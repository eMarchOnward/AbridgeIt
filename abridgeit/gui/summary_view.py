"""The deep summary: its setup window, the job that makes it, and the window it's read in."""
from __future__ import annotations

import bisect
import re
import time
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut, QTextCursor
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog,
                               QSizePolicy, QSlider, QSplitter, QTextBrowser, QTextEdit, QVBoxLayout, QWidget)

from .. import bridge_audio, recap, skipsilence, summary as sm, summary_audio as sa, summary_doc as sd, voices
from .. import booknotes as bn, paid_voice, summary_export
from ..audiotools import Stopped
from ..library import Book
from ..settings import Settings
from ..summary_style import STYLES
from ..textprep import plain
from . import note_marks, theme as th
from .common import WindowMemory, button, icon
from .find_bar import Findable, FindBar, fold
from .margin_pill import MarginPill, side_line, span_extent
from .playback import create_engine
from .player_view import SAVE_EVERY, SPEED_MAX, SPEED_MIN, _KeyFilter, fmt_time
from .reader import MANUAL_SCROLL_HOLD, ReaderView
from .reading_options import ReadingOptions

WPM = 230                # reading speed, for "about N minutes"



def _price_note(subscription: bool = True) -> str:
    """How an estimate in dollars is meant, for the AI chosen in Settings."""
    if Settings.load().ai_provider == "claude":
        return "of Claude use at API prices" + (" (it runs on your subscription)" if subscription else "")
    return "at Claude's API prices (your API model's prices differ)"

class SummaryWorker(QObject):
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book: Book, options: sm.Options, fresh: str = "", speak: bool = False,
                 what: str = "full"):
        super().__init__()
        self.book, self.options, self.fresh, self.speak, self.what = book, options, fresh, speak, what
        self.made = False
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            maker = recap if self.book.genre == "fiction" else sm
            s = maker.make(self.book, self.options, self.progress.emit, lambda: self._stop, self.fresh,
                           **({} if maker is recap else {"what": self.what}))
            self.made = True
            msg = f"Recap made: {len(s['parts'])} parts, {s['words']:,} words." if maker is recap else \
                f"{'Brief' if self.what == 'brief' else 'Summary'} made: {len(s['concepts'])} concepts, {s['words']:,} words."
            if self.speak:
                try:
                    its = []
                    if maker is sm:                     # all there is: the full summary and the brief
                        full, brief = sm.load(self.book), sm.load_brief(self.book)
                        its = (sa.flatten(sd.ideas(full)) if full else []) \
                            + (sa.flatten(sd.brief(brief, bool(full))) if brief else [])
                    sa.generate(self.book, Settings.load(), self.progress.emit, lambda: self._stop, its or None)
                    msg += " Narrated."
                except Stopped:
                    msg += " Narration stopped; the summary's window can finish it."
                except Exception as exc:
                    msg += f" It couldn't be narrated.\n\n{type(exc).__name__}: {exc}"
            self.finished.emit(msg, True)
        except Stopped:
            self.finished.emit("Stopped. What's done is kept: Summary carries on from there.", True)
        except Exception as exc:
            self.finished.emit("The summary isn't finished. What's done is kept: Summary carries on from there."
                               f"\n\n{type(exc).__name__}: {exc}", True)


class SpeechWorker(QObject):
    """Narrates a finished summary."""
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book: Book, settings: Settings, items: list | None = None):
        super().__init__()
        self.book, self.settings, self.items = book, settings, items
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            minutes = sa.generate(self.book, self.settings, self.progress.emit, lambda: self._stop, self.items)
            self.finished.emit(f"Summary narrated: {minutes:.0f} minutes.", True)
        except Stopped:
            self.finished.emit("Narration stopped. What's done is kept: Finish narration carries on from there.", True)
        except Exception as exc:
            self.finished.emit(f"The summary couldn't be narrated.\n\n{type(exc).__name__}: {exc}", True)


class AudiobookWorker(QObject):
    """Exports the narrated summary as an M4B."""
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book: Book, args: tuple, dest, title: str):
        super().__init__()
        self.book, self.args, self.dest, self.title = book, args, dest, title
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            seconds, n = summary_export.export(self.book, *self.args, self.dest, self.title, self.progress.emit,
                                               lambda: self._stop)
            self.finished.emit(f"Exported {fmt_time(seconds)} in {n} chapters:\n{self.dest}", True)
        except Stopped:
            self.finished.emit("Export stopped.", False)
        except Exception as exc:
            self.finished.emit(f"The audiobook couldn't be exported.\n\n{type(exc).__name__}: {exc}", False)


