"""Book view: one table of chapters (text, audio, target, abridged version) and per-chapter abridging."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QSizePolicy, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from .. import bridge_audio, locate, pipeline, styles
from .. import audio_gaps, summary
from ..audiotools import Stopped
from ..settings import Settings
from ..audio import audio_parts, format_duration
from ..library import Book, Chapter, scan_library, trash
from ..textprep import paragraphs
from . import theme as th
from .common import button, dropped_paths, open_path, show_in_explorer, restyle


class AbridgeWorker(QObject):
    """Abridges (or, with keep=None, only aligns; with speak_only, only speaks the bridges of)
    chapters one after another. After abridging, bridges are spoken if Settings say so."""
    progress = Signal(str, float)
    finished = Signal(str, bool)      # message, ok

    def __init__(self, book: Book, chapters: list[Chapter], keeps: dict[str, int] | None, settings: Settings,
                 speak_only: bool = False):
        super().__init__()
        self.book, self.chapters, self.keeps, self.settings = book, chapters, keeps, settings
        self.keep = keeps          # None = align only
        self.speak_only = speak_only
        self.speak = speak_only or (keeps is not None and settings.tts_auto and not bridge_audio.unavailable())
        self.missing: list[Chapter] = []      # looked for, but not in the audio
        self.mark_all = False       # set by "Match every chapter": remember the whole book was done
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        done, problems, not_narrated = 0, [], []
        n = len(self.chapters)
        # Audio not split by chapter: the one-time whole-book transcription is most of the work, so it's
        # its own phase on the bar instead of hiding inside the first chapter.
        lead = 0.0
        if not self.speak_only and any(
                self.book.store.alignment(c) is None and not self.book.store.no_audio(c) for c in self.chapters):
            try:
                if pipeline.needs_book_transcript(self.book):
                    lead = 0.85
                    pipeline.book_transcript(self.book, lambda m, f: self.progress.emit(m, f * lead),
                                             lambda: self._stop)
            except Stopped:
                self._stop = True
            except Exception:
                lead = 0.0                      # the chapter step will report what went wrong
        for i, ch in enumerate(self.chapters):
            if self._stop:
                break

            def progress(msg, frac, i=i, ch=ch):
                prefix = f"[{i + 1}/{n}] {ch.title}: " if n > 1 else ""
                self.progress.emit(prefix + msg, lead + (1 - lead) * (i + frac) / n)

            try:
                s = self.settings
                if self.speak_only:
                    keep = self.book.store.active(ch)
                    if keep is None:
                        problems.append(f"{ch.title}: not abridged yet")
                        continue
                elif self.keep is None:
                    pipeline.prepare_chapter(self.book, ch, progress, lambda: self._stop)
                else:
                    keep = self.keeps[ch.path.stem]
                    pipeline.abridge_chapter(self.book, ch, keep, progress,
                                             lambda: self._stop, claude_model=s.chapter_model(), style=s.style,
                                             voice=s.bridge_voice)
                if self.speak and not self.book.store.no_audio(ch):      # nothing to play them between
                    try:
                        bridge_audio.generate(self.book, ch, keep, s,
                                              lambda m, f: progress(m, 0.9 + f * 0.1 if not self.speak_only else f),
                                              lambda: self._stop)
                    except Stopped:
                        raise
                    except Exception as exc:
                        problems.append(f"{ch.title}: bridges not spoken: {type(exc).__name__}: {exc}")
                done += 1
            except Stopped:
                break
            except pipeline.NotReady as exc:
                if self.keep is None and not self.speak_only and "not narrated" in str(exc):
                    self.missing.append(ch)
                    not_narrated.append(ch.title)      # matching only: expected for front matter etc.
                else:
                    problems.append(f"{ch.title}: {exc}")
            except Exception as exc:
                problems.append(f"{ch.title}: failed: {type(exc).__name__}: {exc}")
        verb = "Created TTS bridges for" if self.speak_only else "Matched" if self.keep is None else "Abridged"
        msg = f"{verb} {done} of {n} chapter(s)." + (" Stopped." if self._stop else "")
        gaps = []
        if self.mark_all and done and not self._stop:
            self.progress.emit("Checking for audio without text…", 0.99)
            try:
                gaps = audio_gaps.find_gaps(self.book)
                self.book.store.set_gap_count(len(audio_gaps.active(gaps)))
            except Exception as exc:
                problems.append(f"Couldn't check for unmatched audio: {type(exc).__name__}: {exc}")
        if self.mark_all and not self._stop:
            self.book.store.set_matched_all()
        if not_narrated:
            msg += (f" Not in the audio, so probably not narrated: {', '.join(not_narrated[:8])}"
                    + (f" and {len(not_narrated) - 8} more" if len(not_narrated) > 8 else "") + ".")
        if problems:
            msg += "\n\n" + "\n".join(problems)
        gaps = audio_gaps.active(gaps)
        if gaps:
            msg += ("\n\n" + f"{len(gaps)} stretch(es) of audio aren't matched to any text:\n"
                    + "\n".join("  " + audio_gaps.describe(g) for g in gaps[:8])
                    + (f"\n  …and {len(gaps) - 8} more" if len(gaps) > 8 else "")
                    + "\nTo listen to them: right-click a chapter → Unmatched audio…")
            hint = audio_gaps.other_edition(self.book, gaps)
            msg += "\n\n" + hint if hint else ""
        self.finished.emit(msg, done > 0)


class GapWorker(QObject):
    """Looks for audio without text."""
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book: Book):
        super().__init__()
        self.book = book
        self.gaps: list | None = None

    def stop(self):
        pass

    def run(self):
        self.progress.emit("Looking for audio without text…", 0.5)
        try:
            self.gaps = audio_gaps.find_gaps(self.book)
            self.book.store.set_gap_count(len(audio_gaps.active(self.gaps)))
            self.finished.emit("" if self.gaps else "No long stretch of audio is without text.", False)
        except Exception as exc:
            self.finished.emit(f"Looking failed.\n\n{type(exc).__name__}: {exc}", False)


class ProposeWorker(QObject):
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book: Book, lo: int, hi: int, model: str, keep_manual: bool):
        super().__init__()
        self.args = (book, lo, hi, model, keep_manual)

    def stop(self):
        pass                      # a single Claude call; nothing to interrupt cleanly

    def run(self):
        from ..bookpass import propose_targets
        book, lo, hi, model, keep_manual = self.args
        try:
            bm = propose_targets(book, lo, hi, model, keep_manual, self.progress.emit)
            self.finished.emit(f"Claude proposes {bm['overall']}% overall.", True)
        except Exception as exc:
            self.finished.emit(f"Proposing targets failed.\n\n{type(exc).__name__}: {exc}", False)


class ProposeDialog(QDialog):
    def __init__(self, settings: Settings, has_manual: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Propose chapter targets")
        self.lo, self.hi = QSpinBox(), QSpinBox()
        for box, v in ((self.lo, settings.book_range_lo), (self.hi, settings.book_range_hi)):
            box.setRange(10, 100)
            box.setSingleStep(5)
            box.setSuffix(" %")
            box.setValue(v)
        rng = QHBoxLayout()
        rng.addWidget(self.lo)
        rng.addWidget(QLabel("to"))
        rng.addWidget(self.hi)
        rng.addStretch(1)
        self.model = QLineEdit(settings.pass_model())
        self.keep_manual = QCheckBox("Keep the targets I set by hand")
        self.keep_manual.setChecked(True)
        self.keep_manual.setVisible(has_manual)
        form = QFormLayout()
        form.addRow("Keep overall", rng)
        form.addRow("Model", self.model)
        note = QLabel("The AI reads the whole book once, picks an overall share within the range (lower for a "
                      "padded book), and proposes a share for each chapter. You can change any of them "
                      "afterwards. This is one large request, roughly the book's length in tokens.")
        note.setWordWrap(True)
        note.setObjectName("DropHint")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Propose")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.keep_manual)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.setMinimumWidth(460)


class BookSettingsDialog(QDialog):
    """Per-book settings: genre, style, default %, instructions to Claude, and file housekeeping."""

    def __init__(self, book: Book, app_keep: int, parent: "BookView"):
        super().__init__(parent)
        self.book, self.view = book, parent
        self.setWindowTitle(f"Book settings: {book.display_title}")

        self.genre = QComboBox()                    # data: "nonfiction|<type>" or "fiction|"
        for kind, (name, about) in styles.NONFICTION_TYPES.items():
            self.genre.addItem(f"Nonfiction: {name}", f"nonfiction|{'' if kind == 'general' else kind}")
            self.genre.setItemData(self.genre.count() - 1, about, Qt.ToolTipRole)
        self.genre.addItem("Fiction", "fiction|")
        self.genre.setItemData(self.genre.count() - 1, "Novels and stories: the scenes that move the plot, reveal "
                               "character or set up later events stay; description and minor beats go.", Qt.ToolTipRole)
        here = f"fiction|" if book.genre == "fiction" else f"nonfiction|{book.kind if book.kind in styles.TYPE_TEXT else ''}"
        self.genre.setCurrentIndex(max(0, self.genre.findData(here)))
        self.genre_about = QLabel()
        self.genre_about.setWordWrap(True)
        self.genre_about.setObjectName("DropHint")
        show_about = lambda: self.genre_about.setText(
            (self.genre.currentData(Qt.ToolTipRole) or "") + " What Claude keeps when abridging; applies to "
            "chapters abridged from now on.")
        self.genre.currentIndexChanged.connect(show_about)
        show_about()

        self.style = QComboBox()
        self.style.addItem("App setting", "")
        for name, st in styles.STYLES.items():
            self.style.addItem(f"{name}: {st.description}", name)
        self.style.setCurrentIndex(max(0, self.style.findData(book.style)))

        self.keep = QSpinBox()
        self.keep.setRange(0, 100)
        self.keep.setSingleStep(5)
        self.keep.setSuffix(" %")
        self.keep.setSpecialValueText(f"App setting ({app_keep}%)")
        self.keep.setValue(book.default_keep)
        self.keep.setToolTip("Share of words to keep for chapters without their own target")

        self.instructions = QPlainTextEdit(book.instructions)
        self.instructions.setPlaceholderText("e.g. Emphasize every passage about Alexander the Great.\n"
                                             "Keep the stories about the author's grandmother.\n"
                                             "Cut the statistics where you can.")
        self.instructions.setMinimumHeight(110)
        self.listening = QCheckBox("Write the bridges to be heard")
        self.listening.setChecked(book.for_listening)
        self.listening.setToolTip("No asides in parentheses and no slashes between words (and/or). Symbols and "
                                  "abbreviations are said in words either way.\nTurn it off for books you'll only read, "
                                  "where those can be useful. It applies to chapters abridged from now on.")
        note = QLabel("Claude follows these when proposing targets and when choosing what to keep, on top of "
                      "the usual rules and your instructions for every book (Settings → AI); where they "
                      "disagree, these win. They apply to chapters abridged from now on.")
        note.setWordWrap(True)
        note.setObjectName("DropHint")

        form = QFormLayout()
        form.addRow("Type", self.genre)
        form.addRow("", self.genre_about)
        form.addRow("Style", self.style)
        form.addRow("Default target", self.keep)
        form.addRow("Instructions\nfor Claude", self.instructions)
        form.addRow("", note)
        form.addRow("Bridges", self.listening)

        # files
        files = QGroupBox("Files")
        fl = QVBoxLayout(files)
        self.epub_label = QLabel()
        self.epub_label.setWordWrap(True)
        self.epub_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.extract_btn = button("Re-extract chapters from EPUB")
        self.extract_btn.clicked.connect(self._reextract)
        self.divide_btn = button("Divide long chapters…", tip="For a book whose chapters came out far too long: "
                                 "shows how they'd be divided before changing anything")
        self.divide_btn.clicked.connect(self._divide)
        row = QHBoxLayout()
        self.replace_btn = button("Replace EPUB…", tip="Use another EPUB for this book, such as the audiobook's "
                                  "edition. The audiobook and its transcript stay.")
        self.replace_btn.clicked.connect(self._replace)
        self.remove_btn = button("Remove EPUB…")
        self.remove_btn.clicked.connect(self._remove)
        fl.addWidget(self.epub_label)
        row.addWidget(self.replace_btn)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        fl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self.extract_btn)
        row.addWidget(self.divide_btn)
        row.addStretch(1)
        fl.addLayout(row)
        self.audio = QListWidget()
        self.audio.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.audio.setMaximumHeight(120)
        self.remove_audio = button("Remove selected audio files")
        self.remove_audio.clicked.connect(self._delete_audio)
        self.audio_note = QLabel()
        self.audio_note.setWordWrap(True)
        self.audio_note.setObjectName("DropHint")
        self.audio_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.locate_btn = button("Locate missing files…")
        self.locate_btn.clicked.connect(self._locate)
        fl.addWidget(self.audio)
        fl.addWidget(self.audio_note)
        bottom = QHBoxLayout()
        bottom.addWidget(self.locate_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.remove_audio)
        fl.addLayout(bottom)
        self._fill_audio()

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        abridging = QWidget()
        al = QVBoxLayout(abridging)
        al.addLayout(form)
        al.addStretch(1)
        files_page = QWidget()
        fl2 = QVBoxLayout(files_page)
        fl2.addWidget(files)
        fl2.addStretch(1)
        self.tabs = QTabWidget()
        self.tabs.addTab(abridging, "Abridging")
        self.tabs.addTab(self._voices_tab(), "Voices")
        from .skip_silences import BookSkipTab
        self.skip_tab = BookSkipTab(book, Settings.load())
        self.tabs.addTab(self.skip_tab, "Playback")
        self.tabs.addTab(files_page, "Files")
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(buttons)
        self.resize(600, 680)

    def _voices_tab(self) -> QWidget:
        """Per-book voices: off = the app's voice (Settings → Voices); on = this book's own."""
        from .. import bridge_audio, voices
        from .voice_editor import VoiceEditor, note
        w = QWidget()
        lay = QVBoxLayout(w)
        self.voice_editors, self.voice_own = {}, {}
        missing = bridge_audio.unavailable()
        if missing:
            lay.addWidget(note(missing))
            return w
        settings = Settings.load()
        lay.addLayout(self._dictionaries_row(settings))
        inner = QTabWidget()
        # the narrator voice reads the book (if it has no audiobook) and its summary; the bridge voice, the
        # bridges of abridged chapters. What the book uses comes first.
        if self.book.audio_files:
            roles = [("bridge", "Abridge", "bridge",
                      "Reads the bridges: the short summaries that stand in for what an abridged chapter leaves out."),
                     ("narrator", "Summary", "summary",
                      "Reads the book's summary aloud (✦ Summary); its excerpts play from the audiobook.")]
        else:
            roles = [("narrator", "Narrate / Summary", "narrator",
                      "Reads this book aloud when AbridgeIt makes its audiobook, and its summary (✦ Summary)."),
                     ("bridge", "Abridge", "bridge",
                      "Reads the bridges of abridged chapters, only when a chapter is narrated abridged: the short "
                      "summaries that stand in for what it leaves out.")]
        for role, label, who, what in roles:
            page = QWidget()
            pl = QVBoxLayout(page)
            own = QCheckBox(f"Use a different {who} voice for this book")
            own.setChecked(voices.overridden(self.book, role))
            app_voice = voices.describe(voices.app_profile(settings, role))
            pl.addWidget(note(f"{what} The app's voice: {app_voice} (Settings → Voices → "
                              f"{voices.TABS[role]})."))
            pl.addWidget(own)
            editor = VoiceEditor(settings, role, voices.profile(self.book, settings, role, book_dictionaries=False))
            editor.where = lambda own=own: self.book.folder if own.isChecked() else "app"
            editor.book = self.book
            # changing anything makes it this book's own voice; unticking goes back to the app's
            editor.edited.connect(lambda own=own: own.setChecked(True))
            own.toggled.connect(lambda on, e=editor, own=own, role=role: on or self._app_voice(e, own, role))
            pl.addWidget(editor)
            pl.addStretch(1)
            inner.addTab(page, label)
            self.voice_editors[role], self.voice_own[role] = editor, own
            editor.show_book_dictionaries(self.book_dicts)
        lay.addWidget(inner)
        return w

    def _dictionaries_row(self, settings) -> QHBoxLayout:
        """This book's own dictionaries: first in both its voices; the first is where its fixes go."""
        self.book_dicts = list(self.book.dictionaries)
        self._dicts_at_open = list(self.book.dictionaries)
        self.dicts_label = QLabel()
        self.dicts_label.setWordWrap(True)
        self.dicts_label.setToolTip("Dictionaries in your dictionaries folder that this book's voices use ahead of "
                                    "their others (the first first). Pronunciations… saves its words to the first. "
                                    "Any other book can use them too.")
        choose = button("Choose…", tip="Choose this book's dictionaries and their order, and review them")
        choose.clicked.connect(lambda: self._choose_book_dicts(settings))
        row = QHBoxLayout()
        row.addWidget(self.dicts_label, 1)
        row.addWidget(choose)
        self._show_book_dicts()
        return row

    def _show_book_dicts(self):
        from pathlib import Path as _P
        names = [_P(d).stem for d in self.book_dicts]
        self.dicts_label.setText("<b>This book's dictionaries</b> (used by both its voices, ahead of their own): "
                                 + (", ".join(names) if names else "none yet. Pronunciations… makes one."))
        for editor in getattr(self, "voice_editors", {}).values():
            editor.show_book_dictionaries(self.book_dicts)

    def _take_new_dicts(self):
        """Dictionaries the book gained while this window was open (Pronunciations… made one): added to its list
        here, so saving the window keeps them."""
        from .. import dictionary_files as df
        self.book.sync()
        new = [d for d in self.book.dictionaries if not any(df.same(d, o) for o in self._dicts_at_open + self.book_dicts)]
        if new:
            self.book_dicts = new + self.book_dicts
            self._dicts_at_open += new
            self._show_book_dicts()

    def _choose_book_dicts(self, settings):
        from .. import dictionary_files as df
        from .dictpicker import DictionaryPickerDialog

        def review(path, chosen):
            from .pronunciation_dialog import PronunciationDialog
            role = "bridge" if self.book.audio_files else "narrator"
            editor = self.voice_editors.get(role)
            own = self.voice_own.get(role)
            profile = editor.profile() if editor is not None else None
            PronunciationDialog(self.book, settings, dialog, dictionary=path, role=role, profile=profile,
                                custom=bool(own and own.isChecked())).exec()
            self._take_new_dicts()          # a new dictionary made there is this book's at once

        dialog = DictionaryPickerDialog(
            self, df.files(settings), self.book_dicts, review=review,
            intro="Tick the dictionaries this book uses ahead of its voices' own, and put them in order: where a "
                  "word is in more than one, the one nearest the top wins. Pronunciations… adds words to the "
                  "first. Review… plays a dictionary's words with any voice.")
        dialog.setWindowTitle(f"{self.book.display_title}: dictionaries")
        if dialog.exec():
            self.book_dicts = dialog.chosen()
            self._show_book_dicts()

    def _app_voice(self, editor, own, role: str):
        from .. import voices
        editor.blockSignals(True)          # filling it in isn't an edit
        editor.set_profile(voices.profile(self.book, Settings.load(), role, own_voice=False, book_dictionaries=False))
        editor.blockSignals(False)
        own.setChecked(False)

    def _fill_audio(self):
        b = self.book
        b.refresh()
        if b.linked_epub:
            state = " (not found)" if b.epub is None else ""
            self.epub_label.setText(f"EPUB, linked{state}:\n{b.linked_epub['path']}")
        elif b.epub:
            self.epub_label.setText(f"EPUB, in the book folder:\n{b.epub.name}")
        elif b.linked_text:
            state = " (not found)" if b.text_source is None else ""
            self.epub_label.setText(f"Text (.txt/.md), linked{state}:\n{b.linked_text['path']}")
        elif b.text_source:
            self.epub_label.setText(f"Text (.txt/.md), in the book folder:\n{b.text_source}")
        else:
            self.epub_label.setText("No EPUB or text. Drop one (or a .txt/.md file or folder) on the book page "
                                    "to add it.")
        what = "text" if b.text_source or b.linked_text else "EPUB"
        self.extract_btn.setText(f"Re-extract chapters from the {what}")
        self.extract_btn.setEnabled(b.has_text)
        has = bool(b.epub or b.linked_epub or b.text_source or b.linked_text)
        self.replace_btn.setText(f"Replace {what}…" if has else "Add EPUB or text…")
        self.remove_btn.setText(f"Remove {what}…")
        self.remove_btn.setEnabled(has)
        self.remove_btn.setToolTip("The file itself is left alone" if b.linked_epub or b.linked_text else
                                   "Moves it to the Recycle Bin")
        self.divide_btn.setEnabled(b.epub is not None)

        files = b.audio_files
        linked = bool(b.linked_audio)
        self.audio.clear()
        for f in files:
            self.audio.addItem(b.file_ref(f) if not linked else str(f))
        many = len(files) > 1
        self.audio.setVisible(many)
        self.remove_audio.setVisible(many)
        self.remove_audio.setText("Remove selected from the book" if linked else "Delete selected audio files")
        self.remove_audio.setToolTip("The files themselves are left alone" if linked
                                     else "Moves them to the Recycle Bin")
        if b.missing:
            note = "Not found (moved, renamed, or on a drive that isn't connected):\n" + "\n".join(b.missing[:8])
        elif not files:
            note = "No audiobook. Drop an M4B, MP3s or a folder of audio on the book page."
        else:
            where = (f"linked, in {files[0].parent}" if linked else "in the book folder")
            note = (f"Audiobook, {where}: {files[0].name}" + (" (one file)" if not many else "")
                    if not many else
                    f"Audiobook, {where}: {len(files)} files. Select ones you don't need (credits, samples) "
                    + ("to remove them from the book." if linked else "to delete them."))
        if b.changed:
            note += "\n\n⚠ Changed since it was linked: " + ", ".join(Path(c).name for c in b.changed) + \
                    ". Timing made before the change may be off; re-abridge if playback doesn't match."
        self.audio_note.setText(note)
        self.locate_btn.setVisible(bool(b.missing))

    def _locate(self):
        from .locate import locate_missing
        root = Settings.load().root
        library = scan_library(root) if root else []
        if locate_missing(self, self.book, library):
            self._fill_audio()
            self.view.reload()
            self.view.changed.emit()

    def _reextract(self):
        if self.view.reextract():
            self._fill_audio()

    def _replace(self):
        if self.view.replace_epub():
            self._fill_audio()

    def _remove(self):
        if self.view.remove_epub():
            self._fill_audio()

    def _divide(self):
        if self.view.divide_chapters():
            self._fill_audio()

    def _delete_audio(self):
        files = [self.book.audio_files[i.row()] for i in self.audio.selectedIndexes()]
        if files and self.view.delete_audio(files):
            self._fill_audio()

    def _save(self):
        b = self.book
        b.genre, b.kind = (self.genre.currentData() or "nonfiction|").split("|")
        b.style = self.style.currentData() or ""
        v = self.keep.value()
        b.default_keep = 0 if v == 0 else max(10, v)
        b.instructions = self.instructions.toPlainText().strip()
        b.for_listening = self.listening.isChecked()
        if hasattr(self, "book_dicts"):
            self._take_new_dicts()
            b.dictionaries = list(self.book_dicts)
        for role, editor in self.voice_editors.items():
            if self.voice_own[role].isChecked():
                b.voices[role] = editor.profile()
            else:
                b.voices.pop(role, None)
        b.save_meta()
        self.skip_tab.apply()
        from .playback import refresh_skip_everywhere
        refresh_skip_everywhere()
        self.accept()

    def done(self, r):
        for e in getattr(self, "voice_editors", {}).values():
            e.shutdown()
        super().done(r)


