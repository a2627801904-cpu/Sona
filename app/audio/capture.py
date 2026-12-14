"""Windows WASAPI loopback capture with real-time 16 kHz mono resampling.

The capture runs on its own thread and pushes fixed-size 16 kHz mono frames
into an ``asyncio.Queue``.  A device change or a broken stream is detected and
the stream is reopened, so a device unplug does not kill the session.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
from scipy.signal import resample_poly

from app.core.config import Config

log = logging.getLogger("livesub.capture")

try:
    import pyaudiowpatch as pyaudio
except ImportError:  # pragma: no cover - non Windows
    pyaudio = None  # type: ignore[assignment]


def list_loopback_devices() -> list[dict[str, Any]]:
    if pyaudio is None:
        return []
    audio = pyaudio.PyAudio()
    try:
        wasapi = audio.get_host_api_info_by_type(pyaudio.paWASAPI)
        out: list[dict[str, Any]] = []
        for idx in range(audio.get_device_count()):
            info = audio.get_device_info_by_index(idx)
            if info.get("hostApi") != wasapi["index"]:
                continue
            if not info.get("isLoopbackDevice"):
                continue
            out.append(
                {
                    "index": idx,
                    "name": info["name"],
                    "channels": int(info["maxInputChannels"]),
                    "sample_rate": int(info["defaultSampleRate"]),
                }
            )
        return out
    finally:
        audio.terminate()


class _Resampler:
    """Block resampler that keeps a pre-roll so block edges stay continuous."""

    def __init__(self, src_rate: int, dst_rate: int) -> None:
        self.src_rate = src_rate
        self.dst_rate = dst_rate
        g = math.gcd(dst_rate, src_rate)
        self.up = dst_rate // g
        self.down = src_rate // g
        # pre-roll length must map to a whole number of output samples
        self.pre_len = self.down * max(1, math.ceil(512 / self.down))
        self.pre_out = self.pre_len * self.up // self.down
        self._tail = np.zeros(0, dtype=np.float32)

    def process(self, block: np.ndarray) -> np.ndarray:
        if self.src_rate == self.dst_rate:
            return block
        merged = np.concatenate([self._tail, block]) if self._tail.size else block
        out = resample_poly(merged, self.up, self.down).astype(np.float32)
        if self._tail.size:
            out = out[self.pre_out :]
        keep = min(self.pre_len, merged.size)
        self._tail = merged[-keep:].copy()
        return out


class LoopbackCapture:
    """Captures system audio and emits 16 kHz mono int16 frames."""

    def __init__(self, config: Config, out_queue: "queue.Queue[np.ndarray]") -> None:
        self.config = config
        self.out_queue = out_queue
        self.frame_samples = int(config.audio["frame_samples"])
        self.target_rate = int(config.audio["sample_rate"])
        self.device_name: str = config.audio.get("device", "") or ""

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._cb_queue: "queue.Queue[tuple[bytes, int] | None]" = queue.Queue(maxsize=64)
        self._pending = np.zeros(0, dtype=np.float32)
        self._resampler: _Resampler | None = None
        self._stream = None
        self._audio = None
        self.dropped_frames = 0

    # ------------------------------------------------------------------ device

    def set_device(self, name: str) -> None:
        self.device_name = name or ""
        log.info("capture device set to %r", self.device_name)

    def _pick_device(self) -> dict[str, Any] | None:
        try:
            devices = list_loopback_devices()
        except Exception as exc:  # noqa: BLE001 - P2-4: device storm must not kill the thread
            log.warning("枚举内录设备失败：%r", exc)
            return None
        if not devices:
            return None
        if self.device_name:
            for dev in devices:
                if self.device_name.lower() in dev["name"].lower():
                    return dev
            log.warning("device %r not found, falling back to default loopback", self.device_name)
        if pyaudio is None:
            return None
        try:
            audio = pyaudio.PyAudio()
        except Exception as exc:  # noqa: BLE001
            log.warning("初始化 PortAudio 失败：%r", exc)
            return None
        try:
            default = audio.get_default_wasapi_loopback()
            for dev in devices:
                if dev["index"] == default["index"]:
                    return dev
            return devices[0]
        except Exception as exc:  # noqa: BLE001 - no default device right now
            log.warning("读取默认内录设备失败，回退第一个可用设备：%r", exc)
            return devices[0]
        finally:
            audio.terminate()

    # ------------------------------------------------------------------ stream

    def _open(self) -> bool:
        if pyaudio is None:
            log.error("pyaudiowpatch 未安装，无法进行 WASAPI 内录")
            return False
        try:
            device = self._pick_device()
        except Exception as exc:  # noqa: BLE001 - P2-4 belt & braces
            log.warning("选择内录设备失败：%r", exc)
            return False
        if device is None:
            log.error("未找到 WASAPI Loopback 设备")
            return False

        try:
            self._audio = pyaudio.PyAudio()
        except Exception as exc:  # noqa: BLE001
            log.warning("初始化 PortAudio 失败：%r", exc)
            self._audio = None
            return False
        rate = device["sample_rate"]
        channels = max(1, device["channels"])
        self._resampler = _Resampler(rate, self.target_rate)
        self._pending = np.zeros(0, dtype=np.float32)

        def _on_audio(
            in_data: bytes | None,
            _frame_count: int,
            _time_info: Any,
            _status_flags: int,
        ) -> tuple[None, int]:
            if self._stop.is_set():
                return (None, pyaudio.paComplete)
            if in_data:
                try:
                    self._cb_queue.put_nowait((in_data, channels))
                except queue.Full:
                    self.dropped_frames += 1
            return (None, pyaudio.paContinue)

        try:
            self._stream = self._audio.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=device["index"],
                frames_per_buffer=4096,
                stream_callback=_on_audio,
            )
            self._stream.start_stream()
        except Exception as exc:  # noqa: BLE001
            log.error("打开内录设备失败：%r", exc)
            self._close()
            return False

        log.info(
            "capturing %s @ %d Hz x%d -> %d Hz mono",
            device["name"], rate, channels, self.target_rate,
        )
        return True

    def _close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None
        if self._audio is not None:
            try:
                self._audio.terminate()
            except Exception:  # noqa: BLE001
                pass
            self._audio = None

    # ------------------------------------------------------------------ frames

    def _emit(self, samples: np.ndarray) -> None:
        pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
        for start in range(0, pcm.size, self.frame_samples):
            chunk = pcm[start : start + self.frame_samples]
            if chunk.size < self.frame_samples:
                chunk = np.pad(chunk, (0, self.frame_samples - chunk.size))
            try:
                self.out_queue.put_nowait(chunk)
            except queue.Full:
                self.dropped_frames += 1

    def _consume(self, raw: bytes, channels: int) -> None:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            data = data.reshape(-1, channels).mean(axis=1)
        assert self._resampler is not None
        resampled = self._resampler.process(data)
        merged = np.concatenate([self._pending, resampled]) if self._pending.size else resampled
        take = (merged.size // self.frame_samples) * self.frame_samples
        if take:
            self._emit(merged[:take])
        self._pending = merged[take:]

    # ------------------------------------------------------------------ thread

    def _run(self) -> None:
        retry = float(self.config.audio.get("reconnect_interval_sec", 5))
        try:
            while not self._stop.is_set():
                try:
                    if self._stream is None and not self._open():
                        if self._stop.wait(retry):
                            return
                        continue
                    assert self._stream is not None
                    try:
                        item = self._cb_queue.get(timeout=0.25)
                    except queue.Empty:
                        if not self._stream.is_active():
                            raise OSError("WASAPI loopback stream inactive")
                        continue
                    if item is None:
                        return
                    raw, channels = item
                    self._consume(raw, channels)
                except Exception as exc:  # noqa: BLE001
                    if self._stop.is_set():
                        return
                    log.warning("内录流中断，%s 秒后重连：%r", retry, exc)
                    self._close()
                    if self._stop.wait(retry):
                        return
        finally:
            self._close()

    def start(self) -> None:
        self._stop.clear()
        while not self._cb_queue.empty():
            try:
                self._cb_queue.get_nowait()
            except queue.Empty:
                break
        self._thread = threading.Thread(target=self._run, name="loopback-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._cb_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        if self._thread is None or not self._thread.is_alive():
            self._close()


class FileCapture:
    """Feeds a WAV file through the same frame pipeline, at real-time pace.

    Used by ``--cli --audio-file`` to verify the VAD and ASR path without
    depending on what the speakers are playing.
    """

    def __init__(self, config: Config, path: Path, out_queue: "queue.Queue[np.ndarray]") -> None:
        self.config = config
        self.path = path
        self.out_queue = out_queue
        self.frame_samples = int(config.audio["frame_samples"])
        self.target_rate = int(config.audio["sample_rate"])
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="file-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        with wave.open(str(self.path), "rb") as wav:
            if wav.getsampwidth() != 2:
                raise ValueError(
                    f"FileCapture 仅支持 16-bit PCM WAV（当前 {wav.getsampwidth() * 8}-bit）"
                )
            channels = wav.getnchannels()
            rate = wav.getframerate()
            resampler = _Resampler(rate, self.target_rate)
            pending = np.zeros(0, dtype=np.float32)
            block = 4096
            while not self._stop.is_set():
                raw = wav.readframes(block)
                if not raw:
                    break
                data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if channels > 1:
                    data = data.reshape(-1, channels).mean(axis=1)
                merged = np.concatenate([pending, resampler.process(data)]) if pending.size else resampler.process(data)
                take = (merged.size // self.frame_samples) * self.frame_samples
                if take:
                    pcm = np.clip(merged[:take] * 32767.0, -32768, 32767).astype(np.int16)
                    for start in range(0, pcm.size, self.frame_samples):
                        if self._stop.is_set():
                            return
                        chunk = pcm[start : start + self.frame_samples]
                        self.out_queue.put(chunk)
                    time.sleep(take / self.target_rate)
                pending = merged[take:]
            if not self._stop.is_set() and pending.size > 0:
                padded = np.pad(
                    pending, (0, max(0, self.frame_samples - pending.size))
                )
                pcm = np.clip(padded[: self.frame_samples] * 32767.0, -32768, 32767).astype(np.int16)
                self.out_queue.put(pcm)
