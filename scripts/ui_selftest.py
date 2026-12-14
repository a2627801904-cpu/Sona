"""Headless UI self-test.

Covers the stroked subtitle renderer, the switching/ready state machine,
click-through window styles, offline QR generation, the tray menu and the
native hotkey lifecycle.  Rendering is verified by saving PNGs, because the
workstation may be locked.

Usage:  python scripts/ui_selftest.py [output_dir]
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ui.hotkeys import HotkeyManager  # noqa: E402
from app.ui.overlay import (  # noqa: E402
    GWL_EXSTYLE,
    LEAVE_DEBOUNCE_MS,
    WS_EX_TRANSPARENT,
    SubtitleCanvas,
    SubtitleOverlay,
    user32,
)
from app.ui.qr_dialog import QrDialog, list_ipv4, make_qr_pixmap  # noqa: E402
from app.ui.settings import UiState  # noqa: E402
from app.ui.theme import AppleToggleSwitch, BG_SURFACE  # noqa: E402
from app.ui.tray import TrayIcon, make_icon  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))


class FakeConfig:
    ui = {
        "hotkeys": {
            "click_through": "Ctrl+Alt+T",
            "pause": "Ctrl+Alt+P",
            "toggle_visible": "Ctrl+Alt+H",
        },
        "idle_fade_sec": 8,
    }


class FakeContext:
    config = FakeConfig()


class FakeController:
    def __init__(self) -> None:
        self.ctx = FakeContext()
        self.calls: list[tuple[str, Any]] = []

    def switch_mode(self, mode: str) -> None:
        self.calls.append(("mode", mode))

    def set_preset(self, name: str) -> None:
        self.calls.append(("preset", name))

    def set_paused(self, value: bool) -> None:
        self.calls.append(("paused", value))

    def set_vad(self, value: float) -> None:
        self.calls.append(("vad", value))

    def set_device(self, name: str) -> None:
        self.calls.append(("device", name))


def status(state: str, mode: str, **pipeline: Any) -> dict[str, Any]:
    return {
        "type": "status",
        "asr_state": state,
        "asr_mode": mode,
        "mt_ready": True,
        "pipeline": {
            "paused": False,
            "preset": "jp_vtuber_game",
            "vad_threshold": 0.55,
            **pipeline,
        },
    }


def main() -> int:
    app = QApplication(sys.argv[:1])
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "logs")
    out_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- renderer
    canvas = SubtitleCanvas()
    canvas.resize(780, 220)
    canvas.background_opacity = 0.0
    canvas.set_entries(
        [
            {"id": 1, "source": "えーと、今日はこのゲームの実況をします。", "translation": ""},
            {
                "id": 2,
                "source": "We need to rotate to the objective and respawn fast.",
                "translation": "我们需要轮换前往目标点并快速复活。",
            },
        ]
    )
    canvas.set_hint("模型切换中（约 20 秒）…")
    canvas.show()
    app.processEvents()
    check(
        "stroked subtitles render at 0% background",
        canvas.grab().save(str(out_dir / "ui_selftest.png"), "PNG"),
    )

    canvas.background_opacity = 0.35
    canvas.set_hint("")
    app.processEvents()
    check("background box renders", canvas.grab().save(str(out_dir / "ui_selftest_box.png"), "PNG"))

    # Word-aware English wrapping: never split "objective" mid-word when it fits
    from PySide6.QtGui import QFontMetrics as _QFM
    from app.ui.overlay import _wrapped as _wrap_fn

    _, dst_f = canvas._fonts()
    wrapped = _wrap_fn(
        "We need to rotate to the objective fast",
        _QFM(dst_f),
        220,
    )
    check(
        "word-aware wrapping preserves English words",
        all("objective" in ln or not any(p in ln for p in ("objec", "tive")) for ln in wrapped),
        str(wrapped),
    )

    # --------------------------------------------------------------- overlay
    controller = FakeController()
    state = UiState("ui_selftest_state.json", defaults={"x": 200, "y": 200})
    overlay = SubtitleOverlay(
        state,
        [("jp", "日语"), ("en", "英语"), ("mix", "混说")],
        [("jp_vtuber_game", "日语 VTuber"), ("fps_en", "英语 FPS")],
        ["扬声器 (Realtek) [Loopback]"],
        controller,
    )
    overlay.show()
    app.processEvents()
    check("overlay branded as 声映 Sona", overlay.windowTitle() == "声映 Sona", overlay.windowTitle())

    overlay.apply_status(status("ready", "jp"))
    check(
        "ready state enables mode combo",
        overlay.mode_combo.isEnabled() and overlay.mode_combo.currentData() == "jp",
        f"combo={overlay.mode_combo.currentData()}",
    )

    overlay.add_subtitle({"id": 7, "source": "こんにちは", "lang": "ja", "asr_ms": 30})
    overlay.add_translation({"id": 7, "translation": "你好", "mt_ms": 50})
    check(
        "subtitle then translation backfill",
        overlay.canvas._entries[-1]["source"] == "こんにちは"
        and overlay.canvas._entries[-1]["translation"] == "你好",
    )

    overlay.apply_status(status("switching", "jp"))
    before = len(controller.calls)
    overlay._mode_changed(0)
    check(
        "switching disables combo and blocks repeat clicks",
        not overlay.mode_combo.isEnabled()
        and overlay.canvas._hint == "准备中…"
        and len(controller.calls) == before,
        overlay.canvas._hint,
    )

    overlay.apply_status(status("ready", "en"))
    check(
        "ready restores combo and follows remote switch",
        overlay.mode_combo.isEnabled() and overlay.mode_combo.currentData() == "en",
    )
    overlay.mode_combo.setCurrentIndex(overlay.mode_combo.findData("jp"))
    check(
        "local mode change reaches the backend",
        ("mode", "jp") in controller.calls,
        str(controller.calls[-3:]),
    )

    overlay.apply_status(status("ready", "jp", paused=True))
    check("pause state reflected", overlay.pause_button.text() == "继续识别")
    overlay.toggle_pause()
    check("pause toggle reaches backend", ("paused", False) in controller.calls)

    # YouTube-CC minimal: ready state must show NO persistent hint text
    overlay.apply_status(status("ready", "jp"))
    check("ready state has no persistent hint", overlay.canvas._hint == "",
          repr(overlay.canvas._hint))

    # draft → final flow on the HUD
    overlay.upsert_partial({"id": 9, "rev": 1, "text": "こんに", "lang": "ja"})
    overlay.upsert_partial({"id": 9, "rev": 2, "text": "こんにちは", "lang": "ja"})
    overlay.upsert_partial({"id": 9, "rev": 1, "text": "stale", "lang": "ja"})  # 乱序丢弃
    draft_entry = next(e for e in overlay.canvas._entries if e["id"] == 9)
    check("draft grows in place, stale rev dropped",
          draft_entry["source"] == "こんにちは" and draft_entry["is_draft"])
    overlay.fill_partial_translation({"id": 9, "rev": 2, "translation": "你好（草稿）"})
    check("draft translation shown", draft_entry["translation"] == "你好（草稿）")
    overlay.add_subtitle({"id": 9, "source": "こんにちは！", "lang": "ja", "asr_ms": 40})
    overlay.add_translation({"id": 9, "translation": "你好！", "mt_ms": 60})
    check("final locks entry (no draft flag, white)",
          not draft_entry["is_draft"] and draft_entry["translation"] == "你好！")
    overlay.upsert_partial({"id": 9, "rev": 99, "text": "late", "lang": "ja"})
    check("late draft after final ignored", draft_entry["source"] == "こんにちは！")

    overlay._opacity_changed(0)
    check("background opacity to 0%", overlay.canvas.background_opacity == 0.0)
    overlay.lines_combo.setCurrentIndex(0)
    check("max lines switch", overlay.canvas.max_lines == 1, str(overlay.canvas.max_lines))

    # ------------------------------------------- popup / leave-debounce guard
    # Regression: moving the mouse onto a combo popup (a separate top-level
    # window) fires leaveEvent on the overlay; the toolbar must NOT collapse
    # while the popup is open, and selecting an item must still work.
    from PySide6.QtCore import QEvent, QEventLoop, QPointF, QTimer as _QT
    from PySide6.QtGui import QCursor, QEnterEvent

    def pump(ms: int) -> None:
        loop = QEventLoop()
        _QT.singleShot(ms, loop.quit)
        loop.exec()

    screen_top_left = app.primaryScreen().availableGeometry().topLeft()
    QCursor.setPos(screen_top_left.x() + 3, screen_top_left.y() + 3)  # outside overlay
    pump(150)  # let the synthetic cursor move settle before opening the popup

    enter = QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(210, 210))
    overlay.enterEvent(enter)
    app.processEvents()
    check("hover shows micro-dock and tiny gear (≤24px)",
          overlay.hover_dock.isVisible()
          and overlay.settings_button.isVisible()
          and overlay.settings_button.width() <= 24,
          f"dock={overlay.hover_dock.isVisible()} w={overlay.settings_button.width()}")

    dock_buttons = (
        overlay.dock_pause_btn,
        overlay.dock_copy_btn,
        overlay.dock_term_btn,
        overlay.dock_lock_btn,
        overlay.settings_button,
    )
    check(
        "hover dock uses crisp monochrome vector icons",
        all(not b.icon().isNull() for b in dock_buttons),
    )
    is_toggle = isinstance(overlay.streaming_check, AppleToggleSwitch)
    orig_stream = overlay.streaming_check.isChecked()
    overlay.streaming_check.setChecked(not orig_stream)
    flipped_stream = overlay.streaming_check.isChecked()
    overlay.streaming_check.setChecked(orig_stream)
    check(
        "AppleToggleSwitch controls streaming draft toggle",
        is_toggle and flipped_stream == (not orig_stream) and overlay.streaming_check.isChecked() == orig_stream,
    )

    # Dynamic Island mode pill cycles modes directly
    overlay.apply_status(status("ready", "jp"))
    pill_before = overlay.dock_mode_btn.text()
    calls_before = len(controller.calls)
    overlay.dock_mode_btn.click()
    check(
        "Dynamic Island mode pill cycles ASR mode",
        pill_before == "JP" and ("mode", "en") in controller.calls[calls_before:],
        f"pill={pill_before} calls={controller.calls[calls_before:]}",
    )

    overlay.apply_status(status("ready", "jp"))
    overlay._toggle_popover()  # combos live in the popover now
    app.processEvents()
    overlay.mode_combo.showPopup()
    pump(150)  # let the popup container map on screen
    popup_open = (
        overlay.mode_combo.view().isVisible()
        or QApplication.activePopupWidget() is not None
    )
    overlay.leaveEvent(QEvent(QEvent.Leave))
    pump(LEAVE_DEBOUNCE_MS + 250)  # wait past the debounce window
    check(
        "combo popup open: leaveEvent does NOT collapse gear",
        popup_open and overlay.is_interacting() and overlay.settings_button.isVisible(),
        f"popup={popup_open} interacting={overlay.is_interacting()} gear={overlay.settings_button.isVisible()}",
    )
    # select an item while the popup is open — must reach the backend
    overlay.mode_combo.setCurrentIndex(overlay.mode_combo.findData("en"))
    overlay.mode_combo.hidePopup()
    app.processEvents()
    check(
        "selection inside popup reaches backend",
        ("mode", "en") in controller.calls,
        str(controller.calls[-3:]),
    )
    # after the popup closes and the cursor is outside, the debounce collapses.
    # Pin the *physical* cursor to a far corner: is_interacting() also checks
    # the real OS cursor (correct in production), so a stray physical cursor
    # over the overlay would legitimately keep it open and flake the test.
    far = app.primaryScreen().availableGeometry()
    QCursor.setPos(far.right() - 2, far.bottom() - 2)
    pump(60)
    overlay.popover.hide()  # close the popover before expecting collapse
    pump(LEAVE_DEBOUNCE_MS + 250)
    check(
        "gear collapses after popup close + cursor outside",
        not overlay.settings_button.isVisible(),
        f"interacting={overlay.is_interacting()}",
    )

    # settings popover keeps the interaction lock as well
    overlay.enterEvent(enter)
    overlay._toggle_popover()
    app.processEvents()
    popover_open = overlay.popover.isVisible()
    overlay.leaveEvent(QEvent(QEvent.Leave))
    pump(LEAVE_DEBOUNCE_MS + 250)
    check(
        "settings popover open: gear stays and no fade",
        popover_open and overlay.settings_button.isVisible() and overlay.windowOpacity() > 0.99,
        f"popover={popover_open}",
    )
    overlay.popover.hide()
    QCursor.setPos(far.right() - 2, far.bottom() - 2)
    pump(60)
    pump(LEAVE_DEBOUNCE_MS + 250)
    check("gear collapses after popover close", not overlay.settings_button.isVisible())
    overlay.apply_status(status("ready", "jp"))

    # ------------------------------------------------------ manual stretch
    from PySide6.QtCore import QPoint as _QP, QPointF as _QPF, Qt as _Qt
    from PySide6.QtGui import QMouseEvent as _QME, QWheelEvent as _QWE

    def _press(x, y):
        overlay.mousePressEvent(_QME(_QME.MouseButtonPress, _QPF(x, y),
            _QPF(overlay.x()+x, overlay.y()+y), _Qt.LeftButton, _Qt.LeftButton, _Qt.NoModifier))
    def _move(gx, gy):
        overlay.mouseMoveEvent(_QME(_QME.MouseMove, _QPF(gx-overlay.x(), gy-overlay.y()),
            _QPF(gx, gy), _Qt.NoButton, _Qt.LeftButton, _Qt.NoModifier))
    def _release():
        overlay.mouseReleaseEvent(_QME(_QME.MouseButtonRelease, _QPF(1, 1),
            _QPF(overlay.x()+1, overlay.y()+1), _Qt.LeftButton, _Qt.NoButton, _Qt.NoModifier))

    overlay.add_subtitle({"id": 50, "source": "拉伸テスト", "lang": "ja", "asr_ms": 30})
    overlay.add_translation({"id": 50, "translation": "拉伸测试", "mt_ms": 50})
    app.processEvents(); overlay._fit_height()

    # Direct manipulation: Ctrl+Wheel font, Shift+Wheel opacity, double-click copy, magnetic snap
    fs0 = overlay.canvas.font_size
    overlay.wheelEvent(_QWE(
        _QPF(40, 40), _QPF(overlay.x() + 40, overlay.y() + 40),
        _QP(0, 0), _QP(0, 120), _Qt.NoButton, _Qt.ControlModifier, _Qt.NoScrollPhase, False,
    ))
    op0 = overlay.opacity_slider.value()
    overlay.wheelEvent(_QWE(
        _QPF(40, 40), _QPF(overlay.x() + 40, overlay.y() + 40),
        _QP(0, 0), _QP(0, 120), _Qt.NoButton, _Qt.ShiftModifier, _Qt.NoScrollPhase, False,
    ))
    check(
        "HUD Ctrl/Shift+Wheel directly adjusts font and opacity",
        overlay.canvas.font_size == fs0 + 1 and overlay.opacity_slider.value() == op0 + 5,
        f"font={fs0}->{overlay.canvas.font_size} op={op0}->{overlay.opacity_slider.value()}",
    )
    overlay.font_slider.setValue(fs0)
    overlay.opacity_slider.setValue(op0)

    overlay.mouseDoubleClickEvent(_QME(
        _QME.MouseButtonDblClick, _QPF(40, 40),
        _QPF(overlay.x() + 40, overlay.y() + 40), _Qt.LeftButton, _Qt.LeftButton, _Qt.NoModifier,
    ))
    clip_text = app.clipboard().text()
    check(
        "HUD double-click copies latest bilingual line",
        "拉伸テスト" in clip_text and "拉伸测试" in clip_text,
        repr(clip_text),
    )

    scr = overlay.screen().availableGeometry()
    center_x = scr.center().x() - overlay.width() // 2
    snapped_pt, guides = overlay._snap_drag_pos(_QP(center_x + 8, overlay.y()))
    check(
        "HUD magnetic snap aligns to horizontal screen center",
        snapped_pt.x() == center_x and any(g[0] == "v" for g in guides),
        f"target={center_x + 8} snapped={snapped_pt.x()} guides={guides}",
    )

    w0, h0 = overlay.width(), overlay.height()
    _press(w0-3, h0//2)
    right_mode = overlay._resize_mode
    _move(overlay.x()+w0+150, overlay.y()+h0//2); _release(); app.processEvents()
    check("stretch right edge widens", right_mode == "right" and overlay.width() == w0+153,
          f"mode={right_mode} w={overlay.width()}")
    h1 = overlay.height()
    _press(overlay.width()//2, h1-3)
    bottom_mode = overlay._resize_mode
    _move(overlay.x()+overlay.width()//2, overlay.y()+h1+120); _release(); app.processEvents()
    mh = int(state.get("min_height", 0))
    check("stretch bottom edge sets min_height", bottom_mode == "bottom" and mh >= h1+100,
          f"mode={bottom_mode} min_height={mh}")
    overlay.add_subtitle({"id": 51, "source": "二", "lang": "ja", "asr_ms": 30})
    app.processEvents(); overlay._fit_height()
    check("auto-fit respects stretched floor", overlay.height() >= mh-2, f"h={overlay.height()}")
    _press(overlay.width()//2, overlay.height()-3)
    _move(overlay.x()+overlay.width()//2, overlay.y()+50); _release(); app.processEvents()
    # 拉回后清除 min_height 即恢复自动；高度贴合当前内容（含已有字幕行）
    check("shrink back restores auto-fit",
          int(state.get("min_height", 0)) == 0
          and abs(overlay.height() - max(48, overlay.canvas.content_height())) <= 2,
          f"h={overlay.height()} content={overlay.canvas.content_height()} min_height={state.get('min_height')}")
    _press(overlay.width()-3, overlay.height()-3)
    corner_mode = overlay._resize_mode
    w2, h2 = overlay.width(), overlay.height()
    _move(overlay.x()+w2+80, overlay.y()+h2+90); _release(); app.processEvents()
    check("corner stretch widens and raises floor",
          corner_mode == "corner" and overlay.width() >= w2+70 and int(state.get("min_height", 0)) > 0)
    overlay.reset_position(); app.processEvents()
    check("reset position clears stretch floor", int(state.get("min_height", 0)) == 0)
    overlay.clear_subtitles(); app.processEvents()

    # ------------------------------------------------- preset editor dialog
    from app.core.config import PresetManager as _PM
    from app.ui.preset_dialog import PresetEditorDialog
    import tempfile, yaml as _yaml

    with tempfile.TemporaryDirectory() as td:
        pdir = Path(td)
        (pdir / "t.yaml").write_text(_yaml.safe_dump({
            "name": "t", "label": "T", "asr_keywords": ["実況=じっきょう"],
            "glossary": [{"source": "rotate", "target": "轮换"}],
        }, allow_unicode=True), encoding="utf-8")
        pm = _PM(pdir)
        dlg = PresetEditorDialog(pm, "t", overlay)
        dlg.show()
        app.processEvents()
        check("preset editor opens with existing rows",
              dlg.table.rowCount() == 1 and dlg.keywords.toPlainText() == "実況=じっきょう")
        dlg.table.insertRow(1)
        from PySide6.QtWidgets import QTableWidgetItem as _TWI
        dlg.table.setItem(1, 0, _TWI("buff"))
        dlg.table.setItem(1, 1, _TWI("加强"))
        dlg.table.setItem(1, 2, _TWI("buf, buffing"))
        # Search filter hides non-matching row 0, yet save must keep BOTH rows!
        dlg.search_input.setText("buff")
        app.processEvents()
        hidden_row0 = dlg.table.isRowHidden(0) and not dlg.table.isRowHidden(1)
        dlg._refresh_lint()
        lint_warned = dlg.lint_label.property("ok") == "false"
        dlg._save()
        app.processEvents()
        check("preset editor 3-col aliases + search + lint work",
              hidden_row0 and lint_warned
              and len(pm.get("t")["glossary"]) == 2
              and pm.get("t")["glossary"][1]["source"] == "buff"
              and pm.get("t")["glossary"][1]["aliases"] == ["buf", "buffing"])
        dlg.search_input.clear()
        dlg.show()
        app.processEvents()
        # row deletion + forgiving Undo restoration
        dlg.table.selectRow(0)
        dlg._delete_selected()
        app.processEvents()
        undo_visible = dlg.undo_bar.isVisible()
        rows_after_del = dlg.table.rowCount()
        dlg._undo_delete()
        app.processEvents()
        rows_after_undo = dlg.table.rowCount()
        undo_hidden = not dlg.undo_bar.isVisible()
        check(
            "preset editor row deletion supports instant Undo",
            undo_visible and rows_after_del == 1 and rows_after_undo == 2 and undo_hidden,
            f"del={rows_after_del} undo={rows_after_undo}",
        )
        # delete row 0 again and save
        dlg.table.selectRow(0)
        dlg._delete_selected()
        dlg._save()
        app.processEvents()
        g = pm.get("t")["glossary"]
        check("preset editor row delete works",
              len(g) == 1 and g[0]["source"] == "buff" and g[0]["target"] == "加强")
        # whole-preset deletion (guarded: needs a second preset to exist)
        pm.save("t2", [], [])
        dlg2 = PresetEditorDialog(pm, "t2", overlay)
        dlg2.show()
        app.processEvents()
        dlg2.presets.delete("t2")  # backend path used by the confirm dialog
        check("preset delete removes file and cache",
              not pm.exists("t2") and not (pdir / "t2.yaml").exists())
        dlg2.close()
        dlg.close()

        # QuickTermDialog: 1-tap token chips + progressive disclosure + hot-reload
        from app.ui.preset_dialog import QuickTermDialog
        qt = QuickTermDialog(
            pm, "t",
            latest_source="We fought Cartesia in Rinascita",
            latest_translation="我们在黎那汐塔迎战卡提",
            parent=overlay,
        )
        qt.show()
        app.processEvents()
        adv_collapsed_initially = not qt.advanced_box.isVisible()
        chip_texts = [b.text() for b in qt.token_buttons]
        # 1st tap fills source; 2nd tap appends to alias and auto-discloses advanced fields
        qt._pick_token("Cartethyia", to_alias=False)
        qt._pick_token("Cartesia")
        app.processEvents()
        adv_expanded_on_alias = qt.advanced_box.isVisible()
        check(
            "quick term chips fill source/alias with progressive disclosure",
            adv_collapsed_initially
            and "Cartesia" in chip_texts
            and "Rinascita" in chip_texts
            and qt.source_input.text() == "Cartethyia"
            and qt.alias_input.text() == "Cartesia"
            and adv_expanded_on_alias,
            f"chips={chip_texts}",
        )
        qt.target_input.setText("卡提希娅")
        qt.alias_input.setText("Cartesia, Kartethyia")
        qt._save()
        app.processEvents()
        qt.close()
        g_after = pm.get("t")["glossary"]
        check(
            "quick term dialog adds & hot-reloads",
            any(x["source"] == "Cartethyia" and x["aliases"] == ["Cartesia", "Kartethyia"] for x in g_after),
        )

    # ---------------------------------------------------------- click-through
    hwnd = int(overlay.winId())
    overlay.set_click_through(True, announce=False)
    on = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT
    overlay.set_click_through(False, announce=False)
    off = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT
    check("WS_EX_TRANSPARENT toggles", bool(on) and not off, f"on={on} off={off}")

    overlay.clear_subtitles()
    check("clear empties the canvas", overlay.canvas._entries == [])

    # ------------------------------------------------------------------ tray
    tray = TrayIcon(
        overlay, controller, [("jp", "日语"), ("en", "英语"), ("mix", "混说")],
        lambda: None, lambda: None, lambda: None,
    )
    tray.apply_status(status("switching", "jp"))
    actions_ok = all(not a.isEnabled() for a in tray.mode_actions.values())
    tray.apply_status(status("ready", "jp"))
    checked = [k for k, a in tray.mode_actions.items() if a.isChecked()]
    check("tray menu syncs state", actions_ok and checked == ["jp"], f"checked={checked}")
    tray_icon = make_icon()
    check(
        "tray branded as 声映 Sona with multi-size icon",
        tray.toolTip().startswith("声映 Sona")
        and not tray_icon.isNull()
        and len(tray_icon.availableSizes()) >= 5,
        f"tip={tray.toolTip()} sizes={len(tray_icon.availableSizes())}",
    )

    # -------------------------------------------------------------------- qr
    addresses = list_ipv4()
    check("LAN IPv4 enumeration", bool(addresses), str(addresses))
    pixmap = make_qr_pixmap("http://192.168.3.107:8000/")
    check("offline QR generation", not pixmap.isNull() and pixmap.width() > 100)
    dialog = QrDialog(8000, "secret", overlay)
    check(
        "pairing dialog builds with unified dark theme",
        dialog.web_url.endswith("?token=secret")
        and dialog.api_base.endswith(":8000")
        and BG_SURFACE in dialog.styleSheet(),
        dialog.web_url,
    )

    # --------------------------------------------------------------- hotkeys
    check(
        "overlay registers its three hotkeys",
        len(overlay.hotkeys.registered) == 3 and not overlay.hotkey_failures,
        str(overlay.hotkeys.registered),
    )
    overlay.shutdown()
    check("overlay shutdown releases hotkeys", overlay.hotkeys.registered == {})

    manager = HotkeyManager(hwnd)
    registered = manager.register(1, "Ctrl+Alt+T")
    duplicate = manager.register(2, "Ctrl+Alt+T")
    check("RegisterHotKey succeeds once released", registered)
    check("duplicate combo is refused by Windows", not duplicate)
    manager.unregister_all()
    check("UnregisterHotKey releases", manager.registered == {})

    state.path.unlink(missing_ok=True)

    failed = [item for item in results if not item[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