def _ro_item(text: str, align=None, tip: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if align is not None:
        item.setTextAlignment(align)
    if tip:
        item.setToolTip(tip)
    return item


RIGHT = Qt.AlignRight | Qt.AlignVCenter
COL_NUM, COL_TITLE, COL_WORDS, COL_TARGET, COL_AUDIO, COL_ABR = range(6)


class BookView(QWidget):
    back = Signal()
    files_dropped = Signal(object, list)        # Book, [Path]
    open_summary = Signal(object)               # Book
    changed = Signal()                          # files were added/deleted
    play_chapter = Signal(object, object, str, bool)  # Book, Chapter, mode ("abridged"/"full"/"" = last used),
                                                      # start over

    def __init__(self, default_keep: int = 60):
        super().__init__()
        self.book: Book | None = None
        self.chapters: list[Chapter] = []
        self.app_keep = default_keep
        self._parts_key, self._parts = None, []
        self.thread: QThread | None = None
        self.worker: AbridgeWorker | None = None
        self.setAcceptDrops(True)
        from .queue_window import hub
        q = hub()
        q.chapter_done.connect(self._queue_chapter_done)
        q.progress.connect(self._queue_progress)
        q.job_done.connect(self._queue_job_done)

        # title row
        back = button("← Library")
        back.clicked.connect(self.back)
        self.title = QLabel()
        self.title.setObjectName("DetailTitle")
        self.title.setWordWrap(True)
        self.meta = QLabel()
        self.meta.setObjectName("Meta")
        self.meta.setWordWrap(True)
        self.meta.setTextFormat(Qt.RichText)
        self.meta.linkActivated.connect(lambda link: self.show_gaps() if link == "gaps" else self.show_book_pass())
        for lbl in (self.title, self.meta):
            lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # never forces the window wider
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(self.title)
        titles.addWidget(self.meta)
        top = QHBoxLayout()
        top.addWidget(back, 0, Qt.AlignTop)
        top.addSpacing(12)
        top.addLayout(titles, 1)

        # action row
        self.match_btn = button("Match text to audio", accent=True,
                                tip="Find every chapter in the audiobook, so it can be read along and abridged")
        self.match_btn.clicked.connect(self.match_all)
        # shown when a chapter is far too long: usually an EPUB whose table of contents stops early
        self.divide_btn = button("Divide long chapters…", accent=True)
        self.divide_btn.clicked.connect(self._offer_divide)
        self.divide_btn.hide()
        self._divide_declined: set = set()
        self.propose_btn = button("Propose targets…", tip="Claude reads the book and proposes a % per chapter")
        self.propose_btn.clicked.connect(self.propose_dialog)
        self.pron_btn = button("Pronunciations…", tip="Find the names and unusual words the voice would guess at "
                               "(in the bridges, chapters or summary) and have the AI fix how they're said, for "
                               "this book's pronunciation dictionary")
        self.pron_btn.clicked.connect(lambda: self.fix_pronunciations(None))
        self.abridge_btn = button("Abridge selected", accent=True)
        self.abridge_btn.clicked.connect(self.abridge_selected)
        self.narrate_btn = button("Make audiobook…", tip="Read this book aloud with the narrator voice "
                                  "(for a book without an audiobook)")
        self.narrate_btn.clicked.connect(self.narrate_dialog)
        self.play_btn = button("▶  Read && listen", accent=True)
        self.play_btn.clicked.connect(self.resume_book)
        self.summary_btn = button("✦  Summary")
        self.summary_btn.clicked.connect(self.summary)
        settings_btn = button("Book settings…", tip="Type, style, default target, instructions for Claude, files")
        settings_btn.clicked.connect(self.settings_dialog)
        folder_btn = button("Open folder")
        folder_btn.clicked.connect(lambda: self.book and open_path(self.book.folder))
        self.export_btn = button("Export EPUB…", tip="Save an EPUB with abridged, full or left-out chapters")
        self.export_btn.clicked.connect(self.export_dialog)
        self.export_audio_btn = button("Export audiobook…", tip="Save the audiobook with abridged, full or left-out "
                                       "chapters: a file per chapter, one file, or an M4B with chapter marks")
        self.export_audio_btn.clicked.connect(self.audiobook_dialog)
        # a book with only its text or only its audiobook: add the other here (or drop it on the page)
        self.add_epub_btn = button("Add EPUB…", tip="Add this book's EPUB (or its text as .txt or .md), to read "
                                   "along, abridge and summarize. You can also drop it on this page.")
        self.add_epub_btn.clicked.connect(lambda: self._add_files("epub"))
        self.add_audio_btn = button("Add audiobook…", tip="Add this book's audiobook files (an M4B, or the MP3s "
                                    "etc. of its parts), to listen along and abridge the audio. You can also drop "
                                    "them on this page.")
        self.add_audio_btn.clicked.connect(lambda: self._add_files("audio"))
        top.addWidget(self.add_epub_btn, 0, Qt.AlignTop)
        top.addWidget(self.add_audio_btn, 0, Qt.AlignTop)
        top.addWidget(self.export_btn, 0, Qt.AlignTop)
        top.addWidget(self.export_audio_btn, 0, Qt.AlignTop)
        top.addWidget(settings_btn, 0, Qt.AlignTop)
        top.addWidget(folder_btn, 0, Qt.AlignTop)
        actions = QHBoxLayout()
        for b in (self.match_btn, self.divide_btn, self.propose_btn, self.pron_btn, self.abridge_btn, self.narrate_btn, self.play_btn,
                  self.summary_btn):
            actions.addWidget(b)
        actions.addStretch(1)

        # the table
        t = self.table = QTableWidget(0, 6)
        t.setHorizontalHeaderLabels(["#", "Chapter", "Words", "Target", "Audio", "Abridged"])
        t.horizontalHeaderItem(COL_TARGET).setToolTip("Share of words to keep: ✎ set by you, ✦ proposed by Claude")
        t.horizontalHeaderItem(COL_AUDIO).setToolTip("The chapter's full audio. Double-click to play it unabridged.")
        t.horizontalHeaderItem(COL_ABR).setToolTip("The abridged version that plays (+N more versions). "
                                                   "Double-click to play it.")
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.ElideRight)
        header = t.horizontalHeader()
        for c in range(t.columnCount()):
            header.setSectionResizeMode(c, QHeaderView.Stretch if c == COL_TITLE else QHeaderView.ResizeToContents)
        t.doubleClicked.connect(self._double_clicked)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._chapter_menu)

        self.hint = QLabel("Read & listen carries on where you left off in the book (▸). Double-click a chapter to "
                           "resume that chapter: on Audio for the full one, on Abridged for the abridged one. "
                           "Right-click for targets and starting over; Delete removes extra chapters.")
        self.hint.setObjectName("DropHint")
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        # status strip
        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setWordWrap(True)                 # long messages wrap instead of running off the edge
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(160)
        self.bar.hide()
        self.stop_btn = button("Stop")
        self.stop_btn.clicked.connect(lambda: self.worker and self.worker.stop())
        self.stop_btn.hide()
        status = QHBoxLayout()
        status.addWidget(self.status, 1)
        status.addWidget(self.bar)
        status.addWidget(self.stop_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.addLayout(top)
        layout.addSpacing(6)
        layout.addLayout(actions)
        layout.addWidget(t, 1)
        layout.addWidget(self.hint)
        layout.addLayout(status)

        QShortcut(QKeySequence.Delete, t, self.delete_selected_chapters)

    # ------------------------------------------------------------ loading
    def show_book(self, book: Book):
        self.book = book
        self.status.clear()
        self.reload()

    def set_app_keep(self, keep: int):
        self.app_keep = keep
        if self.book:
            self._load_chapters()

    @property
    def default_keep(self) -> int:
        return (self.book.default_keep if self.book else 0) or self.app_keep

    def reload(self):
        book = self.book
        if not book:
            return
        book.refresh()
        self.title.setText(book.display_title)
        bm = book.store.book_map()
        gaps = book.store.gap_count() if book.audio_files else 0
        extras = [styles.type_name(book.genre, book.kind)]
        if book.style:
            extras.append(book.style)
        if book.instructions:
            extras.append("your instructions")
        from html import escape
        accent = th.current().accent
        self.meta.setText(" · ".join(x if x.startswith("<a ") else escape(x) for x in [
            book.author,
            book.source_name or "no EPUB",
            (book.audio_summary() or "no audiobook") + (" (linked)" if book.is_linked else ""),
            book.length_text() if book.audio_files else "",
            f"⚠ {len(book.missing)} linked file(s) not found: see Book settings" if book.missing else "",
            ", ".join(extras),
            (f'<a href="bookpass" style="color:{accent}">book pass: {bm["overall"]}% overall</a>' if bm else ""),
            (f'<a href="gaps" style="color:{accent}">unmatched audio: {gaps}</a>' if gaps else ""),
            book.store.usage_summary(),
        ] if x))
        tip = [book.epub.name if book.epub else str(book.text_source or "")]
        if bm:
            tip.append("Click “book pass” to read Claude's explanation.")
        if book.instructions:
            tip.append(f"Your instructions: {book.instructions}")
        self.meta.setToolTip("\n\n".join(x for x in tip if x))
        self._load_chapters()
        self._update_resume_tip()
        self.narrate_btn.setVisible(not book.audio_files and bool(self.chapters))
        self.pron_btn.setVisible(bool(self.chapters) and not bridge_audio.unavailable())
        self.export_btn.setVisible(book.epub is not None)        # an abridged copy of the EPUB
        self.add_epub_btn.setVisible(not book.has_text)
        self.add_audio_btn.setVisible(not book.audio_files)
        self._update_buttons()

    def _add_files(self, kind: str):
        """Pick the book's EPUB (or text) or its audiobook files, and add them as if dropped on the page."""
        if not self.book:
            return
        from ..audio import AUDIO_EXTS
        if kind == "epub":
            files, _ = QFileDialog.getOpenFileNames(self, f"Add the EPUB of {self.book.display_title}", "",
                                                    "EPUB or text (*.epub *.txt *.md);;EPUB (*.epub)")
        else:
            globs = " ".join(f"*{e}" for e in sorted(AUDIO_EXTS))
            files, _ = QFileDialog.getOpenFileNames(self, f"Add the audiobook of {self.book.display_title}", "",
                                                    f"Audio ({globs})")
        if files:
            self.files_dropped.emit(self.book, [Path(f) for f in files])

    def _update_buttons(self):
        book = self.book
        try:
            self.match_btn.setVisible(book.store.needs_matching())
        except OSError:
            self.match_btn.hide()
        made = summary.exists(book)
        self.summary_btn.setVisible(made or bool(self.chapters))
        n = 0 if made else summary.started(book)
        story = book.genre == "fiction"
        self.summary_btn.setText("✦  Recap" if story else "✦  Summary")
        self.summary_btn.setToolTip(
            "Open the recap of the story so far" if story and made else
            "Make a recap of the story that gives nothing away beyond where you've read" if story else
            "Open the summary of this book's ideas" if made else
            f"Carry on making the summary of this book's ideas ({n} chapters read so far)" if n else
            "Make a summary of this book's ideas, with excerpts in the author's words")
        self.summary_btn.setProperty("accent", made)
        restyle(self.summary_btn)

    def summary(self):
        """Open the book's summary, or offer to make one."""
        if not self.book:
            return
        if summary.exists(self.book):
            self.open_summary.emit(self.book)
        else:
            self.make_summary()

    def make_summary(self):
        if not self.book or self.thread:
            return
        if not summary.reads(self.book):
            self.status.setText("This book has no chapters to summarize.")
            return
        from .summary_view import SummaryDialog, SummaryWorker
        dlg = SummaryDialog(self.book, self)
        if dlg.exec() == QDialog.Accepted:
            from .. import booknotes
            from .note_marks import warn
            if not warn(self, booknotes.on_summary(self.book, dlg.what.currentData()), "the summary's writing"):
                return
            if dlg.kind.currentData() != self.book.genre:
                self.book.genre = dlg.kind.currentData()
                self.book.save_meta()
                self.reload()
            if dlg.speak.isChecked():
                from .. import paid_voice
                from .paid_question import confirm
                info = paid_voice.engine(self.book, Settings.load(), "narrator")
                chars = getattr(dlg, "summary_words", 0) * paid_voice.CHARS_PER_WORD
                if not confirm(self, info, chars, "Narrating the summary once it's written"):
                    return
            self._run(SummaryWorker(self.book, dlg.options(), dlg.fresh(), dlg.speak.isChecked(),
                                    dlg.what.currentData()))

    def _book_resume(self) -> tuple[Chapter, str, float] | None:
        """Where the book was left off: (chapter, mode, seconds), or None if it was never played."""
        store = self.book.store
        stem = store.last_chapter()
        ch = next((c for c in self.chapters if c.path.stem == stem), None)
        if ch is None:
            return None
        mode = store.last_mode() or store.chapter_mode(ch) or "abridged"
        if mode == "abridged" and store.active(ch) is None:
            mode = "full"
        key = "full" if mode == "full" else f"keep{store.active(ch)}"
        if mode != "full" and Settings.load().bridge_mode == "voice" \
                and bridge_audio.clips(self.book, ch, store.active(ch)) is not None:
            key += "+voice"
        return ch, mode, store.position(ch, key) or 0.0

    def _update_resume_tip(self):
        r = self._book_resume()
        if r:
            ch, mode, pos = r
            at = "" if self.book.store.reading_place(ch) is not None and not pos else f", at {format_duration(pos)}"
            self.play_btn.setToolTip(f"Resume the book: {ch.title}, {mode}{at}")
        else:
            self.play_btn.setToolTip("Start the book (or the selected chapter) in the player")

    def resume_book(self):
        """Read & listen: carry on where the book was left off."""
        r = self._book_resume()
        if r:
            self.play_chapter.emit(self.book, r[0], r[1], False)
            return
        sel = self._selected_chapters() or self.chapters[:1]
        if sel:
            self.play_chapter.emit(self.book, sel[0], "", False)

    def _audio_parts(self):
        """The audiobook's parts (files, or chapters inside one file); cached while the files don't change."""
        key = tuple(self.book.audio_files)
        if key != self._parts_key:
            self._parts_key, self._parts = key, (audio_parts(list(key)) if key else [])
        return self._parts

    def _chapter_audio(self, ch: Chapter, parts) -> tuple[float | None, str]:
        """(seconds, tooltip) for a chapter's full audio: from its alignment, else by matching titles."""
        files = self.book.audio_files
        if self.book.store.no_audio(ch):
            return None, ""
        al = self.book.store.alignment(ch)
        if al:
            span = al.span
            how = "narrated by AbridgeIt" if al.method.startswith("tts") else "matched to the text"
            if al.method.endswith(":abridged"):
                how += ", abridged text only"
        else:
            span = None
            if len(parts) > 1:
                try:
                    md = ch.path.read_text(encoding="utf-8")
                    headings = [p.text for p in paragraphs(md) if p.kind == "heading"]
                except OSError:
                    headings = []
                span = locate.by_title(ch.title, headings, parts, files)
            how = "found by chapter title; not matched to the text yet"
        if not span:
            return None, ""
        where = ", ".join(f"{Path(al.files[s.file]).name if al else files[s.file].name} "
                          f"{format_duration(s.start)}–{format_duration(s.end)}" for s in span)
        return sum(s.end - s.start for s in span), f"{where} ({how})"

    def _load_chapters(self):
        selected = {c.path for c in self._selected_chapters()}
        self.chapters = self.book.chapters()
        store = self.book.store
        parts = self._audio_parts()
        audio: list[tuple[float | None, str]] = []
        words: list[int] = []
        muted = self.palette().placeholderText()
        t = self.table
        t.setRowCount(len(self.chapters))
        for row, ch in enumerate(self.chapters):
            last = ch.path.stem == store.last_chapter()
            t.setItem(row, COL_NUM, _ro_item(("▸ " if last else "") + ch.number, tip="Where you left off" if last else ""))
            t.setItem(row, COL_TITLE, _ro_item(ch.title, tip=ch.title))
            t.setItem(row, COL_WORDS, _ro_item(f"{ch.words():,}", RIGHT))

            target = store.target(ch)
            if target:
                manual = target.get("source") == "manual"
                item = _ro_item(f"{target['keep']}% {'✎' if manual else '✦'}", Qt.AlignCenter,
                                "Set by you" if manual else f"Claude: {target.get('reason', '')}")
            else:
                item = _ro_item(f"({self.default_keep}%)", Qt.AlignCenter, "No target: uses the book's default")
                item.setForeground(muted)
            t.setItem(row, COL_TARGET, item)

            audio.append(self._chapter_audio(ch, parts))

            t.setItem(row, COL_ABR, self._abridged_item(ch))
            words.append(ch.words())
            if ch.path in selected:
                t.selectRow(row)
        self._fill_audio_column(audio, words, sum(p.length for p in parts))
        self._update_divide(words)
        if not self.chapters:
            self.status.setText("No chapters. Drop an EPUB, or .txt/.md text, on this window to add it."
                                if not self.book.has_text else "No chapters left. Book settings can extract them again.")

    def _fill_audio_column(self, audio: list[tuple[float | None, str]], words: list[int], total: float):
        """Known lengths as they are; the rest estimated from each chapter's share of the words in the
        audio not yet accounted for (the audio files are parts, not chapters, so nothing says where a
        chapter is until it's matched to the text)."""
        store, muted = self.book.store, self.palette().placeholderText()
        skipped = {}                # stem: why ("chosen", or why it's suggested)
        queued: set[str] = set()    # waiting on the narration queue
        if not self.book.audio_files:
            from .queue_window import hub
            queued = set(hub().queue.waiting_for(self.book.folder))
            from .narrate_dialog import choice
            saved = store._state().get("narrate_choices", {})
            for ch in self.chapters:
                c, why = choice(self.book, ch, saved)
                if c == "skip":
                    skipped[ch.path.stem] = why or "chosen"
        known = sum(sec for sec, _ in audio if sec)
        unknown_words = sum(w for ch, (sec, _), w in zip(self.chapters, audio, words)
                            if not sec and not store.no_audio(ch))
        rate = max(0.0, total - known) / unknown_words if unknown_words and total else 0.0
        for row, ((sec, tip), w) in enumerate(zip(audio, words)):
            ch = self.chapters[row]
            if store.no_audio(ch):
                item = _ro_item("no audio", RIGHT, "Marked as not narrated: it isn't looked for in the audiobook, "
                                "and can be read and abridged as text. Right-click → No audio to unmark it.")
                item.setForeground(muted)
            elif not self.book.audio_files and not sec and ch.path.stem in queued:
                item = _ro_item("queued", RIGHT, "Waiting on the narration queue (Queue & Log in the library)")
                item.setForeground(muted)
            elif not self.book.audio_files and not sec and skipped.get(ch.path.stem):
                item = _ro_item("not narrated", RIGHT, "Left out of the audiobook AbridgeIt makes"
                                + (f" ({skipped[ch.path.stem]})" if skipped[ch.path.stem] != "chosen" else "")
                                + ". Right-click → Don't narrate to narrate it.")
                item.setForeground(muted)
            elif sec:
                item = _ro_item(format_duration(sec), RIGHT, tip)
                if not store.alignment(ch):
                    item.setForeground(muted)
            elif rate and w:
                item = _ro_item("≈ " + format_duration(w * rate), RIGHT,
                                "Estimated from the chapter's share of the book's words: the audiobook's files "
                                "aren't split by chapter, so its exact place is found when the chapter is "
                                "abridged or matched to the audio. Right-click → Match every chapter to the "
                                "audio finds them all at once (it transcribes the audiobook once). Chapters "
                                "the narrator skips, like an index, won't be found.")
                item.setForeground(muted)
            else:
                item = _ro_item("—", RIGHT, "" if total else "No audio yet: Make audiobook… reads the book aloud.")
                item.setForeground(muted)
            self.table.setItem(row, COL_AUDIO, item)

    def _abridged_item(self, ch: Chapter) -> QTableWidgetItem:
        store = self.book.store
        active = store.active(ch)
        keeps = store.versions(ch)
        v = store.version(ch, active) if active is not None else None
        if not v:
            return _ro_item("", Qt.AlignCenter)
        share = v.words_kept / max(1, v.words_total)
        text = f"{format_duration(v.seconds)} · {share:.0%}" if v.segments and not store.no_audio(ch) else f"{share:.0%}"
        if v.issues:
            text = "⚠ " + text
        if len(keeps) > 1:
            text += f"  +{len(keeps) - 1}"
        voiced = v.bridges and bridge_audio.clips(self.book, ch, v.keep_percent) is not None
        if voiced:
            text = "🔊 " + text
        tip = [f"{'Shows' if store.no_audio(ch) else 'Plays'} the {v.keep_percent}% version: kept {v.words_kept:,} of {v.words_total:,} words, "
               f"{len(v.segments)} parts, {len(v.bridges)} bridges, {v.style or 'style ?'}"
               + (f", {styles.type_name(v.genre, v.kind).lower()}" if v.genre else "") + "."]
        if len(keeps) > 1:
            tip.append("Other versions: " + ", ".join(f"{k}%" for k in keeps if k != active)
                       + " (switch in the player)")
        if v.bridges:
            tip.append("🔊 Bridges are spoken." if voiced else
                       "Bridges aren't spoken yet: right-click → Create TTS bridges.")
        if v.instructions:
            tip.append(f"Your instructions: {v.instructions}")
        if v.issues:
            tip.append("Rules still broken:\n" + "\n".join(f"⚠ {i}" for i in v.issues))
        return _ro_item(text, RIGHT, "\n\n".join(tip))

    # ------------------------------------------------------------ chapters
    def _selected_chapters(self) -> list[Chapter]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.chapters[r] for r in rows if r < len(self.chapters)]

    def _double_clicked(self, index):
        if 0 <= index.row() < len(self.chapters):
            mode = {COL_AUDIO: "full", COL_ABR: "abridged"}.get(index.column(), "")
            self.play_chapter.emit(self.book, self.chapters[index.row()], mode, False)

    def _play_selected(self, mode: str = "", start_over: bool = False):
        sel = self._selected_chapters()
        if sel:
            self.play_chapter.emit(self.book, sel[0], mode, start_over)
        else:
            self.status.setText("Select a chapter to read and listen to.")

    def _chapter_menu(self, pos):
        sel = self._selected_chapters()
        if not sel:
            return
        menu = QMenu(self)
        menu.addAction("Resume playback", lambda: self._play_selected())
        has_abr = self.book.store.active(sel[0]) is not None
        menu.addAction("Resume abridged", lambda: self._play_selected("abridged")).setEnabled(has_abr)
        menu.addAction("Resume full", lambda: self._play_selected("full"))
        menu.addAction("Start chapter over", lambda: self._play_selected(start_over=True))
        menu.addSeparator()
        menu.addAction("Abridge to target", self.abridge_selected)
        if self.book.audio_files:
            menu.addAction("Match text to audio only", self.match_selected).setEnabled(
                any(not self.book.store.no_audio(c) for c in sel))
            menu.addAction("Match every chapter to the audio", self.match_all)
            menu.addAction("Unmatched audio…", self.show_gaps)
        else:
            why_not = bridge_audio.unavailable()
            full = menu.addAction(f"Narrate {self._n(sel)}", lambda: self.narrate_selected("full"))
            full.setToolTip("Read the whole chapter aloud with the narrator voice")
            full.setEnabled(not why_not)
            abr = menu.addAction(f"Narrate {self._n(sel)}, abridged", lambda: self.narrate_selected("abridged"))
            abr.setToolTip("Read only the kept text aloud, with the spoken bridges")
            abr.setEnabled(not why_not and any(self.book.store.active(c) is not None for c in sel))
            menu.addAction("Make audiobook…", self.narrate_dialog).setEnabled(not why_not)
            prep = menu.addAction("Prepare for TTS…", self.prepare_tts)
            prep.setToolTip("Check how the voice says Roman numerals, units, fractions and symbols in the "
                            "chapters it narrates")
        speak = menu.addAction("Create TTS bridges", self.speak_selected)
        speak.setToolTip("Make (or remake) the spoken bridges with the bridge voice from Settings")
        why = bridge_audio.unavailable()
        speak.setEnabled(not why and any(self.book.store.active(c) is not None
                                          and not self.book.store.no_audio(c) for c in sel))
        fix = menu.addAction("Fix pronunciations…", lambda: self.fix_pronunciations(sel))
        fix.setToolTip("Find the words in these chapters (their bridges, for a book with an audiobook) the voice "
                       "doesn't know, and have the AI fix the ones it would say wrong")
        fix.setEnabled(not why)
        menu.addSeparator()
        menu.addAction(f"Set target % for {len(sel)} chapter(s)…", self.set_target_dialog)
        menu.addAction("Clear target", lambda: self._set_targets(sel, None))
        menu.addSeparator()
        menu.addAction("Open text in editor", lambda: open_path(sel[0].path))
        abr = self.book.store.active_markdown(sel[0])
        if abr and abr.exists():
            menu.addAction("Open abridged text in editor", lambda: open_path(abr))
        menu.addAction("Prompts used…", lambda: self.show_prompts(sel[0])).setToolTip(
            "What Claude was asked for this chapter's abridged version, and for Propose targets")
        menu.addAction("Show in Explorer", lambda: show_in_explorer(sel[0].path))
        menu.addSeparator()
        if self.book.audio_files:
            marked = all(self.book.store.no_audio(c) for c in sel)
            mute = menu.addAction("No audio", lambda: self.set_no_audio(sel, not marked))
            mute.setCheckable(True)
            mute.setChecked(marked)
        else:                       # no audiobook: AbridgeIt narrates it
            from .narrate_dialog import choice
            skipped = all(choice(self.book, c)[0] == "skip" for c in sel)
            dont = menu.addAction("Don't narrate", lambda: self.set_skipped(sel, not skipped))
            dont.setCheckable(True)
            dont.setChecked(skipped)
            dont.setToolTip("Leave these chapters out of the audiobook AbridgeIt makes (they can still be read)")
        menu.addAction(f"Delete {len(sel)} chapter(s)", self.delete_selected_chapters)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    @staticmethod
    def _n(chapters: list) -> str:
        return "this chapter" if len(chapters) == 1 else f"{len(chapters)} chapters"

    def set_skipped(self, chapters: list[Chapter], value: bool):
        """Leave chapters out of the audiobook AbridgeIt narrates (or put them back)."""
        from .narrate_dialog import set_choices
        set_choices(self.book, chapters, "skip" if value else None)
        self._load_chapters()
        self.status.setText(f"{self._n(chapters).capitalize()} won't be narrated." if value else
                            f"{self._n(chapters).capitalize()} will be narrated.")

    def prepare_tts(self):
        """Review how the voice says what it would read wrong: the book's spoken forms."""
        if not self.book:
            return
        from .narrate_dialog import choice
        from .prepare_dialog import PrepareDialog
        chapters = [c for c in self.chapters if choice(self.book, c)[0] != "skip"]
        if not chapters:
            self.status.setText("No chapter is narrated: right-click → Don't narrate to change that.")
            return
        PrepareDialog(self.book, chapters, self).exec()

    def narrate_selected(self, mode: str):
        """Narrate the selected chapters now (abridged: those that are abridged)."""
        if not self.book:
            return
        why = bridge_audio.unavailable()
        if why:
            QMessageBox.information(self, "Narrate", why)
            return
        sel = self._selected_chapters()
        if mode == "abridged":
            sel = [c for c in sel if self.book.store.active(c) is not None]
        if sel:
            self._queue([(c, mode) for c in sel], Settings.load())

    def set_no_audio(self, chapters: list[Chapter], value: bool):
        """Mark chapters as not narrated (or unmark them); their text and any timing are kept."""
        self.book.store.set_no_audio(chapters, value)
        self._load_chapters()
        self.status.setText(f"{len(chapters)} chapter(s) marked as having no audio." if value else
                            f"{len(chapters)} chapter(s) may be looked for in the audio again.")
        self.changed.emit()
        if not value:           # versions made as text alone meanwhile get their audio
            store = self.book.store
            unvoiced = [c for c in chapters if store.alignment(c)
                        and any(not store.version(c, k).segments for k in store.versions(c))]
            self._start_worker(unvoiced, None)

    def show_gaps(self):
        """Look for audio without text and list it."""
        if not self.book or self.thread:
            return
        if not any(self.book.store.alignment(c) for c in self.chapters):
            self.status.setText("No chapter is matched to the audio yet.")
            return
        self._run(GapWorker(self.book))

    def match_selected(self):
        self._start_worker([c for c in self._selected_chapters() if not self.book.store.no_audio(c)], None)

    def delete_selected_chapters(self):
        sel = self._selected_chapters()
        if not sel:
            return
        names = "\n".join(f"  {c.path.stem}" for c in sel[:12]) + ("\n  …" if len(sel) > 12 else "")
        if QMessageBox.question(self, "Delete chapters",
                                f"Move {len(sel)} chapter file(s) to the Recycle Bin?\n\n{names}") \
                != QMessageBox.Yes:
            return
        paths = []
        for c in sel:
            paths += [c.path, self.book.store.chapter_dir(c)]
        trash(paths)
        self.reload()
        self.changed.emit()

    # ------------------------------------------------------------ book settings & files
    def export_dialog(self):
        if not self.book:
            return
        if not self.book.epub:
            self.status.setText("This book has no EPUB to export.")
            return
        from .export_dialog import ExportDialog
        ExportDialog(self.book, Settings.load(), self).exec()

    def audiobook_dialog(self):
        if not self.book:
            return
        from .. import audiobook_export
        if not audiobook_export.has_audio(self.book):
            self.status.setText("This book has no audiobook to export: Make audiobook… narrates it.")
            return
        from .audiobook_dialog import AudiobookDialog
        from .common import app_settings
        AudiobookDialog(self.book, app_settings(Settings.load()), self).exec()     # it remembers your choices

    def settings_dialog(self, tab: str = ""):
        if not self.book:
            return
        dlg = BookSettingsDialog(self.book, self.app_keep, self)
        for i in range(dlg.tabs.count()):
            if dlg.tabs.tabText(i) == tab:
                dlg.tabs.setCurrentIndex(i)
        if dlg.exec() == QDialog.Accepted:
            self.reload()

    def _update_divide(self, words: list[int]):
        """Offer Divide long chapters when an EPUB's chapter looks like several run together (books extracted
        before chapters were divided on their own, or whose table of contents stops early): divide.runaway."""
        from ..divide import runaway
        b = self.book
        offer = b and b.epub and not b.divided and b.folder not in self._divide_declined
        found = runaway([(ch.title, w) for ch, w in zip(self.chapters, words)]) if offer else []
        long = [(self.chapters[i], words[i]) for i in found]
        self.divide_btn.setVisible(bool(long))
        if long:
            ch, w = max(long, key=lambda x: x[1])
            more = f" (and {len(long) - 1} more)" if len(long) > 1 else ""
            self.divide_btn.setToolTip(
                f"“{ch.title}” has {w:,} words{more}: the EPUB's table of contents probably stops early, so the "
                "rest of the book ran into it. This finds its chapters from the headings and shows them before "
                "changing anything (also in Book settings → Files).")

    def _offer_divide(self):
        if not self.divide_chapters() and self.book:
            self._divide_declined.add(self.book.folder)        # not asked again until the app restarts
            self.divide_btn.hide()

    def divide_chapters(self) -> bool:
        """Offer to divide a book's far too long chapters, showing the new chapters first."""
        from ..epub import read_chunks, word_count
        if not self.book or not self.book.epub:
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            now, new = read_chunks(self.book.epub), read_chunks(self.book.epub, True)
        except Exception as exc:
            now = new = []
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if not new:
            QMessageBox.warning(self, "Divide long chapters", error)
            return False
        if self.book.divided or len(new) == len(now):
            QMessageBox.information(self, "Divide long chapters", "This book's chapters were already divided." if
                                    self.book.divided else "No chapter of this book is long enough to need dividing.")
            return False
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Divide long chapters: {self.book.display_title}")
        note = QLabel(f"{len(now)} chapters would become {len(new)}. The chapters' timing and abridged versions, and any "
                      "edits to the chapter files, go to the Recycle Bin; the book's transcript is kept. Chapter targets, "
                      "saved places and any summary or recap belong to the old chapters and would need making again.")
        note.setWordWrap(True)
        table = QTableWidget(len(new), 2)
        table.setHorizontalHeaderLabels(["New chapter", "Words"])
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, c in enumerate(new):
            table.setItem(row, 0, QTableWidgetItem(c.title))
            n = QTableWidgetItem(f"{word_count(c.text):,}")
            n.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, 1, n)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("Divide", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(note)
        lay.addWidget(table, 1)
        lay.addWidget(buttons)
        dlg.resize(560, 560)
        return dlg.exec() == QDialog.Accepted and self.reextract(divide=True)

    def reextract(self, divide: bool | None = None) -> bool:
        if not self.book or not self.book.has_text:
            return False
        if not divide and self.chapters and QMessageBox.question(
                self, "Re-extract chapters",
                f"Replace the chapter files with a fresh extraction from the {self.book.source_name}?\n\n"
                "The current chapter files (including any you edited), and the chapters' timing and "
                "abridged versions, go to the Recycle Bin. Transcripts are kept, so matching the audio "
                "again is quick.") != QMessageBox.Yes:
            return False
        try:
            n = len(self.book.extract_chapters(replace=True, divide=divide))
            self.status.setText(f"Extracted {n} chapters.")
        except Exception as exc:
            QMessageBox.warning(self, "Extraction failed", str(exc))
        self.reload()
        self.changed.emit()
        return True

    def _epub_goes(self, title: str, question: str) -> bool:
        """Say what goes with the book's EPUB, and ask."""
        b = self.book
        if self.thread:
            QMessageBox.information(self, title, "Wait for the work in progress to finish, or stop it, first.")
            return False
        gone = []
        if b.epub and not b.linked_epub:
            gone.append("the EPUB in the book's folder")
        if b.text_source and not b.linked_text:
            gone.append("the text in the book's folder")
        if self.chapters:
            gone.append(f"the {len(self.chapters)} chapter files (including any you edited)")
        if any((b.store.root / "chapters").glob("*")):
            n = b.abridged_count()
            gone.append("the chapters' timing, narration and abridged versions" + (f" ({n})" if n else ""))
        if (b.store.root / "summary").exists():
            gone.append("the recap" if b.genre == "fiction" else "the summary")
        text = question
        if gone:
            text += ("\n\nThese go to the Recycle Bin:\n" + "\n".join(f"  • {x}" for x in gone)
                     + "\n\nYour places, targets and No audio marks are cleared too.")
        if b.linked_epub or b.linked_text:
            text += f"\n\nThe linked {b.source_name or 'file'} itself is left where it is."
        if b.audio_files:
            text += "\n\nThe audiobook and its transcript stay, so matching again is quick."
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    def replace_epub(self) -> bool:
        if not self.book:
            return False
        b = self.book
        had = b.epub or b.linked_epub or b.text_source or b.linked_text
        link = b.linked_epub or b.linked_text
        start = str(Path(link["path"]).parent) if link else ""
        f, _ = QFileDialog.getOpenFileName(self, f"EPUB or text for {b.display_title}", start,
                                           "Book text (*.epub *.txt *.md);;EPUB (*.epub);;Text (*.txt *.md)")
        if not f or (had and not self._epub_goes(f"Replace {b.source_name or 'EPUB'}",
                                                 f"Use {Path(f).name} for this book instead?")):
            return False
        error = ""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = self.book.replace_epub(Path(f), Settings.load().import_mode)
            self.status.setText(f"Extracted {n} chapters."
                                + (" Next: match every chapter to the audio." if self.book.audio_files else ""))
        except Exception as exc:
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, "Not replaced", error)
        self.reload()
        self.changed.emit()
        return True

    def remove_epub(self) -> bool:
        what = self.book.source_name if self.book else ""
        if not self.book or not self._epub_goes(f"Remove {what or 'EPUB'}", f"Remove this book's {what or 'EPUB'}?"):
            return False
        try:
            self.book.remove_epub()
        except Exception as exc:
            QMessageBox.warning(self, "EPUB not removed", str(exc))
        self.reload()
        self.changed.emit()
        return True

    def delete_audio(self, files: list[Path]) -> bool:
        names = "\n".join(f"  {f.name}" for f in files[:12]) + ("\n  …" if len(files) > 12 else "")
        if self.book.linked_audio:
            if QMessageBox.question(self, "Remove audio files",
                                    f"Stop using {len(files)} audio file(s) in this book?\n"
                                    f"The files themselves are left where they are.\n\n{names}") \
                    != QMessageBox.Yes:
                return False
            self.book.unlink_audio(files)
            self.reload()
            self.changed.emit()
            return True
        if QMessageBox.question(self, "Delete audio files",
                                f"Move {len(files)} audio file(s) to the Recycle Bin?\n\n{names}") \
                != QMessageBox.Yes:
            return False
        trash(files)
        self.reload()
        self.changed.emit()
        return True

    # ------------------------------------------------------------ abridging
    def abridge_selected(self):
        sel = self._selected_chapters()
        if not sel:
            self.status.setText("Select one or more chapters to abridge.")
            return
        keeps = {c.path.stem: pipeline.chapter_keep(self.book, c, self.app_keep) for c in sel}
        existing = [c for c in sel if keeps[c.path.stem] in self.book.store.versions(c)]
        if existing and QMessageBox.question(
                self, "Replace versions",
                f"{len(existing)} of the selected chapters already have a version at their target. "
                "Make those again?") != QMessageBox.Yes:
            return
        from .. import booknotes
        from .note_marks import warn
        if not warn(self, booknotes.on_bridges(self.book, {c.path.stem: keeps[c.path.stem] for c in existing}),
                    "the bridges of these chapters"):
            return
        self._start_worker(sel, keeps)

    def _start_worker(self, sel: list[Chapter], keeps: dict[str, int] | None, speak_only: bool = False):
        if self.thread or not sel:
            return
        worker = AbridgeWorker(self.book, sel, keeps, Settings.load(), speak_only)
        if worker.speak and not self._bridges_paid_ok(worker):
            return
        self._run(worker)

    def _bridges_paid_ok(self, worker: AbridgeWorker) -> bool:
        """With a bridge voice that charges: ask first, with the month so far and the bridges' share."""
        from .. import paid_voice
        from .paid_question import confirm
        info = paid_voice.engine(self.book, worker.settings, "bridge")
        if info is None:
            return True
        st = self.book.store
        chars = sum(paid_voice.bridge_chars(self.book, ch, st.active(ch) if worker.speak_only else None,
                                            worker.settings)
                    for ch in worker.chapters if not st.no_audio(ch))
        n = len(worker.chapters)
        what = f"“{worker.chapters[0].title}”" if n == 1 else f"{n} chapters"
        return confirm(self, info, chars, f"Speaking the bridges of {what}"
                       + ("" if worker.speak_only else " (once they're written: a guess)"))

    def narrate_dialog(self):
        if not self.book:
            return
        from .. import bridge_audio as ba
        why = ba.unavailable()
        if why:
            QMessageBox.information(self, "Make audiobook", why)
            return
        from .narrate_dialog import NarrateDialog
        s = Settings.load()
        dlg = NarrateDialog(self.book, s, self)
        if dlg.exec() == QDialog.Accepted and dlg.chosen():
            self._queue(dlg.chosen(), s)

    def _queue(self, jobs: list[tuple[Chapter, str]], settings: Settings) -> bool:
        """Put chapters on the narration queue (after saying the price, for a voice that charges) and start it."""
        from .. import narrate_queue as nq
        from .queue_window import hub
        from .paid_question import confirm
        n = len(jobs)
        what = f"“{jobs[0][0].title}”" if n == 1 else f"{n} chapters"
        cost = nq.estimate(self.book, jobs, settings)
        if cost and not confirm(self, *cost, f"Narrating {what}"):
            return False
        q = hub()
        job, new = q.add(self.book, jobs)
        q.start()
        self.status.setText(f"{what} queued for narrating (Queue & Log in the library shows it)."
                            if q.running or q.queue.pending() else f"{what} queued.")
        self._load_chapters()
        return True

    def _mine(self, folder: str) -> bool:
        return self.book is not None and Path(folder) == self.book.folder

    def _queue_progress(self, folder: str, msg: str, frac: float):
        if self._mine(folder) and not self.thread:
            self.status.setText(f"Narrating {msg}")
            self.bar.setValue(int(frac * 100))
            self.bar.show()

    def _queue_chapter_done(self, folder: str, stem: str):
        if self._mine(folder):
            self._load_chapters()

    def _queue_job_done(self, folder: str):
        if self._mine(folder) and not self.thread:
            self.bar.hide()
            self.status.setText("Narration finished (Queue & Log has the details).")
            self.reload()

    def match_all(self):
        """Find every chapter in the audiobook (and time its sentences), so each shows its real length
        and can be read and listened to. With audio not split by chapter, this transcribes it once."""
        if not self.book:
            return
        store = self.book.store
        todo = [c for c in self.chapters if not (store.chapter_dir(c) / "alignment.json").exists()
                and not store.no_audio(c)]
        parts = self._audio_parts() if self.book.audio_files else []
        better = [c for c in self.chapters if c not in todo and not store.no_audio(c)
                  and (pipeline.found_better(self.book, c, parts) or pipeline.swallows_others(self.book, c))]
        if better and not self.thread:
            names = "\n".join(f"  {c.title}" for c in better[:12]) + ("\n  …" if len(better) > 12 else "")
            answer = QMessageBox.question(
                self, "Match again",
                f"{len(better)} chapter(s) were matched to too little of the audio (for example a chapter the "
                f"audiobook splits into Part One and Part Two), or to too much (audio that's other chapters'):\n\n{names}\n\n"
                "Match them again too? Their old timing goes to the Recycle Bin.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if answer == QMessageBox.Cancel:
                return
            if answer == QMessageBox.Yes:
                trash([store.chapter_dir(c) / "alignment.json" for c in better])
                todo = [c for c in self.chapters if c in todo or c in better]
        if not todo:
            store.set_matched_all()
            self.status.setText("Every chapter is already matched to the audio.")
            self.changed.emit()
            return
        if not self.book.audio_files:
            self.status.setText("This book has no audiobook.")
            return
        if self.thread:
            return
        worker = AbridgeWorker(self.book, todo, None, Settings.load())
        worker.mark_all = True
        self._run(worker)

    def fix_pronunciations(self, chapters: list | None = None):
        """The words the voice would guess at (bridges, chapter text or summary): the AI's fixes, checked, into
        one of the dictionaries (Save to). chapters: the ones to look in (else all)."""
        if not self.book or self.thread:
            return
        from .. import bridge_words, voices
        s = Settings.load()
        why = bridge_words.supported(voices.profile(self.book, s, "narrator"))
        if why:
            QMessageBox.information(self, "Pronunciations", why)
            return
        from .pronunciation_dialog import PronunciationDialog
        dlg = PronunciationDialog(self.book, s, self, chapters=chapters)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.respeak:
            self._start_worker(dlg.respeak, None, speak_only=True)
        elif dlg.renarrate:
            self._queue(dlg.renarrate, s)

    def speak_selected(self):
        sel = [c for c in self._selected_chapters() if self.book.store.active(c) is not None
               and not self.book.store.no_audio(c)]
        if sel:
            self._start_worker(sel, None, speak_only=True)

    @staticmethod
    def _job_name(worker) -> str:
        """What a book-page job is, for the log."""
        kind = type(worker).__name__
        if kind == "AbridgeWorker":
            n = len(worker.chapters)
            what = (f"“{worker.chapters[0].title}”" if n == 1 else f"{n} chapters")
            return ("Speaking the bridges of " if worker.speak_only else "Matching " if worker.keep is None
                    else "Abridging ") + what + ("" if worker.keep is None or worker.speak_only
                                                 or len(set(worker.keeps.values())) != 1
                                                 else f" to {next(iter(worker.keeps.values()))}%")
        if kind == "SummaryWorker":
            return {"brief": "Writing the brief version", "both": "Summarizing (full and brief)"}.get(
                worker.what, "Summarizing") + (" and narrating it" if worker.speak else "")
        return {"SpeechWorker": "Narrating the summary", "ProposeWorker": "Proposing chapter targets",
                "GapWorker": "Looking for audio without text"}.get(kind, kind)

    def _run(self, worker):
        self._last_worker = worker
        self.worker = worker
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        # The log (Queue & Log) has each job: its start, each new step, and how it ended.
        from .queue_window import hub
        title = getattr(getattr(worker, "book", None), "display_title", "") or (self.book.display_title
                                                                               if self.book else "")
        self._logged_step = ""
        self._log = lambda text: hub().note(f"{title}: {text}" if title else text)
        self._log(self._job_name(worker) + "…")
        self.abridge_btn.setEnabled(False)
        self.match_btn.setEnabled(False)
        self.propose_btn.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.stop_btn.show()
        self.thread.start()

    # ------------------------------------------------------------ targets
    def show_prompts(self, ch: Chapter):
        """The prompts this chapter's active abridged version, and the book's targets, were made with."""
        from .prompts_dialog import show_prompts
        store, keep = self.book.store, self.book.store.active(ch)
        files = []
        if keep is not None:
            files.append((f"{ch.title}: the {keep}% version", store.prompts_path(ch, keep)))
        files.append(("Propose targets (the whole book)", store.root / "bookpass.prompts.json"))
        show_prompts(self, f"Prompts used: {ch.title}", files)

    def _set_targets(self, chapters: list[Chapter], keep: int | None):
        self.book.store.set_targets({c.path.stem: ({"keep": keep, "source": "manual"} if keep else None)
                                     for c in chapters})
        self._load_chapters()

    def set_target_dialog(self):
        sel = self._selected_chapters()
        if not sel:
            return
        t = self.book.store.target(sel[0])
        start = t["keep"] if t else self.default_keep
        value, ok = QInputDialog.getInt(self, "Target", f"Keep what share of {len(sel)} chapter(s)?\n"
                                        "100% keeps everything.", start, 10, 100, 5)
        if ok:
            self._set_targets(sel, value)

    def propose_dialog(self):
        if not self.book or self.thread or not self.chapters:
            return
        s = Settings.load()
        manual = any(t.get("source") == "manual" for t in self.book.store.targets().values())
        dlg = ProposeDialog(s, manual, self)
        if dlg.exec() != QDialog.Accepted:
            return
        lo, hi = sorted((dlg.lo.value(), dlg.hi.value()))
        s.book_range_lo, s.book_range_hi = lo, hi
        s.set_pass_model(dlg.model.text().strip())
        s.save()
        self._run(ProposeWorker(self.book, lo, hi, s.pass_model(), dlg.keep_manual.isChecked()))
        self.bar.setRange(0, 0)                    # one long request: busy indicator
        self.stop_btn.hide()

    def show_book_pass(self):
        """Claude's book pass in full: the overall share and why, then each chapter's share, reason and summary."""
        bm = self.book.store.book_map() if self.book else None
        if not bm:
            return
        from html import escape
        rows = "".join(
            f"<tr><td style='padding:4px 10px 4px 0; white-space:nowrap'><b>{escape(c.get('title', stem))}</b></td>"
            f"<td style='padding:4px 10px; text-align:right; white-space:nowrap'>{c.get('keep', '')}%"
            + (f"<br><span style='color:gray'>Claude: {c['proposed']}%</span>" if c.get('proposed') not in (None, c.get('keep')) else "")
            + f"</td><td style='padding:4px 0'>{escape(c.get('reason', ''))}"
            + (f"<br><span style='color:gray'>{escape(c['summary'])}</span>" if c.get("summary") else "")
            + "</td></tr>"
            for stem, c in bm.get("chapters", {}).items())
        lo, hi = (bm.get("range") or ["?", "?"])[:2]
        page = (f"<h2>{bm['overall']}% overall</h2>"
                f"<p style='color:gray'>Your range {lo}–{hi}% · {escape(str(bm.get('model', '')))} · {bm.get('created', '')}"
                + ("" if bm.get("full_text", True) else " · judged from excerpts (a long book)") + "</p>"
                f"<p style='font-size:11pt'>{escape(bm.get('reasoning', ''))}</p>"
                f"<h3>Chapters</h3><table width='100%'>{rows}</table>"
                "<p style='color:gray'>Shares are rescaled from Claude's proposals so the book lands on the "
                "overall figure; targets you set by hand stay as they were.</p>")
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Book pass: {self.book.display_title}")
        view = QTextBrowser()
        view.setHtml(page)
        view.setOpenLinks(False)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(view, 1)
        lay.addWidget(close)
        dlg.resize(760, 640)
        dlg.exec()

    def _on_progress(self, msg: str, frac: float):
        self.status.setText(msg)
        self.bar.setValue(int(frac * 100))
        step = re.sub(r"[\d.,:%]+", "#", msg)           # the same step with new numbers isn't a new line
        if hasattr(self, "_log") and step != self._logged_step:
            self._logged_step = step
            self._log("  " + msg)

    def _on_finished(self, msg: str, ok: bool):
        if hasattr(self, "_log"):
            self._log(("" if ok else "[FAILED] ") + msg.replace("\n\n", "\n").replace("\n", "\n      "))
        self.thread.quit()
        self.thread.wait()
        self.thread = self.worker = None
        self.bar.hide()
        self.bar.setRange(0, 100)
        self.stop_btn.hide()
        self.abridge_btn.setEnabled(True)
        self.match_btn.setEnabled(True)
        self.propose_btn.setEnabled(True)
        first, _, rest = msg.partition("\n\n")
        self.status.setText(first)
        proposed = isinstance(self._last_worker, ProposeWorker)
        self.reload()
        if rest:
            QMessageBox.warning(self, "AbridgeIt", rest)
        worker = self._last_worker
        if getattr(worker, "gaps", None) and worker.book.folder == self.book.folder:
            from .gaps_dialog import GapsDialog
            GapsDialog(self.book, worker.gaps, self).exec()
            self.reload()                       # the count of unmatched audio, if some were ignored
        if getattr(worker, "made", False) and worker.book.folder == self.book.folder:
            self.open_summary.emit(self.book)
        missing = worker.missing if getattr(worker, "mark_all", False) else []
        if missing and worker.book.folder == self.book.folder:
            names = "\n".join(f"  {c.title}" for c in missing[:15]) + (
                f"\n  …and {len(missing) - 15} more" if len(missing) > 15 else "")
            if QMessageBox.question(self, "Chapters not in the audio",
                                    f"Mark these {len(missing)} chapter(s) as having no audio?\n\n{names}\n\n"
                                    "They can still be read and abridged as text, and they won't be looked for "
                                    "again. Say No if any of them should be in the audiobook.") == QMessageBox.Yes:
                self.set_no_audio(missing, True)
        if ok:
            self.changed.emit()
            if proposed:
                self.show_book_pass()

    # ------------------------------------------------------------ drops
    def dragEnterEvent(self, e):
        if self.book and dropped_paths(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = dropped_paths(e.mimeData())
        if self.book and paths:
            e.acceptProposedAction()
            self.files_dropped.emit(self.book, paths)
