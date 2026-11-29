"""Unmatched audio: the long stretches no text is matched to, with a way to listen to each."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ..audio_gaps import Gap, clock, other_edition
from ..library import Book
from .common import button
from .playback import create_engine


class GapsDialog(QDialog):
    def __init__(self, book: Book, gaps: list[Gap], parent=None):
        super().__init__(parent)
        self.book, self.gaps = book, gaps
        self.engine = None
        self.playing_row = -1
        self.setWindowTitle(f"Unmatched audio: {book.display_title}")
        intro = QLabel(
            "Narration that isn't matched to any text. Credits, music and publisher notes can be ignored. "
            "A book's box or sidebar may be read somewhere else than the book prints it: then “Text printed in” "
            "names the chapter it's in. Double-click a row (or Play) to listen.")
        hint = other_edition(book, gaps)
        if hint:
            intro.setText(f"⚠ {hint}\n\n{intro.text()}")
        intro.setWordWrap(True)

        t = self.table = QTableWidget(len(gaps), 4)
        t.setHorizontalHeaderLabels(["Where", "Time", "Length", "Text printed in"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(4):
            h.setSectionResizeMode(c, QHeaderView.Stretch if c in (0, 3) else QHeaderView.ResizeToContents)
        for row, g in enumerate(gaps):
            s = int(round(g.seconds))
            cells = [g.where[:1].upper() + g.where[1:], f"{clock(g.start)}–{clock(g.end)}",
                     f"{s // 60}m {s % 60:02d}s", ", ".join(g.printed) or "—"]
            tip = f"Starts: “{g.opening}…”" if g.opening else "This stretch hasn't been transcribed."
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(tip)
                if c == 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(row, c, item)
        t.selectRow(0)
        t.doubleClicked.connect(lambda i: self._play(i.row()))
        t.itemSelectionChanged.connect(self._show_opening)

        self.opening = QLabel()
        self.opening.setWordWrap(True)
        self.play_btn = button("Play", accent=True)
        self.play_btn.setAutoDefault(False)
        self.play_btn.clicked.connect(self._toggle)
        close = button("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(self.play_btn)
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(t, 1)
        lay.addWidget(self.opening)
        lay.addLayout(row)
        self.resize(860, 380)
        self.finished.connect(lambda _: self._shut())
        self._show_opening()

    def _row(self) -> int:
        return self.table.currentRow()

    def _show_opening(self):
        if 0 <= self._row() < len(self.gaps):
            g = self.gaps[self._row()]
            self.opening.setText(f"As heard: “{g.opening}…”" if g.opening else "This stretch hasn't been transcribed.")
        self._label()

    def _label(self):
        on = self.engine is not None and self.engine.active and self.playing_row == self._row()
        self.play_btn.setText("Stop" if on else "Play")

    def _toggle(self):
        if self.engine is not None and self.engine.active and self.playing_row == self._row():
            self.engine.pause()
        else:
            self._play(self._row())
        self._label()

    def _play(self, row: int):
        if not 0 <= row < len(self.gaps):
            return
        if self.engine is None:
            self.engine = create_engine(self)
            self.engine.playing_changed.connect(lambda _: self._label())
            self.engine.ended.connect(self._label)
        self.playing_row = row
        self.engine.load(self.book.audio_files, self.gaps[row].segments)
        self.engine.play()
        self._label()

    def _shut(self):
        if self.engine is not None:
            self.engine.pause()
            if hasattr(self.engine, "shutdown"):
                self.engine.shutdown()
            self.engine = None
