"""Player window: chapter text on top, audiobook controls at the bottom.

Keys: Space play/pause · ←/→ jump back/forward · ↑/↓ speed up/down.
"Abridged" plays the chapter's active version, skipping the cut parts; "Full" plays everything.
"""
from __future__ import annotations

import bisect
from html import escape
import time

from PySide6.QtCore import QByteArray, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QLabel,
                               QLineEdit, QMainWindow, QMenu, QMessageBox, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..library import Book, Chapter
from ..settings import Settings
from .. import bridge_audio, figures, skipsilence
from ..textprep import plain
from ..store import Alignment, BookStore, Segment, Version
from .. import booknotes as bn
from . import note_marks
from . import theme as th
from PySide6.QtCore import QSize

from .common import WindowMemory, button, icon
from .find_bar import FindBar, fold, places
from .playback import create_engine
from .reader import Block, ReaderView
from .reading_options import ReadingOptions

BRIDGE_PAUSES = [0, 1, 1.5, 2, 3, 5, 8]

def bridge_sid(index: int) -> int:
    """The reader's id for a bridge block (sentence ids are 0 and up)."""
    return -1000 - index


SAVE_EVERY = 5.0          # seconds between position saves while playing
SPEED_MIN, SPEED_MAX = 0.5, 3.0


def fmt_time(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class ChapterTitle(QLabel):
    """The chapter's title on a line of its own, cut short with "…" if the window is narrow, and a ▾:
    clicking it lists the book's chapters to go to."""
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("PlayerTitle")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # lets the window get narrow
        self.setCursor(Qt.PointingHandCursor)
        self.full = ""

    def set_title(self, text: str):
        self.full = text
        self._elide()

    def _elide(self):
        arrow = "  ▾"
        room = max(0, self.width() - self.fontMetrics().horizontalAdvance(arrow) - 4)
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, room) + arrow)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def changeEvent(self, e):                     # a new theme or font
        super().changeEvent(e)
        if e.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._elide()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        else:
            super().mousePressEvent(e)


class _KeyFilter(QObject):
    """Player hotkeys anywhere in the window while the player is showing (but not while typing)."""

    def __init__(self, view: "PlayerView"):
        super().__init__(view)
        self.view = view

    def eventFilter(self, obj, e):
        if e.type() != QEvent.KeyPress or not self.view.isVisible() or e.modifiers() & ~Qt.KeypadModifier:
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QAbstractSpinBox)) or (isinstance(focus, QComboBox) and focus.isEditable()):
            return False
        if QApplication.activeWindow() is not self.view.window():
            return False                       # the library window has the keys
        return self.view.handle_key(e.key())


