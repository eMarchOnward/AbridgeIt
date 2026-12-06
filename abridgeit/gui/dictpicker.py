"""Choose the pronunciation dictionaries a voice uses, and their order of priority (from NarrateIt)."""

import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout,
)

PATH = Qt.ItemDataRole.UserRole


class DictionaryPickerDialog(QDialog):
    """Tick dictionaries and put them in order; chosen() lists the ticked ones, top first.

    Ticked dictionaries are kept above the others, numbered in their order of priority.
    """

    def __init__(self, parent, files: list[str], chosen: list[str], intro: str = "", review=None):
        """review(path, chosen): listen to and edit a dictionary (Review…), with the ticked ones as the voice's
        dictionaries meanwhile."""
        super().__init__(parent)
        self._review = review
        self.setWindowTitle("Dictionaries")
        self.resize(480, 420)
        vbox = QVBoxLayout(self)
        intro = QLabel(intro or "Tick the dictionaries to use. If a word is in more than one, the entry in "
                       "the one nearest the top is used, so put the most important first: drag "
                       "them, or use Move Up and Move Down.")
        intro.setWordWrap(True)
        vbox.addWidget(intro)

        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        known = {os.path.normcase(os.path.abspath(f)) for f in files}
        for path in chosen:
            missing = os.path.normcase(os.path.abspath(path)) not in known and not os.path.isfile(path)
            self._add(path, True, missing)
        chosen_keys = {os.path.normcase(os.path.abspath(p)) for p in chosen}
        for path in files:
            if os.path.normcase(os.path.abspath(path)) not in chosen_keys:
                self._add(path, False)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.list.itemChanged.connect(self._on_ticked)
        # A drag changes the order: renumber once it's done
        self.list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._renumber))
        self.list.model().rowsInserted.connect(lambda *_: QTimer.singleShot(0, self._renumber))
        self.list.currentRowChanged.connect(self._update_buttons)

        row = QHBoxLayout()
        row.addWidget(self.list, stretch=1)
        buttons = QVBoxLayout()
        self.up_btn = QPushButton("Move &Up")
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QPushButton("Move &Down")
        self.down_btn.clicked.connect(lambda: self._move(1))
        none_btn = QPushButton("Use &None")
        none_btn.setToolTip("Untick them all: no dictionary")
        none_btn.clicked.connect(self._untick_all)
        for b in (self.up_btn, self.down_btn):
            buttons.addWidget(b)
        self.review_btn = QPushButton("&Review…")
        self.review_btn.setToolTip("Hear the selected dictionary's words, with any voice, and edit them")
        self.review_btn.clicked.connect(lambda: self._review_path(self.list.currentItem().data(PATH)))
        self.review_btn.setVisible(review is not None)
        buttons.addSpacing(12)
        buttons.addWidget(self.review_btn)
        buttons.addStretch()
        buttons.addWidget(none_btn)
        row.addLayout(buttons)
        vbox.addLayout(row, stretch=1)
        if not files and not chosen:
            vbox.addWidget(QLabel("There are no dictionaries in the dictionaries folder yet."))

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        vbox.addWidget(box)
        self._renumber()

    def _add(self, path: str, ticked: bool, missing: bool = False):
        item = QListWidgetItem()
        item.setData(PATH, path)
        item.setData(Qt.ItemDataRole.UserRole + 1, missing)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsDragEnabled)
        item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        item.setToolTip(str(Path(path)))
        self.list.addItem(item)

    def _items(self) -> list[QListWidgetItem]:
        return [self.list.item(i) for i in range(self.list.count())]

    def chosen(self) -> list[str]:
        return [it.data(PATH) for it in self._items() if it.checkState() == Qt.CheckState.Checked]

    def _renumber(self):
        self.list.blockSignals(True)
        n = 0
        for it in self._items():
            name = Path(it.data(PATH)).stem
            if it.data(Qt.ItemDataRole.UserRole + 1):
                name += "  (not found)"
            if it.checkState() == Qt.CheckState.Checked:
                n += 1
                it.setText(f"{n}.  {name}")
            else:
                it.setText(name)
            font = it.font()
            font.setBold(it.checkState() == Qt.CheckState.Checked)
            it.setFont(font)
        self.list.blockSignals(False)
        self._update_buttons()

    def _on_ticked(self, item: QListWidgetItem):
        """Keep the ticked ones together at the top: a newly ticked one goes last among them."""
        # Ticked: last of the ticked ones. Unticked: first of the others. Both are the boundary.
        self.list.blockSignals(True)
        self.list.takeItem(self.list.row(item))
        self.list.insertItem(len(self.chosen()), item)
        self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self._renumber()

    def _move(self, step: int):
        row = self.list.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.list.count():
            return
        self.list.blockSignals(True)
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self.list.blockSignals(False)
        self._renumber()

    def _untick_all(self):
        self.list.blockSignals(True)
        for it in self._items():
            it.setCheckState(Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self._renumber()

    def _review_path(self, path: str):
        if path and os.path.isfile(path):
            self._review(path, self.chosen())

    def _update_buttons(self, *_):
        row = self.list.currentRow()
        item = self.list.currentItem()
        self.review_btn.setEnabled(item is not None and os.path.isfile(item.data(PATH)))
        self.up_btn.setEnabled(row > 0)
        self.down_btn.setEnabled(0 <= row < self.list.count() - 1)
