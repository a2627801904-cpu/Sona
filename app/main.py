"""LiveSub-Hub entry point.

``(no flag)``   full desktop mode: gateway + engines + capture + PySide6 HUD
``--headless``  gateway + engines + capture, no GUI
``--cli``       terminal debug mode, prints the bilingual stream
``--no-audio``  gateway only, no capture pipeline
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import threading
import time
from typing import Any

import qrcode
import uvicorn

from app.core.config import Config, PresetManager, detect_lan_ip, load_config
from app.core.desktop import (
    grab_single_instance,
    notify_second_instance,
    redirect_stdio,
)
from app.core.pipeline import LivePipeline
from app.core.process_manager import ProcessManager
from app.server.api import AppContext, create_app, forward_event
from app.services.asr_service import ASRService
from app.services.mt_service import MTService

log = logging.getLogger("livesub.main")


def _uvicorn_config(app: Any, args: argparse.Namespace, ctx: AppContext) -> uvicorn.Config:
    """Build a uvicorn config that never touches a console.

    ``log_config=None`` keeps uvicorn from installing its own StreamHandler,
    which would call ``isatty()`` on the redirected stream and crash under
    ``--windowed``; the project file logger already captures everything.
    """
    return uvicorn.Config(
        app,
        host=args.host or ctx.config.server["host"],
        port=args.port or int(ctx.config.server["port"]),
        log_level="warning",
        access_log=False,
        log_config=None,
        # P1-15: never wait forever on a live phone WebSocket or keep-alive HTTP
        # connection during shutdown; uvicorn cancels remaining tasks after this grace period.
        timeout_graceful_shutdown=1,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="livesub-hub")
    parser.add_argument("--cli", action="store_true", help="终端调试模式，不启动网关")
    parser.add_argument("--headless", action="store_true", help="无 GUI，仅网关 + 引擎")
    parser.add_argument("--no-audio", action="store_true", help="不启动内录与实时流水线")
    parser.add_argument("--audio-file", default="", help="用 WAV 文件替代系统内录")
    parser.add_argument("--mode", default="", help="覆盖初始 ASR 模式")
    parser.add_argument("--preset", default="", help="覆盖初始术语预设")
    parser.add_argument("--host", default="", help="覆盖网关监听地址")
    parser.add_argument("--port", type=int, default=0, help="覆盖网关端口")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def build_context(config: Config, with_pipeline: bool, cli: bool) -> AppContext:
    presets = PresetManager()
    ctx = AppContext(
        config=config,
        processes=None,  # type: ignore[arg-type]
        presets=presets,
        asr=None,  # type: ignore[arg-type]
        mt=None,  # type: ignore[arg-type]
        lan_ip=detect_lan_ip(),
        port=int(config.server["port"]),
    )

    processes = ProcessManager(config, on_event=lambda ev: forward_event(ctx, ev))
    ctx.processes = processes
    ctx.asr = ASRService(config, processes, presets)
    ctx.mt = MTService(config, processes)

    if with_pipeline:
        async def publish(event: dict[str, Any]) -> None:
            if cli:
                print_event(event)
            await ctx.emit(event)

        ctx.pipeline = LivePipeline(config, processes, presets, ctx.asr, ctx.mt, publish)

    return ctx


def print_event(event: dict[str, Any]) -> None:
    stamp = time.strftime("%H:%M:%S")
    kind = event.get("type")
    if kind == "subtitle":
        print(f"[{stamp}] #{event['id']} {event.get('lang', '')} asr {event.get('asr_ms', 0)}ms")
        print(f"  SRC  {event['source']}", flush=True)
        print("  DST  …", flush=True)
    elif kind == "translation":
        print(f"  DST  {event['translation']}  (mt {event.get('mt_ms', 0)}ms)", flush=True)
    elif kind == "status":
        print(
            f"[{stamp}] asr={event.get('asr_state')} mode={event.get('asr_mode')} "
            f"mt_ready={event.get('mt_ready')}",
            flush=True,
        )


async def shutdown(ctx: AppContext) -> None:
    log.info("shutting down")

    async def _close_clients() -> None:
        for closer in (ctx.asr.close, ctx.mt.close):
            try:
                await closer()
            except Exception:  # noqa: BLE001
                log.exception("client close failed")

    async def _stop_pipeline() -> None:
        if ctx.pipeline is not None:
            await ctx.pipeline.stop()

    await asyncio.gather(
        _stop_pipeline(),
        _close_clients(),
        ctx.processes.stop(),
        return_exceptions=True,
    )
    log.info("all child processes released")


def _install_stop(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    def handler(*_: Any) -> None:
        loop.call_soon_threadsafe(stop.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):  # pragma: no cover - platform dependent
            pass


async def _boot(ctx: AppContext, args: argparse.Namespace) -> None:
    try:
        await ctx.processes.start()
    except Exception as exc:  # noqa: BLE001 - keep the gateway alive and report the state
        log.error("引擎启动失败：%r", exc)
        await ctx.broadcast_status()
        return

    if ctx.pipeline is None:
        return
    try:
        await ctx.pipeline.start(audio_file=args.audio_file or None)
    except Exception as exc:  # noqa: BLE001
        log.error("实时流水线启动失败：%r", exc)


async def run_cli(ctx: AppContext, args: argparse.Namespace) -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    _install_stop(loop, stop)

    await _boot(ctx, args)
    try:
        await stop.wait()
    finally:
        await shutdown(ctx)


async def run_service(ctx: AppContext, args: argparse.Namespace) -> None:
    app = create_app(ctx)
    server = uvicorn.Server(_uvicorn_config(app, args, ctx))
    boot = asyncio.create_task(_boot(ctx, args))
    try:
        await server.serve()
    finally:
        boot.cancel()
        try:
            await boot
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        await shutdown(ctx)


def _uvicorn_server(ctx: AppContext, args: argparse.Namespace) -> uvicorn.Server:
    return uvicorn.Server(_uvicorn_config(create_app(ctx), args, ctx))


async def run_desktop_backend(ctx: AppContext, args: argparse.Namespace) -> None:
    """Gateway + engines + capture, all on the backend loop."""
    ctx.stop_event = asyncio.Event()  # type: ignore[attr-defined]
    await ctx.broadcast_status()

    server = _uvicorn_server(ctx, args)
    serve = asyncio.create_task(server.serve())
    boot = asyncio.create_task(_boot(ctx, args))

    await ctx.stop_event.wait()  # type: ignore[attr-defined]
    server.should_exit = True
    boot.cancel()
    await ctx.hub.close_all()

    async def _stop_server() -> None:
        try:
            await serve
        except Exception:  # noqa: BLE001
            log.exception("gateway stopped with an error")

    async def _stop_boot() -> None:
        try:
            await boot
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    await asyncio.gather(_stop_server(), _stop_boot(), shutdown(ctx))


def _loop_worker(
    loop: asyncio.AbstractEventLoop, ctx: AppContext, args: argparse.Namespace, bridge: Any
) -> None:
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run_desktop_backend(ctx, args))
    except Exception:  # noqa: BLE001
        log.exception("backend loop crashed")
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:  # noqa: BLE001
            pass
        loop.close()
        bridge.emit_finished()


def app_icon() -> QIcon | None:
    """Load assets/app_icon.ico when available."""
    from PySide6.QtGui import QIcon

    from app.core.paths import PROJECT_ROOT

    candidate = PROJECT_ROOT / "assets" / "app_icon.ico"
    if candidate.exists():
        icon = QIcon(str(candidate))
        if not icon.isNull():
            return icon
    return None


def run_desktop(ctx: AppContext, args: argparse.Namespace) -> int:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QDesktopServices, QIcon
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon

    from app.audio.capture import list_loopback_devices
    from app.ui.bridge import UiBridge, UiController
    from app.ui.overlay import SubtitleOverlay
    from app.ui.qr_dialog import QrDialog
    from app.ui.settings import UiState
    from app.ui.tray import TrayIcon

    app = QApplication(sys.argv[:1])
    app.setApplicationName("声映 Sona")
    app.setQuitOnLastWindowClosed(False)

    icon = app_icon()
    if icon is not None:
        app.setWindowIcon(icon)

    bridge = UiBridge()
    ctx.ui_sink = bridge.emit_event

    loop = asyncio.new_event_loop()
    controller = UiController(ctx, loop, bridge)

    ui_cfg = ctx.config.ui
    state = UiState(
        str(ui_cfg.get("state_file", "ui_state.json")),
        defaults={
            "width": ui_cfg.get("width"),
            "height": ui_cfg.get("height"),
            "font_size": ui_cfg.get("font_size"),
            "src_font_ratio": ui_cfg.get("src_font_ratio"),
            "background_opacity": ui_cfg.get("background_opacity"),
            "max_lines": ui_cfg.get("max_lines"),
            "display_mode": ui_cfg.get("display_mode"),
            "idle_fade_enabled": ui_cfg.get("idle_fade_enabled"),
        },
    )

    modes = [(key, cfg.get("label", key)) for key, cfg in ctx.config.asr["modes"].items()]
    presets = [(item["name"], item["label"] or item["name"]) for item in ctx.presets.list()]
    devices = [item["name"] for item in list_loopback_devices()]

    overlay = SubtitleOverlay(state, modes, presets, devices, controller)

    def open_pair() -> None:
        dialog = QrDialog(ctx.port, ctx.auth_token, overlay)
        overlay.track_qr_dialog(dialog)
        try:
            dialog.exec()
        finally:
            overlay.track_qr_dialog(None)

    def open_web() -> None:
        url = ctx.base_url + (f"/?token={ctx.auth_token}" if ctx.auth_token else "/")
        QDesktopServices.openUrl(QUrl(url))

    force_timer = QTimer()
    force_timer.setSingleShot(True)
    force_timer.setInterval(10000)

    def force_quit() -> None:
        log.warning("后端未在 10 秒内退出，强制回收引擎进程")
        ctx.processes.force_kill_all()
        # P1-15: also wake the backend loop so its shutdown() actually runs
        # instead of being abandoned when the daemon thread is dropped.
        stop_event = getattr(ctx, "stop_event", None)
        if stop_event is not None:
            try:
                loop.call_soon_threadsafe(stop_event.set)
            except RuntimeError:
                pass
        app.quit()

    force_timer.timeout.connect(force_quit)

    def request_quit() -> None:
        if controller.stopping:
            return
        controller.request_stop()
        overlay.shutdown()
        tray.hide()
        force_timer.start()

    tray = TrayIcon(overlay, controller, modes, open_pair, open_web, request_quit, icon=icon)

    def on_event(payload: dict[str, Any]) -> None:
        kind = payload.get("type")
        if kind == "subtitle":
            overlay.add_subtitle(payload)
        elif kind == "translation":
            overlay.add_translation(payload)
        elif kind == "subtitle_partial":
            overlay.upsert_partial(payload)
        elif kind == "translation_partial":
            overlay.fill_partial_translation(payload)
        elif kind == "clear":
            overlay.clear_subtitles()
        elif kind == "status":
            overlay.apply_status(payload)
            tray.apply_status(payload)

    def on_failure(message: str) -> None:
        overlay.toast.show_text(message, overlay, 2600)

    bridge.event.connect(on_event)
    bridge.failed.connect(on_failure)
    bridge.loop_finished.connect(app.quit)
    overlay.pair_requested.connect(open_pair)
    overlay.closed.connect(request_quit)
    app.aboutToQuit.connect(overlay.shutdown)
    app.aboutToQuit.connect(lambda: ctx.processes.force_kill_all())

    thread = threading.Thread(
        target=_loop_worker, args=(loop, ctx, args, bridge), name="livesub-backend", daemon=True
    )
    thread.start()

    if state.get("visible", True):
        overlay.show()
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray.show()
        if overlay.hotkey_failures:
            tray.notify(
                "部分全局快捷键暂不可用",
                "已被其他应用占用：" + "、".join(overlay.hotkey_failures),
            )

    announce(ctx)
    code = app.exec()
    thread.join(timeout=15)
    return code


def announce(ctx: AppContext) -> None:
    log_url = ctx.base_url + ("/?token=***" if ctx.auth_token else "")
    log.info("gateway at %s", log_url)
    # Only emit the raw pairing URL (with token) and ASCII QR when attached to a
    # real terminal; redirected logs (e.g. logs/app.log) must never receive secrets.
    isatty = getattr(sys.stdout, "isatty", None)
    if not callable(isatty) or not isatty():
        return
    url = ctx.base_url
    if ctx.auth_token:
        url += f"/?token={ctx.auth_token}"
    print(f"声映 Sona 服务地址: {url}", flush=True)
    if ctx.lan_ip.startswith("127."):
        print("提示：未探测到局域网地址，连接副屏时请检查局域网或设置 LIVESUB_LAN_IP", flush=True)
    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    redirect_stdio()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    if not args.cli and not grab_single_instance():
        log.warning("LiveSub-Hub 已在运行，本次启动仅为提醒")
        notify_second_instance()
        return 0

    config = load_config()
    if args.mode:
        config.asr["mode"] = args.mode

    with_pipeline = not args.no_audio
    ctx = build_context(config, with_pipeline, args.cli)

    if args.preset and ctx.pipeline is not None:
        try:
            ctx.pipeline.set_preset(args.preset)
        except KeyError:
            log.warning("未知预设：%s", args.preset)

    if args.cli:
        runner = run_cli
    elif args.headless:
        announce(ctx)
        runner = run_service
    else:
        return run_desktop(ctx, args)

    try:
        asyncio.run(runner(ctx, args))
    except KeyboardInterrupt:
        ctx.processes.force_kill_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
