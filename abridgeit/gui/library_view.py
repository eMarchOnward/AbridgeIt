"""Library view: one card per book. Drop EPUBs or audiobooks on the window to import them."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QProgressBar, QScrollArea,
                               QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import booknotes, covers, summary
from ..library import Book, title_key
from . import theme as th
from .common import button, dropped_paths, icon, restyle


COVER = 64                                  # thumbnail box, pixels


class BookCard(QFrame):
    opened = Signal(object)                 # Book
    files_dropped = Signal(object, list)    # Book, [Path]
    menu_requested = Signal(object, object) # Book, global QPoint
    play_requested = Signal(object)         # Book: resume reading and listening
    summary_requested = Signal(object)      # Book: open its summary
    notes_requested = Signal(object)        # Book: open its notes
    match_requested = Signal(object)        # Book: find every chapter in the audio

    def __init__(self, book: Book):
        super().__init__()
        self.book = book
        self.setObjectName("Card")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)

        try:
            self._needs_matching = book.store.needs_matching()
        except OSError:
            self._needs_matching = False
        try:
            self.archived = book.store.is_archived()
        except OSError:
            self.archived = False
        try:
            self._progress = book.store.progress(book.chapters())
        except (OSError, ValueError):
            self._progress = None
        title = QLabel(book.display_title)
        title.setObjectName("BookTitle")
        self.meta = meta = QLabel(self._meta_text())
        meta.setObjectName("Meta")
        meta.setTextFormat(Qt.RichText)
        for lbl in (title, meta):
            lbl.setWordWrap(True)
            lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        text = QVBoxLayout()
        text.setSpacing(4)
        text.addWidget(title)
        text.addWidget(meta)
        if self._progress is not None:
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(int(self._progress * 1000))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            t = th.current()
            bar.setStyleSheet(f"QProgressBar {{ background: {t.border}; border: none; border-radius: 2px; }} "
                              f"QProgressBar::chunk {{ background: {t.accent}; border-radius: 2px; }}")
            bar.setToolTip(f"{self._progress:.0%} listened or read")
            text.addSpacing(2)
            text.addWidget(bar)

        # Play rather than delete here: deleting is only in the right-click menu, so it can't be hit by accident.
        play = button("", accent=True)
        play.setProperty("round", True)
        play.setIcon(icon("play", th.current().accent_text, 20))
        play.setIconSize(QSize(20, 20))
        play.setCursor(Qt.PointingHandCursor)
        readable = bool(book.has_text and book.chapters())
        play.setEnabled(readable)
        play.setToolTip("Nothing to read yet: the book has no chapters (add its EPUB or text)" if not readable else
                        "Read & listen, carrying on where you left off" if self._playable() else
                        "Read the book, carrying on where you left off (its text isn't matched to the audio yet)" if book.audio_files else
                        "Read the book, carrying on where you left off")
        play.clicked.connect(lambda: self.play_requested.emit(self.book))

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 14, 10)
        row.setSpacing(14)
        row.addWidget(self._cover(), 0, Qt.AlignVCenter)
        row.addLayout(text, 1)
        if self._needs_matching:
            t = th.current()
            match = button("")
            match.setIcon(icon("match", t.accent, 24))
            match.setIconSize(QSize(24, 24))
            match.setCursor(Qt.PointingHandCursor)
            match.setStyleSheet(f"QPushButton {{ background: transparent; border: 2px solid {t.accent}; "
                                f"border-radius: 24px; min-width: 44px; max-width: 44px; min-height: 44px; "
                                f"max-height: 44px; padding: 0; }} QPushButton:hover {{ background: {t.hover}; }}")
            match.setToolTip("Match the text to the audio: find every chapter in the audiobook so each can be "
                             "read along and abridged. It transcribes the audiobook once (roughly 4–5 minutes "
                             "per hour of audio).")
            match.clicked.connect(lambda: self.match_requested.emit(self.book))
            row.addWidget(match, 0, Qt.AlignVCenter)
        if summary.exists(self.book):
            t = th.current()
            s = button("")
            s.setIcon(icon("summary", t.accent, 24))
            s.setIconSize(QSize(24, 24))
            s.setCursor(Qt.PointingHandCursor)
            s.setStyleSheet(f"QPushButton {{ background: transparent; border: 2px solid {t.accent}; "
                            f"border-radius: 24px; min-width: 44px; max-width: 44px; min-height: 44px; "
                            f"max-height: 44px; padding: 0; }} QPushButton:hover {{ background: {t.hover}; }}")
            s.setToolTip("Open the recap" if self.book.genre == "fiction" else "Open the summary of this book's ideas")
            s.clicked.connect(lambda: self.summary_requested.emit(self.book))
            row.addWidget(s, 0, Qt.AlignVCenter)
        self.notes_btn = button("")
        self.notes_btn.setIconSize(QSize(22, 22))
        self.notes_btn.setCursor(Qt.PointingHandCursor)
        self.notes_btn.clicked.connect(lambda: self.notes_requested.emit(self.book))
        row.addWidget(self.notes_btn, 0, Qt.AlignVCenter)
        self.refresh_notes()
        row.addWidget(play, 0, Qt.AlignVCenter)

    def refresh_notes(self):
        """The notes button, shown when the book has notes."""
        try:
            n = booknotes.count(self.book)
        except OSError:
            n = 0
        self.notes_btn.setVisible(n > 0)
        if n:
            t = th.current()
            self.notes_btn.setIcon(icon("notes", t.accent, 22))
            self.notes_btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: 2px solid {t.accent}; border-radius: 24px; "
                f"min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px; padding: 0; }} "
                f"QPushButton:hover {{ background: {t.hover}; }}")
            self.notes_btn.setToolTip(f"Open the notes: {n} note{'' if n == 1 else 's'}")

    def _cover(self) -> QLabel:
        """The book's cover thumbnail, or a plain tile with its first letter."""
        box = QLabel()
        box.setFixedSize(COVER, COVER)
        box.setAlignment(Qt.AlignCenter)
        try:
            path = covers.cover(self.book)
        except Exception:                      # a cover is never worth failing the library over
            path = None
        pm = QPixmap(str(path)) if path else QPixmap()
        if not pm.isNull():
            box.setPixmap(pm.scaled(COVER, COVER, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            box.setObjectName("Cover")
        else:
            t = th.current()
            box.setText((self.book.display_title.lstrip("The ").strip() or "?")[:1].upper())
            box.setStyleSheet(f"background: {t.hover}; color: {t.muted}; border-radius: 6px; "
                              f"font-family: Georgia; font-size: 20pt; font-weight: bold;")
        return box

    def _playable(self) -> bool:
        """Whether any chapter has audio, matched or narrated (else there's only the text to read)."""
        return self.book.store.has_audio(self.book.chapters())

    def _meta_text(self) -> str:
        b = self.book
        t = th.current()
        bits = [f'<span style="color:{t.muted}">Archived</span>'] if self.archived else []
        if b.author:
            bits.append(b.author)
        chapters = b.chapters()
        if b.has_text:
            bits.append(f"{len(chapters)} chapters" if chapters else b.source_name)
        else:
            bits.append(f'<span style="color:{t.warn}">no EPUB</span>')
        if b.audio_files:
            bits.append(" · ".join(x for x in (b.audio_summary(), b.length_text()) if x))
        else:               # with text, AbridgeIt can narrate it
            bits.append(f'<span style="color:{t.muted if b.has_text else t.warn}">no audiobook</span>')
        if b.missing:
            bits.append(f'<span style="color:{t.warn}">⚠ {len(b.missing)} linked file(s) not found</span>')
        elif b.changed:
            bits.append(f'<span style="color:{t.warn}">⚠ a linked file changed</span>')
        if self._needs_matching:
            matched = sum((b.store.chapter_dir(c) / "alignment.json").exists() for c in chapters)
            note = (f"{matched} of {len(chapters)} chapters matched to the audio" if matched
                    else "not matched to the audio yet")
            bits.append(f'<span style="color:{t.warn}">{note}</span>')
        if self._progress is not None:
            p = self._progress
            bits.append(f'<span style="color:{t.ok}">Finished</span>' if p >= 0.999 else f"{p:.0%} read")
        done = b.abridged_count()
        if done:
            bits.append(f'<span style="color:{t.ok}">{done} abridged</span>')
        return " · ".join(bits)

    def set_archived(self, value: bool):
        self.book.store.set_archived(value)
        self.archived = value
        self.meta.setText(self._meta_text())

    # -- interaction
    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.opened.emit(self.book)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(self.book, e.globalPos())

    def _set_flag(self, name: str, value: bool):
        self.setProperty(name, value)
        restyle(self)

    def enterEvent(self, e):
        self._set_flag("hover", True)

    def leaveEvent(self, e):
        self._set_flag("hover", False)

    def dragEnterEvent(self, e):
        if dropped_paths(e.mimeData()):
            e.acceptProposedAction()
            self._set_flag("dropTarget", True)

    def dragLeaveEvent(self, e):
        self._set_flag("dropTarget", False)

    def dropEvent(self, e):
        self._set_flag("dropTarget", False)
        paths = dropped_paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            self.files_dropped.emit(self.book, paths)


class LibraryView(QWidget):
    open_book = Signal(object)
    import_files = Signal(list)                # dropped on the library: new or matching books
    add_files_to_book = Signal(object, list)   # dropped on a card
    book_menu = Signal(object, object)
    play_book = Signal(object)
    match_book = Signal(object)
    open_summary = Signal(object)
    open_notes = Signal(object)

    sort_changed = Signal(str)
    show_archived_changed = Signal(bool)

    SORTS = {"played": "Recently played", "added": "Recently added", "title": "Title A–Z", "author": "Author A–Z"}

    def __init__(self, sort: str = "played", show_archived: bool = False):
        super().__init__()
        self.setAcceptDrops(True)
        self.cards: list[BookCard] = []

        # search and sort
        from .note_marks import hub
        hub().changed.connect(self._notes_changed)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles and authors…  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply)
        self.sort = QComboBox()
        for key, label in self.SORTS.items():
            self.sort.addItem(label, key)
        self.sort.setCurrentIndex(max(0, self.sort.findData(sort)))
        self.sort.currentIndexChanged.connect(lambda _: (self._apply(), self.sort_changed.emit(self.sort.currentData())))
        self.count = QLabel()
        self.count.setObjectName("Meta")
        self.show_archived = QCheckBox("Show archived")
        self.show_archived.setChecked(show_archived)
        self.show_archived.setToolTip("Also list archived books (right-click a book → Archive). "
                                  "A search finds them either way.")
        self.show_archived.toggled.connect(lambda on: (self._apply(), self.show_archived_changed.emit(on)))
        bar = QHBoxLayout()
        bar.setContentsMargins(16, 12, 16, 0)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count)
        bar.addWidget(self.show_archived)
        bar.addWidget(QLabel("Sort"))
        bar.addWidget(self.sort)
        QShortcut(QKeySequence.Find, self, lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence(Qt.Key_Escape), self.search, self.search.clear)

        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(16, 16, 16, 16)
        self.list_layout.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.list_host)

        hint = QLabel("Drop an EPUB or audiobook (an M4B, MP3s, or a folder) here to add a book. "
                      "Drop one on a book to add it to that book.")
        hint.setObjectName("DropHint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        self.no_match = QLabel()
        self.no_match.setObjectName("Empty")
        self.no_match.setAlignment(Qt.AlignCenter)
        self.no_match.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.addLayout(bar)
        layout.addWidget(self.no_match)
        layout.addWidget(scroll, 1)
        layout.addWidget(hint)

    def set_books(self, books: list[Book], root: Path | None):
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards = []
        self.no_match.hide()
        self.count.clear()
        if not books:
            msg = ("Choose a library folder in Settings to get started." if root is None
                   else "No books yet. Drop an EPUB and its audiobook here.")
            empty = QLabel(msg)
            empty.setObjectName("Empty")
            empty.setAlignment(Qt.AlignCenter)
            self.list_layout.addWidget(empty, 1)
            return
        for book in books:
            card = BookCard(book)
            card.setParent(self.list_host)          # a card shown without a parent flashes up as its own window
            card.hide()
            card.opened.connect(self.open_book)
            card.files_dropped.connect(self.add_files_to_book)
            card.menu_requested.connect(self.book_menu)
            card.play_requested.connect(self.play_book)
            card.match_requested.connect(self.match_book)
            card.summary_requested.connect(self.open_summary)
            card.notes_requested.connect(self.open_notes)
            try:
                card.played = book.store.last_played()
            except OSError:
                card.played = 0.0
            self.cards.append(card)
        self._apply()

    def _notes_changed(self, book):
        for card in self.cards:
            if card.book.folder == book.folder:
                card.refresh_notes()

    def touched(self, book: Book):
        """The book was just read or played: its card takes its new place when sorted by Recently played."""
        for card in self.cards:
            if card.book.folder == book.folder:
                try:
                    card.played = book.store.last_played()
                except OSError:
                    return
                self._apply()
                return

    def _apply(self, *_):
        """Show the cards matching the search, in the chosen order."""
        if not self.cards:
            return
        words = self.search.text().lower().split()

        def matches(card) -> bool:
            if card.archived and not (words or self.show_archived.isChecked()):
                return False
            hay = f"{card.book.display_title} {card.book.author}".lower()
            return all(w in hay for w in words)

        key = self.sort.currentData()
        title = lambda c: title_key(c.book.display_title)
        orders = {
            "played": lambda c: (-c.played, title(c)),
            "added": lambda c: (-c.book.added, title(c)),
            "title": title,
            "author": lambda c: ((c.book.author or "~").lower(), title(c)),
        }
        cards = sorted(self.cards, key=orders.get(key, title))
        while self.list_layout.count():                    # re-lay the same cards out in the new order
            self.list_layout.takeAt(0)
        shown = 0
        for card in cards:
            ok = matches(card)
            self.list_layout.addWidget(card)            # on the page first, then shown
            card.setVisible(ok)
            shown += ok
        self.list_layout.addStretch(1)
        archived = sum(c.archived for c in cards)
        self.show_archived.setVisible(bool(archived))
        if words:
            self.count.setText(f"{shown} of {len(cards)}")
        else:
            n = len(cards) - archived
            hidden = "" if self.show_archived.isChecked() or not archived else f" · {archived} archived"
            self.count.setText(f"{n} book{'s' * (n != 1)}{hidden}")
        self.no_match.setText("Every book is archived. Tick Show archived to see them." if not words else
                              f"No books match “{self.search.text().strip()}”.")
        self.no_match.setVisible(not shown)

    def set_archived(self, book: Book, value: bool):
        card = next((c for c in self.cards if c.book.folder == book.folder), None)
        if card is None:
            book.store.set_archived(value)
            return
        card.set_archived(value)
        self._apply()

    def dragEnterEvent(self, e):
        if dropped_paths(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = dropped_paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            self.import_files.emit(paths)
