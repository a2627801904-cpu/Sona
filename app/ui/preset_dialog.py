"""Visual preset editor: 3-column glossary + aliases table, live search,
Haas reading list, and non-blocking lint diagnostics.

Opened from the HUD ⚙ panel's「编辑术语」. Strictly compatible with the
existing presets/*.yaml schema (name/label/asr_keywords/glossary/...).
"""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.config import PresetManager
from app.core.glossary import lint_preset, merge_quick_term
from app.ui.theme import dialog_qss

_ALIAS_SPLIT = re.compile(r"[,，]")
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'-]{1,}|[\u30A0-\u30FFー]{2,}|[\u4E00-\u9FFF]{2,}")
_STOP_WORDS = frozenset({
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had", "her",
    "was", "one", "our", "out", "has", "his", "how", "its", "may", "new", "now",
    "see", "two", "way", "who", "did", "get", "let", "put", "say", "she", "too",
    "use", "is", "to", "in", "of", "on", "at", "we", "it", "he", "be", "or",
    "an", "as", "by", "do", "go", "if", "my", "no", "so", "up", "us", "this",
    "that", "with", "have", "from", "they", "will", "what", "when", "need",
})


def extract_term_tokens(text: str, limit: int = 8) -> list[str]:
    """Extract candidate terms/misheard words from a subtitle line for 1-tap fill."""
    seen: set[str] = set()
    out: list[str] = []
    for m in _TOKEN_RE.findall(text or ""):
        tok = m.strip("-'")
        if len(tok) < 2:
            continue
        low = tok.lower()
        if low in _STOP_WORDS or low in seen:
            continue
        seen.add(low)
        out.append(tok)
        if len(out) >= limit:
            break
    return out