class ChaptersDialog(QDialog):
    """Tick the chapters a summary covers."""

    def __init__(self, chapters: list, checked: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Chapters to summarize")
        self.stems = [c.path.stem for c in chapters]
        self.all = QCheckBox("All chapters")
        self.all.setTristate(False)
        self.list = QListWidget()
        for n, c in enumerate(chapters, 1):
            item = QListWidgetItem(f"{n}. {c.title}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if c.path.stem in set(checked) else Qt.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(self._sync)
        self.all.clicked.connect(self._all)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.all)
        lay.addWidget(self.list)
        lay.addWidget(self.buttons)
        self.resize(460, 520)
        self._sync()

    def picked(self) -> list[str]:
        return [st for n, st in enumerate(self.stems) if self.list.item(n).checkState() == Qt.Checked]

    def _all(self, on: bool):
        self.list.blockSignals(True)
        for n in range(self.list.count()):
            self.list.item(n).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.list.blockSignals(False)
        self._sync()

    def _sync(self, *_):
        n = len(self.picked())
        self.all.setChecked(n == len(self.stems))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(n > 0)

    @classmethod
    def pick(cls, chapters: list, checked: list[str], parent=None) -> list[str] | None:
        dlg = cls(chapters, checked, parent)
        return dlg.picked() if dlg.exec() == QDialog.Accepted else None


class SummaryDialog(QDialog):
    """Length, instructions and the likely cost, before anything is spent."""

    def __init__(self, book: Book, parent=None):
        super().__init__(parent)
        self.book = book
        self.setWindowTitle(f"Summary: {book.display_title}")
        self.redo = sm.has_full(book)
        was = sm.load(book) or sm.load_brief(book) or {}
        saved = was.get("options", {})
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        self.kind = QComboBox()
        self.kind.addItem("Ideas (nonfiction)", "nonfiction")
        self.kind.addItem("Story recap, safe from spoilers (fiction)", "fiction")
        self.kind.setCurrentIndex(1 if book.genre == "fiction" else 0)
        self.kind.currentIndexChanged.connect(self._fill)
        self.was = "fiction" if was.get("kind") == "fiction" else "nonfiction"
        self.saved_length = saved.get("length", "standard")
        self.length = QComboBox()
        self.length.currentIndexChanged.connect(self._update)
        self.what = QComboBox()
        for label, key in (("Full and brief", "both"), ("Full only", "full"), ("Brief only (it can be expanded later)", "brief")):
            self.what.addItem(label, key)
        if self.redo and not sm.load_brief(book):
            self.what.setCurrentIndex(1)
        self.what.currentIndexChanged.connect(lambda *_: self._update())
        self.style_box = QComboBox()
        for key, label in STYLES.items():
            self.style_box.addItem(label, key)
        self.style_box.setCurrentIndex(max(0, self.style_box.findData(saved.get("style", "plain"))))
        self.instructions = QPlainTextEdit(saved.get("instructions", ""))
        self.instructions.setPlaceholderText("Optional, e.g. Focus on the practical advice.\nExplain technical terms.")
        self.instructions.setMaximumHeight(80)
        self.listening = QCheckBox("Write it to be heard: no asides in parentheses, no and/or")
        self.listening.setChecked(bool(saved.get("listening", False)))
        self.listening.setToolTip("For a summary you'll listen to. Turn it off for one you'll only read, where "
                                  "parentheses can be useful. Symbols and abbreviations are said in words either way.\nThe author's own words in the excerpts "
                                  "are always kept as written.")
        self.speak = QCheckBox()
        why = bridge_audio.unavailable()
        self.speak.setEnabled(not why)
        self.speak.setToolTip(why or "Read the summary aloud, quotes included, so the whole of it can be listened "
                              "to. You can also do this later.")
        self.speak.setChecked(not why and bool(sa.clips(book)))
        self.cost = QLabel()
        self.cost.setWordWrap(True)
        self.cost.setObjectName("DropHint")
        self.quotes = QLabel()                       # the chapters not matched to the audiobook: their quotes
        self.quotes.setWordWrap(True)
        self.quotes.setObjectName("DropHint")
        self.speak.toggled.connect(lambda *_: self._update())
        # which chapters: the whole book, through a chapter (what's been read), or a hand-picked set
        self.every = sm.reads(book)
        self.saved_stems = [st for st in saved.get("chapters") or [] if st in {c.path.stem for c in self.every}]
        self.chapters = QComboBox()
        self.chapters.setToolTip("Summarize only part of the book, e.g. the chapters you read a while ago, to catch "
                                 "up before carrying on. A new summary replaces the one the book has.")
        self._fill_chapters(self.saved_stems)
        self.chapters.currentIndexChanged.connect(self._chapters_changed)
        form = QFormLayout()
        form.addRow("Kind", self.kind)
        form.addRow("Make", self.what)
        form.addRow("Chapters", self.chapters)
        form.addRow("Length", self.length)
        self.form = form
        form.addRow("Style", self.style_box)
        form.addRow("Instructions", self.instructions)
        form.addRow("", self.listening)
        self.reread = QCheckBox("Read the chapters again (otherwise their saved notes are used, which costs less)")
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        label = "Make it again" if self.redo else "Carry on" if sm.started(book) else "Create"
        ok = buttons.addButton(label, QDialogButtonBox.AcceptRole)
        ok.setProperty("accent", True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.intro)
        lay.addLayout(form)
        lay.addWidget(self.reread)
        lay.addWidget(self.speak)
        lay.addWidget(self.quotes)
        lay.addWidget(self.cost)
        lay.addWidget(buttons)
        self.resize(600, 380)
        self._fill()

    def fiction(self) -> bool:
        return self.kind.currentData() == "fiction"

    # ---- chapters
    CHOOSE = "choose"

    def _fill_chapters(self, stems: list[str]):
        """Whole book, "Through chapter n" for each, a hand-picked set (if that's what's chosen), Choose…"""
        order = [c.path.stem for c in self.every]
        self.chapters.blockSignals(True)
        self.chapters.clear()
        self.chapters.addItem("Whole book", [])
        for n, c in enumerate(self.every, 1):
            if n < len(self.every):
                self.chapters.addItem(f"Through chapter {n}: {c.title}", order[:n])
        picked = [st for st in order if st in set(stems)]
        at = 0
        if picked and len(picked) < len(order):
            if picked == order[:len(picked)]:
                at = len(picked)
            else:
                self.chapters.addItem(f"{len(picked)} chosen chapters", picked)
                at = self.chapters.count() - 1
        self.chapters.addItem("Choose chapters…", self.CHOOSE)
        self.chapters.setCurrentIndex(at)
        self._chapters_at = at
        self.chapters.blockSignals(False)

    def stems(self) -> list[str]:
        """The chosen chapters' file stems; empty for the whole book."""
        data = self.chapters.currentData()
        return [] if data == self.CHOOSE else list(data or [])

    def _chapters_changed(self, _=None):
        if self.chapters.currentData() == self.CHOOSE:
            self.chapters.blockSignals(True)
            self.chapters.setCurrentIndex(self._chapters_at)          # back to what it was, unless one is chosen
            self.chapters.blockSignals(False)
            picked = ChaptersDialog.pick(self.every, self.stems() or [c.path.stem for c in self.every], self)
            if picked is None:
                return
            self._fill_chapters(picked if len(picked) < len(self.every) else [])
        self._chapters_at = self.chapters.currentIndex()
        self._fill()

    def _fill(self, *_):
        f = self.fiction()
        self.intro.setText(
            "Claude reads the book in order, a part at a time, seeing only what comes before, and keeps a record of the "
            "story, people, terms and open threads. You say how far you've read, and nothing later is shown. A "
            "whole-book recap, for before a sequel, stays locked until you've finished. Claude may know a famous "
            "novel, so this lowers the risk of spoilers but can't rule it out." if f else
            "Claude reads every chapter, works out the book's key concepts, and explains each one with excerpts in the "
            "author's own words, which you can hear if the book is matched to its audio.")
        mod = recap if f else sm
        self.length.blockSignals(True)
        self.length.clear()
        for key, (label, _) in mod.LENGTHS.items():
            words = (recap.estimate(self.book, key) if f else sm.estimate(self.book, key, self.stems()))["summary"]
            self.length.addItem(f"{label}: about {round(words, -2):,} words, {round(words / WPM)} minutes to read" if f else
                                f"{label}: about {round(words, -2):,} words in full, {round(words / WPM)} minutes to read", key)
        self.length.setCurrentIndex(max(0, self.length.findData(self.saved_length)))
        self.length.blockSignals(False)
        self.form.setRowVisible(self.style_box, not f)
        self.form.setRowVisible(self.what, not f)
        self.form.setRowVisible(self.chapters, not f)     # a recap goes as far as the reader's place instead
        self.speak.setVisible(not f)                     # a recap is narrated up to the reader's place, later
        self.reread.setVisible(self.redo and self.was == self.kind.currentData())
        self.reread.setText("Read the book again (otherwise what was read is kept where it still fits, which costs less)"
                            if f else
                            "Read the chapters again (otherwise their saved notes are used, which costs less)")
        self._update()

    def _unmatched(self) -> int:
        """How many of the chapters it reads aren't matched to the audiobook (0 without one)."""
        if not self.book.audio_files:
            return 0
        store = self.book.store
        chapters = self.every if self.fiction() else sm.chosen(self.book, self.stems())
        return sum(1 for c in chapters if not (store.chapter_dir(c) / "alignment.json").exists()
                   and not store.no_audio(c))

    def _note_quotes(self):
        n = self._unmatched() if self.speak.isChecked() else 0
        self.quotes.setVisible(n > 0)
        if n:
            self.quotes.setText(
                f"The narrator voice reads all of it, quotes too: {n} of these chapters aren't matched to the "
                "audiobook. To have the quotes play from the audiobook instead (Aa → Quotes from the audiobook), "
                "match them: right-click a chapter → Match every chapter to the audio.")

    def _update(self):
        self._note_quotes()
        brief = self.what.currentData() == "brief"
        self.form.setRowVisible(self.length, self.fiction() or not (brief and self.redo))
        self.form.setRowVisible(self.chapters, not self.fiction() and not (brief and self.redo))
        if self.fiction():
            e = recap.estimate(self.book, self.length.currentData())
            n = len(list((sm.folder(self.book) / "parts").glob("*.json")))
            self.cost.setText(
                f"Reads {e['words']:,} words in about {e['parts']} parts. From nothing it takes roughly "
                f"${e['dollars']:.2f} {_price_note()} and {e['minutes']} "
                "minutes." + (f" {n} parts are already saved." if n else "")
                + (" It replaces the summary this book has." if self.redo and self.was != "fiction" else ""))
            return
        e = sm.estimate(self.book, self.length.currentData(), self.stems())
        n = sm.started(self.book)
        if brief:
            e["summary"], e["dollars"] = 1100, sm.brief_dollars(self.book)
        elif self.what.currentData() == "both":
            e["dollars"] += 0.30
        who = voices.describe(voices.profile(self.book, Settings.load(), "narrator"))
        self.summary_words = e["summary"] + (1100 if self.what.currentData() == "both" else 0)
        paid = paid_voice.engine(self.book, Settings.load(), "narrator")
        self.speak.setText(f"Also narrate it with {who} (about {sa.estimate(e['summary'])[1]} minutes more, "
                           + (f"about {self.summary_words * paid_voice.CHARS_PER_WORD:,} characters of "
                              f"{paid.short or paid.label})" if paid else "no cost)"))
        if brief and self.redo:
            self.cost.setText(f"A brief is written from the summary this book has: roughly $0.30 {_price_note(False)}, "
                              "and a minute.")
            return
        self.cost.setText(
            f"Reads {e['chapters']} chapters, {e['words']:,} words. From nothing it takes roughly "
            f"${e['dollars']:.2f} {_price_note()} and 15–25 minutes."
            + (f" Notes on {n} chapters are already saved." if n else "")
            + (" It replaces the summary this book has." if self.redo and self.was == "nonfiction"
               and self.stems() != self.saved_stems else ""))

    def options(self) -> sm.Options:
        return sm.Options(self.length.currentData(), self.instructions.toPlainText().strip(),
                          Settings.load().chapter_model(),
                          "plain" if self.fiction() else self.style_box.currentData(),
                          self.listening.isChecked(), [] if self.fiction() else self.stems())

    def fresh(self) -> str:
        if not self.redo or self.was != self.kind.currentData():
            return ""
        return "all" if self.reread.isChecked() else "writing"


class PlaceDialog(QDialog):
    """How far the reader has read, without showing anything from further on (not even chapter titles)."""

    def __init__(self, book: Book, data: dict, parent=None):
        super().__init__(parent)
        self.book, self.data = book, data
        n = len(data["parts"])
        self.setWindowTitle("How far have you read?")
        intro = QLabel("The recap shows only the parts you've finished.")
        self.words = QLineEdit()
        self.words.setPlaceholderText("Type a few words from the page you're on, then press Enter")
        self.words.returnPressed.connect(self._find)
        self.found = QLabel()
        self.found.setObjectName("DropHint")
        self.found.setWordWrap(True)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, n)
        self.slider.setPageStep(1)
        self.label = QLabel()
        self.read_all = QCheckBox("I've finished the book: unlock the whole-book recap")
        self.read_all.toggled.connect(lambda on: on and self.slider.setValue(n))
        self.slider.valueChanged.connect(self._moved)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        # Enter in the box looks for the words; it doesn't close the window
        for b in buttons.buttons():
            b.setAutoDefault(False)
            b.setDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        for w in (intro, self.words, self.found, self.slider, self.label, self.read_all, buttons):
            lay.addWidget(w)
        now, player = recap.through(book, data), recap.from_player(book, data)
        if now is None and player:
            self.found.setText("Set to where you are in the player.")
        elif player is not None and now is not None and player > now:
            self.found.setText(f"In the player you've read further: {self._say(player)}.")
        self.slider.setValue(now if now is not None else player or 0)
        self.read_all.setChecked(recap.finished(book, data))
        self.resize(520, 250)
        self._moved()

    def _say(self, n: int) -> str:
        parts = self.data["parts"]
        if n == 0:
            return "nothing finished yet"
        at = parts[n - 1]["place"]
        piece = f", part {at['k']} of {at['of']}" if at["of"] > 1 else ""
        return f"through chapter {at['chapter']}{piece}: {n} of {len(parts)} parts, {at['end']:.0%} of the book"

    def _moved(self, *_):
        n = self.slider.value()
        self.label.setText("Read " + self._say(n) if n else "Nothing finished yet")
        if n < self.slider.maximum():
            self.read_all.setChecked(False)

    def _find(self):
        n = recap.find_words(self.book, self.data, self.words.text())
        if n is None:
            self.found.setText("Those words weren't found. Try a longer run of words, exactly as printed.")
        else:
            self.found.setText(f"Found. Everything before the part you're in is shown: {self._say(n)}.")
            self.slider.setValue(n)


