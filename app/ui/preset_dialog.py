"""Visual preset editor: glossary table + Haas reading list, atomic save.

Opened from the HUD ⚙ panel's「编辑术语」. Strictly compatible with the
existing presets/*.yaml schema (name/label/asr_keywords/glossary/...):
only glossary + asr_keywords are edited, every other field is preserved.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.core.config import PresetManager

_QSS = """
QDialog { background: #14161B; }
QLabel { color: #9AA3AC; font-size: 12px; }
QTableWidget {
    background: #1A1D23; color: #E7EAEE; gridline-color: rgba(255,255,255,20);
    border: 1px solid rgba(255,255,255,26); font-size: 13px;
}
QHeaderView::section {
    background: #14161B; color: #9AA3AC; border: none; padding: 4px;
}
QPlainTextEdit {
    background: #1A1D23; color: #E7EAEE; border: 1px solid rgba(255,255,255,26);
    font-size: 13px;
}
QComboBox {
    background: #1A1D23; color: #E7EAEE; border: 1px solid rgba(255,255,255,26);
    border-radius: 5px; padding: 3px 8px; font-size: 13px;
}
QComboBox QAbstractItemView {
    background: #16181D; color: #E7EAEE; selection-background-color: rgba(255,255,255,26);
}
QPushButton {
    background: rgba(255,255,255,12); color: #E7EAEE;
    border: 1px solid rgba(255,255,255,20); border-radius: 5px;
    padding: 5px 12px; font-size: 12px;
}
QPushButton:hover { background: rgba(255,255,255,24); }
QPushButton#primary { background: #E7EAEE; color: #0B0C0E; font-weight: 600; }
"""


class PresetEditorDialog(QDialog):
    """Two-zone editor: MT glossary table + Haas reading keywords list."""

    saved = Signal(str)
    deleted = Signal(str)

    def __init__(self, presets: PresetManager, current: str = "",
                 parent: Any = None) -> None:
        super().__init__(parent)
        self.presets = presets
        self.setWindowTitle("编辑术语预设")
        self.setStyleSheet(_QSS)
        self.setMinimumSize(460, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        self.preset_combo = QComboBox(self)
        for item in presets.list():
            self.preset_combo.addItem(item["label"] or item["name"], item["name"])
        idx = self.preset_combo.findData(current)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.currentIndexChanged.connect(self._load_current)
        top.addWidget(self.preset_combo, 1)
        new_btn = QPushButton("+ 新建", self)
        new_btn.clicked.connect(self._new_preset)
        top.addWidget(new_btn)
        self.delete_preset_btn = QPushButton("删除预设", self)
        self.delete_preset_btn.setToolTip("删除当前选中的整个预设文件")
        self.delete_preset_btn.clicked.connect(self._delete_preset)
        top.addWidget(self.delete_preset_btn)
        root.addLayout(top)

        root.addWidget(QLabel("翻译术语对照表（Hy-MT3）", self))
        self.table = QTableWidget(0, 2, self)
        self.table.setHorizontalHeaderLabels(["原文术语", "中文译文"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        # 整行选择：点任意单元格即选中整行，「删除选中行」直接可用
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        root.addWidget(self.table, 3)

        row_btns = QHBoxLayout()
        add_btn = QPushButton("+ 添加一行", self)
        add_btn.clicked.connect(lambda: self.table.insertRow(self.table.rowCount()))
        row_btns.addWidget(add_btn)
        del_btn = QPushButton("删除选中行", self)
        del_btn.setToolTip("选中一行或多行后点击删除（Delete 键同效）")
        del_btn.clicked.connect(self._delete_selected)
        row_btns.addWidget(del_btn)
        row_btns.addStretch(1)
        root.addLayout(row_btns)

        root.addWidget(QLabel("日语读音词表（Haas-ja，每行一条）", self))
        self.keywords = QPlainTextEdit(self)
        self.keywords.setPlaceholderText("実況=じっきょう")
        root.addWidget(self.keywords, 1)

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

    def _load_current(self) -> None:
        name = self.preset_combo.currentData()
        if not name or not self.presets.exists(name):
            return
        preset = self.presets.get(name)
        # keep aliases per (source,target) so table edits don't drop them
        self._aliases_map = {
            (str(g["source"]), str(g["target"])): list(g.get("aliases") or [])
            for g in preset["glossary"]
        }
        self.table.setRowCount(0)
        for item in preset["glossary"]:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(item["source"])))
            self.table.setItem(row, 1, QTableWidgetItem(str(item["target"])))
        self.keywords.setPlainText("\n".join(preset["asr_keywords"]))

    def _delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]  # 正在编辑的单元格所在行也可删
        for row in rows:
            self.table.removeRow(row)

    def keyPressEvent(self, event: Any) -> None:
        # Delete 键快捷删除选中行（焦点在表格且不在单元格编辑态时）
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
        aliases_map = getattr(self, "_aliases_map", {})
        for row in range(self.table.rowCount()):
            src_item = self.table.item(row, 0)
            dst_item = self.table.item(row, 1)
            src = (src_item.text() if src_item else "").strip()
            dst = (dst_item.text() if dst_item else "").strip()
            if src and dst:  # 空白行自动忽略
                entry: dict = {"source": src, "target": dst}
                aliases = aliases_map.get((src, dst))
                if aliases:
                    entry["aliases"] = list(aliases)  # 保留原 aliases，不丢字段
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