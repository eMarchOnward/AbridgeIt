"""Main window: header bar; library and book pages in a stack; settings dialog. The player has its own window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QSizePolicy, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget, QApplication)

from .. import booknotes, styles, summary
from ..audio import AUDIO_EXTS
from ..library import Book, ImportReport, add_to_book, import_paths, scan_library, trash
from ..settings import Settings
from . import theme as th
from .book_view import BookView
from .common import WindowMemory, button, open_path, show_in_explorer
from .library_view import LibraryView
from .player_view import PlayerWindow
from .settings_dialog import SettingsDialog

AUDIO_GLOBS = " ".join(f"*{e}" for e in sorted(AUDIO_EXTS))
AUDIO_FILTER = f"Audio ({AUDIO_GLOBS})"


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle("AbridgeIt")
        self.setMinimumWidth(520)
        self.memory = WindowMemory(self, settings, "main_geometry", (1100, 760))
        # F1 anywhere in the app (library, book page, player, dialogs): Help, opening on the Keyboard & mouse sheet
        from PySide6.QtGui import QKeySequence, QShortcut
        self._help = QShortcut(QKeySequence(Qt.Key_F1), self, context=Qt.ApplicationShortcut)
        self._help.activated.connect(self.show_shortcuts)

        # header
        title = QLabel("AbridgeIt")
        title.setObjectName("AppTitle")
        subtitle = QLabel("your abridged library")
        subtitle.setObjectName("AppSubtitle")
        self.brand_labels = (title, subtitle)     # the library folder shows as their tooltip
        brand = QVBoxLayout()
        brand.setSpacing(0)
        brand.addWidget(title)
        brand.addWidget(subtitle)

        refresh = button("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        open_root = button("Open folder")
        open_root.clicked.connect(lambda: self.settings.root and open_path(self.settings.root))
        self.export_summaries_btn = button("Export summaries…", tip="Several books' summaries, in the order you "
                                           "choose, as one EPUB and/or one audiobook")
        self.export_summaries_btn.clicked.connect(self.export_summaries)
        self.queue_btn = button("Queue && Log", tip="Narration waiting, running and done, and its log")
        self.queue_btn.clicked.connect(self.show_queue)
        add = button("Add books…", accent=True)
        add.clicked.connect(self.add_books_dialog)
        help_btn = button("?", tip="Help: keyboard & mouse, narrating & voices (F1)")
        help_btn.clicked.connect(self.show_shortcuts)
        settings_btn = button("Settings", accent=True)
        settings_btn.clicked.connect(self.edit_settings)

        header = QWidget()
        header.setObjectName("Header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 10, 16, 10)
        hl.addLayout(brand)
        hl.addStretch(1)
        for b in (refresh, open_root, self.export_summaries_btn, self.queue_btn, add, settings_btn,
                  help_btn):
            hl.addWidget(b)

        # pages
        self.library = LibraryView(settings.library_sort, settings.library_show_archived)
        self.library.sort_changed.connect(self._sort_changed)
        self.library.show_archived_changed.connect(self._show_archived_changed)
        self.library.open_book.connect(self.open_book)
        self.library.import_files.connect(self.import_files)
        self.library.add_files_to_book.connect(self.dropped_on_book)
        self.library.book_menu.connect(self.book_menu)
        self.library.find_moved.connect(self.locate_files)
        self.library.play_book.connect(self.play_book)
        self.library.open_summary.connect(self.open_summary)
        self.library.open_notes.connect(self.open_notes)
        self.library.match_book.connect(lambda book: (self.open_book(book), self.book_view.match_all()))

        self.book_view = BookView(settings.keep_percent)
        self.book_view.back.connect(self.show_library)
        self.book_view.files_dropped.connect(self.add_files_to_book)
        self.book_view.play_chapter.connect(self.open_player)
        self.book_view.open_summary.connect(self.open_summary)

        self.player: PlayerWindow | None = None     # created on first use
        self.summary = None                         # SummaryWindow, the same
        self.notes = None                           # NotesWindow, the same

        self.stack = QStackedWidget()
        self.stack.addWidget(self.library)
        self.stack.addWidget(self.book_view)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(header)
        cl.addWidget(self.stack, 1)
        self.header = header
        self.setCentralWidget(central)

        from .queue_window import hub
        hub().changed.connect(self._queue_changed)
        self._queue_changed()
        self.refresh()

    def show_queue(self):
        from .queue_window import open_window
        open_window(self.settings)

    def _queue_changed(self):
        from .queue_window import hub
        from ..narrate_queue import QUEUED, RUNNING
        q = hub()
        n = sum(j.status in (QUEUED, RUNNING) for j in q.queue.snapshot())
        self.queue_btn.setText(f"Queue && Log ({n})" if n else "Queue && Log")
        self.queue_btn.setToolTip(("Narrating now. " if q.running else f"{n} waiting: Start in Queue & Log. "
                                   if n else "") + "Narration waiting, running and done, and its log")

    # ------------------------------------------------------------ library
    def refresh(self):
        root = self.settings.root
        title, subtitle = self.brand_labels
        subtitle.setText("your abridged library" if root else "choose a library folder in Settings")
        for lbl in self.brand_labels:
            lbl.setToolTip(f"Library folder: {root}" if root else "")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            books = scan_library(root) if root else []
        finally:
            QApplication.restoreOverrideCursor()
        self.library.set_books(books, root)
        if self.stack.currentWidget() is self.book_view:
            self.book_view.reload()

    def export_summaries(self):
        root = self.settings.root
        books = [b for b in (scan_library(root) if root else []) if summary.exists(b)]
        if not books:
            QMessageBox.information(self, "Export summaries", "No book has a summary yet: make one from a book's "
                                    "page (✦ Summary) or by right-clicking it here.")
            return
        from .summaries_dialog import SummariesDialog
        SummariesDialog(books, self.settings, self).exec()

    def _ensure_player(self):
        if self.player is None:
            self.player = PlayerWindow(self.settings)
            self.player.view.theme_changed.connect(self.set_theme)
            self.player.view.style_changed.connect(lambda: self.summary and self.summary.apply_style())
            self.player.view.back_to_summary.connect(self._back_to_summary)
            self.player.view.notes_requested.connect(self.toggle_notes)
            self.player.view.style_changed.connect(lambda: self.notes and self.notes.apply_style())
            self.player.closed.connect(self._player_closed)

    def open_summary(self, book: Book):
        from .summary_view import SummaryWindow
        if self.summary is None:
            self.summary = SummaryWindow(self.settings)
            self.summary.theme_changed.connect(self.set_theme)
            self.summary.style_changed.connect(lambda: self.player and self.player.view.apply_style())
            self.summary.open_in_book.connect(self._open_in_book)
            self.summary.continue_in_book.connect(self._continue_in_book)
            self.summary.redo_requested.connect(self._make_summary)
            self.summary.deleted.connect(lambda _: self.refresh())
            self.summary.narrate_requested.connect(self._narrate_summary)
            self.summary.brief_requested.connect(self._make_brief)
            self.summary.stop_requested.connect(self._stop_narrating)
            self.summary.notes_requested.connect(self.toggle_notes)
            self.summary.style_changed.connect(lambda: self.notes and self.notes.apply_style())
        self.summary.open_book(book)
        self.library.touched(book)                  # a summary read counts as the book read

    def open_notes(self, book: Book, note_id: str = ""):
        from .notes_window import NotesWindow
        if self.notes is None:
            self.notes = NotesWindow(self.settings)
            self.notes.open_in_book.connect(self._open_in_book)
            self.notes.open_bridge.connect(self._open_bridge)
            self.notes.open_in_summary.connect(self._open_note_in_summary)
        self.notes.open_book(book, note_id)

    def toggle_notes(self, book: Book, note_id: str = ""):
        """The notes button of the player or the summary: pressed while the book's notes are open, it closes
        them. Clicking a note's mark (note_id) always shows the note."""
        from .note_marks import same
        w = self.notes
        if not note_id and w is not None and w.isVisible() and not w.isMinimized() and same(book, w.book):
            w.close()
        else:
            self.open_notes(book, note_id)

    def _open_bridge(self, book: Book, stem: str):
        ch = next((c for c in book.chapters() if c.path.stem == stem), None)
        if ch is None:
            QMessageBox.information(self, "Open in book", "That chapter was deleted from AbridgeIt.")
            return
        self.open_player(book, ch, "abridged")

    def _open_note_in_summary(self, book: Book, note_id: str):
        self.open_summary(book)
        self.summary.show()
        self.summary.raise_()
        self.summary.activateWindow()
        self.summary.show_note(note_id)

    def _make_summary(self, book: Book):
        self.open_book(book)
        self.raise_()
        self.activateWindow()
        self.book_view.make_summary()

    def _narrate_summary(self, book: Book, items):
        """Narrate a summary as the book page's job, with its progress in the summary's window too."""
        if self.book_view.thread:
            QMessageBox.information(self.summary, "Narrate summary", "AbridgeIt is busy with another job. "
                                    "Try again when it's finished.")
            return
        from .summary_view import SpeechWorker
        self._summary_job(book, SpeechWorker(book, Settings.load(), items))

    def _make_brief(self, book: Book, options):
        if self.book_view.thread:
            QMessageBox.information(self.summary, "Brief", "AbridgeIt is busy with another job. "
                                    "Try again when it's finished.")
            return
        from .note_marks import warn
        if not warn(self.summary, booknotes.on_summary(book, "brief"), "the brief version"):
            return
        from .summary_view import SummaryWorker
        self._summary_job(book, SummaryWorker(book, options, what="brief"))

    def _summary_job(self, book: Book, worker):
        self.open_book(book)
        worker.progress.connect(self.summary.narrating)
        worker.finished.connect(self.summary.narrated)
        self.summary.narrating_book = book
        self.book_view._run(worker)

    def _stop_narrating(self):
        if self.book_view.worker:
            self.book_view.worker.stop()

    def _open_in_book(self, book: Book, stem: str, sid: int):
        ch = next((c for c in book.chapters() if c.path.stem == stem), None)
        if ch is None:
            QMessageBox.information(self, "Open in book", "That chapter was deleted from AbridgeIt.")
            return
        self._ensure_player()
        self.player.open_at(book, ch, sid)

    def _continue_in_book(self, book: Book, stem: str):
        """After a summary of part of the book: the book from the next chapter, as it's usually played."""
        ch = next((c for c in book.chapters() if c.path.stem == stem), None)
        if ch is not None:
            self.open_player(book, ch)

    def _back_to_summary(self):
        if self.summary is not None and self.summary.data:
            self.player.view.engine.pause()
            self.summary.show()
            self.summary.raise_()
            self.summary.activateWindow()

    def open_player(self, book: Book, chapter, mode: str = "", start_over: bool = False):
        self._ensure_player()
        self.player.open_chapter(book, chapter, mode, start_over)

    def _player_closed(self):
        if self.stack.currentWidget() is self.book_view:
            self.book_view.reload()            # the active version may have changed
        else:                                  # its progress and order (not while the app is closing)
            QTimer.singleShot(0, lambda: self.isVisible() and self.refresh())

    def set_theme(self, name: str):
        self.settings.theme = name
        self.settings.save()
        th.apply(QApplication.instance(), name)
        if self.player:
            self.player.view.apply_style()
        if self.summary:
            self.summary.apply_style()
        if self.notes:
            self.notes.apply_style()
        self.refresh()

    def closeEvent(self, e):
        from .queue_window import hub
        q = hub()
        if q.running:
            if QMessageBox.question(self, "Narrating", "AbridgeIt is narrating. Stop and quit? The queue is kept: "
                                    "Start in Queue & Log carries on with the chapters not narrated yet."
                                    ) != QMessageBox.Yes:
                e.ignore()
                return
            q.stop()
            q.wait(15)
        from . import dictionaries_window, queue_window, voices_window
        for tool in (queue_window, voices_window, dictionaries_window):     # else they'd keep AbridgeIt open
            if tool._window is not None:
                tool._window.close()
        if self.player and self.player.isVisible():
            self.player.close()
        if self.summary and self.summary.isVisible():
            self.summary.close()
        super().closeEvent(e)

    def show_library(self):
        self.stack.setCurrentWidget(self.library)
        self.refresh()

    def open_book(self, book: Book):
        self.book_view.show_book(book)
        self.stack.setCurrentWidget(self.book_view)

    def _need_root(self) -> Path | None:
        root = self.settings.root
        if root and root.is_dir():
            return root
        QMessageBox.information(self, "Choose a library folder",
                                "Choose a library folder first; each book gets its own folder inside it.")
        self.edit_settings()
        root = self.settings.root
        return root if root and root.is_dir() else None

    def _report(self, report: ImportReport):
        self.refresh()
        if report.messages:
            QMessageBox.information(self, "Import", "\n".join(report.messages))

    def _busy(self, fn, *args) -> ImportReport | None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return fn(*args)
        except Exception as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return None
        finally:
            QApplication.restoreOverrideCursor()

    def import_files(self, paths: list[Path]):
        root = self._need_root()
        if not root:
            return
        report = self._busy(import_paths, root, paths, self.settings.import_mode)
        if report:
            self._report(report)

    def dropped_on_book(self, book: Book, paths: list[Path]):
        """Files dropped on a book's card: added to it, unless they're plainly another book, when adding them as
        a book of their own is offered first."""
        from ..library import classify, looks_like
        try:
            odd = [i for i in classify(paths) if not looks_like(i.title, i.author, book)]
        except Exception:  # noqa: BLE001 - unreadable tags: just add them, as before
            odd = []
        if odd:
            it = odd[0]
            what = f"“{it.title}”" + (f" by {it.author}" if it.author else "")
            box = QMessageBox(QMessageBox.Question, "Add to this book?",
                              f"{what} doesn't look like {book.display_title}.\n\nAdd it as a book of its own "
                              f"(or to the book it matches in the library), or to {book.display_title} anyway?",
                              parent=self)
            own = box.addButton("Add as its own book", QMessageBox.AcceptRole)
            here = box.addButton("Add to this book", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(own)
            box.exec()
            if box.clickedButton() is own:
                self.import_files(paths)
                return
            if box.clickedButton() is not here:
                return
        self.add_files_to_book(book, paths)

    def add_files_to_book(self, book: Book, paths: list[Path]):
        report = self._busy(add_to_book, book, paths, self.settings.import_mode)
        if report:
            self._report(report)

    def add_books_dialog(self):
        if not self._need_root():
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add EPUBs, text or audiobook files", "",
            f"Books (*.epub *.txt *.md {AUDIO_GLOBS});;EPUB (*.epub);;Text (*.txt *.md);;{AUDIO_FILTER}")
        if files:
            self.import_files([Path(f) for f in files])

    def book_menu(self, book: Book, pos):
        menu = QMenu(self)
        menu.addAction("Open", lambda: self.open_book(book))
        menu.addAction("Read && listen", lambda: (self.open_book(book), self.book_view.resume_book()))
        if book.store.is_archived():
            menu.addAction("Unarchive", lambda: self.library.set_archived(book, False))
        else:
            menu.addAction("Archive", lambda: self.library.set_archived(book, True))
        if summary.exists(book):
            menu.addAction("Recap" if book.genre == "fiction" else "Summary", lambda: self.open_summary(book))
        else:
            menu.addAction("Create recap…" if book.genre == "fiction" else "Create summary…", lambda: self._make_summary(book)).setEnabled(bool(book.chapters()))
        if booknotes.count(book):
            menu.addAction("Notes", lambda: self.open_notes(book))
        match = menu.addAction("Match every chapter to the audio",
                               lambda: (self.open_book(book), self.book_view.match_all()))
        match.setEnabled(bool(book.audio_files and book.has_text))
        export = menu.addAction("Export EPUB…", lambda: (self.open_book(book), self.book_view.export_dialog()))
        export.setEnabled(book.epub is not None)
        export_audio = menu.addAction("Export audiobook…",
                                      lambda: (self.open_book(book), self.book_view.audiobook_dialog()))
        export_audio.setEnabled(bool(book.audio_files) or bool(book.chapters()))   # narrated chapters too
        propose = menu.addAction("Propose targets…", lambda: (self.open_book(book), self.book_view.propose_dialog()))
        propose.setEnabled(bool(book.chapters()))
        menu.addAction("Skip silences…", lambda: (self.open_book(book), self.book_view.settings_dialog("Playback")))
        menu.addSeparator()
        add_epub = menu.addAction("Add EPUB or text…", lambda: self._pick_for_book(book, "epub"))
        add_epub.setEnabled(not book.has_text)
        add_audio = menu.addAction("Add audiobook files…", lambda: self._pick_for_book(book, "audio"))
        add_folder = menu.addAction("Add audiobook folder…", lambda: self._pick_for_book(book, "folder"))
        add_audio.setEnabled(not book.audio_files)
        add_folder.setEnabled(not book.audio_files)
        menu.addSeparator()
        menu.addAction("Show in Explorer", lambda: show_in_explorer(book.folder))
        if book.missing:
            menu.addAction("Locate missing files…", lambda: self.locate_files(book))
        menu.addAction("Move to Recycle Bin…", lambda: self.delete_book(book))
        menu.exec(pos)

    def _pick_for_book(self, book: Book, kind: str):
        if kind == "epub":
            f, _ = QFileDialog.getOpenFileName(self, f"EPUB or text for {book.display_title}", "",
                                               "Book text (*.epub *.txt *.md);;EPUB (*.epub);;Text (*.txt *.md)")
            paths = [Path(f)] if f else []
        elif kind == "audio":
            fs, _ = QFileDialog.getOpenFileNames(self, f"Audiobook for {book.display_title}", "", AUDIO_FILTER)
            paths = [Path(f) for f in fs]
        else:
            d = QFileDialog.getExistingDirectory(self, f"Audiobook folder for {book.display_title}")
            paths = [Path(d)] if d else []
        if paths:
            self.add_files_to_book(book, paths)

    def locate_files(self, book: Book | None = None):
        """Re-link a book whose linked files moved (by default the first that has any): pick one, the rest are
        looked for beside it, and other books' files from the same folder in its new place."""
        from .locate import locate_missing
        root = self.settings.root
        books = scan_library(root) if root else []
        book = next((b for b in books if b.folder == book.folder), book) if book else \
            next((b for b in books if b.missing), None)
        if book and book.missing and locate_missing(self, book, books):
            self.refresh()

    def show_shortcuts(self):
        from .shortcuts import ShortcutsDialog
        ShortcutsDialog.show_for(self.settings, self)

    def _show_archived_changed(self, on: bool):
        self.settings.library_show_archived = on
        self.settings.save()

    def _sort_changed(self, key: str):
        self.settings.library_sort = key
        self.settings.save()

    def play_book(self, book: Book):
        """The card's play button: resume the book in the player, staying on the library page."""
        self.book_view.show_book(book)
        self.book_view.resume_book()

    def delete_book(self, book: Book):
        if QMessageBox.question(
                self, "Delete book",
                f"Move “{book.display_title}” and everything in its folder to the Recycle Bin?\n\n{book.folder}"
                + ("\n\nLinked files (your original EPUB and audiobook) are left where they are."
                   if book.is_linked else "")) \
                != QMessageBox.Yes:
            return
        trash([book.folder])
        from .. import filecache
        filecache.forget(book.folder)
        self.show_library()

    # ------------------------------------------------------------ settings
    def edit_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self.book_view.set_app_keep(self.settings.keep_percent)
            from .playback import refresh_skip_everywhere
            refresh_skip_everywhere()
            if self.player:
                self.player.view.engine.gap = self.settings.bridge_pause
                self.player.refresh_pin()
            self.set_theme(self.settings.theme)