class PlayerView(ReadingOptions, QWidget):
    SUMMARY_TEXT = True
    theme_changed = Signal(str)
    style_changed = Signal()
    chapter_changed = Signal(str)
    back_to_summary = Signal()
    pin_toggled = Signal(bool)
    notes_requested = Signal(object, str)     # Book, a note to show ("": the first)       # the chapter title, for the window title

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.book: Book | None = None
        self.store: BookStore | None = None
        self.chapters: list[Chapter] = []
        self.chapter: Chapter | None = None
        self.alignment: Alignment | None = None
        self.version: Version | None = None
        self.mode = "abridged"
        self.sent_keys: list[tuple[int, float]] = []   # (file, start) sorted, for the spoken-sentence lookup
        self.sent_ids: list[int] = []
        self.engine = create_engine(self)
        self.engine.tick.connect(self._on_tick)
        self.engine.playing_changed.connect(self._on_playing)
        self.engine.ended.connect(self._on_ended)
        self.engine.gap_started.connect(self._on_gap)
        self.engine.error.connect(lambda msg: self.status.setText(msg))
        self.engine.set_rate(settings.speed)
        self._slider_held = False
        self._last_save = 0.0
        self.browsing = False        # opened from the summary and not played: the saved place stays
        self.clip_bridge: dict[int, int] = {}
        self.voiced = False

        # the footnote being read aloud (see _show_note)
        self.note_panel = QLabel()
        self.note_panel.setObjectName("NotePanel")
        self.note_panel.setWordWrap(True)
        self.note_panel.setTextFormat(Qt.RichText)
        self.note_panel.setMaximumHeight(160)
        self.note_panel.hide()

        # ---- reader bar (top)
        self.title = ChapterTitle()
        self.title.clicked.connect(self._chapter_menu)
        self.mode_abr = button("Abridged")
        self.mode_full = button("Full")
        group = QButtonGroup(self)
        for b in (self.mode_abr, self.mode_full):
            b.setCheckable(True)
            group.addButton(b)
        self.mode_abr.clicked.connect(lambda: self.set_mode("abridged"))
        self.mode_full.clicked.connect(lambda: self.set_mode("full"))
        self.version_box = QComboBox()
        self.version_box.setToolTip("Which abridged version of this chapter to read and play")
        self.version_box.activated.connect(self._pick_version)

        self.pin_btn = button("", flat=True)
        self.pin_btn.setCheckable(True)
        self.pin_btn.clicked.connect(lambda on: self.pin_toggled.emit(on))
        self.view_btn = self._view_button()

        bar = QWidget()
        bar.setObjectName("ReaderBar")
        rows = QVBoxLayout(bar)                  # the title on a line of its own, the controls under it
        rows.setContentsMargins(14, 8, 14, 8)
        rows.setSpacing(6)
        top = QHBoxLayout()
        self.summary_btn = button("← Summary", tip="Back to the summary")
        self.summary_btn.clicked.connect(self.back_to_summary)
        self.summary_btn.hide()
        top.addWidget(self.summary_btn)
        top.addWidget(self.title, 1)
        rows.addLayout(top)
        rb = QHBoxLayout()
        rows.addLayout(rb)
        for w in (self.mode_abr, self.mode_full, self.version_box):
            rb.addWidget(w)
        rb.addStretch(1)
        help_btn = button("?", flat=True, tip="Help: keyboard & mouse, narrating & voices (F1)")
        help_btn.clicked.connect(self._shortcuts)
        self.find_btn = button("", flat=True, tip="Find in this chapter (Ctrl+F)")
        self.find_btn.clicked.connect(lambda: self.find.toggle())
        rb.addWidget(self.find_btn)
        self.notes_btn = button("", flat=True, tip="This book's notes (select words, right-click → Add to notes)")
        self.notes_btn.clicked.connect(lambda: self.book and self.notes_requested.emit(self.book, ""))
        rb.addWidget(self.notes_btn)
        rb.addWidget(self.pin_btn)
        rb.addWidget(help_btn)
        rb.addWidget(self.view_btn)

        # ---- reader
        self.reader = ReaderView()
        self.reader.image_source = lambda src: figures.image_data(self.book, src) if self.book else None
        self.reader.sentence_clicked.connect(self._jump_to_sentence)
        self.reader.word_lookup.connect(self._lookup_word)
        self.reader.can_note = True
        self.reader.note_add.connect(self._add_note)
        self.reader.note_open.connect(lambda nid: self.book and self.notes_requested.emit(self.book, nid))
        self.reader.note_delete.connect(self._delete_note)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, self.reader.add_note)
        note_marks.hub().changed.connect(lambda b: note_marks.same(b, self.book) and self._mark_notes())
        # Books read without audio: the place is saved shortly after the page last moved.
        self._reading = False             # the page shows a place to save
        self._read_at: tuple[int, int] | None = None     # (scroll value, sentence) as opened
        self._read_timer = QTimer(self)
        self._read_timer.setSingleShot(True)
        self._read_timer.setInterval(2000)
        self._read_timer.timeout.connect(self._save_position)
        self.reader.verticalScrollBar().valueChanged.connect(lambda _: self._reading and self._read_timer.start())
        self.word_popup = None
        self._resume_after_popup = False

        # ---- player bar (bottom)
        self.prev_ch = button("", flat=True, tip="Previous chapter")
        self.prev_ch.clicked.connect(lambda: self._step_chapter(-1))
        self.back_btn = button("", flat=True)
        self.back_btn.clicked.connect(lambda: self._jump(-self.settings.jump_back))
        self.play_btn = button("")
        self.play_btn.setProperty("round", True)
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.clicked.connect(self.engine.toggle)
        self.fwd_btn = button("", flat=True)
        self.fwd_btn.clicked.connect(lambda: self._jump(self.settings.jump_forward))
        self.next_ch = button("", flat=True, tip="Next chapter")
        self.next_ch.clicked.connect(lambda: self._step_chapter(1))

        self.elapsed = QLabel("0:00")
        self.elapsed.setObjectName("Time")
        self.remaining = QLabel("0:00")
        self.remaining.setObjectName("Time")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_slider_held", True))
        self.slider.sliderReleased.connect(self._slider_released)

        slower = button("−", tip="Slower (↓)")
        slower.clicked.connect(lambda: self._speed_step(-1))
        faster = button("+", tip="Faster (↑)")
        faster.clicked.connect(lambda: self._speed_step(1))
        self.speed_label = QLabel()
        self.speed_label.setObjectName("Time")
        self.speed_label.setMinimumWidth(48)
        self.speed_label.setAlignment(Qt.AlignCenter)
        self.speed_label.setToolTip(
            "Playback: mpv (scaletempo2 keeps voices natural when sped up)" if self.engine.name == "mpv" else
            "Playback: Qt. mpv couldn't be loaded, so sped-up speech may sound rougher.\n"
            + self.engine.fallback_reason)

        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        # Only for a book with its own skip-silences choice (Book settings → Playback): switches that
        # choice on and off. Books that follow the app's setting don't show it.
        self.skip_box = QCheckBox("Skip silences")
        self.skip_box.setFocusPolicy(Qt.NoFocus)
        self.skip_box.setStyleSheet("QCheckBox { background: transparent; }")     # the bar's colour
        self.skip_box.hide()
        self.skip_box.clicked.connect(self._skip_box_clicked)

        transport = QHBoxLayout()
        transport.setSpacing(6)
        status = QVBoxLayout()
        status.setSpacing(0)
        status.addWidget(self.skip_box)
        status.addWidget(self.status)
        transport.addLayout(status, 1)
        for w in (self.prev_ch, self.back_btn, self.play_btn, self.fwd_btn, self.next_ch):
            transport.addWidget(w)
        speed = QHBoxLayout()
        speed.setSpacing(4)
        speed.addStretch(1)
        speed.addWidget(slower)
        speed.addWidget(self.speed_label)
        speed.addWidget(faster)
        transport.addLayout(speed, 1)

        progress = QHBoxLayout()
        progress.addWidget(self.elapsed)
        progress.addWidget(self.slider, 1)
        progress.addWidget(self.remaining)

        pbar = QWidget()
        pbar.setObjectName("PlayerBar")
        pl = QVBoxLayout(pbar)
        pl.setContentsMargins(18, 10, 18, 12)
        pl.setSpacing(6)
        pl.addLayout(progress)
        pl.addLayout(transport)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(bar)
        self.find = FindBar(self.reader, self, elsewhere=self._cut_matches)
        layout.addWidget(self.find)
        layout.addWidget(self.reader, 1)
        layout.addWidget(self.note_panel)
        layout.addWidget(pbar)

        QApplication.instance().installEventFilter(_KeyFilter(self))
        self.apply_style()

    # ------------------------------------------------------------ style
    def apply_style(self):
        s = self.settings
        self.reader.set_style(th.get(s.theme), s.reader_font, s.reader_font_size, s.reader_line_height,
                              s.reader_width, s.follow_style, s.follow_color, s.auto_scroll, s.bridge_style,
                              s.summary_font)
        self.reader.note_color = th.mark_color(th.get(s.theme), s.follow_color)
        self.speed_label.setText(f"{self.engine.rate:.2f}×")
        self._paint_icons()
        self.back_btn.setToolTip(f"Back {s.jump_back}s (←)")
        self.fwd_btn.setToolTip(f"Forward {s.jump_forward}s (→)")

    def _paint_icons(self):
        t = th.get(self.settings.theme)
        on = self.pin_btn.isChecked()
        self.pin_btn.setIcon(icon("pinned" if on else "pin", t.accent if on else t.muted, 20))
        self.pin_btn.setIconSize(QSize(20, 20))
        self.find_btn.setIcon(icon("search", t.muted, 20))
        self.find_btn.setIconSize(QSize(20, 20))
        self.notes_btn.setIcon(icon("notes", t.muted, 20))
        self.notes_btn.setIconSize(QSize(20, 20))
        for b, kind in ((self.prev_ch, "prev"), (self.back_btn, "back"), (self.fwd_btn, "forward"),
                        (self.next_ch, "next")):
            b.setIcon(icon(kind, t.text, 22))
            b.setIconSize(QSize(22, 22))
        self.play_btn.setIcon(icon("pause" if self.engine.active else "play", t.accent_text, 24))
        self.play_btn.setIconSize(QSize(24, 24))

    def _shortcuts(self):
        from .shortcuts import ShortcutsDialog
        ShortcutsDialog.show_for(self.settings, self.window())

    def _cut_matches(self, query: str) -> str:
        """How often the words occur in what this version leaves out."""
        if self.mode != "abridged" or not (self.version and self.alignment):
            return ""
        kept = self.version.kept_ids()
        n = sum(len(places(fold(plain(s.text)), query)) for s in self.alignment.sentences
                if s.id not in kept and s.kind != "note")
        return f"{n} more in the full text" if n else ""

    def _more_options(self, m):
        m.addSeparator()
        pauses = m.addMenu("Pause at bridge text")
        for sec in BRIDGE_PAUSES:
            a = pauses.addAction("No pause" if not sec else f"{sec:g} seconds",
                                 lambda sec=sec: self._set_bridge_pause(sec))
            a.setCheckable(True)
            a.setChecked(abs(self.settings.bridge_pause - sec) < 0.01)
        if all(abs(self.settings.bridge_pause - sec) >= 0.01 for sec in BRIDGE_PAUSES):
            a = pauses.addAction(f"{self.settings.bridge_pause:g} seconds (Settings → Playback)")
            a.setCheckable(True)
            a.setChecked(True)
        if self.store and self.engine.can_skip_silences():
            kind = self.engine.skip_kind() or "audiobook"
            a = m.addAction("Skip silences in this book" + ("" if kind == "audiobook" else " (Kokoro narration)")
                            + "	F2", self.toggle_skip)
            a.setCheckable(True)
            a.setChecked(skipsilence.enabled(self.settings, self.store, kind))

    def _scrolling_changed(self):
        self.status.setText("Scrolling along with the audio" if self.settings.auto_scroll else
                            "Not scrolling along: the page stays where you put it")
        if self.settings.auto_scroll:
            self.reader.follow()

    def _set_bridge_pause(self, sec: float):
        self.settings.bridge_pause = sec
        self.settings.save()
        self.engine.gap = sec

    def _speed_step(self, d: int):
        rate = round(self.engine.rate + d * self.settings.speed_step, 2)
        rate = min(SPEED_MAX, max(SPEED_MIN, rate))
        self.engine.set_rate(rate)
        self.settings.speed = rate              # the starting speed for books not listened to yet
        self.settings.save()
        if self.store:
            self.store.set_speed(rate)          # this book's own speed
        self.speed_label.setText(f"{rate:.2f}×")
        self.status.setText(f"Speed {rate:.2f}× for this book")

    # ------------------------------------------------------------ keys
    def handle_key(self, key) -> bool:
        if key == Qt.Key_Space:
            self.engine.toggle()
        elif key == Qt.Key_Left:
            self._jump(-self.settings.jump_back)
        elif key == Qt.Key_Right:
            self._jump(self.settings.jump_forward)
        elif key == Qt.Key_Up:
            self._speed_step(1)
        elif key == Qt.Key_Down:
            self._speed_step(-1)
        elif key == Qt.Key_F2:
            self.toggle_skip()
        else:
            return False
        return True

    def toggle_skip(self):
        if self.store:
            self.status.setText(skipsilence.toggle(self.settings, self.store, self.engine))
            self._refresh_skip_box()

    def _refresh_skip_box(self):
        """Show the checkbox only for a book with its own choice; checked when that's on (partly, when
        the audiobook and Kokoro narration differ)."""
        kinds = skipsilence.own_kinds(self.store) if self.store else []
        show = bool(kinds) and skipsilence.available() and self.engine.can_skip_silences()
        self.skip_box.setVisible(show)
        if not show:
            return
        state = skipsilence.own_state(self.store)
        self.skip_box.setTristate(state is None)
        self.skip_box.setCheckState(Qt.PartiallyChecked if state is None else
                                    Qt.Checked if state else Qt.Unchecked)
        what = {("audiobook",): "the audiobook", ("kokoro",): "Kokoro narration"}.get(
            tuple(kinds), "the audiobook and Kokoro narration")
        self.skip_box.setToolTip(f"Skip silences in this book, for {what} (this book's own setting; "
                                 "Book settings → Playback has the rest)")

    def _skip_box_clicked(self):
        on = skipsilence.own_state(self.store) is not True       # partly on: on for both
        skipsilence.set_own(self.store, on)
        self.engine.refresh_skip()
        self._refresh_skip_box()
        kinds = skipsilence.own_kinds(self.store)
        what = " and ".join("the audiobook" if k == "audiobook" else "Kokoro narration" for k in kinds)
        self.status.setText(f"Skip silences {'on' if on else 'off'} for {what} in this book")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._refresh_skip_box()           # Book settings may have changed this book's choice

    def _jump(self, seconds: float):
        if self.settings.jump_scale:
            seconds *= self.engine.rate          # the same listening time at any speed
        self.engine.skip(seconds)
        self.reader.follow()

    # ------------------------------------------------------------ opening chapters
    def open_chapter(self, book: Book, chapter: Chapter, autoplay: bool = False, mode: str = "",
                     start_over: bool = False):
        """Open a chapter at its saved position, in `mode` or else the mode it was last played in."""
        self._save_position()
        self._reading = False
        self.browsing = False
        self.summary_btn.hide()
        self.engine.load([], [])          # so nothing of the previous chapter is saved under this one
        same_book = self.book is not None and self.book.folder == book.folder
        self.book, self.store, self.chapter = book, book.store, chapter
        if not same_book:
            rate = self.store.speed() or self.settings.speed
            self.engine.set_rate(rate)
            self.speed_label.setText(f"{rate:.2f}×")
        if start_over:
            self.store.clear_positions(chapter)
        self.chapters = book.chapters()
        self.title.set_title(chapter.title)
        self.title.setToolTip(f"{book.display_title}: {chapter.title}\nClick to go to another chapter")
        self.chapter_changed.emit(chapter.title)
        self.alignment = self.store.alignment(chapter)
        idx = self._chapter_index()
        self.prev_ch.setEnabled(idx > 0)
        self.next_ch.setEnabled(0 <= idx < len(self.chapters) - 1)
        self._fill_versions()
        if mode not in ("abridged", "full"):
            mode = self.store.chapter_mode(chapter) or self.mode
        if mode == "abridged" and self.store.active(chapter) is None:
            mode = "full"
        self.set_mode(mode, autoplay=autoplay)

    def open_at(self, book: Book, chapter: Chapter, sid: int):
        """Show a sentence of the full chapter, from the summary. The book's saved place doesn't move
        unless it's played from here."""
        self.open_chapter(book, chapter, mode="full")
        self.browsing = True
        self.summary_btn.show()
        s = self.sent_by_id.get(sid)
        if self.alignment is not None and s is not None and s.start is not None:
            self.engine.seek_file_time(s.file, s.start)
        self.reader.last_manual_scroll = 0.0

        def show():
            self.reader.highlight(sid)
            if not self.reader.auto_scroll or self.alignment is None:
                span = self.reader.spans.get(sid)
                if span:
                    self.reader._scroll_into_view(span)
            else:
                self.reader.follow()
        QTimer.singleShot(120, show)

    def _chapter_index(self) -> int:
        stems = [c.path.stem for c in self.chapters]
        return stems.index(self.chapter.path.stem) if self.chapter and self.chapter.path.stem in stems else -1

    def _fill_versions(self):
        self.version_box.clear()
        keeps = self.store.versions(self.chapter)          # readable even before audio is matched
        for k in keeps:
            v = self.store.version(self.chapter, k)
            mins = f" · {fmt_time(v.seconds)}" if v else ""
            self.version_box.addItem(f"{k}% kept{mins}", k)
        active = self.store.active(self.chapter)
        if active is not None:
            self.version_box.setCurrentIndex(self.version_box.findData(active))
        self.version_box.setVisible(bool(keeps))
        self.mode_abr.setEnabled(bool(keeps))

    def _pick_version(self, _i):
        keep = self.version_box.currentData()
        if keep is not None:
            self.store.set_active(self.chapter, keep)
            self.set_mode("abridged")

    def set_mode(self, mode: str, autoplay: bool = False):
        self.note_panel.hide()
        self._save_position()
        self._reading = False
        was_playing = self.engine.active or autoplay
        self.engine.pause()
        self.mode = mode
        self.mode_abr.setChecked(mode == "abridged")
        self.mode_full.setChecked(mode == "full")
        al = self.alignment
        if al is None:
            return self._text_only(mode)
        self.version = None
        if mode == "abridged":
            keep = self.store.active(self.chapter)
            self.version = self.store.version(self.chapter, keep) if keep is not None else None
            if self.version is None:
                return self.set_mode("full", autoplay)
        segments = list(self.version.segments if self.version else al.span)
        files = self.store.audio_paths(al)
        self.clip_bridge = {}                 # file index of a spoken bridge -> bridge index
        self.voiced, pause_after, missing_voice = False, set(), False
        if self.version and self.version.bridges:
            where = self._bridge_segments(al, segments)
            clips = None
            if self.settings.bridge_mode == "voice":
                clips = bridge_audio.clips(self.book, self.chapter, self.version.keep_percent)
                missing_voice = clips is None
            if clips:
                segments, files = self._with_clips(segments, files, clips, where)
                self.voiced = True
            else:
                pause_after = {i for i in where.values() if 0 <= i < len(segments) - 1}
        self.reader.set_blocks(self._blocks())
        self._mark_notes()
        self._index_sentences()
        start = self.store.position(self.chapter, self._mode_key())
        read = self.store.reading_place(self.chapter) if start is None and not autoplay else None
        start = start or 0.0
        self.engine.set_skip_rule(skipsilence.rule(self.settings, self.store, self.book.audio_files))
        self._refresh_skip_box()
        self.engine.load(files, segments, start, pause_after=pause_after, gap=self.settings.bridge_pause)
        s = self.sent_by_id.get(read) if read is not None else None
        if s is not None and s.start is not None:         # it was read before it had audio: from there
            self.engine.seek_file_time(s.file, s.start)
        # Once the page is laid out (and the window shown), bring the saved spot into view, or the top.
        QTimer.singleShot(50, self.reader.follow)
        self._set_transport(True)
        if self.version:
            v = self.version
            bridges = (f"{len(v.bridges)} spoken bridges" if self.voiced else
                       "bridges not spoken yet" if missing_voice else f"{len(v.bridges)} bridges")
            self.status.setText(f"Abridged: {v.words_kept:,} of {v.words_total:,} words · "
                                f"{len(v.segments)} parts · {bridges}")
        else:
            self.status.setText(f"Full chapter · {len(al.sentences)} sentences")
        if was_playing:
            self.engine.play()

    def _text_only(self, mode: str):
        """A chapter without audio (not matched or not narrated yet): show the full or abridged text
        to read, with the playback controls off."""
        from ..narration import text_alignment
        self.engine.load([], [])
        self.clip_bridge, self.voiced = {}, False
        self.alignment = text_alignment(self.chapter)
        self.version = None
        if mode == "abridged":
            keep = self.store.active(self.chapter)
            self.version = self.store.version(self.chapter, keep) if keep is not None else None
            if self.version is None:
                self.mode = "full"
                self.mode_full.setChecked(True)
        self.reader.set_blocks(self._blocks())
        self._mark_notes()
        self._index_sentences()
        self._set_transport(False)
        chapter = self.chapter
        QTimer.singleShot(50, lambda: self._restore_reading(chapter, self.mode))
        if self.store.no_audio(self.chapter):
            self.status.setText("Reading only: this chapter is marked as having no audio.")
        elif self.book.audio_files:
            self.status.setText("Reading only: this chapter isn't matched to the audio yet. On the book page, "
                                "right-click it → Match text to audio only (or abridge it).")
        else:
            self.status.setText("Reading only: this book has no audio yet. On the book page, Make audiobook… "
                                "reads it aloud.")
        self.alignment = None                 # nothing to save positions against

    def _restore_reading(self, chapter: Chapter, mode: str):
        """Back to where this chapter was left, once the page is laid out; from now on its place is saved, if the
        book has no audio (in one that has, reading a chapter without it doesn't move the listening place)."""
        if chapter is not self.chapter or mode != self.mode or self.alignment is not None or self.engine.segments:
            return
        if self.browsing or self.store.has_audio(self.chapters):
            self.reader.follow()
            return
        sid = self.store.reading_place(chapter)
        if sid is not None:
            self.reader.show_sentence(sid)
        self._read_at = None if sid is None else (self.reader.verticalScrollBar().value(), sid)
        self._reading = True

    def _mode_key(self) -> str:
        """Positions are kept per timeline: spoken bridges make the abridged one longer."""
        if not self.version:
            return "full"
        return f"keep{self.version.keep_percent}" + ("+voice" if self.voiced else "")

    def _set_transport(self, on: bool):
        for w in (self.play_btn, self.back_btn, self.fwd_btn, self.slider):
            w.setEnabled(on)
        if not on:
            self.elapsed.setText("0:00")
            self.remaining.setText("0:00")
            self.slider.setValue(0)

    def _bridge_segments(self, al: Alignment, segments) -> dict[int, int]:
        """For each bridge (by index), the segment it follows: -1 = before the first one.
        Bridges whose place can't be found in the audio are left out."""
        from ..audiobook_export import bridge_places
        return bridge_places(al, self.version, segments)

    def _with_clips(self, segments, files, clips, where: dict[int, int]):
        """Segments and files with each spoken bridge played right after the part it follows."""
        files = list(files)
        by_seg: dict[int, list] = {}
        for c in clips:
            if c.index in where:
                self.clip_bridge[len(files)] = c.index
                by_seg.setdefault(where[c.index], []).append(Segment(len(files), 0.0, c.seconds))
                files.append(c.path)
        out = list(by_seg.get(-1, []))
        for j, seg in enumerate(segments):
            out.append(seg)
            out += by_seg.get(j, [])
        return out, files

    def _on_gap(self, seconds: float):
        self.status.setText(f"Bridge text · going on in {seconds:g} s (Space to stop here)")

    def _blocks(self) -> list[Block]:
        al, v = self.alignment, self.version
        ids = v.kept_ids() if v else None
        bridges = {b.after: (bridge_sid(i), b.text) for i, b in enumerate(v.bridges)} if v else {}
        blocks: list[Block] = []
        paras: list[int | None] = []                   # each block's paragraph, for placing pictures and dividers
        if -1 in bridges:
            blocks.append(("bridge", [bridges[-1]]))
            paras.append(None)
        para = None
        notes: dict[str, list] = {}
        for s in al.sentences:
            if s.kind == "note":                       # footnotes: listed after the chapter (full text only)
                notes.setdefault(s.note, []).append((s.id, s.text))
                continue
            if ids is None or s.id in ids:
                if s.para != para:
                    blocks.append(("heading" if s.kind == "heading" else "para", []))
                    paras.append(s.para)
                    para = s.para
                blocks[-1][1].append((s.id, s.text))
            if s.id in bridges and s.id >= 0:
                blocks.append(("bridge", [bridges[s.id]]))
                paras.append(None)
                para = None
        if notes and ids is None:
            blocks.append(("notes_heading", [(None, "Notes")]))
            for n, parts in enumerate(notes.values(), start=1):
                sid, text = parts[0]
                blocks.append(("note", [(sid, f"{n}.  {text}")] + parts[1:]))
        paras += [None] * (len(blocks) - len(paras))
        kept = None if ids is None else {s.para for s in al.sentences if s.id in ids and s.kind != "note"}
        return figures.insert(blocks, paras, figures.for_chapter(self.book, self.chapter), kept)

    # ------------------------------------------------------------ notes
    def _add_note(self):
        """Add the selected words to the book's notes, anchored to the sentences (or the bridge) they're in."""
        parts = self.reader.selection_parts()
        if not parts or not self.book or not self.chapter:
            return
        a, b, text, before, after, context = parts
        sids = sorted(sid for sid, (x, y) in self.reader.spans.items() if x < b and y > a)
        own = [sid for sid in sids if sid >= 0]
        stem = self.chapter.path.stem
        if own:
            where = {"in": "book", "chapter": stem, "first": own[0], "last": own[-1]}
        elif sids and self.version and 0 <= -1000 - sids[0] < len(self.version.bridges):
            where = {"in": "bridge", "chapter": stem, "keep": self.version.keep_percent,
                     "after": self.version.bridges[-1000 - sids[0]].after}
        else:
            self.status.setText("Pick words of the chapter to add them to the notes")
            return
        bn.add(self.book, bn.new(text, before, after, context, where))
        self.reader.clear_selection()
        self.status.setText(f"Added to notes · {bn.count(self.book)} in this book")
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

    def _mark_notes(self):
        """A faint line under the passages of this chapter that have notes."""
        r = self.reader
        r.noted = []
        if self.book and self.chapter and r.spans:
            stem, keep = self.chapter.path.stem, self.version.keep_percent if self.version else None
            for n in bn.load(self.book):
                w = n.get("where") or {}
                if w.get("chapter") != stem:
                    continue
                if w.get("in") == "book":
                    first = w.get("first", -1)
                    sids = [sid for sid in r.spans if 0 <= sid and first <= sid <= w.get("last", first)]
                    if not sids:
                        continue                     # not in this version
                    lo, hi = r.spans[min(sids)][0], r.spans[max(sids)][1]
                elif w.get("in") == "bridge" and self.version and w.get("keep") == keep:
                    i = next((i for i, b in enumerate(self.version.bridges) if b.after == w.get("after")), None)
                    if i is None or bridge_sid(i) not in r.spans:
                        continue
                    lo, hi = r.spans[bridge_sid(i)]
                else:
                    continue
                at = note_marks.locate(r.document(), n, lo, hi) or (lo, hi)
                r.noted.append((*at, n["id"], note_marks.tip(n)))
        r.viewport().update()

    def _index_sentences(self):
        timed = sorted([(s.file, s.start, s.id) for s in self.alignment.sentences
                        if s.start is not None and s.file is not None]
                       + [(f, 0.0, bridge_sid(b)) for f, b in self.clip_bridge.items()])
        self.sent_keys = [(f, t) for f, t, _ in timed]
        self.sent_ids = [i for _, _, i in timed]
        self.sent_by_id = {s.id: s for s in self.alignment.sentences}

    # ------------------------------------------------------------ playback events
    def _on_tick(self, pos: float, total: float, file: int, t: float):
        if self.engine.playing and time.monotonic() - self._last_save > SAVE_EVERY:
            self._save_position()
        if not self._slider_held and total > 0:
            self.slider.setValue(int(pos / total * 1000))
        rate = self.engine.rate or 1.0
        self.elapsed.setText(fmt_time(pos))
        self.remaining.setText(f"-{fmt_time((total - pos) / rate)}")
        i = bisect.bisect_right(self.sent_keys, (file, t + 0.05)) - 1
        if i >= 0 and self.sent_keys[i][0] == file:
            sid = self.sent_ids[i]
            s = self.sent_by_id.get(sid)
            if s is not None and s.kind == "note":
                self._show_note(s)                     # the text keeps its place; the note shows below
            else:
                self.note_panel.hide()
                self.reader.highlight(sid)

    def _show_note(self, s):
        """The footnote the narrator is reading, in the panel above the controls."""
        parts = [x for x in self.alignment.sentences if x.kind == "note" and x.note == s.note]
        accent = th.get(self.settings.theme).accent
        html = " ".join((f"<span style='color:{accent}'>{escape(x.text)}</span>" if x.id == s.id else escape(x.text))
                        for x in parts)
        self.note_panel.setText(f"<b>Note</b> · {html}")
        self.note_panel.show()

    def _on_playing(self, playing: bool):
        self._paint_icons()
        if playing:
            self.browsing = False
        if playing and self.store:
            self.store.mark_played()
        if not playing:
            self._save_position()

    def _on_ended(self):
        idx = self._chapter_index()
        # the next chapter to play: past any marked as having no audio
        nxt = next((c for c in self.chapters[idx + 1:] if not self.store.no_audio(c)), None) \
            if self.store and idx >= 0 else None
        self._save_position(reset=True)                    # replaying the chapter starts at the top...
        if self.store and self.chapter:                    # ...but it counts as fully heard
            self.store.save_position(self.chapter, self._mode_key(), 0.0, fraction=1.0,
                                     finished=idx >= 0 and nxt is None)
        if nxt is not None and self.store.alignment(nxt):
            self.open_chapter(self.book, nxt, autoplay=True)
            return
        self.status.setText("End of chapter.")

    def _slider_released(self):
        self._slider_held = False
        self.engine.seek(self.slider.value() / 1000 * self.engine.total)
        self.reader.follow()

    def _lookup_word(self, word: str, at):
        """Double-clicked word: its definitions and pronunciation (playback pauses meanwhile)."""
        from .word_popup import WordPopup
        if self.word_popup is None:
            self.word_popup = WordPopup(self)
            self.word_popup.closed.connect(self._popup_closed)
        self._resume_after_popup = self.settings.dict_pause and self.engine.active
        if self._resume_after_popup:
            self.engine.pause()
        self.word_popup.show_word(self.book, self.settings, word, at, self.reader.lookup_context)

    def _popup_closed(self):
        self.reader.clear_selection()
        if self._resume_after_popup:
            self._resume_after_popup = False
            self.engine.play()

    def _jump_to_sentence(self, sid: int):
        clip_file = next((f for f, b in self.clip_bridge.items() if bridge_sid(b) == sid), None)
        if clip_file is not None:
            if self.engine.seek_file_time(clip_file, 0.0):
                self.reader.follow()
                if not self.engine.playing:
                    self.engine.play()
            return
        s = self.sent_by_id.get(sid)
        if s and s.start is not None and self.engine.seek_file_time(s.file, s.start):
            self.reader.follow()
            if not self.engine.playing:
                self.engine.play()

    def chapter_menu_items(self) -> list[tuple[str, bool, bool]]:
        """For the title's menu: each chapter's (label, current, no audio). The label has the share the
        chapter's chosen version keeps after a tab, which the menu shows at the right."""
        here = self._chapter_index()
        out = []
        for i, c in enumerate(self.chapters):
            keep = self.store.active(c)
            out.append((c.title.replace("&", "&&") + (f"\t{keep}% kept" if keep is not None else ""),
                        i == here, self.store.no_audio(c)))
        return out

    def _chapter_menu(self):
        if not self.book or not self.chapters:
            return
        menu = QMenu(self)
        for i, (label, current, no_audio) in enumerate(self.chapter_menu_items()):
            # "No audio" chapters (notes, an index…) can still be read, so they stay clickable
            act = menu.addAction(label.replace("\t", "\tno audio · ", 1) if no_audio and "\t" in label
                                 else label + "\tno audio" if no_audio else label)
            act.setCheckable(True)
            act.setChecked(current)
            act.setData(i)
        here = next((a for a in menu.actions() if a.isChecked()), None)
        if here:
            menu.setActiveAction(here)
        picked = menu.exec(self.title.mapToGlobal(self.title.rect().bottomLeft()))
        if picked is not None and picked.data() != self._chapter_index():
            self.open_chapter(self.book, self.chapters[picked.data()], autoplay=self.engine.active)

    def _step_chapter(self, d: int):
        idx = self._chapter_index() + d
        if 0 <= idx < len(self.chapters):
            self.open_chapter(self.book, self.chapters[idx], autoplay=self.engine.active)

    def _save_position(self, reset: bool = False):
        self._last_save = time.monotonic()
        if self.browsing:
            return
        if self._reading and self.store and self.chapter:
            self._read_timer.stop()
            sid, fraction = self.reader.top_sentence()
            value = self.reader.verticalScrollBar().value()
            if self._read_at and self._read_at[0] == value:
                sid = self._read_at[1]                     # not moved: exactly the place it opened at
            if sid is not None:
                self._read_at = (value, sid)
                self.store.save_reading_place(self.chapter, self.mode, sid, fraction)
            return
        if self.store and self.chapter and self.alignment and self.engine.segments:
            pos = 0.0 if reset else self.engine.position()
            total = self.engine.total
            self.store.save_position(self.chapter, self._mode_key(), pos,
                                     fraction=pos / total if total and not reset else None)

    def stop(self):
        self.engine.pause()
        self._save_position()


