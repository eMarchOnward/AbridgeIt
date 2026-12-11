"""Pronunciations: the words in a book's bridges, chapter text or summary that its voice would guess at, the AI's
fixes for the ones it would say wrong, and saving the ones the reader keeps to a dictionary in the dictionaries
folder: a new one named for the book, or one it (or another book) has already (bridge_words.py).

Given a dictionary instead, the same window reviews it: its words, each played with and without its entry (in a
sentence from the book, when there's a book), edited, or taken out. Either way, any named voice can play them, to
hear which says them best."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QTableWidget,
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

    def __init__(self, book, settings, word, ipa, text, role, respelling, profile=None, marked=False):
        super().__init__()
        self.args = (book, settings, word, ipa, text, role, respelling, profile, marked)

    def run(self):
        book, settings, word, ipa, text, role, respelling, profile, marked = self.args
        try:
            import soundfile as sf
            audio = pronounce.speak_word(book, settings, word, ipa if (ipa or respelling) else None, role=role,
                                         text=text, respelling=respelling, profile=profile, marked=marked)
            path = Path(tempfile.gettempdir()) / "abridgeit_pronunciation.wav"
            sf.write(path, audio, bridge_audio.SR, subtype="PCM_16")
            self.done.emit(str(path), "")
        except Exception as exc:
            self.done.emit("", f"{type(exc).__name__}: {exc}")


class _SayAll(QObject):
    """Each fixed word on its own, in order, with one voice: ready(row, wav path) as each is made."""
    ready = Signal(int, str)
    done = Signal(str)                       # error

    def __init__(self, book, settings, words: list[tuple], role: str, profile=None):
        super().__init__()
        self.book, self.settings, self.words, self.role = book, settings, words, role   # (row, word, ipa, respelling, marked)
        self.profile = profile
        self.stop = False

    def run(self):
        try:
            import soundfile as sf
            from ..bridge_audio import speakable
            speaker = pronounce.guided_speaker(self.book, self.settings,
                                               {w: (ipa, sp, m) for _, w, ipa, sp, m in self.words}, role=self.role,
                                               profile=self.profile)
            folder = Path(tempfile.mkdtemp(prefix="abridgeit_fixes_"))
            for row, word, *_ in self.words:
                if self.stop:
                    break
                path = folder / f"{row}.wav"
                sf.write(path, speaker.speak(speakable(word)), bridge_audio.SR, subtype="PCM_16")
                self.ready.emit(row, str(path))
            self.done.emit("")
        except Exception as exc:
            self.done.emit(f"{type(exc).__name__}: {exc}")


class _Examples(QObject):
    """Where a dictionary's words are said in the book: done({word lowercase: (times, sentence)}, error)."""
    done = Signal(object, str)

    def __init__(self, book, words: list[str]):
        super().__init__()
        self.book, self.words = book, words

    def run(self):
        try:
            texts = bw.chapter_texts(self.book) or bw.summary_texts(self.book)
            self.done.emit(bw.examples(texts, self.words), "")
        except Exception as exc:  # noqa: BLE001
            self.done.emit({}, f"{type(exc).__name__}: {exc}")


RESPELLING_TIP = ("Edge and Gemini can't take IPA. They say a word their own way, which for names they know is "
                  "usually right, unless its respelling is ticked: then they say the respelling. Tick it for the "
                  "words they get wrong (play the word with Edge as the Voice to hear). Double-click to edit.")
