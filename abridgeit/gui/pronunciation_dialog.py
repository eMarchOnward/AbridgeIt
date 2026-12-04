"""Fix pronunciations: the words in a book's bridges that Kokoro guesses at, the AI's fixes for the ones
it says wrong, and saving the ones the reader keeps to the book's pronunciation.txt (bridge_words.py)."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QProgressBar, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import bridge_audio, bridge_words as bw, pronounce
from ..library import Book
from .common import button


class _Find(QObject):
    progress = Signal(str, float)
    done = Signal(object, int, str)          # fixes, words asked about, error

    def __init__(self, book: Book, settings):
        super().__init__()
        self.book, self.settings = book, settings

    def run(self):
        try:
            words = bw.unknown(self.book, self.settings, self.progress.emit)
            fixes = bw.ask(self.book, words, self.settings, self.progress.emit) if words else []
            self.done.emit(fixes, len(words), "")
        except Exception as exc:
            self.done.emit([], 0, f"{type(exc).__name__}: {exc}")


class _Say(QObject):
    done = Signal(str, str)                  # wav path, error

    def __init__(self, book, settings, word, ipa, text):
        super().__init__()
        self.args = (book, settings, word, ipa, text)

    def run(self):
        book, settings, word, ipa, text = self.args
        try:
            import soundfile as sf
            audio = pronounce.speak_word(book, settings, word, ipa or None, role="bridge", text=text)
            path = Path(tempfile.gettempdir()) / "abridgeit_pronunciation.wav"
            sf.write(path, audio, bridge_audio.SR, subtype="PCM_16")
            self.done.emit(str(path), "")
        except Exception as exc:
            self.done.emit("", f"{type(exc).__name__}: {exc}")


class _SayAll(QObject):
    """Each fixed word on its own, in order, with one voice: ready(row, wav path) as each is made."""
    ready = Signal(int, str)
    done = Signal(str)                       # error

    def __init__(self, book, settings, words: list[tuple[int, str, str]]):
        super().__init__()
        self.book, self.settings, self.words = book, settings, words      # (row, word, ipa)
        self.stop = False

    def run(self):
        try:
            import soundfile as sf
            from ..bridge_audio import speakable
            speaker = pronounce.guided_speaker(self.book, self.settings, {w: ipa for _, w, ipa in self.words},
                                               role="bridge")
            folder = Path(tempfile.mkdtemp(prefix="abridgeit_fixes_"))
            for row, word, _ in self.words:
                if self.stop:
                    break
                path = folder / f"{row}.wav"
                sf.write(path, speaker.speak(speakable(word)), bridge_audio.SR, subtype="PCM_16")
                self.ready.emit(row, str(path))
            self.done.emit("")
        except Exception as exc:
            self.done.emit(f"{type(exc).__name__}: {exc}")


class PronunciationDialog(QDialog):
    """After Save, respeak holds the chapters whose spoken bridges should be made again (maybe none)."""

    def __init__(self, book: Book, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Fix pronunciations: {book.display_title}")
        self.book, self.settings = book, settings
        self.fixes: list[bw.Word] = []
        self.respeak: list = []
        self._threads: list[QThread] = []
        self._player = None

        intro = QLabel("AbridgeIt finds the words in this book's bridges that the bridge voice doesn't know "
                       "(names, places, invented words), hears how it says them, and asks the AI how to say "
                       "the ones it gets wrong. Check them here: the ones you keep go in this book's "
                       "pronunciation dictionary, ahead of your others.")
        intro.setWordWrap(True)
        intro.setObjectName("Meta")
        self.status = QLabel("Starting…")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Word", "Says now", "Fix (IPA)", "Respelling", "Why"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        h = self.table.horizontalHeader()
        for c, mode in enumerate((QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                  QHeaderView.ResizeToContents, QHeaderView.ResizeToContents, QHeaderView.Stretch)):
            h.setSectionResizeMode(c, mode)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.hide()

        self.context = QLabel()
        self.context.setWordWrap(True)
        self.context.setObjectName("Meta")
        self.play_now = button("▶  As it's said now", tip="The selected word, as the bridge voice says it now")
        self.play_fix = button("▶  With the fix", tip="The selected word, following the IPA in the table")
        self.play_now.clicked.connect(lambda: self._play(False))
        self.play_fix.clicked.connect(lambda: self._play(True))
        self.in_sentence = QCheckBox("Use in sentence")
        self.in_sentence.setToolTip("Play the word in the sentence it's in, rather than on its own")
        self.play_all = button("▶  Play all (fixed)",
                               tip="Every word in the list with its fix, one after another, from the first; "
                                   "untick the ones that don't sound right as you go")
        self.play_all.clicked.connect(self._play_all_clicked)
        plays = QHBoxLayout()
        plays.addWidget(self.play_now)
        plays.addWidget(self.play_fix)
        plays.addWidget(self.in_sentence)
        plays.addStretch(1)
        plays.addWidget(self.play_all)
        for w in (self.play_now, self.play_fix, self.play_all):
            w.setEnabled(False)
        # Play all: "off", "playing" or "paused"; the words' clips by row as they're made
        self._all_state, self._all_order, self._all_pos, self._all_clips = "off", [], 0, {}
        self._all_current, self._all_waiting, self._say_all = False, False, None
        self._gap = QTimer(self)
        self._gap.setSingleShot(True)
        self._gap.setInterval(600)              # between one word and the next
        self._gap.timeout.connect(self._all_next)

        self.save_btn = button("Save to this book's dictionary", accent=True)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save)
        close = button("Cancel")
        close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(close)
        bottom.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        for w in (intro, self.status, self.bar, self.table, self.context):
            lay.addWidget(w)
        lay.addLayout(plays)
        lay.addLayout(bottom)
        self.resize(820, 560)
        self._start()

    def _thread(self, worker: QObject) -> QThread:
        """A thread for one job; it ends when the job does (the job's done signal quits it)."""
        t = QThread(self)
        worker.moveToThread(t)
        t.started.connect(worker.run)
        worker.done.connect(t.quit)
        self._threads = [x for x in self._threads if x.isRunning()] + [t]
        self._workers = getattr(self, "_workers", []) + [worker]
        return t

    def _start(self):
        self._find = _Find(self.book, self.settings)
        t = self._thread(self._find)
        self._find.progress.connect(self._progress)            # bound methods: run in the dialog's thread
        self._find.done.connect(self._found)
        t.start()

    def _progress(self, message: str, fraction: float):
        self.status.setText(message)
        self.bar.setValue(int(fraction * 1000))

    def _found(self, fixes: list, asked: int, error: str):
        self.bar.hide()
        if error:
            self.status.setText(f"Couldn't finish: {error}")
            return
        if not asked:
            self.status.setText("The bridge voice knows every word in this book's bridges (or your dictionaries "
                                "already have them): nothing to fix.")
            return
        if not fixes:
            self.status.setText(f"The bridge voice didn't know {asked} words, but the AI found none it says wrong.")
            return
        self.fixes = fixes
        self.status.setText(f"Of {asked} words the bridge voice doesn't know, the AI would change how it says "
                            f"{len(fixes)}. Untick any to leave as they are, and edit the IPA if you like; "
                            "select one to hear it, or play them all.")
        self.table.setRowCount(len(fixes))
        for r, w in enumerate(fixes):
            word = QTableWidgetItem(w.word)
            word.setFlags(word.flags() & ~Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            word.setCheckState(Qt.Checked)
            word.setToolTip(f"“{w.context}”" + (f"\nIn the bridges {w.count} times" if w.count > 1 else ""))
            now = QTableWidgetItem(w.now)
            now.setFlags(now.flags() & ~Qt.ItemIsEditable)
            fix = QTableWidgetItem(w.ipa)
            fix.setToolTip("Standard IPA; double-click to edit")
            spell = QTableWidgetItem(w.respelling)
            spell.setToolTip("For voices that can't take IPA, such as Edge; Kokoro uses the IPA. Double-click to edit")
            why = QTableWidgetItem(w.note)
            why.setFlags(why.flags() & ~Qt.ItemIsEditable)
            for c, item in enumerate((word, now, fix, spell, why)):
                self.table.setItem(r, c, item)
        self.table.show()
        self.table.selectRow(0)
        self.save_btn.setEnabled(True)
        self.play_all.setEnabled(True)

    def _row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _selected(self):
        r = self._row()
        ok = 0 <= r < len(self.fixes)
        self.context.setText(f"“{self.fixes[r].context}”" if ok else "")
        for w in (self.play_now, self.play_fix):
            w.setEnabled(ok)

    def _play(self, fixed: bool):
        r = self._row()
        if r < 0 or (self._say_thread is not None and self._say_thread.isRunning()):
            return
        if self._all_state == "playing":
            self._all_pause()
        w = self.fixes[r]
        ipa = self.table.item(r, 2).text().strip() if fixed else ""
        if fixed and not ipa:
            return
        self.status.setText("Speaking… (the first time takes a little while the voice loads)")
        text = w.context.replace("…", "") if self.in_sentence.isChecked() else None
        say = _Say(self.book, self.settings, w.word, ipa, text)
        self._say_thread = t = self._thread(say)
        say.done.connect(self._said)
        t.start()

    _say_thread: QThread | None = None

    def _said(self, path: str, error: str):
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            return
        self.status.setText("")
        self._play_file(path, False)

    def _play_file(self, path: str, from_all: bool):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._out = QAudioOutput(self)
            self._player.setAudioOutput(self._out)
            self._player.mediaStatusChanged.connect(self._media_status)
        self._all_current = from_all
        self._player.stop()
        self._player.setSource(QUrl())
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    # ------------------------------------------------------------ Play all (fixed)
    def _play_all_clicked(self):
        if self._all_state == "playing":
            self._all_pause()
        elif self._all_state == "paused":
            self._all_state = "playing"
            self.play_all.setText("⏸  Pause")
            if self._all_current and self._player is not None \
                    and self._player.playbackState() == self._player.PlaybackState.PausedState:
                self._player.play()
            else:
                self._all_next()
        else:
            self._all_start()

    def _all_start(self):
        words = [(r, self.fixes[r].word, self.table.item(r, 2).text().strip()) for r in range(self.table.rowCount())]
        words = [w for w in words if w[2]]
        if not words:
            return
        self._all_order, self._all_pos, self._all_clips = [r for r, _, _ in words], 0, {}
        self._all_state, self._all_waiting = "playing", True
        self.play_all.setText("⏸  Pause")
        self.status.setText("Speaking the fixed words… (the first takes a little while the voice loads)")
        self._say_all = say = _SayAll(self.book, self.settings, words)
        t = self._thread(say)
        say.ready.connect(self._all_ready)
        say.done.connect(self._all_made)
        t.start()

    def _all_ready(self, row: int, path: str):
        self._all_clips[row] = path
        if self._all_waiting and self._all_state == "playing":
            self._all_next()

    def _all_made(self, error: str):
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            self._all_stop()

    def _all_next(self):
        """The next word, if it's been made (else it plays as soon as it is)."""
        if self._all_state != "playing":
            return
        if self._all_pos >= len(self._all_order):
            self._all_stop()
            return
        row = self._all_order[self._all_pos]
        path = self._all_clips.get(row)
        if path is None:
            self._all_waiting = True
            return
        self._all_waiting = False
        self._all_pos += 1
        self.status.setText(f"Playing the fixed words: {self._all_pos} of {len(self._all_order)}")
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))
        self._play_file(path, True)

    def _media_status(self, status):
        from PySide6.QtMultimedia import QMediaPlayer
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._all_current and self._all_state == "playing":
            self._gap.start()

    def _all_pause(self):
        self._all_state = "paused"
        self._gap.stop()
        if self._all_current and self._player is not None:
            self._player.pause()
        self.play_all.setText("▶  Resume")

    def _all_stop(self):
        self._all_state, self._all_current, self._all_waiting = "off", False, False
        self._gap.stop()
        if self._say_all is not None:
            self._say_all.stop = True
        self.play_all.setText("▶  Play all (fixed)")
        if self.status.text().startswith(("Playing the fixed", "Speaking the fixed")):
            self.status.setText("")

    def chosen(self) -> list[tuple[str, str, str]]:
        """The ticked words, as (word, ipa, respelling)."""
        out = []
        for r in range(self.table.rowCount()):
            ipa = self.table.item(r, 2).text().strip().strip("/[]").strip()
            if self.table.item(r, 0).checkState() == Qt.Checked and ipa:
                out.append((self.fixes[r].word, ipa, self.table.item(r, 3).text().strip()))
        return out

    def _save(self):
        chosen = self.chosen()
        if not chosen:
            self.reject()
            return
        for word, ipa, respelling in chosen:
            pronounce.save(self.book, word, ipa, respelling)
        chapters = bw.chapters_to_respeak(self.book)
        if chapters and QMessageBox.question(
                self, "Speak the bridges again",
                f"Saved {len(chosen)} pronunciation(s). Speak the bridges of {len(chapters)} chapter(s) again now, "
                "so they use them?") == QMessageBox.Yes:
            self.respeak = chapters
        self.accept()

    def done(self, result):
        """Closing while the AI is still answering doesn't wait for it: the dialog (a child of the book
        page) stays alive, hidden, until its thread ends, and is then deleted."""
        self._all_stop()
        if self._player is not None:
            self._player.stop()
        running = [t for t in self._threads if t.isRunning()]
        if running:
            running[-1].finished.connect(self.deleteLater)
        super().done(result)
