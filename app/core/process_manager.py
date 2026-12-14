"""Lifecycle management for the two local inference engines.

* ``speech serve``  -> ASR on 127.0.0.1:8081 (one model resident at a time)
* ``llama-server``  -> Hy-MT3 translation on 127.0.0.1:8082

Both are killed as process trees on stop, so no orphan can keep VRAM busy.
"""

from __future__ import annotations

import asyncio
import atexit
import ctypes
import logging
import os
import subprocess
import threading
import time
from collections import deque
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from app.core.config import PROJECT_ROOT, Config

log = logging.getLogger("livesub.process")

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

LOG_DIR = PROJECT_ROOT / "logs"


def _child_env() -> dict[str, str]:
    """Environment for engine subprocesses.

    Windows limits a process environment block to 32767 characters; some
    launchers (agent shells, CI) inject very large variables and an oversized
    block corrupts the child's heap at startup (0xC0000374 in llama-server).
    Drop the largest non-essential variables until the block fits.
    """
    env = dict(os.environ)
    if os.name != "nt":
        return env

    def block_size(e: dict[str, str]) -> int:
        return sum(len(k) + len(v) + 2 for k, v in e.items()) + 2

    if block_size(env) <= 32000:
        return env
    essential = {
        "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "COMSPEC",
        "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "PROGRAMFILES",
        "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
        "COMMONPROGRAMW6432", "HOMEDRIVE", "HOMEPATH", "OS", "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
        "PROCESSOR_REVISION", "SYSTEMDRIVE", "ALLUSERSPROFILE", "PUBLIC",
        "SPEECH_MODEL_DIR", "CUDA_PATH", "CUDA_VISIBLE_DEVICES", "VK_DRIVER_FILES",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    }
    droppable = sorted(
        (k for k in env if k.upper() not in essential),
        key=lambda k: len(env[k]),
        reverse=True,
    )
    for key in droppable:
        if block_size(env) <= 32000:
            break
        log.warning("dropping oversized env var %s (%d chars) for engine child", key, len(env[key]))
        env.pop(key, None)
    return env


def _no_window_flags() -> int:
    """Windows: never let a child engine pop its own black console window."""
    if os.name == "nt":
        return subprocess.CREATE_NO_WINDOW
    return 0


class ASRState(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    READY = "ready"
    SWITCHING = "switching"
    ERROR = "error"


class SwitchInProgress(RuntimeError):
    """Raised when a hot switch is requested while one is already running."""


class EngineUnavailable(RuntimeError):
    """Raised when a request arrives while the engine is not ready."""


def _kill_tree(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/F", "/T", "/PID", str(pid)],
        capture_output=True,
        check=False,
        creationflags=_no_window_flags(),
    )


# --------------------------------------------------------------- job object

_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JobObject:
    """Kills every assigned engine as soon as this process goes away.

    ``taskkill /F`` on the hub, a closed terminal or a crash would otherwise
    leave speech.exe and llama-server.exe holding VRAM.
    """

    def __init__(self) -> None:
        self._handle: int | None = None
        self._kernel32: Any = None
        self._close_lock = threading.Lock()
        if os.name != "nt":
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            log.warning("CreateJobObject failed: %s", ctypes.get_last_error())
            return
        info = _ExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            handle,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            log.warning("SetInformationJobObject failed: %s", ctypes.get_last_error())
            kernel32.CloseHandle(handle)
            return
        self._kernel32 = kernel32
        self._handle = handle

    def assign(self, proc: subprocess.Popen[bytes]) -> None:
        if self._handle is None:
            return
        if not self._kernel32.AssignProcessToJobObject(self._handle, int(proc._handle)):  # noqa: SLF001
            log.warning("AssignProcessToJobObject failed: %s", ctypes.get_last_error())

    @property
    def closed(self) -> bool:
        return self._handle is None

    def close(self) -> None:
        with self._close_lock:
            if self._handle is not None:
                self._kernel32.CloseHandle(self._handle)
                self._handle = None


class _Engine:
    def __init__(self, name: str, host: str, port: int, job: JobObject) -> None:
        self.name = name
        self.host = host
        self.port = port
        self.job = job
        self.proc: subprocess.Popen | None = None
        self.log_path: Path | None = None
        # P1-15: force_quit / atexit / backend shutdown may call kill()
        # concurrently from different threads; make it idempotent and safe.
        self._kill_lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def alive(self) -> bool:
        proc = self.proc
        return proc is not None and proc.poll() is None

    def spawn(self, cmd: list[str], cwd: Path, env: dict[str, str]) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = LOG_DIR / f"{self.name}.log"
        handle = open(self.log_path, "ab", buffering=0)
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                env=env,
                stdout=handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | _no_window_flags(),
            )
        finally:
            # P2-1: the child owns a duplicated handle; close ours deterministically.
            handle.close()
        self.job.assign(self.proc)
        log.info("%s started pid=%s cmd=%s", self.name, self.proc.pid, " ".join(cmd))

    def kill(self) -> None:
        with self._kill_lock:
            proc = self.proc
            if proc is None:
                return
            self.proc = None
            pid = proc.pid
            if proc.poll() is None and self.job.closed:
                # JobObject.close() already sent kernel termination; brief wait avoids spawning taskkill.exe.
                try:
                    proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is None:
                _kill_tree(pid)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    log.warning("%s pid=%s did not exit after taskkill", self.name, pid)
            log.info("%s stopped pid=%s", self.name, pid)