class PresetEditorDialog(QDialog):
    """Unified editor: 3-col glossary (source/target/aliases) + Haas readings."""

    saved = Signal(str)
    deleted = Signal(str)

    def __init__(
        self, presets: PresetManager, current: str = "", parent: Any = None
    ) -> None:
        super().__init__(parent)
        self.presets = presets
        self._loading = False
        self._undo_stack: list[list[tuple[int, str, str, str]]] = []
        self.setWindowTitle("管理场景词库")
        self.setStyleSheet(dialog_qss())
        self.setMinimumSize(660, 580)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.preset_combo = QComboBox(self)
        for item in presets.list():
            self.preset_combo.addItem(item["label"] or item["name"], item["name"])
        idx = self.preset_combo.findData(current)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.currentIndexChanged.connect(self._load_current)
        top.addWidget(self.preset_combo, 1)

        self.count_badge = QLabel("0 条词条", self)
        self.count_badge.setObjectName("badge")
        top.addWidget(self.count_badge)

        new_btn = QPushButton("+ 新建场景", self)
        new_btn.clicked.connect(self._new_preset)
        top.addWidget(new_btn)

        self.delete_preset_btn = QPushButton("删除场景", self)
        self.delete_preset_btn.setObjectName("danger")
        self.delete_preset_btn.setToolTip("删除当前选中的场景词库")
        self.delete_preset_btn.clicked.connect(self._delete_preset)
        top.addWidget(self.delete_preset_btn)
        root.addLayout(top)

        # Search + table actions
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("searchField")
        self.search_input.setPlaceholderText("搜一下原文、译文或听错的拼法…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._apply_filter)
        tools.addWidget(self.search_input, 1)

        add_btn = QPushButton("+ 添加词条", self)
        add_btn.clicked.connect(self._add_row)
        tools.addWidget(add_btn)

        del_btn = QPushButton("移除选中", self)
        del_btn.setToolTip("选中一行或多行后移除，支持 Delete 键与 Ctrl+Z 撤销")
        del_btn.clicked.connect(self._delete_selected)
        tools.addWidget(del_btn)
        root.addLayout(tools)

        sec1 = QLabel("翻译对照表（遇到这些词，按你指定的译法来翻）", self)
        sec1.setProperty("class", "sectionTitle")
        root.addWidget(sec1)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(
            ["原文词语", "想翻译成", "容易听错写成（选填，逗号隔开）"]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 175)
        self.table.setColumnWidth(1, 155)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.itemChanged.connect(self._on_content_edited)
        root.addWidget(self.table, 3)

        kw_head = QHBoxLayout()
        sec2 = QLabel("日语怎么念（仅日语模式生效，每行写「词语=假名读音」）", self)
        sec2.setProperty("class", "sectionTitle")
        kw_head.addWidget(sec2)
        kw_head.addStretch(1)
        self.kw_badge = QLabel("0 条读音", self)
        self.kw_badge.setObjectName("badge")
        kw_head.addWidget(self.kw_badge)
        root.addLayout(kw_head)

        self.keywords = QPlainTextEdit(self)
        self.keywords.setPlaceholderText("例如：鳴潮=めいちょう、吟霖=いんりん（多种念法用逗号隔开，如 音骸=おんがい,エコー）")
        self.keywords.textChanged.connect(self._on_content_edited)
        root.addWidget(self.keywords, 1)

        self.lint_label = QLabel("✓ 词库校验通过", self)
        self.lint_label.setObjectName("lintBar")
        self.lint_label.setProperty("ok", "true")
        self.lint_label.setWordWrap(True)
        root.addWidget(self.lint_label)

        # Forgiving inline undo banner (shown only when rows were deleted)
        self.undo_bar = QFrame(self)
        self.undo_bar.setObjectName("undoBar")
        undo_lay = QHBoxLayout(self.undo_bar)
        undo_lay.setContentsMargins(12, 6, 8, 6)
        undo_lay.setSpacing(8)
        self.undo_label = QLabel("", self.undo_bar)
        undo_lay.addWidget(self.undo_label, 1)
        self.undo_btn = QPushButton("撤销 (Ctrl+Z)", self.undo_bar)
        self.undo_btn.setObjectName("undoAction")
        self.undo_btn.clicked.connect(self._undo_delete)
        undo_lay.addWidget(self.undo_btn)
        self.undo_bar.hide()
        root.addWidget(self.undo_bar)

        self._lint_timer = QTimer(self)
        self._lint_timer.setSingleShot(True)
        self._lint_timer.setInterval(180)
        self._lint_timer.timeout.connect(self._refresh_lint)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        save = QPushButton("保存并生效", self)
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        bottom.addWidget(save)
        root.addLayout(bottom)

        self._load_current()

    # ------------------------------------------------------------------ data

    def _add_row(self) -> None:
        if self.search_input.text().strip():
            self.search_input.clear()
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setCurrentCell(row, 0)
        self.table.scrollToBottom()

    def _load_current(self) -> None:
        name = self.preset_combo.currentData()
        if not name or not self.presets.exists(name):
            return
        self._undo_stack.clear()
        self.undo_bar.hide()
        self._loading = True
        try:
            preset = self.presets.get(name)
            self.table.setRowCount(0)
            for item in preset["glossary"]:
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.table.setItem(row, 0, QTableWidgetItem(str(item["source"])))
                self.table.setItem(row, 1, QTableWidgetItem(str(item["target"])))
                aliases = ", ".join(str(a) for a in (item.get("aliases") or []) if str(a).strip())
                self.table.setItem(row, 2, QTableWidgetItem(aliases))
            self.keywords.setPlainText("\n".join(preset["asr_keywords"]))
        finally:
            self._loading = False
        self._apply_filter(self.search_input.text())
        self._refresh_lint()

    def _apply_filter(self, query: str) -> None:
        needle = query.strip().lower()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            hit = False
            for col in range(3):
                it = self.table.item(row, col)
                if it is not None and needle in it.text().lower():
                    hit = True
                    break
            self.table.setRowHidden(row, not hit)

    def _on_content_edited(self, *_args: Any) -> None:
        if self._loading:
            return
        self._lint_timer.start()

    def _refresh_lint(self) -> None:
        glossary, keywords = self._collect()
        self.count_badge.setText(f"{len(glossary)} 条词条")
        self.kw_badge.setText(f"{len(keywords)} 条读音")
        issues = lint_preset(glossary, keywords)
        if not issues:
            self.lint_label.setText("✓ 词库校验通过")
            self.lint_label.setProperty("ok", "true")
            self.lint_label.setToolTip("")
        else:
            head = issues[0].message
            extra = f"（共 {len(issues)} 条提示，悬停查看全部）" if len(issues) > 1 else ""
            self.lint_label.setText(f"⚠ {head} {extra}".strip())
            self.lint_label.setProperty("ok", "false")
            self.lint_label.setToolTip("\n".join(f"• {i.message}" for i in issues))
        # Re-polish dynamic property styling
        self.lint_label.style().unpolish(self.lint_label)
        self.lint_label.style().polish(self.lint_label)

    def _delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        if not rows:
            return
        snapshot: list[tuple[int, str, str, str]] = []
        for row in sorted(rows):
            s = self.table.item(row, 0).text() if self.table.item(row, 0) else ""
            t = self.table.item(row, 1).text() if self.table.item(row, 1) else ""
            a = self.table.item(row, 2).text() if self.table.item(row, 2) else ""
            snapshot.append((row, s, t, a))
        self._undo_stack.append(snapshot)
        for row in rows:
            self.table.removeRow(row)
        self.undo_label.setText(f"已移除 {len(snapshot)} 条词条（保存前可随时撤销）")
        self.undo_bar.show()
        self._refresh_lint()

    def _undo_delete(self) -> None:
        if not self._undo_stack:
            return
        snapshot = self._undo_stack.pop()
        self._loading = True
        try:
            for row, s, t, a in snapshot:
                idx = min(row, self.table.rowCount())
                self.table.insertRow(idx)
                self.table.setItem(idx, 0, QTableWidgetItem(s))
                self.table.setItem(idx, 1, QTableWidgetItem(t))
                self.table.setItem(idx, 2, QTableWidgetItem(a))
        finally:
            self._loading = False
        if self._undo_stack:
            self.undo_label.setText(f"还有 {len(self._undo_stack)} 步可撤销")
        else:
            self.undo_bar.hide()
        self._apply_filter(self.search_input.text())
        self._refresh_lint()

    def keyPressEvent(self, event: Any) -> None:
        mods = event.modifiers()
        if (mods & Qt.ControlModifier) and event.key() == Qt.Key_F:
            self.search_input.setFocus()
            self.search_input.selectAll()
            return
        if (mods & Qt.ControlModifier) and event.key() == Qt.Key_S:
            self._save()
            return
        if (mods & Qt.ControlModifier) and event.key() == Qt.Key_Z:
            if self.table.state() != QTableWidget.EditingState and self._undo_stack:
                self._undo_delete()
                return
        if event.key() == Qt.Key_Delete and self.table.hasFocus():
            if self.table.state() != QTableWidget.EditingState:
                self._delete_selected()
                return
        super().keyPressEvent(event)

    def _delete_preset(self) -> None:
        name = self.preset_combo.currentData()
        if not name:
            return
        if self.presets.count() <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个场景词库")
            return
        ans = QMessageBox.question(
            self, "删除场景词库", f"确定删除场景「{name}」？删除后无法恢复。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        try:
            self.presets.delete(name)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.preset_combo.blockSignals(True)
        self.preset_combo.removeItem(self.preset_combo.findData(name))
        self.preset_combo.blockSignals(False)
        self._load_current()
        self.deleted.emit(name)

    def _new_preset(self) -> None:
        name, ok = QInputDialog.getText(
            self, "新建场景词库", "场景名称（支持字母、数字、下划线与短横线）:"
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        if not PresetManager.SAFE_NAME.match(name):
            QMessageBox.warning(self, "名称格式不符", "仅支持字母、数字、下划线与短横线")
            return
        try:
            self.presets.save(name, [], [], label=name)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "创建失败", str(exc))
            return
        self.preset_combo.blockSignals(True)
        self.preset_combo.addItem(name, name)
        self.preset_combo.setCurrentIndex(self.preset_combo.findData(name))
        self.preset_combo.blockSignals(False)
        self._load_current()

    def _collect(self) -> tuple[list[dict], list[str]]:
        glossary = []
        for row in range(self.table.rowCount()):
            src_item = self.table.item(row, 0)
            dst_item = self.table.item(row, 1)
            alias_item = self.table.item(row, 2)
            src = (src_item.text() if src_item else "").strip()
            dst = (dst_item.text() if dst_item else "").strip()
            if src and dst:
                entry: dict[str, Any] = {"source": src, "target": dst}
                raw_aliases = alias_item.text() if alias_item else ""
                aliases = [a.strip() for a in _ALIAS_SPLIT.split(raw_aliases) if a.strip()]
                if aliases:
                    entry["aliases"] = aliases
                glossary.append(entry)
        keywords = [
            line.strip()
            for line in self.keywords.toPlainText().splitlines()
            if line.strip()
        ]
        return glossary, keywords

    def _save(self) -> None:
        name = self.preset_combo.currentData()
        if not name:
            return
        glossary, keywords = self._collect()
        try:
            self.presets.save(name, glossary, keywords)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.saved.emit(name)
        self.accept()


class QuickTermDialog(QDialog):
    """Lightweight 3-second term / alias quick-add modal launched from the HUD."""

    saved = Signal(str)

    def __init__(
        self,
        presets: PresetManager,
        preset_name: str,
        latest_source: str = "",
        latest_translation: str = "",
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.presets = presets
        self.preset_name = preset_name
        self.setWindowTitle("添加词条")
        self.setStyleSheet(dialog_qss())
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        label_text = preset_name
        if presets.exists(preset_name):
            label_text = presets.get(preset_name).get("label") or preset_name
        head = QHBoxLayout()
        head.addWidget(QLabel("当前场景", self))
        badge = QLabel(str(label_text), self)
        badge.setObjectName("badge")
        head.addWidget(badge)
        head.addStretch(1)
        root.addLayout(head)

        self.token_buttons: list[QPushButton] = []
        if latest_source or latest_translation:
            preview_lines = []
            if latest_source:
                preview_lines.append(f"原文：{latest_source}")
            if latest_translation:
                preview_lines.append(f"译文：{latest_translation}")
            preview = QLabel("\n".join(preview_lines), self)
            preview.setObjectName("previewCard")
            preview.setWordWrap(True)
            preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
            root.addWidget(preview)

            tokens = extract_term_tokens(latest_source)
            if tokens:
                hint = QLabel("点一下词块填入原文 · 按住 Shift 点它记为「容易听错的词」", self)
                hint.setProperty("class", "chipHint")
                root.addWidget(hint)
                row_box: QHBoxLayout | None = None
                for i, tok in enumerate(tokens):
                    if i % 4 == 0:
                        row_box = QHBoxLayout()
                        row_box.setSpacing(6)
                        root.addLayout(row_box)
                    btn = QPushButton(tok, self)
                    btn.setProperty("class", "tokenChip")
                    btn.setToolTip("点一下填入原文；按住 Shift 点它记为容易听错的词")
                    btn.clicked.connect(lambda _checked=False, w=tok: self._pick_token(w))
                    assert row_box is not None
                    row_box.addWidget(btn)
                    self.token_buttons.append(btn)
                if row_box is not None:
                    row_box.addStretch(1)

        root.addWidget(QLabel("原文里怎么写（必填）", self))
        self.source_input = QLineEdit(self)
        self.source_input.setPlaceholderText("例如：Pikachu、Faker 或 鳴潮")
        self.source_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.source_input)

        root.addWidget(QLabel("想翻译成什么（必填）", self))
        self.target_input = QLineEdit(self)
        self.target_input.setPlaceholderText("例如：皮卡丘、大魔王 或 鸣潮")
        self.target_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.target_input)

        # Progressive disclosure for optional misheard spellings / Japanese reading
        self.advanced_toggle = QPushButton("▸ 听不准时再填：容易听错的词 / 日语怎么念", self)
        self.advanced_toggle.setObjectName("disclosureBtn")
        self.advanced_toggle.clicked.connect(self._toggle_advanced)
        root.addWidget(self.advanced_toggle)

        self.advanced_box = QWidget(self)
        adv_lay = QVBoxLayout(self.advanced_box)
        adv_lay.setContentsMargins(0, 2, 0, 2)
        adv_lay.setSpacing(8)
        adv_lay.addWidget(QLabel("容易听错写成什么（选填，多个用逗号隔开）", self.advanced_box))
        self.alias_input = QLineEdit(self.advanced_box)
        self.alias_input.setPlaceholderText("例如：把 Pikachu 听成 Pika chew，就填 Pika chew")
        self.alias_input.textChanged.connect(self._refresh_lint)
        adv_lay.addWidget(self.alias_input)

        adv_lay.addWidget(QLabel("日语怎么念（仅日语模式，格式：词语=假名读音）", self.advanced_box))
        self.keyword_input = QLineEdit(self.advanced_box)
        self.keyword_input.setPlaceholderText("例如：鳴潮=めいちょう 或 吟霖=いんりん")
        self.keyword_input.textChanged.connect(self._refresh_lint)
        adv_lay.addWidget(self.keyword_input)
        root.addWidget(self.advanced_box)
        self._set_advanced_visible(False)

        self.lint_label = QLabel("填好原文和想翻译成的中文，保存后下一句字幕立刻生效", self)
        self.lint_label.setObjectName("lintBar")
        self.lint_label.setProperty("ok", "true")
        self.lint_label.setWordWrap(True)
        root.addWidget(self.lint_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        self.save_btn = QPushButton("保存并生效", self)
        self.save_btn.setObjectName("primary")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save)
        bottom.addWidget(self.save_btn)
        root.addLayout(bottom)

    def _set_advanced_visible(self, visible: bool) -> None:
        self.advanced_box.setVisible(visible)
        self.advanced_toggle.setText(
            "▾ 收起「听错纠错 / 日语读音」"
            if visible
            else "▸ 听不准时再填：容易听错的词 / 日语怎么念"
        )
        self.adjustSize()

    def _toggle_advanced(self) -> None:
        self._set_advanced_visible(not self.advanced_box.isVisible())

    def _pick_token(self, word: str, to_alias: bool | None = None) -> None:
        """One-tap fill: populates source, or appends to aliases when Shift-clicked / source filled."""
        shift = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        existing_src = self.source_input.text().strip()
        want_alias = to_alias if to_alias is not None else (
            shift or (bool(existing_src) and existing_src.lower() != word.lower())
        )
        if want_alias:
            cur = [a.strip() for a in _ALIAS_SPLIT.split(self.alias_input.text()) if a.strip()]
            if not any(a.lower() == word.lower() for a in cur):
                cur.append(word)
            self.alias_input.setText(", ".join(cur))
            self._set_advanced_visible(True)
        else:
            self.source_input.setText(word)
            self.target_input.setFocus()

    def _refresh_lint(self) -> None:
        src = self.source_input.text().strip()
        dst = self.target_input.text().strip()
        if not src or not dst:
            self.lint_label.setText("填好原文和想翻译成的中文，保存后下一句字幕立刻生效")
            self.lint_label.setProperty("ok", "true")
        else:
            aliases = [
                a.strip()
                for a in _ALIAS_SPLIT.split(self.alias_input.text())
                if a.strip()
            ]
            kw = self.keyword_input.text().strip()
            issues = lint_preset(
                [{"source": src, "target": dst, "aliases": aliases}],
                [kw] if kw else [],
            )
            if issues:
                self.lint_label.setText(f"⚠ {issues[0].message}")
                self.lint_label.setProperty("ok", "false")
            else:
                self.lint_label.setText("✓ 校验通过，保存后下一句立即生效")
                self.lint_label.setProperty("ok", "true")
        self.lint_label.style().unpolish(self.lint_label)
        self.lint_label.style().polish(self.lint_label)

    def _save(self) -> None:
        src = self.source_input.text().strip()
        dst = self.target_input.text().strip()
        if not src or not dst:
            QMessageBox.warning(self, "请补全信息", "请填写「原文里怎么写」和「想翻译成什么」")
            return
        if not self.presets.exists(self.preset_name):
            QMessageBox.warning(self, "场景不存在", f"未找到词库场景：{self.preset_name}")
            return
        cur = self.presets.get(self.preset_name)
        glossary, keywords = merge_quick_term(
            list(cur["glossary"]),
            list(cur["asr_keywords"]),
            src,
            dst,
            alias=self.alias_input.text(),
            asr_keyword=self.keyword_input.text(),
        )
        try:
            self.presets.save(self.preset_name, glossary, keywords)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.saved.emit(self.preset_name)
        self.accept()