class PlayerWindow(QMainWindow):
    """(The pin keeps this window on top; while pinned, the player's keys work from any program on
    Windows: see hotkeys.py.)"""
    """The player in its own window, so it can sit beside the library at any size."""
    closed = Signal()

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.view = PlayerView(settings)
        self.view.chapter_changed.connect(lambda t: self.setWindowTitle(f"{t} · AbridgeIt"))
        self.setCentralWidget(self.view)
        self.setMinimumWidth(420)
        self.memory = WindowMemory(self, settings, "player_geometry", (720, 860))
        from .hotkeys import GlobalHotkeys
        self.hotkeys = GlobalHotkeys(self.view.handle_key)
        self.view.pin_toggled.connect(self.set_pinned)
        self.set_pinned(settings.pinned, initial=True)

    def set_pinned(self, on: bool, initial: bool = False):
        """Keep the window on top (or not), and grab or release the global hotkeys."""
        from . import hotkeys
        self.hotkeys.unregister()                      # the window's handle changes with its flags
        if not initial:
            geo = self.saveGeometry()
            visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        if not initial:
            self.restoreGeometry(geo)
            if visible:
                self.show()
        self.settings.pinned = on
        self.settings.save()
        v = self.view
        v.pin_btn.setChecked(on)
        v._paint_icons()
        failed = []
        if on and self.settings.global_hotkeys and hotkeys.available():
            failed = self.hotkeys.register(int(self.winId()), self.settings.hotkey_modifier, self.settings.media_keys)
        keys = hotkeys.describe(self.settings.hotkey_modifier) if self.hotkeys.active else ""
        v.pin_btn.setToolTip(("Pinned on top. Click to unpin." if on else "Keep this window on top of other windows")
                             + (f"\nWhile pinned, from any program: {keys}" if keys or not on and
                                self.settings.global_hotkeys and hotkeys.available() else ""))
        if not initial:
            if failed:
                v.status.setText("Pinned on top. Another program already uses " + ", ".join(failed)
                                 + "; the other keys work.")
            elif on:
                v.status.setText("Pinned on top" + (f". From any program: {keys}" if keys else "."))
            else:
                v.status.setText("Unpinned.")

    def refresh_pin(self):
        """Re-apply after Settings change (hotkey modifier, media keys, on/off)."""
        if self.settings.pinned:
            self.set_pinned(True)

    def open_chapter(self, book: Book, chapter: Chapter, mode: str = "", start_over: bool = False):
        self.view.open_chapter(book, chapter, mode=mode, start_over=start_over)
        self.show()
        self.raise_()
        self.activateWindow()

    def open_at(self, book: Book, chapter: Chapter, sid: int):
        self.show()
        self.view.open_at(book, chapter, sid)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        self.hotkeys.unregister()
        self.view.stop()
        self.closed.emit()
        super().closeEvent(e)
