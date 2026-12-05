"""Pronunciations: the words in a book's bridges, chapter text or summary that its voice would guess at, the AI's
fixes for the ones it would say wrong, and saving the ones the reader keeps to the book's pronunciation.txt (and
maybe a shared dictionary too) (bridge_words.py)."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import bridge_audio, bridge_words as bw, pronounce
from ..library import Book
from .common import button


class _Find(QObject):
    progress = Signal(str, float)
    done = Signal(object, str)               # words, error

    def __init__(self, book: Book, settings, source: str, chapters, also):
        super().__init__()
        self.args = (book, settings, source, chapters, also)

    def run(self):
        book, settings, source, chapters, also = self.args
        try:
            self.done.emit(bw.unknown(book, settings, self.progress.emit, source, chapters, also), "")
        except Exception as exc:
            self.done.emit([], f"{type(exc).__name__}: {exc}")


class _Ask(QObject):
    progress = Signal(str, float)
    done = Signal(object, str)               # fixes, error

    def __init__(self, book: Book, settings, words, source: str):
        super().__init__()
        self.args = (book, words, settings)
        self.source = source
        self.stop = False

    def run(self):
        book, words, settings = self.args
        try:
            self.done.emit(bw.ask(book, words, settings, self.progress.emit, self.source, lambda: self.stop), "")
        except Exception as exc:
            self.done.emit([], f"{type(exc).__name__}: {exc}")


class _Say(QObject):
    done = Signal(str, str)                  # wav path, error

    def __init__(self, book, settings, word, ipa, text, role, respelling):
        super().__init__()
        self.args = (book, settings, word, ipa, text, role, respelling)

    def run(self):
        book, settings, word, ipa, text, role, respelling = self.args
        try:
            import soundfile as sf
            audio = pronounce.speak_word(book, settings, word, ipa or None, role=role, text=text,
                                         respelling=respelling)
            path = Path(tempfile.gettempdir()) / "abridgeit_pronunciation.wav"
            sf.write(path, audio, bridge_audio.SR, subtype="PCM_16")
            self.done.emit(str(path), "")
        except Exception as exc:
            self.done.emit("", f"{type(exc).__name__}: {exc}")


class _SayAll(QObject):
    """Each fixed word on its own, in order, with one voice: ready(row, wav path) as each is made."""
    ready = Signal(int, str)
    done = Signal(str)                       # error

    def __init__(self, book, settings, words: list[tuple[int, str, str, str]], role: str):
        super().__init__()
        self.book, self.settings, self.words, self.role = book, settings, words, role   # (row, word, ipa, respelling)
        self.stop = False

    def run(self):
        try:
            import soundfile as sf
            from ..bridge_audio import speakable
            speaker = pronounce.guided_speaker(self.book, self.settings,
                                               {w: (ipa, sp) for _, w, ipa, sp in self.words}, role=self.role)
            folder = Path(tempfile.mkdtemp(prefix="abridgeit_fixes_"))
            for row, word, _, _ in self.words:
                if self.stop:
                    break
                path = folder / f"{row}.wav"
                sf.write(path, speaker.speak(speakable(word)), bridge_audio.SR, subtype="PCM_16")
                self.ready.emit(row, str(path))
            self.done.emit("")
        except Exception as exc:
            self.done.emit(f"{type(exc).__name__}: {exc}")


GAP = 0.6                                    # seconds between one word and the next in Play all


class _Stream(QObject):
    """One open sound output for Play all. Each word, and the pause after it, is written into it as it's
    made, so the sound device isn't closed and opened again between words (which made a little blip). While
    the next word is still being made, silence keeps it going. reached(item) when an item starts being heard;
    finished() after the last, once close() has said nothing more is coming."""
    reached = Signal(int)
    finished = Signal()

    def __init__(self, sr: int, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        fmt = QAudioFormat()
        fmt.setSampleRate(sr)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.sr = sr
        self.sink = QAudioSink(QMediaDevices.defaultAudioOutput(), fmt, self)
        self.sink.setBufferSize(sr * 2 // 4)                   # a quarter of a second
        self.io = self.sink.start()
        self.pending = bytearray()                              # made, not yet handed to the device
        self.written = 0                                        # bytes handed to the device
        self.marks: list[tuple[int, int]] = []                  # (byte where an item starts, item)
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._pump)
        self.timer.start()

    def add(self, item: int, samples, gap: float) -> None:
        import numpy as np
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        self.marks.append((self.written + len(self.pending), item))
        self.pending += pcm + bytes(2 * int(gap * self.sr))

    def close(self) -> None:
        self.closed = True

    def _pump(self) -> None:
        if self.io is None:
            return
        free = self.sink.bytesFree() & ~1
        if free and not self.pending and not self.closed:
            self.pending += bytes(min(free, 2 * self.sr // 50))     # waiting for the next word: silence
        if free and self.pending:
            n = self.io.write(bytes(self.pending[:free]))
            if n > 0:
                del self.pending[:n]
                self.written += n
        heard = self.sink.processedUSecs() * self.sr // 1_000_000 * 2
        while self.marks and self.marks[0][0] <= heard:
            self.reached.emit(self.marks.pop(0)[1])
        if self.closed and not self.pending and not self.marks and heard >= self.written:
            self.timer.stop()
            self.finished.emit()

    def pause(self) -> None:
        self.timer.stop()
        self.sink.suspend()

    def resume(self) -> None:
        self.sink.resume()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()
        self.sink.stop()
        self.io = None


def sources(book: Book) -> list[str]:
    """What this book has to look for words in."""
    from .. import summary as sm
    out = []
    if bw.bridge_texts(book):
        out.append("bridges")
    if book.chapters():
        out.append("chapters")
    try:
        if sm.load(book):
            out.append("summary")
    except Exception:  # noqa: BLE001
        pass
    return out


class PronunciationDialog(QDialog):
    """After Save: respeak holds the chapters whose spoken bridges should be made again, renarrate the
    (chapter, mode) pairs to narrate again (either may be empty)."""

    def __init__(self, book: Book, settings, parent=None, chapters: list | None = None, source: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Pronunciations: {book.display_title}")
        self.book, self.settings = book, settings
        self.fixes: list[bw.Word] = []
        self.respeak: list = []
        self.renarrate: list = []
        self._threads: list[QThread] = []
        self._player = None
        self._picked = chapters
        self._ask = None

        intro = QLabel("AbridgeIt finds the words its voice doesn't know (names, places, species, invented words) "
                       "and asks the AI how to say the ones it would get wrong. Check them here: the ones you keep "
                       "go in this book's pronunciation dictionary, which the narrator, the bridges and the summary "
                       "all use ahead of your other dictionaries. Words a dictionary has already aren't asked about.")
        intro.setWordWrap(True)
        intro.setObjectName("Meta")

        self.source = QComboBox()
        avail = sources(book)
        for key in avail:
            self.source.addItem(bw.SOURCES[key], key)
        default = source if source in avail else ("bridges" if book.audio_files and "bridges" in avail
                                                  else "chapters" if "chapters" in avail else (avail or [""])[0])
        self.source.setCurrentIndex(max(0, self.source.findData(default)))
        self.source.currentIndexChanged.connect(self._fill_chapters)
        self.voice_note = QLabel()
        self.voice_note.setObjectName("Meta")
        self.chapter_list = QListWidget()
        self.chapter_list.setMaximumHeight(170)
        self.all_box = QCheckBox("All chapters")
        self.all_box.toggled.connect(self._tick_all)
        self.find_btn = button("Find words", accent=True)
        self.find_btn.clicked.connect(self._start)
        top = QHBoxLayout()
        top.addWidget(QLabel("Words from"))
        top.addWidget(self.source)
        top.addWidget(self.voice_note, 1)
        top.addWidget(self.all_box)
        top.addWidget(self.find_btn)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()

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
        self.play_now = button("▶  As it's said now", tip="The selected word, as the voice says it now")
        self.play_fix = button("▶  With the fix", tip="The selected word with its fix: Kokoro follows the IPA, "
                                                      "other voices the respelling")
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
        self._all_state, self._all_order, self._all_pos = "off", [], 0
        self._say_all, self._stream = None, None

        self.also = QComboBox()
        self.also.addItem("This book's dictionary only", "")
        from .. import dictionary_files as df
        for path in df.files(settings):
            self.also.addItem(f"Also add to {Path(path).name}", path)
        self.also.setToolTip("A dictionary in your dictionaries folder to add the kept words to as well, for "
                             "other books that use these names (a series, the same subject). Its words aren't "
                             "asked about.")
        self.save_btn = button("Save", accent=True)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save)
        close = button("Cancel")
        close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(self.also)
        bottom.addStretch(1)
        bottom.addWidget(close)
        bottom.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(self.chapter_list)
        for w in (self.status, self.bar):
            lay.addWidget(w)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.context)
        lay.addLayout(plays)
        lay.addLayout(bottom)
        self.resize(860, 640)
        if not avail:
            self.status.setText("This book has no text to look in yet.")
            self.find_btn.setEnabled(False)
        self._fill_chapters()

    # ------------------------------------------------------------ what to look in
    def _key(self) -> str:
        return self.source.currentData() or ""

    def _role(self) -> str:
        return bw.role(self._key())

    def _profile(self) -> dict:
        from .. import voices
        return voices.profile(self.book, self.settings, self._role())

    def _fill_chapters(self):
        from .. import voices
        key = self._key()
        p = self._profile()
        self.voice_note.setText(f"  {'Bridge voice' if self._role() == 'bridge' else 'Narrator'}: "
                                f"{voices.describe(p)}")
        self.table.setColumnHidden(1, not bw.phoneme_voice(p))
        self.chapter_list.clear()
        show = key in ("bridges", "chapters")
        self.chapter_list.setVisible(show)
        self.all_box.setVisible(show)
        if not show:
            return
        store = self.book.store
        chs = [c for c in self.book.chapters()
               if key == "chapters" or (store.active(c) is not None and not store.no_audio(c))]
        picked = {c.path for c in self._picked} if self._picked else None
        for c in chs:
            item = QListWidgetItem(c.title)
            item.setData(Qt.UserRole, c)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            on = c.path in picked if picked is not None else True
            item.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.chapter_list.addItem(item)
        self.all_box.blockSignals(True)
        self.all_box.setChecked(picked is None)
        self.all_box.blockSignals(False)

    def _tick_all(self, on: bool):
        for i in range(self.chapter_list.count()):
            self.chapter_list.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _chapters(self) -> list | None:
        if self._key() not in ("bridges", "chapters"):
            return None
        return [self.chapter_list.item(i).data(Qt.UserRole) for i in range(self.chapter_list.count())
                if self.chapter_list.item(i).checkState() == Qt.Checked]

    # ------------------------------------------------------------ finding and asking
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
        why = bw.supported(self._profile())
        if why:
            self.status.setText(why)
            return
        chapters = self._chapters()
        if chapters is not None and not chapters:
            self.status.setText("Tick the chapters to look in.")
            return
        for w in (self.source, self.chapter_list, self.all_box, self.find_btn, self.also):
            w.setEnabled(False)
        self.bar.show()
        also = [self.also.currentData()] if self.also.currentData() else []
        self._find = _Find(self.book, self.settings, self._key(), chapters, also)
        t = self._thread(self._find)
        self._find.progress.connect(self._progress)            # bound methods: run in the dialog's thread
        self._find.done.connect(self._found_words)
        t.start()

    def _progress(self, message: str, fraction: float):
        self.status.setText(message)
        self.bar.setValue(int(fraction * 1000))

    def _found_words(self, words: list, error: str):
        if error:
            self.bar.hide()
            self.status.setText(f"Couldn't finish: {error}")
            return
        if not words:
            self.bar.hide()
            self.status.setText("The voice knows every word there (or your dictionaries already have them): "
                                "nothing to fix.")
            return
        parts = bw.batches(words)
        if len(parts) > 1:
            box = QMessageBox(QMessageBox.Question, "Pronunciations",
                              f"{len(words):,} words aren't in the voice's dictionary. Asking the AI about all of "
                              f"them takes {len(parts)} requests (each like one chapter's plan; Settings → AI shows "
                              f"which model). Or ask about the {bw.BATCH} most frequent now, and the rest another "
                              "time (the words you save aren't asked about again).", parent=self)
            every = box.addButton(f"All {len(words):,}", QMessageBox.AcceptRole)
            most = box.addButton(f"The {bw.BATCH} most frequent", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(most)
            box.exec()
            if box.clickedButton() is most:
                words = parts[0]
            elif box.clickedButton() is not every:
                self.bar.hide()
                self.status.setText("Not asked.")
                return
        self._asked = len(words)
        self._ask = _Ask(self.book, self.settings, words, self._key())
        t = self._thread(self._ask)
        self._ask.progress.connect(self._progress)
        self._ask.done.connect(self._found)
        t.start()

    def _found(self, fixes: list, error: str):
        self.bar.hide()
        asked = self._asked
        if error:
            self.status.setText(f"Couldn't finish: {error}")
            return
        if not fixes:
            self.status.setText(f"The voice didn't know {asked} words, but the AI found none it would say wrong.")
            return
        self.fixes = fixes
        self.status.setText(f"Of {asked} words the voice doesn't know, the AI would change how it says "
                            f"{len(fixes)}. Untick any to leave as they are, and edit the fixes if you like; "
                            "select one to hear it, or play them all.")
        self.table.setRowCount(len(fixes))
        for r, w in enumerate(fixes):
            word = QTableWidgetItem(w.word)
            word.setFlags(word.flags() & ~Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            word.setCheckState(Qt.Checked)
            word.setToolTip(f"“{w.context}”" + (f"\nSaid {w.count} times" if w.count > 1 else ""))
            now = QTableWidgetItem(w.now)
            now.setFlags(now.flags() & ~Qt.ItemIsEditable)
            fix = QTableWidgetItem(w.ipa)
            fix.setToolTip("Standard IPA, which Kokoro follows; double-click to edit")
            spell = QTableWidgetItem(w.respelling)
            spell.setToolTip("For voices that can't take IPA, such as Edge; double-click to edit")
            why = QTableWidgetItem(w.note)
            why.setFlags(why.flags() & ~Qt.ItemIsEditable)
            for c, item in enumerate((word, now, fix, spell, why)):
                self.table.setItem(r, c, item)
        self.table.show()
        self.table.selectRow(0)
        self.save_btn.setEnabled(True)
        self.play_all.setEnabled(True)

    # ------------------------------------------------------------ listening
    def _row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _selected(self):
        r = self._row()
        ok = 0 <= r < len(self.fixes)
        self.context.setText(f"“{self.fixes[r].context}”" if ok else "")
        for w in (self.play_now, self.play_fix):
            w.setEnabled(ok)

    def _cells(self, r: int) -> tuple[str, str]:
        """The row's IPA and respelling, as edited."""
        return (self.table.item(r, 2).text().strip().strip("/[]").strip(), self.table.item(r, 3).text().strip())

    def _play(self, fixed: bool):
        r = self._row()
        if r < 0 or (self._say_thread is not None and self._say_thread.isRunning()):
            return
        if self._all_state == "playing":
            self._all_pause()
        w = self.fixes[r]
        ipa, respelling = self._cells(r) if fixed else ("", "")
        if fixed and not ipa:
            return
        self.status.setText("Speaking… (the first time takes a little while the voice loads)")
        text = w.context.replace("…", "") if self.in_sentence.isChecked() else None
        say = _Say(self.book, self.settings, w.word, ipa, text, self._role(), respelling)
        self._say_thread = t = self._thread(say)
        say.done.connect(self._said)
        t.start()

    _say_thread: QThread | None = None

    def _said(self, path: str, error: str):
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            return
        self.status.setText("")
        self._play_file(path)

    def _play_file(self, path: str):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._out = QAudioOutput(self)
            self._player.setAudioOutput(self._out)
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
            if self._stream is not None:
                self._stream.resume()
        else:
            self._all_start()

    def _all_start(self):
        words = [(r, self.fixes[r].word, *self._cells(r)) for r in range(self.table.rowCount())]
        words = [w for w in words if w[2]]
        if not words:
            return
        self._all_order, self._all_pos = [w[0] for w in words], 0
        self._all_state = "playing"
        self.play_all.setText("⏸  Pause")
        self.status.setText("Speaking the fixed words… (the first takes a little while the voice loads)")
        self._say_all = say = _SayAll(self.book, self.settings, words, self._role())
        t = self._thread(say)
        say.ready.connect(self._all_ready)
        say.done.connect(self._all_made)
        t.start()

    def _all_ready(self, row: int, path: str):
        """A word is made: into the stream, with the pause after it (the stream opens with the first)."""
        if self._all_state == "off":
            return
        import soundfile as sf
        samples, sr = sf.read(path, dtype="float32")
        if self._stream is None:
            self._stream = _Stream(sr, self)
            self._stream.reached.connect(self._all_reached)
            self._stream.finished.connect(self._all_stop)
            if self._all_state == "paused":
                self._stream.pause()
        self._stream.add(row, samples, GAP)

    def _all_made(self, error: str):
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            self._all_stop()
        elif self._stream is not None:
            self._stream.close()                 # nothing more is coming: it ends after the last word
        else:
            self._all_stop()

    def _all_reached(self, row: int):
        """The word now being heard."""
        self._all_pos += 1
        self.status.setText(f"Playing the fixed words: {self._all_pos} of {len(self._all_order)}")
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))

    def _all_pause(self):
        self._all_state = "paused"
        if self._stream is not None:
            self._stream.pause()
        self.play_all.setText("▶  Resume")

    def _all_stop(self):
        self._all_state = "off"
        if self._stream is not None:
            self._stream.stop()
            self._stream.deleteLater()
            self._stream = None
        if self._say_all is not None:
            self._say_all.stop = True
        self.play_all.setText("▶  Play all (fixed)")
        if self.status.text().startswith(("Playing the fixed", "Speaking the fixed")):
            self.status.setText("")

    # ------------------------------------------------------------ saving
    def chosen(self) -> list[tuple[str, str, str]]:
        """The ticked words, as (word, ipa, respelling)."""
        out = []
        for r in range(self.table.rowCount()):
            ipa, respelling = self._cells(r)
            if self.table.item(r, 0).checkState() == Qt.Checked and ipa:
                out.append((self.fixes[r].word, ipa, respelling))
        return out

    def _save(self):
        chosen = self.chosen()
        if not chosen:
            self.reject()
            return
        shared = self.also.currentData()
        tools = bridge_audio.dictionary_tools() if shared else None
        for word, ipa, respelling in chosen:
            pronounce.save(self.book, word, ipa, respelling)
            if tools is not None:
                tools.set_entry(shared, pronounce.entry(word, ipa, respelling))
        where = "this book's dictionary" + (f" and {Path(shared).name}" if shared else "")
        saved = f"Saved {len(chosen)} pronunciation(s) to {where}."
        key = self._key()
        if key == "bridges":
            chapters = bw.chapters_to_respeak(self.book)
            if chapters and QMessageBox.question(
                    self, "Speak the bridges again",
                    f"{saved} Speak the bridges of {len(chapters)} chapter(s) again now, so they use them?") \
                    == QMessageBox.Yes:
                self.respeak = chapters
        elif key == "chapters":
            done = bw.chapters_narrated(self.book, self._chapters() or [])
            if done and QMessageBox.question(
                    self, "Narrate again",
                    f"{saved} Narrate {len(done)} chapter(s) again now, so they use them? Only the sentences "
                    "with these words are spoken again.") == QMessageBox.Yes:
                self.renarrate = [(c, _mode(self.book, c)) for c in done]
        else:
            from .. import summary_audio as sa
            if sa.started(self.book):
                QMessageBox.information(self, "Pronunciations", f"{saved} Narrate the summary again (on its page) "
                                        "to use them: only the paragraphs with these words are spoken again.")
        self.accept()

    def done(self, result):
        """Closing while the AI is still answering doesn't wait for it: the dialog (a child of the book
        page) stays alive, hidden, until its thread ends, and is then deleted."""
        self._all_stop()
        if self._ask is not None:
            self._ask.stop = True
        if self._player is not None:
            self._player.stop()
        running = [t for t in self._threads if t.isRunning()]
        if running:
            running[-1].finished.connect(self.deleteLater)
        super().done(result)


def _mode(book: Book, chapter) -> str:
    """How a chapter was narrated: "full" or "abridged" (narration's method is "tts-<key>:<mode>")."""
    al = book.store.alignment(chapter)
    mode = (al.method.rsplit(":", 1)[-1] if al and ":" in (al.method or "") else "full")
    return mode if mode in ("full", "abridged") else "full"
