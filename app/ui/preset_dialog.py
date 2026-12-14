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
    QComboBox,
    QDialog,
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
)

from app.core.config import PresetManager
from app.core.glossary import lint_preset, merge_quick_term
from app.ui.theme import dialog_qss

_ALIAS_SPLIT = re.compile(r"[,，]")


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
        self.setWindowTitle("编辑术语预设")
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

        self.count_badge = QLabel("0 条术语", self)
        self.count_badge.setObjectName("badge")
        top.addWidget(self.count_badge)

        new_btn = QPushButton("+ 新建", self)
        new_btn.clicked.connect(self._new_preset)
        top.addWidget(new_btn)

        self.delete_preset_btn = QPushButton("删除预设", self)
        self.delete_preset_btn.setObjectName("danger")
        self.delete_preset_btn.setToolTip("删除当前选中的整个预设文件")
        self.delete_preset_btn.clicked.connect(self._delete_preset)
        top.addWidget(self.delete_preset_btn)
        root.addLayout(top)

        # Search + table actions
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("searchField")
        self.search_input.setPlaceholderText("搜索原文 / 译文 / ASR 别名…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._apply_filter)
        tools.addWidget(self.search_input, 1)

        add_btn = QPushButton("+ 添加一行", self)
        add_btn.clicked.connect(self._add_row)
        tools.addWidget(add_btn)

        del_btn = QPushButton("删除选中行", self)
        del_btn.setToolTip("选中一行或多行后点击删除（Delete 键同效）")
        del_btn.clicked.connect(self._delete_selected)
        tools.addWidget(del_btn)
        root.addLayout(tools)

        sec1 = QLabel("翻译术语与听写纠错（Hy-MT3 对照 + Cohere 别名归一化）", self)
        sec1.setProperty("class", "sectionTitle")
        root.addWidget(sec1)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(
            ["原文术语", "中文译文", "ASR 纠错别名（逗号分隔）"]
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
        sec2 = QLabel("日语读音词表（Haas-ja，每行 写法=读音）", self)
        sec2.setProperty("class", "sectionTitle")
        kw_head.addWidget(sec2)
        kw_head.addStretch(1)
        self.kw_badge = QLabel("0 条读音", self)
        self.kw_badge.setObjectName("badge")
        kw_head.addWidget(self.kw_badge)
        root.addLayout(kw_head)

        self.keywords = QPlainTextEdit(self)
        self.keywords.setPlaceholderText("実況=じっきょう（多读音逗号分隔，如 音骸=おんがい,エコー）")
        self.keywords.textChanged.connect(self._on_content_edited)
        root.addWidget(self.keywords, 1)

        self.lint_label = QLabel("✓ 词表校验通过", self)
        self.lint_label.setObjectName("lintBar")
        self.lint_label.setProperty("ok", "true")
        self.lint_label.setWordWrap(True)
        root.addWidget(self.lint_label)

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
        self.count_badge.setText(f"{len(glossary)} 条术语")
        self.kw_badge.setText(f"{len(keywords)} 条读音")
        issues = lint_preset(glossary, keywords)
        if not issues:
            self.lint_label.setText("✓ 词表校验通过")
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
        for row in rows:
            self.table.removeRow(row)
        self._refresh_lint()

    def keyPressEvent(self, event: Any) -> None:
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
            QMessageBox.warning(self, "无法删除", "至少保留一个预设")
            return
        ans = QMessageBox.question(
            self, "删除预设", f"确定删除预设「{name}」？此操作不可恢复。",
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
            self, "新建预设", "预设名（字母/数字/下划线/短横线）:"
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        if not PresetManager.SAFE_NAME.match(name):
            QMessageBox.warning(self, "名称不合法", "仅允许字母/数字/下划线/短横线")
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
        self.setWindowTitle("快速添加术语")
        self.setStyleSheet(dialog_qss())
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        label_text = preset_name
        if presets.exists(preset_name):
            label_text = presets.get(preset_name).get("label") or preset_name
        head = QHBoxLayout()
        head.addWidget(QLabel("目标预设", self))
        badge = QLabel(str(label_text), self)
        badge.setObjectName("badge")
        head.addWidget(badge)
        head.addStretch(1)
        root.addLayout(head)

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

        root.addWidget(QLabel("规范原文（source，必填）", self))
        self.source_input = QLineEdit(self)
        self.source_input.setPlaceholderText("例如：Cartethyia 或 吟霖")
        self.source_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.source_input)

        root.addWidget(QLabel("中文译文（target，必填）", self))
        self.target_input = QLineEdit(self)
        self.target_input.setPlaceholderText("例如：卡提希娅 或 吟霖")
        self.target_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.target_input)

        root.addWidget(QLabel("ASR 错听别名（可选，逗号分隔，供 Cohere 纠错）", self))
        self.alias_input = QLineEdit(self)
        self.alias_input.setPlaceholderText("例如：Cartesia, Kartethyia")
        self.alias_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.alias_input)

        root.addWidget(QLabel("Haas 日语读音（可选，格式 写法=读音）", self))
        self.keyword_input = QLineEdit(self)
        self.keyword_input.setPlaceholderText("例如：吟霖=いんりん")
        self.keyword_input.textChanged.connect(self._refresh_lint)
        root.addWidget(self.keyword_input)

        self.lint_label = QLabel("输入原文与译文后按回车或点击保存即可热生效", self)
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

    def _refresh_lint(self) -> None:
        src = self.source_input.text().strip()
        dst = self.target_input.text().strip()
        if not src or not dst:
            self.lint_label.setText("输入原文与译文后即可保存热生效")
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
            QMessageBox.warning(self, "信息不完整", "请填写规范原文和中文译文")
            return
        if not self.presets.exists(self.preset_name):
            QMessageBox.warning(self, "预设不存在", f"未知预设：{self.preset_name}")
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
