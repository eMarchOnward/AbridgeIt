"""Make audiobook: choose which chapters AbridgeIt narrates, and how (abridged, full or skip)."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QMenu, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import narration, voices
from ..audio import format_duration
from ..library import Book, Chapter
from ..settings import Settings
from . import theme as th
from .common import button

CHOICES = {"abridged": "Abridged", "full": "Full", "skip": "Skip"}


@dataclass
class NarrateRow:
    chapter: Chapter
    keep: int | None
    words: int             # all of the chapter's words
    kept: int              # words in its active abridged version
    done: str              # "full", "abridged" or "" (already narrated)
    choice: str
    why: str = ""          # skipped as a suggestion: why (front or back matter)


def choice(book: Book, ch: Chapter, saved: dict | None = None) -> tuple[str, str]:
    """How the chapter is narrated ("abridged", "full" or "skip") and why it's skipped if it's only a suggestion:
    the choice last made for it, else abridged if it's abridged, else full; front and back matter (contents,
    notes, index…) is skipped unless chosen."""
    from ..textbook import apparatus_reason
    store = book.store
    if saved is None:
        saved = store._state().get("narrate_choices", {})
    has_version = store.active(ch) is not None
    if ch.path.stem in saved:
        c = saved[ch.path.stem]
        return ("full" if c == "abridged" and not has_version else c), ""
    why = apparatus_reason(ch.path)
    if why:
        return "skip", why
    return ("abridged" if has_version else "full"), ""


def set_choices(book: Book, chapters: list[Chapter], value: str | None) -> None:
    """Remember how chapters are narrated; None: narrate them (abridged if they are)."""
    store = book.store
    state = store._state()
    saved = state.setdefault("narrate_choices", {})
    for ch in chapters:
        saved[ch.path.stem] = value or ("abridged" if store.active(ch) is not None else "full")
    store._save_state(state)


def narrate_rows(book: Book) -> list[NarrateRow]:
    store = book.store
    saved = store._state().get("narrate_choices", {})
    rows = []
    for ch in book.chapters():
        keep = store.active(ch)
        v = store.version(ch, keep) if keep is not None else None
        c, why = choice(book, ch, saved)
        row = NarrateRow(ch, keep, ch.words(), v.words_kept if v else 0, narration.narrated(book, ch), c)
        row.why = why
        rows.append(row)
    return rows


class NarrateDialog(QDialog):
    def __init__(self, book: Book, settings: Settings, parent=None):
        super().__init__(parent)
        self.book, self.settings = book, settings
        self.setWindowTitle(f"Make audiobook: {book.display_title}")
        self.rows = narrate_rows(book)

        narr = voices.describe(voices.profile(book, settings, "narrator"))
        brid = voices.describe(voices.profile(book, settings, "bridge"))
        intro = QLabel(
            f"AbridgeIt reads the chosen chapters aloud. <b>Narrator:</b> {narr} · <b>Bridges:</b> {brid}. "
            "Change them in Book settings → Voices (this book) or Settings → Voices (all books).<br>"
            "<b>Abridged</b> narrates only the kept text, and speaks the bridges. <b>Full</b> narrates every "
            "sentence, so you can listen to both the full and the abridged chapter. Select several rows "
            "and pick a choice for all of them.")
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.RichText)

        t = self.table = QTableWidget(len(self.rows), 5)
        t.setHorizontalHeaderLabels(["#", "Chapter", "Words", "Narrated", "Make"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(5):
            h.setSectionResizeMode(c, QHeaderView.Stretch if c == 1 else QHeaderView.ResizeToContents)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        for key, choice in (("A", "abridged"), ("F", "full"), ("S", "skip")):
            QShortcut(QKeySequence(key), t, lambda c=choice: self._set(c))

        choose = QHBoxLayout()
        choose.addWidget(QLabel("Set selected to:"))
        for choice, label in (("abridged", "Abridged (A)"), ("full", "Full (F)"), ("skip", "Skip (S)")):
            b = button(label)
            b.clicked.connect(lambda _=False, c=choice: self._set(c))
            choose.addWidget(b)
        choose.addStretch(1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("Meta")
        prepare = button("Prepare for TTS…", tip="Check how the voice says Roman numerals, units, fractions and "
                         "symbols in the chosen chapters")
        prepare.clicked.connect(self._prepare)
        start = button("Start narrating", accent=True)
        start.clicked.connect(self._start)
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(prepare)
        bottom.addWidget(cancel)
        bottom.addWidget(start)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(t, 1)
        layout.addLayout(choose)
        layout.addLayout(bottom)
        self.resize(760, 640)
        self._fill()

    def _fill(self):
        t, accent = self.table, QBrush(QColor(th.current().accent))
        muted = self.palette().placeholderText()
        for row, r in enumerate(self.rows):
            items = [QTableWidgetItem(r.chapter.number), QTableWidgetItem(r.chapter.title),
                     QTableWidgetItem(f"{r.words:,}"),
                     QTableWidgetItem({"full": "Full", "abridged": "Abridged"}.get(r.done, "")),
                     QTableWidgetItem(CHOICES[r.choice] + (f" ({r.keep}%)" if r.choice == "abridged" else ""))]
            items[2].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            items[4].setForeground(accent if r.choice != "skip" else muted)
            if r.why and r.choice == "skip":
                items[4].setText("Skip (suggested)")
                items[4].setToolTip(f"Probably not worth narrating: {r.why}. Choose Full or Abridged to narrate it.")
            for c, item in enumerate(items):
                t.setItem(row, c, item)
        words = sum(r.kept if r.choice == "abridged" else r.words for r in self.rows if r.choice != "skip")
        n = sum(r.choice != "skip" for r in self.rows)
        minutes = narration.estimate_minutes(words)
        self.summary.setText(
            f"{n} chapter(s), about {words:,} words: roughly {format_duration(minutes * 60)} of audio. On a laptop "
            f"CPU it takes about as long to make; sentences already spoken are reused.")

    def _selected(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _set(self, choice: str):
        for row in self._selected():
            r = self.rows[row]
            if choice == "abridged" and r.keep is None:
                continue
            r.choice, r.why = choice, ""
        self._fill()

    def _menu(self, pos):
        if not self._selected():
            return
        m = QMenu(self)
        for choice, label in CHOICES.items():
            m.addAction(label, lambda c=choice: self._set(c))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _prepare(self):
        from .prepare_dialog import PrepareDialog
        chapters = [r.chapter for r in self.rows if r.choice != "skip"]
        if chapters:
            PrepareDialog(self.book, chapters, self).exec()

    def _start(self):
        state = self.book.store._state()
        state["narrate_choices"] = {r.chapter.path.stem: r.choice for r in self.rows}
        self.book.store._save_state(state)
        self.accept()

    def chosen(self) -> list[tuple[Chapter, str]]:
        return [(r.chapter, r.choice) for r in self.rows if r.choice != "skip"]