def _rich(text: str) -> str:
    """Plain text with *emphasis*, as HTML."""
    t = escape(text.strip(), quote=False)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    return re.sub(r"(?<!\w)[*_]([^*_]+)[*_](?!\w)", r"<i>\1</i>", t)


class SummaryPage(Findable):
    """The page, underlining what's being spoken as the player's reader does."""
    _underline_runs = ReaderView._underline_runs

    def __init__(self):
        super().__init__()
        self.setObjectName("Reader")
        self.setOpenLinks(False)
        self.span: tuple[int, int] | None = None
        self.color, self.font_size, self.line_height = "", 15, 160
        self.line_color = ""                  # the line beside each quote
        self.spoken_quote: int | None = None  # the quote being spoken: its line is darker
        self.pill = MarginPill(self)          # the margin bar beside the sentence being spoken
        self.last_manual_scroll = 0.0
        self.verticalScrollBar().actionTriggered.connect(self._by_hand)

    def _by_hand(self, *_):
        self.last_manual_scroll = time.time()

    def mark(self, span, color: str, size: int, line_height: int, line_color: str = "",
             spoken_quote: int | None = None, pill: bool = False, glide: bool = True):
        """The sentence being spoken: underlined in `color` (if any), or beside the margin bar (pill), which
        steps aside for a quote: that quote's own line darkens instead."""
        self.span, self.color, self.font_size, self.line_height = span, color, size, line_height
        self.line_color, self.spoken_quote = line_color, spoken_quote
        self.pill.set_color(line_color or "#888888")
        self.pill.move_to(span_extent(self, span) if span and pill and spoken_quote is None else None, glide)
        self.viewport().update()

    def _quote_lines(self, painter: QPainter):
        """The line down the left of each quote (each is a table: see SummaryWindow._excerpt)."""
        from PySide6.QtGui import QTextTable
        layout = self.document().documentLayout()
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        h = self.viewport().height()
        k = 0
        for frame in self.document().rootFrame().childFrames():
            if not isinstance(frame, QTextTable):
                continue
            r = layout.frameBoundingRect(frame)
            top, bottom = r.top() + dy + 2, r.bottom() + dy - 2
            if bottom > 0 and top < h:
                side_line(painter, r.left() + dx + 2, top, bottom, self.line_color, k == self.spoken_quote)
            k += 1

    def wheelEvent(self, e):
        self._by_hand()
        super().wheelEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.line_color:
            painter = QPainter(self.viewport())
            self._quote_lines(painter)
            painter.end()
        if not self.span or not self.color:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(self.color), max(1.5, self.font_size / 9))
        pen.setCapStyle(Qt.FlatCap)
        painter.setPen(pen)
        for x1, x2, y in self._underline_runs(self.span):
            painter.drawLine(QPointF(x1, y), QPointF(x2, y))
        painter.end()


