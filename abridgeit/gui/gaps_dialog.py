"""Unmatched audio: the long stretches no text is matched to, with a way to listen to each, to ignore the ones
that are fine (credits, an intro), and to copy a report of the book's matching (for an AI chat, or a bug report)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import audio_gaps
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
            "names the chapter it's in. Double-click a row (or Play) to listen. Ignore the ones that are fine, and "
            "they're no longer counted or warned about.")
        hint = other_edition(book, audio_gaps.active(gaps))
        if hint:
            intro.setText(f"⚠ {hint}\n\n{intro.text()}")
        intro.setWordWrap(True)

        t = self.table = QTableWidget(len(gaps), 5)
        t.setHorizontalHeaderLabels(["Where", "Time", "Length", "Text printed in", "Ignored"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(5):
            h.setSectionResizeMode(c, QHeaderView.Stretch if c in (0, 3) else QHeaderView.ResizeToContents)
        for row in range(len(gaps)):
            self._fill(row)
        t.selectRow(0)
        t.doubleClicked.connect(lambda i: self._play(i.row()))
        t.itemSelectionChanged.connect(self._show_opening)

        self.opening = QLabel()
        self.opening.setWordWrap(True)
        self.play_btn = button("Play", accent=True)
        self.play_btn.setAutoDefault(False)
        self.play_btn.clicked.connect(self._toggle)
        self.ignore_btn = button("Ignore…", tip="It's fine (credits, music, a publisher's intro): stop counting it")
        self.ignore_btn.setAutoDefault(False)
        self.ignore_btn.clicked.connect(self._ignore)
        report = button("Copy report", tip="How the book's text is matched to its audio, as text: paste it into an "
                        "AI chat (or a bug report) to work out what went wrong")
        report.setAutoDefault(False)
        report.clicked.connect(self._copy_report)
        self.copied = QLabel()
        self.copied.setObjectName("Meta")
        close = button("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(self.play_btn)
        row.addWidget(self.ignore_btn)
        row.addWidget(report)
        row.addWidget(self.copied)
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

    def _fill(self, row: int):
        g = self.gaps[row]
        s = int(round(g.seconds))
        cells = [g.where[:1].upper() + g.where[1:], f"{clock(g.start)}–{clock(g.end)}",
                 f"{s // 60}m {s % 60:02d}s", ", ".join(g.printed) or "—", g.ignored]
        tip = f"Starts: “{g.opening}…”" if g.opening else "This stretch hasn't been transcribed."
        dim = self.palette().color(self.palette().ColorRole.PlaceholderText)
        for c, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setToolTip(tip)
            if c == 2:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if g.ignored:
                item.setForeground(QColor(dim))
            self.table.setItem(row, c, item)

    def _ignore(self):
        row = self._row()
        if not 0 <= row < len(self.gaps):
            return
        g = self.gaps[row]
        if g.ignored:
            audio_gaps.ignore(self.book, g, "")
        else:
            reasons = ["Credits or music", "Publisher's intro or ads", "Read elsewhere: fine as it is"]
            reason, ok = QInputDialog.getItem(self, "Ignore", "Why is this stretch fine? (pick or type)", reasons,
                                              0, True)
            if not ok or not reason.strip():
                return
            audio_gaps.ignore(self.book, g, reason.strip())
        self.book.store.set_gap_count(len(audio_gaps.active(self.gaps)))
        self._fill(row)
        self._show_opening()

    def _copy_report(self):
        QApplication.clipboard().setText(audio_gaps.report(self.book, self.gaps))
        self.copied.setText("Copied")

    def _row(self) -> int:
        return self.table.currentRow()

    def _show_opening(self):
        if 0 <= self._row() < len(self.gaps):
            g = self.gaps[self._row()]
            self.opening.setText(f"As heard: “{g.opening}…”" if g.opening else "This stretch hasn't been transcribed.")
        self._label()

    def _label(self):
        row = self._row()
        if hasattr(self, "ignore_btn") and 0 <= row < len(self.gaps):
            self.ignore_btn.setText("Don't ignore" if self.gaps[row].ignored else "Ignore…")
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