NEW = "<new>"                                # Save to: a new dictionary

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

    def __init__(self, book: Book | None, settings, parent=None, chapters: list | None = None,
                 source: str | None = None, dictionary: str | None = None, role: str = "narrator",
                 profile: dict | None = None, custom: bool | None = None):
        """dictionary: review that dictionary (book may be None then), spoken by the role's voice: profile if
        given (a voice being edited), else the book's (or the app's). custom: whether that voice is the book's
        own rather than the app's (None: as the book has it)."""
        super().__init__(parent)
        self.review = dictionary
        self._review_role, self._given_profile, self._custom = role, profile, custom
        self.setWindowTitle(f"Dictionary: {Path(dictionary).name}" if dictionary
                            else f"Pronunciations: {book.display_title}")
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
                       "go in a dictionary in your dictionaries folder (Save to): a new one named for the book, or "
                       "one you have. It becomes this book's, which the narrator, the bridges and the summary all "
                       "use ahead of your other dictionaries; other books can use it too. Words a dictionary has "
                       "already aren't asked about.")
        intro.setWordWrap(True)
        intro.setObjectName("Meta")

        if dictionary:
            intro.setText(f"The words in {Path(dictionary).name}. Select one to hear it said with its entry and "
                          "without it, or play them all; pick another voice to hear how it says them. Edit an "
                          "entry, or untick a word to take it out of the dictionary, then Save."
                          + (" Words this book says show a sentence they're in." if book is not None else ""))
        self.source = QComboBox()
        avail = sources(book) if book is not None and not dictionary else []
        for key in avail:
            self.source.addItem(bw.SOURCES[key], key)
        default = source if source in avail else ("bridges" if book is not None and book.audio_files
                                                  and "bridges" in avail
                                                  else "chapters" if "chapters" in avail else (avail or [""])[0])
        self.source.setCurrentIndex(max(0, self.source.findData(default)))
        self.source.currentIndexChanged.connect(self._fill_chapters)
        self.voice_note = QLabel()
        self.voice_note.setObjectName("Meta")
        self.chapter_list = QListWidget()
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
        self.table.setHorizontalHeaderLabels(["Word", "Says now", "Fix (IPA)", "Respelling (✓ Edge)", "Why"])
        self.table.horizontalHeaderItem(3).setToolTip(RESPELLING_TIP)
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
                                                      "Edge and Gemini the respelling if it's ticked")
        self.play_now.clicked.connect(lambda: self._play(False))
        self.play_fix.clicked.connect(lambda: self._play(True))
        self.in_sentence = QCheckBox("Use in sentence")
        self.in_sentence.setToolTip("Play the word in the sentence it's in, rather than on its own")
        self.play_all = button("▶  Play all (fixed)",
                               tip="Every word in the list with its fix, one after another, from the first; "
                                   "untick the ones that don't sound right as you go")
        self.play_all.clicked.connect(self._play_all_clicked)
        self.voice = QComboBox()
        self.voice.setToolTip("The voice that plays the words: the one these settings use now, or any named "
                              "voice, to hear which says them best. Nothing is changed by picking one.")
        self.voice.currentIndexChanged.connect(self._voice_changed)
        plays = QHBoxLayout()
        plays.addWidget(self.play_now)
        plays.addWidget(self.play_fix)
        plays.addWidget(self.in_sentence)
        plays.addStretch(1)
        plays.addWidget(QLabel("Voice"))
        plays.addWidget(self.voice)
        plays.addWidget(self.play_all)
        for w in (self.play_now, self.play_fix, self.play_all):
            w.setEnabled(False)
        self._labels = {self.play_now: self.play_now.text(), self.play_fix: self.play_fix.text()}
        self._single = None                      # the play button now speaking or playing its word (it says Stop)
        # Play all: "off", "playing" or "paused"; the words' clips by row as they're made
        self._all_state, self._all_order, self._all_pos = "off", [], 0
        self._say_all, self._stream = None, None

        # where the kept words go: a new dictionary named for the book, or one there is already
        self.also = QComboBox()
        self.also.setToolTip("The dictionary the words you keep go in. It becomes this book's first, so its "
                             "voices use it ahead of their others; any book can use it too. Its words aren't "
                             "asked about.")
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Dictionary name")
        self.new_name.setToolTip("The new dictionary's name, in your dictionaries folder")
        self.new_name.setMinimumWidth(300)
        self.also.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.also.currentIndexChanged.connect(lambda *_: self.new_name.setVisible(self.also.currentData() == NEW))
        if book is not None and not dictionary:
            self._fill_targets()
        self.save_btn = button("Save", accent=True)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save)
        close = button("Cancel")
        close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        self.save_to = QLabel("Save to")
        bottom.addWidget(self.save_to)
        bottom.addWidget(self.also)
        bottom.addWidget(self.new_name, 1)
        bottom.addStretch(1)
        bottom.addWidget(close)
        bottom.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(self.chapter_list, 1)     # fills the window until there are words to show
        for w in (self.status, self.bar):
            lay.addWidget(w)
        lay.addWidget(self.table, 1)
        self._lay = lay
        lay.addWidget(self.context)
        lay.addLayout(plays)
        lay.addLayout(bottom)
        self.resize(900, 640)
        if dictionary:
            self._start_review(dictionary)
            return
        if not avail:
            self.status.setText("This book has no text to look in yet.")
            self.find_btn.setEnabled(False)
        self._fill_chapters()

    # ------------------------------------------------------------ what to look in
    def _key(self) -> str:
        return self.source.currentData() or ""

    def _role(self) -> str:
        return self._review_role if self.review else bw.role(self._key())

    def _profile(self) -> dict:
        """The voice these settings use now."""
        from .. import voices
        if self._given_profile is None:
            return voices.profile(self.book, self.settings, self._role())
        p = dict(self._given_profile)
        return voices.with_book_dictionaries(self.book, p)

    # ------------------------------------------------------------ where the words go
    def _fill_targets(self):
        """A new dictionary named for the book, then the book's own (its first chosen), then the rest."""
        from .. import dictionary_files as df
        own = pronounce.dictionaries(self.book)
        folder = df.folder(self.settings)
        if folder:
            self.also.addItem("A new dictionary:", NEW)
        listed = []
        for path in own + [f for f in df.files(self.settings) if not any(df.same(f, o) for o in own)]:
            if Path(path).exists() and not any(df.same(path, q) for q in listed):
                listed.append(path)
                mine = any(df.same(path, o) for o in own)
                self.also.addItem(Path(path).stem + ("  (this book's)" if mine else ""), path)
        if not folder and not listed:
            self.also.addItem("This book's pronunciation.txt (choose a dictionaries folder in Settings to "
                              "share it)", str(pronounce.legacy_dictionary(self.book)))
        self.new_name.setText(pronounce.default_name(self.book))
        self.new_name.setCursorPosition(0)
        self.also.setCurrentIndex(1 if own and folder and self.also.count() > 1 else 0)
        self.new_name.setVisible(self.also.currentData() == NEW)

    def _target(self) -> str:
        """The dictionary to save to, made now if it's a new one."""
        from .. import dictionary_files as df
        target = self.also.currentData()
        if target == NEW:
            return str(pronounce.new_dictionary(self.book, df.folder(self.settings), self.new_name.text()))
        return target

    # ------------------------------------------------------------ the voice that plays them
    def _fill_voices(self):
        """Current settings (named for where they're from), then every named voice."""
        from .. import voices
        keep = self.voice.currentData()
        p = self._profile()
        custom = self._custom if self._custom is not None else (
            self.book is not None and voices.overridden(self.book, self._role()))
        where = p.get("conversion") or ("book custom" if custom else "global")
        self.voice.blockSignals(True)
        self.voice.clear()
        self.voice.addItem(f"Current settings ({where})", "")
        self.voice.setItemData(0, voices.describe(p), Qt.ToolTipRole)
        try:
            names = voices.named_voices().names()
        except Exception:  # noqa: BLE001
            names = []
        for name in names:
            if name != p.get("conversion"):
                self.voice.addItem(name, name)
                self.voice.setItemData(self.voice.count() - 1, voices.describe({"conversion": name}),
                                       Qt.ToolTipRole)
        self.voice.setCurrentIndex(max(0, self.voice.findData(keep)))
        self.voice.blockSignals(False)

    def _voice_profile(self) -> dict:
        """The voice picked to play the words: the current settings, or a named voice with their dictionaries."""
        from .. import voices
        p, name = self._profile(), self.voice.currentData()
        return voices.with_named_voice({**p, "conversion": name}) if name else p

    def _voice_changed(self, *_):
        self._all_stop()
        self._single_stop()

    def _fill_chapters(self):
        from .. import voices
        key = self._key()
        p = self._profile()
        self._fill_voices()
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

    def _chapters_small(self):
        """Once the words are in, the chapter list gives the room to them."""
        self.chapter_list.setMaximumHeight(170)
        self._lay.setStretchFactor(self.chapter_list, 0)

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
        for w in (self.source, self.chapter_list, self.all_box, self.find_btn, self.also, self.new_name):
            w.setEnabled(False)
        self.bar.show()
        also = [self.also.currentData()] if self.also.currentData() not in (None, NEW) else []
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
        self.status.setText(f"Of {asked} words the voice doesn't know, the AI would change how it says "
                            f"{len(fixes)}. Untick any to leave as they are, and edit the fixes if you like; "
                            "select one to hear it, or play them all.")
        self._fill_table(fixes)

    def _fill_table(self, fixes: list):
        self.fixes = fixes
        self.table.setRowCount(len(fixes))
        for r, w in enumerate(fixes):
            word = QTableWidgetItem(w.word)
            word.setFlags(word.flags() & ~Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            word.setCheckState(Qt.Checked)
            word.setToolTip(f"“{w.context}”" + (f"\nSaid {w.count} times" if w.count > 1 else ""))
            now = QTableWidgetItem(w.now)
            now.setFlags(now.flags() & ~Qt.ItemIsEditable)
            fix = QTableWidgetItem(w.ipa)
            fix.setToolTip("Standard IPA, which Kokoro and Google Chirp follow; double-click to edit")
            spell = QTableWidgetItem(w.respelling)
            spell.setFlags(spell.flags() | Qt.ItemIsUserCheckable)
            spell.setCheckState(Qt.Checked if w.marked else Qt.Unchecked)
            spell.setToolTip(RESPELLING_TIP)
            why = QTableWidgetItem(w.note)
            why.setFlags(why.flags() & ~Qt.ItemIsEditable)
            for c, item in enumerate((word, now, fix, spell, why)):
                self.table.setItem(r, c, item)
        self.table.show()
        self._chapters_small()
        self.table.selectRow(0)
        self.save_btn.setEnabled(True)
        self.play_all.setEnabled(bool(fixes))

    # ------------------------------------------------------------ reviewing a dictionary
    def _start_review(self, path: str):
        for w in (self.source, self.voice_note, self.chapter_list, self.all_box, self.find_btn, self.also,
                  self.new_name, self.save_to):
            w.hide()
        for i in range(self.layout().itemAt(1).layout().count()):     # the "Words from" row
            item = self.layout().itemAt(1).layout().itemAt(i)
            if item.widget() is not None:
                item.widget().hide()
        self.play_now.setText("▶  Without it")
        self.play_now.setToolTip("The selected word as the voice says it without this dictionary's entry")
        self.play_fix.setText("▶  With it")
        self.play_fix.setToolTip("The selected word with its entry: Kokoro and Google Chirp follow the IPA, "
                                 "Edge and Gemini the respelling if it's ticked")
        self._labels = {self.play_now: self.play_now.text(), self.play_fix: self.play_fix.text()}
        self.play_all.setText("▶  Play all")
        self._play_all_label = "▶  Play all"
        self.table.setHorizontalHeaderLabels(["Word", "Says now", "IPA", "Respelling (✓ Edge)", "In this book"])
        self.table.horizontalHeaderItem(3).setToolTip(RESPELLING_TIP)
        self.table.setColumnHidden(1, True)
        self.table.setColumnHidden(4, self.book is None)
        if self.book is None:                    # no book: no sentences, and the respelling takes the room
            self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
            self.in_sentence.hide()
        self._fill_voices()
        tools = bridge_audio.dictionary_tools()
        try:
            entries = tools.read_entries(path)
        except (OSError, UnicodeDecodeError) as exc:
            self.status.setText(f"Couldn't read it: {exc}")
            return
        fixes = []
        for word, value in entries:
            ipa, respelling = tools.parse_value(value)
            fixes.append(bw.Word(word, 0, "", ipa=ipa or "", respelling=respelling or "",
                                 marked=tools.respelling_marked(value)))
        self._original = {w.word: (w.ipa, w.respelling, w.marked) for w in fixes}
        self._fill_table(fixes)
        for r in range(len(fixes)):
            self.table.item(r, 0).setToolTip("Untick to take it out of the dictionary")
        n = len(fixes)
        self.status.setText(f"{n} word{'s' if n != 1 else ''}." if n else "This dictionary has no words yet.")
        if n and self.book is not None:
            self.status.setText(self.status.text() + " Looking for them in the book…")
            ex = _Examples(self.book, [w.word for w in fixes])
            t = self._thread(ex)
            ex.done.connect(self._examples)
            t.start()

    def _examples(self, found: dict, error: str):
        n = len(self.fixes)
        said = 0
        for r, w in enumerate(self.fixes):
            times, sentence = found.get(w.word.lower().replace("’", "'"), (0, ""))
            w.count, w.context = times, sentence
            said += bool(times)
            cell = self.table.item(r, 4)
            cell.setText(f"{times} time{'s' if times != 1 else ''}" if times else "")
        self.status.setText(f"{n} word{'s' if n != 1 else ''}; this book says {said} of them."
                            if not error else f"{n} words. Couldn't look in the book: {error}")
        self._selected()

    # ------------------------------------------------------------ listening
    def _row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _selected(self):
        r = self._row()
        ok = 0 <= r < len(self.fixes)
        context = self.fixes[r].context if ok else ""
        self.context.setText(f"“{context}”" if context else "")
        for w in (self.play_now, self.play_fix):
            w.setEnabled(ok)
        self.in_sentence.setEnabled(bool(context) or not self.review)

    def _cells(self, r: int) -> tuple[str, str, bool]:
        """The row's IPA and respelling, as edited, and whether Edge and Gemini use the respelling (ticked;
        a respelling with no IPA they always use)."""
        spell = self.table.item(r, 3)
        return (self.table.item(r, 2).text().strip().strip("/[]").strip(), spell.text().strip(),
                spell.checkState() == Qt.Checked)

    def _play(self, fixed: bool):
        btn = self.play_fix if fixed else self.play_now
        if self._single is btn:                  # it says Stop
            self._single_stop()
            return
        self._single_stop()
        r = self._row()
        if r < 0 or (self._say_thread is not None and self._say_thread.isRunning()):
            return
        if self._all_state == "playing":
            self._all_pause()
        w = self.fixes[r]
        ipa, respelling, marked = self._cells(r) if fixed else ("", "", False)
        if fixed and not ipa and not respelling:
            return
        self._single = btn
        btn.setText("■  Stop")
        self.status.setText("Speaking… (the first time takes a little while the voice loads)")
        text = w.context.replace("…", "") if self.in_sentence.isChecked() and w.context else None
        say = _Say(self.book, self.settings, w.word, ipa, text, self._role(), respelling, self._say_profile(fixed),
                   marked)
        self._say_thread = t = self._thread(say)
        say.done.connect(self._said)
        t.start()

    _say_thread: QThread | None = None
    _play_all_label = "▶  Play all (fixed)"

    def _say_profile(self, fixed: bool) -> dict:
        """The picked voice; reviewing, "without it" leaves out the dictionary being reviewed."""
        from .. import dictionary_files as df
        p = self._voice_profile()
        if self.review and not fixed:
            p = {**p, "dictionaries": [d for d in p.get("dictionaries") or [] if not df.same(d, self.review)]}
        return p

    def _said(self, path: str, error: str):
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            self._single_stop()
            return
        if self._single is None:                 # stopped while it was being spoken
            if self.status.text().startswith("Speaking"):
                self.status.setText("")
            return
        self.status.setText("")
        self._play_file(path)

    def _single_stop(self):
        """Stop the word playing (or about to) and put its button back."""
        btn, self._single = self._single, None
        if btn is not None:
            btn.setText(self._labels[btn])
            if self._player is not None:
                self._player.stop()

    def _single_status(self, status):
        from PySide6.QtMultimedia import QMediaPlayer
        if status in (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia):
            self._single_stop()

    def _play_file(self, path: str):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._out = QAudioOutput(self)
            self._player.setAudioOutput(self._out)
            self._player.mediaStatusChanged.connect(self._single_status)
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
        self._single_stop()
        words = [(r, self.fixes[r].word, *self._cells(r)) for r in range(self.table.rowCount())]
        words = [w for w in words if w[2] or w[3]]
        if not words:
            return
        self._all_order, self._all_pos = [w[0] for w in words], 0
        self._all_state = "playing"
        self.play_all.setText("⏸  Pause")
        self.status.setText("Speaking the fixed words… (the first takes a little while the voice loads)")
        self._say_all = say = _SayAll(self.book, self.settings, words, self._role(), self._say_profile(True))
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
        self.play_all.setText(self._play_all_label)
        if self.status.text().startswith(("Playing the fixed", "Speaking the fixed")):
            self.status.setText("")

    # ------------------------------------------------------------ saving
    def chosen(self) -> list[tuple[str, str, str]]:
        """The ticked words, as (word, ipa, respelling, marked)."""
        out = []
        for r in range(self.table.rowCount()):
            ipa, respelling, marked = self._cells(r)
            if self.table.item(r, 0).checkState() == Qt.Checked and (ipa or respelling):
                out.append((self.fixes[r].word, ipa, respelling, marked))
        return out

    def _save(self):
        if self.review:
            self._save_review()
            return
        chosen = self.chosen()
        if not chosen:
            self.reject()
            return
        try:
            target = self._target()
            for word, ipa, respelling, marked in chosen:
                pronounce.save(self.book, word, ipa, respelling, path=target, marked=marked)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Pronunciations", f"Couldn't save them: {exc}")
            return
        if Path(target).parent != self.book.folder:
            pronounce.use(self.book, target)                     # the book's first: its voices use it
        saved = f"Saved {len(chosen)} pronunciation(s) to {Path(target).name}."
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

    def _save_review(self):
        """Edited entries written back, unticked ones (after asking) taken out; the rest left as they are."""
        tools = bridge_audio.dictionary_tools()
        gone = [w.word for r, w in enumerate(self.fixes) if self.table.item(r, 0).checkState() != Qt.Checked]
        if gone and QMessageBox.question(
                self, "Take words out",
                f"Take {len(gone)} word{'s' if len(gone) != 1 else ''} out of {Path(self.review).name}? "
                + ", ".join(gone[:8]) + ("…" if len(gone) > 8 else "")) != QMessageBox.Yes:
            return
        changed = 0
        for r, w in enumerate(self.fixes):
            if self.table.item(r, 0).checkState() != Qt.Checked:
                continue
            ipa, respelling, marked = self._cells(r)
            if (ipa, respelling, marked) != self._original.get(w.word) and (ipa or respelling):
                tools.set_entry(self.review, pronounce.entry(w.word, ipa, respelling, marked))
                changed += 1
        for word in gone:
            tools.remove_entry(self.review, word)
        self.changed = changed + len(gone)
        self.accept()

    changed = 0

    def done(self, result):
        """Closing while the AI is still answering doesn't wait for it: the dialog (a child of the book
        page) stays alive, hidden, until its thread ends, and is then deleted."""
        self._all_stop()
        self._single_stop()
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