class SummaryWindow(ReadingOptions, QMainWindow):
    theme_changed = Signal(str)
    style_changed = Signal()
    open_in_book = Signal(object, str, int)      # Book, chapter stem, sentence id
    continue_in_book = Signal(object, str)       # Book, chapter stem: carry on reading there, after a partial summary
    redo_requested = Signal(object)              # Book
    deleted = Signal(object)
    narrate_requested = Signal(object, object)   # Book, the items to speak (None: all of a nonfiction summary)
    stop_requested = Signal()
    brief_requested = Signal(object, object)     # Book, the options its full summary was made with
    notes_requested = Signal(object, str)        # Book, a note to show ("": the first)

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.book: Book | None = None
        self.data: dict | None = None
        self.excerpts: list[dict] = []
        self.playing = -1
        self.engine = None
        self._held = False
        self.rate = 1.0
        self.items: list[sa.Item] = []
        self.track = None                            # (files, segments, owners) when it's narrated
        self.item = -1                               # the item being played
        self.sentence = 0                            # and its sentence being spoken
        self._timed: dict[int, list] = {}            # items' sentences and when they start
        self.at: list[int] = []                      # where each item starts in the page's text
        self._shown = (-1, False)                    # what the page's Listen links were drawn for
        self._saved_at = 0.0
        self.narrating_book: Book | None = None
        self.doc: list[sd.Section] = []
        self.fiction = False
        self.terms: list[dict] | None = None         # its key terms
        self.full: dict | None = None                # a nonfiction summary's two versions
        self.short: dict | None = None
        self.brief = False                           # the brief version is shown
        self.through, self.whole = 0, False          # a novel: parts read, and whether the whole-book recap shows

        self.title = QLabel()
        self.title.setObjectName("PlayerTitle")
        self.title.setWordWrap(True)
        self.meta = QLabel()
        self.meta.setObjectName("Meta")
        more = button("⋯", tip="Make again, export or delete")
        self.menu = QMenu(self)
        self.menu.addAction("Make it again…", lambda: self.redo_requested.emit(self.book))
        self.renarrate = self.menu.addAction("Narrate again…", self._narrate)
        self.unnarrate = self.menu.addAction("Delete narration…", self._delete_speech)
        self.menu.addAction("Export as Markdown…", self._export)
        self.menu.addAction("Copy as Markdown", self._copy_markdown)
        self.menu.addAction("Export as EPUB…", self._export_epub)
        self.menu.addAction("Export as audiobook…", self._export_audio)
        self.menu.addAction("Prompts used…", self._show_prompts)
        self.menu.addSeparator()
        self.menu.addAction("Delete summary…", self._delete)
        more.setMenu(self.menu)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(self.title)
        names.addWidget(self.meta)
        bar = QWidget()
        bar.setObjectName("ReaderBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 10, 16, 10)
        bl.addLayout(names, 1)
        self.full_btn, self.brief_btn = button("Full"), button("Brief")
        group = QButtonGroup(self)
        for b, on in ((self.full_btn, False), (self.brief_btn, True)):
            b.setCheckable(True)
            group.addButton(b)
            b.clicked.connect(lambda _=False, on=on: self._set_brief(on))
            bl.addWidget(b, 0, Qt.AlignTop)
        self.place_btn = button("", tip="How far you've read: nothing later is shown")
        self.place_btn.clicked.connect(self._set_place)
        self.whole_btn = button("Whole book", tip="The recap of the whole book, with the ending")
        self.whole_btn.setCheckable(True)
        self.whole_btn.clicked.connect(self._set_whole)
        bl.addWidget(self.place_btn, 0, Qt.AlignTop)
        bl.addWidget(self.whole_btn, 0, Qt.AlignTop)
        self.continue_btn = button("", accent=True)
        self.continue_btn.clicked.connect(self._continue)
        bl.addWidget(self.continue_btn, 0, Qt.AlignTop)
        self.narrate_btn = button("Narrate…")
        self.narrate_btn.clicked.connect(self._narrate)
        self.stop_btn = button("Stop")
        self.stop_btn.clicked.connect(self._stop_narrating)
        bl.addWidget(self.narrate_btn, 0, Qt.AlignTop)
        bl.addWidget(self.stop_btn, 0, Qt.AlignTop)
        self.find_btn = button("", tip="Find on this page (Ctrl+F)")
        self.find_btn.clicked.connect(lambda: self.find.toggle())
        bl.addWidget(self.find_btn, 0, Qt.AlignTop)
        self.notes_btn = button("", tip="This book's notes (select words, right-click → Add to notes)")
        self.notes_btn.clicked.connect(lambda: self.book and self.notes_requested.emit(self.book, ""))
        bl.addWidget(self.notes_btn, 0, Qt.AlignTop)
        bl.addWidget(self._view_button(), 0, Qt.AlignTop)
        bl.addWidget(more, 0, Qt.AlignTop)

        self.toc = QListWidget()
        self.toc.setWordWrap(True)
        self.toc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.toc.setFrameShape(QListWidget.NoFrame)
        self.toc.setStyleSheet("QListWidget { border: none; border-radius: 0; padding: 8px 4px; } "
                               "QListWidget::item { padding: 6px 8px; }")
        self.toc.setMinimumWidth(150)
        self.toc.itemClicked.connect(lambda item: self._go(item.data(Qt.UserRole)))
        self.page = SummaryPage()
        self.page.anchorClicked.connect(self._link)
        self.page.word_lookup.connect(self._lookup_word)
        self.page.can_note = True
        self.page.note_add.connect(self._add_note)
        self.page.note_open.connect(lambda nid: self.book and self.notes_requested.emit(self.book, nid))
        self.page.note_delete.connect(self._delete_note)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, self.page.add_note)
        note_marks.hub().changed.connect(lambda b: note_marks.same(b, self.book) and self._mark_notes())
        self.word_popup = None
        self._resume_after_popup = False
        self.page.verticalScrollBar().valueChanged.connect(self._scrolled)
        split = self.split = QSplitter()
        split.addWidget(self.toc)
        split.addWidget(self.page)
        split.setStretchFactor(1, 1)
        split.setSizes([240, 700])
        split.setCollapsible(1, False)

        self.page.viewport().installEventFilter(self)
        self.work = QProgressBar()
        self.work.setRange(0, 1000)
        self.work.setTextVisible(False)
        self.work.hide()

        self.prev_btn = button("", flat=True)
        self.prev_btn.clicked.connect(lambda: self._step(-1))
        self.back_btn = button("", flat=True)
        self.back_btn.clicked.connect(lambda: self._jump(-self.settings.jump_back))
        self.fwd_btn = button("", flat=True)
        self.fwd_btn.clicked.connect(lambda: self._jump(self.settings.jump_forward))
        self.next_btn = button("", flat=True)
        self.next_btn.clicked.connect(lambda: self._step(1))
        self.play_btn = button("")
        self.play_btn.setProperty("round", True)
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.clicked.connect(self._toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_held", True))
        self.slider.sliderReleased.connect(self._seek)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.clock = QLabel("0:00")
        self.clock.setObjectName("Time")
        self.left = QLabel("0:00")
        self.left.setObjectName("Time")
        self.what = QLabel()
        self.what.setObjectName("Meta")
        pbar = self.pbar = QWidget()
        pbar.setObjectName("PlayerBar")
        self.what.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        slower = button("−", tip="Slower (↓)")
        slower.clicked.connect(lambda: self._speed_step(-1))
        faster = button("+", tip="Faster (↑)")
        faster.clicked.connect(lambda: self._speed_step(1))
        self.speed_label = QLabel()
        self.speed_label.setObjectName("Time")
        self.speed_label.setMinimumWidth(48)
        self.speed_label.setAlignment(Qt.AlignCenter)
        line = QHBoxLayout()
        line.addWidget(self.clock)
        line.addWidget(self.slider, 1)
        line.addWidget(self.left)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        controls.addWidget(self.what, 1)
        for x in (self.prev_btn, self.back_btn, self.play_btn, self.fwd_btn, self.next_btn):
            controls.addWidget(x)
        speed = QHBoxLayout()
        speed.setSpacing(4)
        speed.addStretch(1)
        for x in (slower, self.speed_label, faster):
            speed.addWidget(x)
        controls.addLayout(speed, 1)
        pl = QVBoxLayout(pbar)
        pl.setContentsMargins(18, 10, 18, 12)
        pl.setSpacing(6)
        pl.addLayout(line)
        pl.addLayout(controls)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        self.find = FindBar(self.page, self, prefer=self._person)
        lay.addWidget(self.work)
        lay.addWidget(self.find)
        lay.addWidget(split, 1)
        lay.addWidget(pbar)
        self.setCentralWidget(w)
        self.setMinimumWidth(480)
        QApplication.instance().installEventFilter(_KeyFilter(self))       # the player's keys
        self.memory = WindowMemory(self, settings, "summary_geometry", (980, 820))
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(1000)
        self._save.timeout.connect(self._save_place)
        self._resized = QTimer(self)
        self._resized.setSingleShot(True)
        self._resized.setInterval(60)
        self._resized.timeout.connect(self._margins)

    # ------------------------------------------------------------ content
    def open_book(self, book: Book):
        if self.book is not None and self._save.isActive():
            self._save_place()
        self._stop()
        self.book, self.full, self.short = book, sm.load(book), sm.load_brief(book)
        self.terms = sm.load_terms(book)
        s = self.data = self.full or self.short
        self.rate = book.store.speed() or self.settings.speed
        self.fiction = s.get("kind") == "fiction"
        self.whole = False
        self.setWindowTitle(f"{book.display_title} · {'Recap' if self.fiction else 'Summary'} · AbridgeIt")
        self.title.setText(book.display_title)
        self.brief = bool(book.store._state().get("summary_brief"))
        if not self.fiction:
            self.brief = bool(self.short) and (self.brief or not self.full)
        if self.fiction:
            if recap.through(book, s) is None:
                self._ask_place()
            self.through = recap.through(book, s) or 0
        self._build()
        self._render()
        self._margins()
        place = float(book.store._state().get("summary_place") or 0.0)
        if s:
            book.store.mark_played()                         # the library's "Recently played" counts summaries
        QTimer.singleShot(80, lambda: self._restore(place))
        self._bar()
        self.show()
        self.raise_()
        self.activateWindow()

    def _build(self):
        """What's shown: the sections, their items and excerpts."""
        s = self.data
        if not self.fiction:
            self.doc = sd.brief(self.short, bool(self.full), self.terms) if self.brief \
                else sd.ideas(self.full, self.terms)
            self.meta.setToolTip("\n".join((self.short if self.brief else self.full).get("warnings") or []))
        elif self.whole:
            self.doc = sd.whole_brief(s) if self.brief else sd.whole(s)
        else:
            self.doc = (sd.story_brief if self.brief else sd.story)(s, self.through)
            self.meta.setToolTip("")
        self.items = sa.flatten(self.doc)
        # each section's first item
        self.starts = [n for n, it in enumerate(self.items) if n == 0 or self.items[n - 1].section != it.section]
        self.excerpts = [it.x for it in self.items if it.x]
        self.sources = [sm.excerpt_segments(self.book, x) for x in self.excerpts]
        self.playable = [bool(x[1]) for x in self.sources]
        self.toc.clear()
        for sec in self.doc:
            self.toc.addItem(sec.title)
            self.toc.item(self.toc.count() - 1).setData(Qt.UserRole, sec.anchor)
        self._load_track()

    def _set_brief(self, on: bool, anchor: str = "top"):
        if on == self.brief:
            return
        if not self.fiction and not (self.short if on else self.full):
            self._buttons()                                 # the buttons stay as they were
            if self.narrating_book is not None:
                return
            if not on:
                self.redo_requested.emit(self.book)
            elif QMessageBox.question(self, "Brief", "Write a brief version of this summary? It takes about a minute and "
                                      f"roughly $0.30 {_price_note(False)}.") == QMessageBox.Yes:
                self._remember_brief(True)
                self.brief_requested.emit(self.book, sm.Options(**self.full["options"]))
            return
        self.brief = on
        self._remember_brief(on)
        self._show_again(anchor)

    def _remember_brief(self, on: bool):
        state = self.book.store._state()
        state["summary_brief"] = on
        self.book.store._save_state(state)

    def _ask_place(self) -> bool:
        dlg = PlaceDialog(self.book, self.data, self if self.isVisible() else None)
        if dlg.exec() != QDialog.Accepted:
            return False
        recap.set_through(self.book, dlg.slider.value(), dlg.read_all.isChecked())
        return True

    def _set_place(self):
        if self._ask_place():
            self.through = recap.through(self.book, self.data) or 0
            self.whole = self.whole and recap.finished(self.book, self.data)
            self._show_again()

    def _continue(self):
        nxt = sm.next_chapter(self.book, self.full or self.short)
        if nxt is not None:
            self._stop()
            self.continue_in_book.emit(self.book, nxt.path.stem)

    def _set_whole(self):
        self.whole = self.whole_btn.isChecked()
        self._show_again()

    def _show_again(self, anchor: str = "top"):
        self._save.stop()
        self._stop()
        self._build()
        self._render()
        self._go(anchor)
        self._bar()

    def _load_track(self):
        """Use the whole narrated summary if there is one, at the place it was left."""
        book, s = self.book, self.data
        self.at, self._timed = [], {}
        self.track = sa.track(book, self.items, self.sources, self.settings.summary_quotes_from_book)
        self.pbar.setVisible(bool(self.track) or any(self.playable))
        if self.fiction:
            words = sum(len(it.text.split()) for it in self.items)
            meta = ["Whole-book recap" if self.whole else
                    f"Story so far · {self.through} of {len(s['parts'])} parts read", f"{words:,} words",
                    f"about {max(1, round(words / WPM))} minutes to read"]
        elif self.brief:
            meta = [f"Brief · {len(s['concepts'])} concepts · {self.short['words']:,} words",
                    f"about {max(1, round(self.short['words'] / WPM))} minutes to read"]
        else:
            meta = [f"Summary · {len(s['concepts'])} concepts · {s['words']:,} words",
                    f"about {max(1, round(s['words'] / WPM))} minutes to read",
                    f"{s['excerpt_words'] / max(1, s['words']):.0%} in the author's words"]
        if self.track:
            files, segments, owner = self.track
            saved = book.store._state().get("summary_audio") or {}
            ids = [sa.text_id(it) for it in self.items]
            start = 0.0
            if saved.get("id") in ids:
                n = ids.index(saved["id"])
                first = next((k for k, o in enumerate(owner) if o == n), 0)
                start = sum(x.length for x in segments[:first]) + float(saved.get("t", 0.0))
            e = self._engine()
            e.set_skip_rule(skipsilence.rule(self.settings, book.store))     # all of it is Kokoro narration
            e.load(files, segments, start)
            e.set_rate(self.rate)
            meta.insert(2, f"{fmt_time(e.total)} to listen to")
        if not self.fiction and (part := sm.coverage(book, self.full or self.short)):
            meta.insert(0, part)
        self.meta.setText(" · ".join(meta))
        self._buttons()

    def _buttons(self):
        busy = self._mine()
        (self.brief_btn if self.brief else self.full_btn).setChecked(True)
        self.full_btn.setToolTip("Make the full summary" if not (self.full or self.fiction) else "")
        self.brief_btn.setToolTip("Write a brief version" if not (self.short or self.fiction) else "")
        why = bridge_audio.unavailable()
        who = voices.describe(voices.profile(self.book, Settings.load(), "narrator"))
        some = sa.started(self.book)
        self.place_btn.setVisible(self.fiction)
        self.whole_btn.setVisible(self.fiction)
        nxt = None if self.fiction else sm.next_chapter(self.book, self.full or self.short)
        self.continue_btn.setVisible(nxt is not None)
        if nxt is not None:
            self.continue_btn.setText(f"Continue with “{nxt.title}” ▶")
            self.continue_btn.setToolTip("This summary covers the book up to here: carry on reading or listening "
                                         "from the next chapter")
        if self.fiction:
            at = self.data["parts"][self.through - 1]["place"]["end"] if self.through else 0
            self.place_btn.setText(f"Read: {at:.0%} ▾")
            done = recap.finished(self.book, self.data)
            self.whole_btn.setEnabled(done)
            self.whole_btn.setChecked(self.whole)
            self.whole_btn.setText("Whole book" if done else "🔒 Whole book")
            self.whole_btn.setToolTip("The recap of the whole book, with the ending" if done else
                                      "Locked until you've finished: set your place to the end of the book")
        # narrated before quotes were spoken too: with them read by the summary's voice, those are still to do
        quotes = bool(self.track) and not self.settings.summary_quotes_from_book             and sa.unspoken(self.book, self.items) > 0
        self.narrate_btn.setVisible((not self.track or quotes) and not busy
                                    and not (self.fiction and not self.whole and not self.through))
        self.narrate_btn.setText("Narrate the quotes…" if quotes else
                                 "Finish narration…" if some and not sa.clips(self.book) else "Narrate…")
        self.narrate_btn.setEnabled(not why)
        self.narrate_btn.setToolTip(why or (f"Read the quotes aloud with {who} too: until then they play from the "
                                            "audiobook" if quotes else
                                            f"Read the summary aloud with {who}, so the whole of it can be "
                                            "listened to"))
        self.renarrate.setVisible(bool(self.track))
        self.renarrate.setEnabled(not why and not busy)
        self.unnarrate.setVisible(some)
        self.unnarrate.setEnabled(not busy)
        self.stop_btn.setVisible(busy)
        self.work.setVisible(busy)

    def _restore(self, place: float):
        sb = self.page.verticalScrollBar()
        sb.setValue(round(place * sb.maximum()))
        self._save.stop()

    def apply_style(self):
        if self.data:
            cur = self.page.cursorForPosition(self.page.viewport().rect().topLeft())
            at = cur.position()                          # the line at the top stays there
            self._render()
            self._margins()
            cur = QTextCursor(self.page.document())
            cur.setPosition(min(at, max(0, self.page.document().characterCount() - 1)))
            sb = self.page.verticalScrollBar()
            sb.setValue(sb.value() + self.page.cursorRect(cur).top())
            self._save.start()
            self._bar()

    def _render(self):
        """The page. Re-made when the theme or the playing excerpt changes, keeping the place."""
        t, st, s = th.get(self.settings.theme), self.settings, self.data
        size, lh = st.reader_font_size, st.reader_line_height
        p = f"margin-top:0; margin-bottom:{size * .8:.0f}px; line-height:{lh}%;"
        small = f"color:{t.page_muted}; font-size:{size * .72:.1f}pt;"
        out = [f"<html><body style='font-family:{th.css_family(st.reader_font)}; font-size:{size}pt; color:{t.reader_text};'>"
               f"<style>a {{ color:{t.page_accent}; text-decoration:none; }}</style>"]

        n_item = 0

        def mark() -> str:
            """The next item's anchor (the same order as summary_audio.items)."""
            nonlocal n_item
            n_item += 1
            return f"<a name='i{n_item - 1}'></a>"

        def heading(text, anchor, level=2, silent=False):
            f = 1.45 if level == 2 else 1.12
            out.append(f"<p style='margin-top:{size * (2.2 if level == 2 else 1.4):.0f}px; margin-bottom:{size * .7:.0f}px;"
                       f" font-size:{size * f:.1f}pt; font-weight:bold;'><a name='{anchor}'></a>{'' if silent else mark()}{_rich(text)}</p>")

        k = 0
        self._shown = self._showing()
        for sec in self.doc:
            bullets = False
            for b in sec.blocks:
                if (b.kind == "li") != bullets:
                    out.append("</ul>" if bullets else "<ul style='margin-left:0;'>")
                    bullets = not bullets
                if b.kind in ("h", "h3"):
                    heading(b.text, sec.anchor if b.kind == "h" else "", 2 if b.kind == "h" else 3, b.silent)
                elif b.kind == "li":
                    out.append(f"<li style='{p} margin-bottom:{size * .4:.0f}px;'>{mark()}{_rich(b.text)}</li>")
                elif b.kind == "small":
                    out.append(f"<p style='margin-top:0; {small}'>{escape(b.text)}</p>")
                elif b.kind == "x":
                    self._excerpt(out, k, b.x, p, small, size, t, mark())
                    k += 1
                elif b.href:
                    out.append(f"<p style='{p}'>{mark()}<a href='{b.href}'><b>{_rich(b.lead)}</b></a><br/>{_rich(b.text)}</p>")
                else:
                    lead = f"<b>{_rich(b.lead)}.</b> " if b.lead else ""
                    links = " &nbsp;·&nbsp; ".join(f"<a href='{to}'>{escape(label)}</a>" for label, to in b.links)
                    links = f"<br/><span style='{small}'>{links}</span>" if links else ""
                    out.append(f"<p style='{p}'>{'' if b.silent else mark()}{lead}{_rich(b.text)}{links}</p>")
            if bullets:
                out.append("</ul>")
        out.append("</body></html>")
        self.page.note_color = th.mark_color(t, self.settings.follow_color)
        self.page.setHtml("".join(out))
        self._find_items()
        self._mark_item(glide=False)
        self._mark_notes()

    def _excerpt(self, out: list, k: int, x: dict, p: str, small: str, size: int, t, here: str):
        on = self._shown == (k, True)
        play = f"<a href='play:{k}'>{'❚❚&nbsp; Pause' if on else '▸&nbsp; Listen'}</a> &nbsp;·&nbsp; " \
            if self.playable[k] or self.track else ""
        text = "".join(f"<p style='{p}'>{'' if i else here}{_rich(q)}</p>"
                       for i, q in enumerate(x["text"].split("\n\n")))
        # a table, for the indent; the line down its left is painted (SummaryPage._quote_lines)
        out.append(
            f"<table width='100%' cellspacing='0' cellpadding='0' style='margin-top:{size * .3:.0f}px;"
            f" margin-bottom:{size * 1.1:.0f}px;'><tr><td width='4'></td>"
            f"<td style='padding-left:{size * 1.2:.0f}px; padding-top:2px;'><a name='x{k}'></a>{text}"
            f"<p style='margin:0; {small}'>{play}{escape(x['title'])} &nbsp;·&nbsp; "
            f"<a href='open:{k}'>Open in book</a></p></td></tr></table>"
            f"<p style='margin:0; font-size:{size * .55:.0f}pt;'>&nbsp;</p>")

    def _rerender(self):
        sb = self.page.verticalScrollBar()
        at = sb.value()
        self._render()
        sb.setValue(at)

    def _margins(self):
        """Keep the text to the reading width, in the middle."""
        w = self.page.width()
        side = max(24, (w - self.settings.reader_width) // 2)
        self.page.setViewportMargins(side, 18, max(8, side - 10), 0)
        QTimer.singleShot(0, lambda: self._mark_item(glide=False))   # re-wrapped: the bar jumps to its place

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._resized.start()

    # ------------------------------------------------------------ moving about
    def _go(self, anchor: str):
        self.page.scrollToAnchor(anchor)

    def _link(self, url: QUrl):
        text = url.toString()
        if text.startswith("full:"):
            self._set_brief(False, text[5:] or "top")
        elif text.startswith("#"):
            self._go(text[1:])
        elif text.startswith("play:"):
            self._play(int(text[5:]))
        elif text.startswith("term:"):
            if self.engine is not None:
                self.engine.pause()
            self.open_in_book.emit(self.book, *self.terms[int(text[5:])]["at"])
        elif text.startswith("open:"):
            x = self.excerpts[int(text[5:])]
            if self.engine is not None:
                self.engine.pause()
            self.open_in_book.emit(self.book, x["chapter"], x["first"])

    def _scrolled(self, *_):
        if self.data:
            self._save.start()

    def _save_place(self):
        sb = self.page.verticalScrollBar()
        state = self.book.store._state()
        state["summary_place"] = round(sb.value() / max(1, sb.maximum()), 4)
        state["last_played"] = round(time.time())        # reading the summary is reading the book
        self.book.store._save_state(state)

    def _person(self, query: str) -> int | None:
        """Where a novel's recap describes the person of that name, to find them there first."""
        q = fold(query).strip()
        if not (self.fiction and len(q) > 1 and self.at):
            return None
        n, best = 0, None
        for sec in self.doc:
            for b in sec.blocks:
                if b.kind == "small" or b.silent:
                    continue
                if sec.anchor == "people" and b.lead and self.at[n] >= 0:
                    name = " " + fold(b.lead)
                    if name.strip() == q or name.strip().split(" (also")[0] == q:
                        return self.at[n]
                    if best is None and (" " + q) in name:
                        best = self.at[n]
                n += 1
        return best

    # ------------------------------------------------------------ the spoken paragraph
    def _find_items(self):
        """Where each item's text starts, from the anchors."""
        at = {}
        block = self.page.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                f = it.fragment()
                for name in f.charFormat().anchorNames():
                    if re.fullmatch(r"i\d+", name):
                        at.setdefault(int(name[1:]), f.position())
                it += 1
            block = block.next()
        self.at = [at.get(n, -1) for n in range(len(self.items))]

    def _from_book(self, n: int) -> bool:
        """Item n is an excerpt that plays from the audiobook (not spoken by the summary's voice)."""
        it = self.items[n]
        if it.excerpt < 0 or not self.sources[it.excerpt][1]:
            return False
        if not self.track:
            return True                                     # Listen: only the audiobook has it
        return self.track[0][self.track[1][self.track[2].index(n)].file] in set(self.sources[it.excerpt][0])

    def _more_options(self, m):
        """Aa: where a narrated summary's quotes come from."""
        if not (self.track and any(self.playable)):
            return
        m.addSeparator()
        a = m.addAction("Quotes from the audiobook", lambda: self._set_quotes(not self.settings.summary_quotes_from_book))
        a.setCheckable(True)
        a.setChecked(self.settings.summary_quotes_from_book)
        a.setToolTip("On: quotes from chapters matched to the audiobook play in its narrator's voice. "
                     "Off: the summary's voice reads them too")
        m.setToolTipsVisible(True)

    def _set_quotes(self, on: bool):
        """Switch the quotes between the audiobook and the summary's voice, carrying on where it was."""
        self.settings.summary_quotes_from_book = on
        self.settings.save()
        if not self.track:
            return
        e = self.engine
        playing = e is not None and (e.active or e.want_play)
        n = self.item
        self._save_audio()
        if 0 <= n < len(self.items) and self.items[n].excerpt >= 0:      # its times differ: start the quote over
            state = self.book.store._state()
            state["summary_audio"] = {"id": sa.text_id(self.items[n]), "t": 0.0}
            self.book.store._save_state(state)
        if e is not None:
            e.pause()
        self._load_track()
        self._rerender()
        if playing and self.track:
            self.engine.play()
        self._mark_item()
        self._bar()

    def _sentences(self, n: int) -> list[tuple[str, int, float]]:
        """An item's sentences as (text, file of the track or -1 for any, when it starts there)."""
        if n in self._timed:
            return self._timed[n]
        it, out = self.items[n], []
        try:
            if it.excerpt >= 0 and self._from_book(n):
                ch = next(c for c in self.book.chapters() if c.path.stem == it.x["chapter"])
                al = self.book.store.alignment(ch)
                mine = self.sources[it.excerpt][0]
                files = self.track[0] if self.track else mine
                for s in al.sentences:
                    if it.x["first"] <= s.id <= it.x["last"]:
                        out.append((s.text, -1 if s.start is None else files.index(mine[s.file]),
                                    out[-1][2] if s.start is None and out else s.start or 0.0))
            elif self.track:
                texts = sa.split_sentences(it.text)
                clip = self.track[0][self.track[1][self.track[2].index(n)].file]
                out = [(t, -1, at) for t, at in zip(texts, sa.clip_sentences(clip, texts))]
        except Exception:                                   # the whole paragraph is marked instead
            out = []
        self._timed[n] = out
        return out

    def _spans(self, n: int) -> list[tuple[int, int]]:
        """Where an item's sentences are in the page (the whole item, when they can't be told apart)."""
        it, doc = self.items[n], self.page.document()
        block = doc.findBlock(self.at[n])
        base, text = block.position(), ""
        for _ in range(len(it.text.split("\n\n")) if it.excerpt >= 0 else 1):
            if block.isValid():
                text += block.text() + "\n"
                block = block.next()
        whole = [(base, base + len(text.rstrip()))]
        sents = self._sentences(n)
        words = list(re.finditer(r"\w+", text))
        counts = [len(re.findall(r"\w+", plain(t))) for t, _, _ in sents]
        said = [w.lower() for t, _, _ in sents for w in re.findall(r"\w+", plain(t))]
        if len(sents) < 2 or [m.group().lower() for m in words] != said or 0 in counts:
            return whole
        out, k = [], 0
        for c in counts:
            a = words[k].start()
            k += c
            b = words[k].start() if k < len(words) else len(text.rstrip())
            out.append((base + a, base + a + len(text[a:b].rstrip(" \n“‘\"'([*—–-"))))
        return out

    def _speaking(self, file: int, t: float) -> int:
        """Which sentence of the item being played is being said."""
        k = 0
        for i, (_, f, start) in enumerate(self._sentences(self.item)):
            if f in (-1, file) and start <= t + 0.05:
                k = i
        return k

    def _mark_item(self, glide: bool = True):
        """Mark the sentence being spoken, in the reader's chosen way."""
        span = None
        if (self.track or self.playing >= 0) and 0 <= self.item < len(self.at) and self.at[self.item] >= 0:
            spans = self._spans(self.item)
            span = spans[min(self.sentence, len(spans) - 1)]
        s, t = self.settings, th.get(self.settings.theme)
        picks = []
        if span and s.follow_style == "highlight":
            sel = QTextEdit.ExtraSelection()
            sel.cursor = QTextCursor(self.page.document())
            sel.cursor.setPosition(span[0])
            sel.cursor.setPosition(span[1], QTextCursor.KeepAnchor)
            sel.format.setBackground(QColor(th.highlight_color(t, s.follow_color)))
            picks.append(sel)
        self.page.setExtraSelections(picks)
        color = th.mark_color(t, s.follow_color)
        quote = self.items[self.item].excerpt if span and self.items[self.item].excerpt >= 0 else None
        self.page.mark(span, color if s.follow_style == "underline" else "", s.reader_font_size,
                       s.reader_line_height, color, quote, s.follow_style == "margin", glide)

    def _follow(self, force: bool = False):
        """Bring the sentence being spoken into view, if the page is to scroll with the audio and hasn't just
        been scrolled by hand."""
        if not self.page.span or not (force or (self.settings.auto_scroll and not self.page.finding)):
            return
        if not force and (time.time() - self.page.last_manual_scroll < MANUAL_SCROLL_HOLD
                          or self.page.textCursor().hasSelection()):      # words picked out stay put
            return
        cur = QTextCursor(self.page.document())
        cur.setPosition(self.page.span[0])
        top = self.page.cursorRect(cur).top()
        cur.setPosition(self.page.span[1])
        bottom, h = self.page.cursorRect(cur).bottom(), self.page.viewport().height()
        if top < h * .05 or bottom > h * .8:
            sb = self.page.verticalScrollBar()
            sb.setValue(int(sb.value() + top - h * .25))

    def _scrolling_changed(self):
        if self.settings.auto_scroll:
            self._follow(True)

    def eventFilter(self, obj, e):
        if obj is self.page.viewport() and e.type() == QEvent.MouseButtonRelease and self.data \
                and e.button() == Qt.LeftButton and e.modifiers() & Qt.AltModifier:
            pos = self.page.cursorForPosition(e.position().toPoint()).position()
            known = [(p, n) for n, p in enumerate(self.at) if p >= 0]
            i = bisect.bisect_right(known, (pos, len(self.at))) - 1
            if i >= 0 and not self.track:
                # Not narrated in full (or narrated before the summary was rewritten): only its excerpts play,
                # from the audiobook
                k = self.items[known[i][1]].excerpt
                if k >= 0 and self.playable[k]:
                    if k != self.playing:
                        self._play(k)
                    else:
                        self._engine().play()
                elif self.narrate_btn.isVisible():
                    self.what.setText("Only the quotes play until the summary is narrated: "
                                      f"{self.narrate_btn.text().rstrip('…')} first")
                return True
            if i >= 0:
                n = known[i][1]
                self._play_item(n)
                spans, sents = self._spans(n), self._sentences(n)
                k = max((j for j, sp in enumerate(spans) if sp[0] <= pos), default=0)
                if k and len(spans) == len(sents):
                    self._play_sentence(n, k)
            return True
        return super().eventFilter(obj, e)

    def _lookup_word(self, word: str, at):
        """Double-clicked word: its definitions and pronunciation, as in the player (playback pauses meanwhile)."""
        if self.book is None:
            return
        from .word_popup import WordPopup
        if self.word_popup is None:
            self.word_popup = WordPopup(self)
            self.word_popup.closed.connect(self._popup_closed)
        self._resume_after_popup = self.settings.dict_pause and self.engine is not None and self.engine.active
        if self._resume_after_popup:
            self.engine.pause()
        self.word_popup.show_word(self.book, self.settings, word, at, self.page.lookup_context)

    def _popup_closed(self):
        self.page.clear_selection()
        if self._resume_after_popup:
            self._resume_after_popup = False
            self.engine.play()

    # ------------------------------------------------------------ playing
    def _engine(self):
        if self.engine is None:
            self.engine = create_engine(self)
            self.engine.tick.connect(self._tick)
            self.engine.playing_changed.connect(self._changed)
            self.engine.ended.connect(self._ended)
            self.engine.error.connect(self.what.setText)
        return self.engine

    def _play(self, k: int):
        e = self._engine()
        if self.track:
            if self.playing == k and e.active:
                e.pause()
            elif self.playing == k:
                e.play()
            else:
                self._play_item(next(n for n, it in enumerate(self.items) if it.excerpt == k))
            return
        if k == self.playing and e.segments:
            e.toggle()
        else:
            files, segments = self.sources[k]
            if not segments:
                return
            self.playing = k
            self.item, self.sentence = next(n for n, it in enumerate(self.items) if it.excerpt == k), 0
            self._mark_item()
            e.load(files, segments)
            e.set_rate(self.rate)
            e.play()
        self._changed()

    def _play_sentence(self, n: int, k: int):
        _, file, start = self._sentences(n)[k]
        e = self.engine
        for i, (seg, owner) in enumerate(zip(self.track[1], self.track[2])):
            if owner == n and file in (-1, seg.file) and seg.start - 0.5 <= start < seg.end:
                e.seek(e.offsets[i] + max(0.0, start - seg.start))
                return

    def _play_item(self, n: int, play: bool = True):
        e = self._engine()
        e.seek(e.offsets[self.track[2].index(n)])
        if play:
            e.play()
        self._set_item(n, True)

    def _set_item(self, n: int, force: bool = False):
        if n != self.item or force:
            self.item, self.sentence = n, 0
            self.playing = self.items[n].excerpt
            self._changed()
            self._mark_item()
            self._follow(force)

    def _step(self, d: int):
        """The previous or next section; without narration, the previous or next excerpt."""
        if self.track:
            e = self.engine
            here = bisect.bisect_right(self.starts, max(0, self.item)) - 1      # not every section is spoken
            into = e.position() - e.offsets[self.track[2].index(self.starts[here])]
            i = here + d + (1 if d < 0 and into > 3 else 0)         # back goes to this one's start first
            if 0 <= i < len(self.starts):
                self._play_item(self.starts[i], e.active)
            return
        rest = [k for k, ok in enumerate(self.playable) if ok and (k - self.playing) * d > 0]
        if rest:
            k = rest[0] if d > 0 else rest[-1]
            self._play(k)
            self._go(f"x{k}")

    def _jump(self, seconds: float):
        if self.engine is not None and self.engine.segments:
            if self.settings.jump_scale:
                seconds *= self.engine.rate      # the same listening time at any speed
            self.engine.skip(seconds)
            self._follow()

    def _speed_step(self, d: int):
        self.rate = min(SPEED_MAX, max(SPEED_MIN, round(self.rate + d * self.settings.speed_step, 2)))
        if self.engine is not None:
            self.engine.set_rate(self.rate)
        self.settings.speed = self.rate            # as in the player: the book's speed, and new books' start
        self.settings.save()
        self.book.store.set_speed(self.rate)
        self._bar()

    def handle_key(self, key) -> bool:
        if not self.pbar.isVisible():
            return False
        if key == Qt.Key_Space:
            self._toggle()
        elif key in (Qt.Key_Left, Qt.Key_Right):
            self._jump(-self.settings.jump_back if key == Qt.Key_Left else self.settings.jump_forward)
        elif key in (Qt.Key_Up, Qt.Key_Down):
            self._speed_step(1 if key == Qt.Key_Up else -1)
        elif key == Qt.Key_F2 and self.engine is not None:
            self.what.setText(skipsilence.toggle(self.settings, self.book.store, self.engine, "kokoro"))
        else:
            return False
        return True

    def _toggle(self):
        if self.track:
            self.engine.toggle()
            if self.engine.want_play:
                self._follow()
            return
        if self.playing >= 0:
            self._play(self.playing)
        else:
            first = next((k for k, ok in enumerate(self.playable) if ok), None) if self.data else None
            if first is not None:
                self._play(first)
                self._go(f"x{first}")

    def _showing(self) -> tuple[int, bool]:
        """Which excerpt's link says Pause."""
        on = self.playing >= 0 and self.engine is not None and (self.engine.active or self.engine.want_play)
        return (self.playing, True) if on else (-1, False)

    def _changed(self, *_):
        self._bar()
        if self.engine is not None and not self.engine.want_play:
            self._save_audio()
        QTimer.singleShot(0, self._refresh_links)

    def _refresh_links(self):
        if self.data and self._showing() != self._shown:
            self._rerender()

    def _ended(self):
        if self.track:                       # the next listen starts from the beginning
            self.engine.seek(0)
        self._changed()

    def _save_audio(self):
        """Where the narrated summary was left."""
        e = self.engine
        if not (self.track and e.segments and 0 <= self.item < len(self.items)):
            return
        self._saved_at = time.monotonic()
        t = e.position() - e.offsets[self.track[2].index(self.item)]
        saved = {"id": sa.text_id(self.items[self.item]), "t": round(max(0.0, t), 1)}
        state = self.book.store._state()
        if state.get("summary_audio") != saved:
            state["summary_audio"] = saved
            state["last_played"] = round(time.time())
            self.book.store._save_state(state)

    def _tick(self, pos: float, total: float, file: int, t: float):
        if self.engine.segments and (self.track or self.playing >= 0):
            if self.track:
                self._set_item(self.track[2][self.engine.index])
            k = self._speaking(file, t)
            if k != self.sentence:
                self.sentence = k
                self._mark_item()
                if self.engine.active:
                    self._follow()
        if self.track and self.engine.segments:
            if self.engine.active and time.monotonic() - self._saved_at > SAVE_EVERY:
                self._save_audio()
        if not self._held and total > 0:
            self.slider.setValue(int(pos / total * 1000))
        self.clock.setText(fmt_time(pos))
        self.left.setText("-" + fmt_time(total - pos))

    def _seek(self):
        self._held = False
        if self.engine is not None and self.engine.segments:
            self.engine.seek(self.slider.value() / 1000 * self.engine.total)

    def _bar(self):
        t = th.get(self.settings.theme)
        on = self.engine is not None and self.engine.active
        self.play_btn.setIcon(icon("pause" if on else "play", t.accent_text, 20))
        self.play_btn.setIconSize(QSize(20, 20))
        self.find_btn.setIcon(icon("search", t.text, 18))
        self.find_btn.setIconSize(QSize(18, 18))
        self.notes_btn.setIcon(icon("notes", t.text, 18))
        self.notes_btn.setIconSize(QSize(18, 18))
        unit = ("section" if self.fiction else "concept") if self.track else "excerpt"
        for b, kind, tip in ((self.prev_btn, "prev", f"Previous {unit}"),
                             (self.back_btn, "back", f"Back {self.settings.jump_back}s (←)"),
                             (self.fwd_btn, "forward", f"Forward {self.settings.jump_forward}s (→)"),
                             (self.next_btn, "next", f"Next {unit}")):
            b.setIcon(icon(kind, t.text, 20))
            b.setIconSize(QSize(20, 20))
            b.setToolTip(tip)
        self.speed_label.setText(f"{self.rate:.2f}×")
        if self.playing >= 0:
            self.what.setText(f"Excerpt from {self.excerpts[self.playing]['title']}")
        elif self.track:
            where = self.toc.item(self.items[max(0, self.item)].section)
            self.what.setText(where.text() if where else "")
        else:
            self.what.setText("Excerpts play from the audiobook")

    def _stop(self):
        if self.engine is not None:
            self.engine.pause()
            self.track = None
            self.engine.release()
        self.track, self.item, self.playing = None, -1, -1
        self.slider.setValue(0)
        self.clock.setText("0:00")
        self.left.setText("0:00")

    # ------------------------------------------------------------ narration
    def _narrate(self):
        from .paid_question import confirm
        s = Settings.load()
        who = voices.describe(voices.profile(self.book, s, "narrator"))
        info = paid_voice.engine(self.book, s, "narrator")
        if info is not None:            # a voice that charges: the month so far and this job's share
            name = "the recap" if self.fiction else "the brief" if self.brief else "the summary"
            if confirm(self, info, paid_voice.summary_chars(self.book, self.items, s), f"Narrating {name} with {who}"):
                self.narrate_requested.emit(self.book, self.items)
            return
        was = sa.voice(self.book)
        speech, work = sa.estimate(sa.words(self.book, self.items))
        kept = " Parts already spoken in this voice are kept." if sa.started(self.book) else ""
        if QMessageBox.question(
                self, "Narrate summary",
                f"Read {'the recap' if self.fiction else 'the brief' if self.brief else 'the summary'}, quotes included, aloud with {who}?" + (f" (It's narrated by {was} now.)" if was else "")
                + f"\n\nAbout {speech} minutes of speech and up to {work} minutes of work on this computer. It costs "
                f"nothing.{kept} Quotes from chapters matched to the audiobook can play from it instead: "
                f"Aa → Quotes from the audiobook.\n\nTo change the voice: Book settings → "
                f"Voices → {'Summary' if self.book.audio_files else 'Narrate / Summary'}.") == QMessageBox.Yes:
            self.narrate_requested.emit(self.book, self.items)

    def _stop_narrating(self):
        self.stop_btn.setEnabled(False)
        self.stop_requested.emit()

    def _mine(self) -> bool:
        return self.data is not None and self.narrating_book is not None \
            and self.narrating_book.folder == self.book.folder

    def narrating(self, msg: str, frac: float):
        if self._mine():
            if self.work.isHidden():
                self.stop_btn.setEnabled(True)
                self._buttons()
            self.work.setValue(int(frac * 1000))
            self.meta.setText(msg)

    def narrated(self, msg: str, _ok: bool):
        mine = self._mine()
        self.narrating_book = None
        if mine:
            self._stop()
            self._load_track()
            self._bar()
            self._rerender()
            if not self.track:
                self.meta.setText(msg.partition("\n")[0])

    def _delete_speech(self):
        if QMessageBox.question(self, "Delete narration", "Move this summary's narration to the Recycle Bin? "
                                "The summary stays.") == QMessageBox.Yes:
            self._stop()
            sa.delete(self.book)
            self._load_track()
            self._bar()
            self._rerender()

    # ------------------------------------------------------------ menu
    def _show_prompts(self):
        """What Claude was asked to make this summary or recap (summary/prompts.json)."""
        from .prompts_dialog import show_prompts
        if self.book is not None:
            what = "recap" if self.book.genre == "fiction" else "summary"
            show_prompts(self, f"Prompts used: {self.book.display_title}",
                         [(f"The {what}", sm.folder(self.book) / "prompts.json")])

    def _export(self):
        name = re.sub(r'[<>:"/\\|?*]+', "", self.book.display_title) + (" - Recap.md" if self.fiction else " - Summary.md")
        path, _ = QFileDialog.getSaveFileName(self, "Export summary", name, "Markdown (*.md)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self._markdown())
            except OSError as exc:
                QMessageBox.warning(self, "Export", str(exc))

    def _markdown(self) -> str:
        """What's shown (summary, brief, recap or story so far), as Markdown."""
        return sd.markdown(self.book, self.doc, ("in brief" if self.brief else "a summary of its ideas") if not self.fiction
                           else "the whole book" if self.whole else "the story so far")

    def _copy_markdown(self):
        QApplication.clipboard().setText(self._markdown())
        self.what.setText(f"Copied the {self._what().lower()} as Markdown")

    # ------------------------------------------------------------ notes
    def _quote_at(self, pos: int) -> int | None:
        """The quote (its number in self.excerpts) a position of the page is in."""
        table = QTextCursor(self.page.document())
        table.setPosition(pos)
        t = table.currentTable()
        if t is None:
            return None
        block = self.page.document().findBlock(t.firstPosition())
        while block.isValid() and block.position() <= t.lastPosition():
            it = block.begin()
            while not it.atEnd():
                for name in it.fragment().charFormat().anchorNames():
                    if re.fullmatch(r"x\d+", name):
                        return int(name[1:])
                it += 1
            block = block.next()
        return None

    def _add_note(self):
        """Add the selected words to the book's notes: a quote's are the book's own words (and found in the book
        too); the rest is the summary's writing."""
        parts = self.page.selection_parts()
        if not parts or not self.book:
            return
        a, b, text, before, after, context = parts
        k = self._quote_at(a)
        if k is not None and 0 <= k < len(self.excerpts):
            x = self.excerpts[k]
            where = {"in": "book", "chapter": x["chapter"], "first": x["first"], "last": x["last"],
                     "from": "summary"}
        else:
            where = {"in": "summary", "doc": self._what()}
        bn.add(self.book, bn.new(text, before, after, context, where))
        self.page.clear_selection()
        self.what.setText(f"Added to notes · {bn.count(self.book)} in this book")
        note_marks.changed(self.book)

    def _delete_note(self, note_id: str):
        note = next((n for n in bn.load(self.book) if n["id"] == note_id), None) if self.book else None
        if note is None:
            return
        if QMessageBox.question(self, "Delete note", f"Delete the note on “{note['text'][:80]}”?",
                                QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
            return
        bn.delete(self.book, note_id)
        note_marks.changed(self.book)

    def show_note(self, note_id: str):
        """Bring a note's passage into view (and pick it out, so it's plain which)."""
        hit = next((n for n in self.page.noted if n[2] == note_id), None)
        if hit is None:
            self.what.setText("That note's words aren't on this page")
            return
        cur = QTextCursor(self.page.document())
        cur.setPosition(hit[0])
        cur.setPosition(hit[1], QTextCursor.KeepAnchor)
        self.page.setTextCursor(cur)
        sb = self.page.verticalScrollBar()
        sb.setValue(int(sb.value() + self.page.cursorRect(cur).top() - self.page.viewport().height() * .3))
        self.page._by_hand()

    def _mark_notes(self):
        """A faint line under the passages on the page that have notes taken from the summary."""
        p = self.page
        p.noted = []
        if self.book and self.data:
            for n in bn.load(self.book):
                w = n.get("where") or {}
                if w.get("in") == "summary" or w.get("from") == "summary":
                    at = note_marks.locate(p.document(), n)
                    if at is not None:
                        p.noted.append((*at, n["id"], note_marks.tip(n)))
        p.viewport().update()

    def _what(self) -> str:
        """What's shown, as a name: Summary, Brief, Recap or Story so far."""
        if self.fiction:
            return "Recap" if self.whole else "Story so far"
        return "Brief" if self.brief else "Summary"

    def _named(self) -> str:
        """_what, with the part of the book a partial summary covers: "Summary, chapters 1–14 of 30"."""
        part = "" if self.fiction else sm.coverage(self.book, self.full or self.short)
        return f"{self._what()}, {part[0].lower() + part[1:]}" if part else self._what()

    def _export_epub(self):
        from .. import summary_epub
        what = self._what()
        name = re.sub(r'[<>:"/\\|?*]+', "", self.book.display_title) + f" - {self._named()}.epub"
        start = Path(self.settings.export_dir) if self.settings.export_dir else self.book.folder.parent
        path, _ = QFileDialog.getSaveFileName(self, "Export as EPUB", str(start / name), "EPUB (*.epub)")
        if not path:
            return
        try:
            part = summary_epub.Part(self.book, self.doc, what, summary_epub.book_cover(self.book))
            summary_epub.write([part], Path(path).with_suffix(".epub"), f"{self.book.display_title} ({self._named()})",
                               sm.author(self.book))
        except OSError as exc:
            QMessageBox.warning(self, "Export as EPUB", str(exc))

    def _export_audio(self):
        what = self._what()
        if getattr(self, "_export_thread", None) is not None:
            return
        if not self.track:
            why = bridge_audio.unavailable()
            if self._mine():
                QMessageBox.information(self, "Export as audiobook", f"The {what.lower()} is being narrated: "
                                        "export it when that's finished.")
            elif why:
                QMessageBox.information(self, "Export as audiobook", f"The {what.lower()} isn't narrated, and "
                                        f"narration isn't available: {why}")
            elif QMessageBox.question(
                    self, "Export as audiobook", f"The {what.lower()} isn't narrated yet, or not all of it. Narrate "
                    "it now? Export it when that's finished.") == QMessageBox.Yes:
                self._narrate()
            return
        name = re.sub(r'[<>:"/\\|?*]+', "", self.book.display_title) + f" - {self._named()}.m4b"
        start = self.settings.audiobook_base(self.book.folder.parent)
        path, _ = QFileDialog.getSaveFileName(self, "Export as audiobook", str(start / name), "Audiobook (*.m4b)")
        if not path:
            return
        dest = Path(path).with_suffix(".m4b")
        files, segments, owner = self.track
        args = (files, segments, owner, [it.section for it in self.items], [s.title for s in self.doc])
        self._export_dlg = dlg = QProgressDialog("Starting…", "Stop", 0, 1000, self)
        dlg.setWindowTitle("Export as audiobook")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumWidth(420)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        worker = self._export_worker = AudiobookWorker(self.book, args, dest,
                                                       f"{self.book.display_title} ({self._named()})")
        thread = self._export_thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(lambda m, f: (dlg.setLabelText(m), dlg.setValue(int(f * 1000))))
        worker.finished.connect(self._exported)
        dlg.canceled.connect(worker.stop)
        dlg.show()
        thread.start()

    def _exported(self, msg: str, ok: bool):
        self._export_thread.quit()
        self._export_thread.wait()
        self._export_thread = self._export_worker = None
        self._export_dlg.close()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Export as audiobook", msg)

    def _delete(self):
        if QMessageBox.question(self, "Delete summary", "Move this summary (and its saved notes) to the "
                                "Recycle Bin?") == QMessageBox.Yes:
            self._stop()
            self.data = None
            sm.delete(self.book)
            self.close()
            self.deleted.emit(self.book)

    def closeEvent(self, e):
        if self._save.isActive():
            self._save.stop()
            self._save_place()
        if self.engine is not None:
            self.engine.pause()
        super().closeEvent(e)