class ProcessManager:
    def __init__(self, config: Config, on_event: EventCallback | None = None) -> None:
        self.config = config
        self.on_event = on_event

        self._job = JobObject()
        self._asr = _Engine("speech", config.asr["host"], config.asr["port"], self._job)
        self._mt = _Engine("llama-server", config.mt["host"], config.mt["port"], self._job)

        self._client = httpx.AsyncClient(trust_env=False, timeout=5.0)
        self._switch_lock = asyncio.Lock()

        self.asr_state = ASRState.STOPPED
        self.asr_mode: str = config.asr["mode"]
        self.asr_error: str = ""
        self.mt_ready = False
        self.mt_error: str = ""
        self.device_warning: str = ""
        self.device_used: str = config.asr["device"]

        self._stopping = False
        self._watchdog_task: asyncio.Task[Any] | None = None
        self._switch_task: asyncio.Task[Any] | None = None
        self.asr_restarts = 0
        self.mt_restarts = 0
        self._restart_window_sec = 600.0
        self._max_auto_restarts = 2
        self._restart_times: dict[str, deque[float]] = {
            "asr": deque(),
            "mt": deque(),
        }

        atexit.register(self.force_kill_all)

    # ------------------------------------------------------------------ events

    async def _emit(self, event: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            await self.on_event(event)
        except Exception:  # noqa: BLE001 - a listener must never break the state machine
            log.exception("event listener failed")

    async def _emit_status(self) -> None:
        await self._emit({"type": "status", **self.status()})

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        return {
            "asr_state": self.asr_state.value,
            "asr_mode": self.asr_mode,
            "asr_error": self.asr_error,
            "mt_ready": self.mt_ready,
            "mt_error": self.mt_error,
            "device_used": self.device_used,
            "device_warning": self.device_warning,
            "asr_restarts": self.asr_restarts,
            "mt_restarts": self.mt_restarts,
        }

    def require_asr_ready(self) -> None:
        if self.asr_state != ASRState.READY:
            raise EngineUnavailable(
                f"ASR 不可用（当前状态 {self.asr_state.value}）"
            )

    # ------------------------------------------------------------------ device

    def probe_devices(self) -> list[dict[str, str]]:
        """Run ``speech devices`` and return [{name, kind, description}]."""
        exe = self.config.resolve_path(self.config.asr["exe"])
        if not exe.exists():
            return []
        env = _child_env()
        env["SPEECH_MODEL_DIR"] = str(self.config.resolve_path(self.config.asr["model_dir"]))
        try:
            out = subprocess.run(
                [str(exe), "devices"],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
                check=False,
                creationflags=_no_window_flags(),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("speech devices failed: %r", exc)
            return []

        devices: list[dict[str, str]] = []
        for line in out.stdout.splitlines():
            parts = line.split(None, 2)
            if len(parts) < 3:
                continue
            devices.append(
                {"name": parts[0], "kind": parts[1], "description": parts[2].strip()}
            )
        return devices

    def resolve_device(self) -> str:
        """Make sure the configured Vulkan device is an NVIDIA GPU.

        A driver update can renumber devices and silently drop the model onto
        the integrated GPU, so the choice is verified on every start.
        """
        wanted = self.config.asr["device"]
        devices = self.probe_devices()
        if not devices:
            self.device_warning = "无法读取 speech devices，沿用配置设备名"
            self.device_used = wanted
            return wanted

        by_name = {d["name"]: d for d in devices}
        chosen = by_name.get(wanted)
        if chosen and chosen["kind"] == "gpu" and "NVIDIA" in chosen["description"].upper():
            self.device_warning = ""
            self.device_used = wanted
            return wanted

        nvidia = [
            d for d in devices
            if d["kind"] == "gpu" and "NVIDIA" in d["description"].upper()
        ]
        if nvidia:
            self.device_used = nvidia[0]["name"]
            self.device_warning = (
                f"配置的设备 {wanted} 不是 NVIDIA 独显，已自动改用 "
                f"{self.device_used}（{nvidia[0]['description']}）"
            )
            log.warning(self.device_warning)
            return self.device_used

        self.device_used = wanted
        self.device_warning = (
            f"未找到 NVIDIA Vulkan 设备，ASR 可能落到核显或 CPU（当前沿用 {wanted}）"
        )
        log.warning(self.device_warning)
        return wanted

    # ------------------------------------------------------------------ health

    async def _wait_health(self, engine: _Engine, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not engine.alive:
                return False
            try:
                resp = await self._client.get(f"{engine.base_url}/health")
                if resp.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
        return False

    # ------------------------------------------------------------------ asr

    def _asr_env(self) -> dict[str, str]:
        env = _child_env()
        env["SPEECH_MODEL_DIR"] = str(self.config.resolve_path(self.config.asr["model_dir"]))
        return env

    async def _start_asr(self, mode: str) -> None:
        exe = self.config.resolve_path(self.config.asr["exe"])
        mode_cfg = self.config.asr_mode(mode)
        device = self.resolve_device()
        cmd = [
            str(exe),
            "serve",
            mode_cfg["model"],
            "--host",
            self.config.asr["host"],
            "--port",
            str(self.config.asr["port"]),
            "--device",
            device,
        ]
        self._asr.spawn(cmd, cwd=exe.parent, env=self._asr_env())

        ok = await self._wait_health(self._asr, float(self.config.asr["startup_timeout_sec"]))
        if not ok:
            tail = ""
            if self._asr.log_path and self._asr.log_path.exists():
                tail = self._asr.log_path.read_text(encoding="utf-8", errors="ignore")[-800:]
            self._asr.kill()
            raise RuntimeError(f"speech serve 启动超时或失败：{tail.strip()[-400:]}")

    async def _stop_asr(self) -> None:
        self._asr.kill()
        await asyncio.sleep(0.5)

    async def start_asr(self) -> None:
        self.asr_state = ASRState.STARTING
        self.asr_error = ""
        await self._emit_status()
        try:
            await self._start_asr(self.asr_mode)
            self.asr_state = ASRState.READY
        except Exception as exc:  # noqa: BLE001
            self.asr_state = ASRState.ERROR
            self.asr_error = str(exc)
            raise
        finally:
            await self._emit_status()

    def is_same_model(self, mode: str) -> bool:
        """True when ``mode`` uses the already-loaded, live ASR model."""
        if self.asr_state != ASRState.READY or not self._asr.alive:
            return False
        return (
            self.config.asr_mode(mode)["model"]
            == self.config.asr_mode(self.asr_mode)["model"]
        )

    def request_switch(self, mode: str) -> asyncio.Task:
        """Start a hot switch and return immediately.

        Same-model switches (e.g. Cohere en <-> mix) flip mode
        in place without killing or reloading speech.cpp. Cross-model switches
        transition to SWITCHING before returning so concurrent requests reject.
        """
        if mode not in self.config.asr["modes"]:
            raise KeyError(f"unknown asr mode: {mode}")
        if self.asr_state == ASRState.SWITCHING:
            raise SwitchInProgress("模型切换中，请等待完成")
        if mode == self.asr_mode and self.asr_state == ASRState.READY:
            raise ValueError("already running this mode")

        self.asr_error = ""
        if self.is_same_model(mode):
            self.asr_mode = mode
            task = asyncio.create_task(self._emit_status())
            setattr(task, "_instant_switch", True)
            self._switch_task = task
            log.info("instant asr mode switch -> %s", mode)
            return task

        self.asr_state = ASRState.SWITCHING
        self._switch_task = asyncio.create_task(self._do_switch(mode))
        return self._switch_task

    async def _do_switch(self, mode: str) -> None:
        await self._emit_status()
        async with self._switch_lock:
            try:
                await self._stop_asr()
                await self._start_asr(mode)
                self.asr_mode = mode
                self.asr_state = ASRState.READY
            except Exception as exc:  # noqa: BLE001
                self.asr_state = ASRState.ERROR
                self.asr_error = str(exc)
            finally:
                await self._emit_status()

    # ------------------------------------------------------------------ mt

    async def start_mt(self) -> None:
        exe = self.config.resolve_path(self.config.mt["exe"])
        model = self.config.resolve_path(self.config.mt["model"])
        if not model.exists():
            self.mt_error = f"翻译模型不存在：{model}"
            raise RuntimeError(self.mt_error)

        cmd = [
            str(exe),
            "-m",
            str(model),
            "-ngl",
            str(self.config.mt["ngl"]),
            "-fa",
            "on",
            "-c",
            # 每槽位至少 2048 token：术语块+上下文+输出余量（--parallel 2 均分）
            str(max(4096, int(self.config.mt["ctx"]))),
            "--parallel",
            str(self.config.mt["parallel"]),
            "--host",
            self.config.mt["host"],
            "--port",
            str(self.config.mt["port"]),
        ]
        self._mt.spawn(cmd, cwd=exe.parent, env=_child_env())

        ok = await self._wait_health(self._mt, float(self.config.mt["startup_timeout_sec"]))
        if not ok:
            tail = ""
            if self._mt.log_path and self._mt.log_path.exists():
                tail = self._mt.log_path.read_text(encoding="utf-8", errors="ignore")[-800:]
            self._mt.kill()
            self.mt_error = f"llama-server 启动超时或失败：{tail.strip()[-400:]}"
            raise RuntimeError(self.mt_error)
        self.mt_ready = True
        self.mt_error = ""

    # ------------------------------------------------------------------ watchdog

    def _can_restart(self, kind: str) -> bool:
        now = time.monotonic()
        dq = self._restart_times[kind]
        while dq and now - dq[0] > self._restart_window_sec:
            dq.popleft()
        return len(dq) < self._max_auto_restarts

    async def _recover_asr(self) -> None:
        if not self._can_restart("asr"):
            return
        dq = self._restart_times["asr"]
        dq.append(time.monotonic())
        backoff = 2.0 if len(dq) == 1 else 5.0
        await asyncio.sleep(backoff)
        if self._stopping:
            return
        async with self._switch_lock:
            if self._stopping or self.asr_state != ASRState.ERROR:
                return
            log.warning("watchdog restarting ASR engine (mode=%s)", self.asr_mode)
            try:
                await self._stop_asr()
                await self._start_asr(self.asr_mode)
                self.asr_restarts += 1
                self.asr_state = ASRState.READY
                self.asr_error = ""
            except Exception as exc:  # noqa: BLE001
                self.asr_state = ASRState.ERROR
                self.asr_error = str(exc)
            finally:
                await self._emit_status()

    async def _recover_mt(self) -> None:
        if not self._can_restart("mt"):
            return
        dq = self._restart_times["mt"]
        dq.append(time.monotonic())
        backoff = 2.0 if len(dq) == 1 else 5.0
        await asyncio.sleep(backoff)
        if self._stopping:
            return
        async with self._switch_lock:
            if self._stopping or self.mt_ready:
                return
            log.warning("watchdog restarting MT engine")
            try:
                self._mt.kill()
                await self.start_mt()
                self.mt_restarts += 1
            except Exception as exc:  # noqa: BLE001
                self.mt_ready = False
                self.mt_error = str(exc)
            finally:
                await self._emit_status()

    async def _watchdog_loop(self) -> None:
        """Zero-overhead process liveness patrol (poll() only, no GPU/HTTP probe)."""
        while not self._stopping:
            await asyncio.sleep(2.0)
            if self._stopping:
                return
            if (
                self.asr_state == ASRState.READY
                and self.asr_state != ASRState.SWITCHING
                and not self._asr.alive
            ):
                log.error("speech.cpp exited unexpectedly; flagging ERROR")
                self.asr_state = ASRState.ERROR
                self.asr_error = "ASR 引擎进程意外退出"
                await self._emit_status()
                await self._recover_asr()
            if self.mt_ready and not self._mt.alive:
                log.error("llama-server exited unexpectedly; flagging mt_ready=False")
                self.mt_ready = False
                self.mt_error = "翻译引擎进程意外退出"
                await self._emit_status()
                await self._recover_mt()

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self._stopping = False
        await self.start_mt()
        await self._emit_status()
        await self.start_asr()
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(
                self._watchdog_loop(), name="engine-watchdog"
            )

    async def stop(self) -> None:
        # Idempotent: force_quit / atexit may already have killed the engines.
        self._stopping = True
        for task in (self._watchdog_task, self._switch_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        self._watchdog_task = None
        self._switch_task = None
        self._job.close()
        await asyncio.gather(
            asyncio.to_thread(self._asr.kill),
            asyncio.to_thread(self._mt.kill),
            return_exceptions=True,
        )
        self.asr_state = ASRState.STOPPED
        self.mt_ready = False
        if not self._client.is_closed:
            await self._client.aclose()

    def force_kill_all(self) -> None:
        """Synchronous last-resort cleanup, safe to call from atexit."""
        try:
            self._asr.kill()
            self._mt.kill()
        except Exception:  # noqa: BLE001
            pass
