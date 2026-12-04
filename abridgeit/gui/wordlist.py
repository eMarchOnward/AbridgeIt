"""Build or edit a pronunciation dictionary by walking through its words, one at a time (from NarrateIt)."""

import re
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ..speech.dictionary import (
    NEW_DICTIONARY, load_dictionary, parse_value, read_entries, remove_entry, set_entry,
)
from ..speech.engines import engine_info


def parse_word_list(text: str) -> list[str]:
    """Words and phrases from a list: one per line, or separated by commas, semicolons or tabs.

    '#' starts a comment, and for 'word = …' lines (another dictionary) only the word is taken.
    Duplicates are dropped, ignoring case; the order is kept.
    """
    words, seen = [], set()
    for line in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line).partition("=")[0]
        for w in re.split(r"[,;\t]", line):
            w = w.strip().strip("\"'“”‘’()[]").strip()
            if any(c.isalnum() for c in w) and w.casefold() not in seen:
                seen.add(w.casefold())
                words.append(w)
    return words


class WordListDialog(QDialog):
    """Set up a word list, then go through it: listen, respell, Accept or Skip.

    Accepted entries are written to the dictionary straight away, so closing part-way loses
    nothing. A new dictionary is only created when the first word is accepted.

    edit: go through the entries of the target dictionary itself, with no word list to set up.
    """

    def __init__(self, win, folder: Path, target: Path | None = None, edit: bool = False):
        super().__init__(win)
        self.edit = edit
        self.new_file = False
        self.win = win  # the main window: speaks entries and turns respellings into phonemes
        self.folder = folder
        self.target = target  # None: a new dictionary, named on the first page
        self.words: list[str] = []
        self.index = 0
        self.accepted: dict[int, str] = {}  # word index -> the line written
        self.sounds: dict[int, str] = {}    # word index -> what was typed in Sounds like
        self.skipped: set[int] = set()
        self.current: dict[int, str] = {}   # edit: word index -> the line now in the dictionary
        self.removed: set[int] = set()      # edit: word indexes taken out of the dictionary
        self.setWindowTitle(f"Add Words to {target.name}" if target else "New Dictionary from a Word List")
        self.resize(640, 480)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._make_setup_page())
        self.pages.addWidget(self._make_walk_page())
        layout = QVBoxLayout(self)
        layout.addWidget(self.pages)
        # Enter in Sounds like plays the word; it mustn't also press Accept or Skip
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
            b.setDefault(False)
        if edit:
            self._load_entries()

    # ── Page 1: the word list ─────────────────────────────────────────────────

    def _make_setup_page(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        intro = QLabel("Paste or load a list of words to check: one per line, or separated by commas. "
                       "You'll hear each one in turn. Respell the ones that sound wrong and Accept them; "
                       "Skip the rest. Only the words you accept go in the dictionary.")
        intro.setWordWrap(True)
        vbox.addWidget(intro)
        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText("e.g. dawkins")
        if self.target is None:
            row = QHBoxLayout()
            row.addWidget(QLabel("Dictionary name:"))
            row.addWidget(self.name_field)
            vbox.addLayout(row)
        self.list_edit = QPlainTextEdit()
        self.list_edit.setPlaceholderText("Smolin\nTiktaalik\nPhanerozoic, Archaeopteryx, coelacanth")
        self.list_edit.textChanged.connect(self._update_count)
        vbox.addWidget(self.list_edit, stretch=1)
        row = QHBoxLayout()
        load_btn = QPushButton("Load File…")
        load_btn.setToolTip("Read the words from a text file (a dictionary file works too: its words are used)")
        load_btn.clicked.connect(self._load_file)
        row.addWidget(load_btn)
        self.count_label = QLabel()
        self.count_label.setObjectName("Meta")
        row.addWidget(self.count_label)
        row.addStretch()
        vbox.addLayout(row)
        self.skip_existing = QCheckBox(f"Skip words already in {self.target.name}" if self.target else "")
        self.skip_existing.setChecked(True)
        self.skip_existing.setVisible(self.target is not None)
        self.skip_existing.toggled.connect(self._update_count)
        vbox.addWidget(self.skip_existing)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self._start)
        row.addWidget(cancel)
        row.addWidget(self.start_btn)
        vbox.addLayout(row)
        self._update_count()
        return w

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Word List", str(self.folder),
                                              "Text files (*.txt *.md *.csv);;All files (*)")
        if path:
            try:
                self.list_edit.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError) as e:
                QMessageBox.warning(self, "Couldn't Read", f"{Path(path).name}: {e}")

    def _existing(self) -> set[str]:
        if self.target is None or not self.target.exists() or not self.skip_existing.isChecked():
            return set()
        try:
            return set(load_dictionary(str(self.target)))
        except (OSError, UnicodeDecodeError, ValueError):
            return set()

    def _words_to_check(self) -> tuple[list[str], int]:
        """(words, how many were left out because the dictionary already has them)."""
        words = parse_word_list(self.list_edit.toPlainText())
        existing = self._existing()
        keep = [w for w in words if w.lower() not in existing]
        return keep, len(words) - len(keep)

    def _update_count(self, *_):
        words, known = self._words_to_check()
        text = f"{len(words)} word{'s' if len(words) != 1 else ''}"
        if known:
            text += f" ({known} already in the dictionary, skipped)"
        self.count_label.setText(text)
        self.start_btn.setEnabled(bool(words))

    def _load_entries(self):
        """Edit mode: the word list is the dictionary. The first word shows once the window is up."""
        entries = read_entries(str(self.target))
        self.words = [word for word, _ in entries]
        self.current = {i: f"{word} = {value}" for i, (word, value) in enumerate(entries)}
        self.setWindowTitle(f"Edit {self.target.name}")
        self.sounds_field.setPlaceholderText("type a new sounds-like spelling, e.g. fanner uh ZOH ik, "
                                             "or edit the Entry line")
        self.entry_field.setToolTip("The line in the dictionary. Edit it to change the phonemes, e.g. to "
                                    "move a stress mark ˈ.")
        self.play_btn.setText("▶ &Without Entry")
        self.play_btn.setToolTip("Hear how the word is said with no dictionary (Alt+W)")
        self.play_change_btn.setText("▶ &Play Entry")
        self.play_change_btn.setToolTip("Hear the word with the entry as shown (Alt+P, or Enter in Sounds like)")
        self.skip_btn.setToolTip("Leave this entry as it is, undoing any changes here (Alt+S)")
        self.accept_btn.setToolTip("Save this entry to the dictionary and go on to the next word (Alt+A)")
        self.done_btn.setToolTip("Stop here. Changes you've accepted are already saved.")
        self.remove_btn.show()
        self.pages.setCurrentIndex(1)
        QTimer.singleShot(0, lambda: self._show_word(0))

    def _start(self):
        if self.target is None:
            from ..speech.model import safe_filename
            name = self.name_field.text().strip().removesuffix(".txt")
            if not name:
                QMessageBox.information(self, "No Name", "Give the new dictionary a name.")
                return
            path = self.folder / f"{safe_filename(name, 80)}.txt"
            if path.exists():
                QMessageBox.warning(self, "Already Exists", f"{path.name} already exists: use Add Words "
                                    "to add to it, or choose another name.")
                return
            self.target = path
            self.new_file = True
        self.words, _ = self._words_to_check()
        self.setWindowTitle(f"{'New dictionary' if self.new_file else 'Add Words to'} {self.target.name}")
        self.pages.setCurrentIndex(1)
        self._show_word(0)

    # ── Page 2: one word at a time ────────────────────────────────────────────

    def _make_walk_page(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("Meta")
        self.find_field = QLineEdit()
        self.find_field.setPlaceholderText("Find a word…  (Ctrl+F)")
        self.find_field.setToolTip("Type part of a word and press Enter (or pick it from the list) to go "
                                   "straight to it. Enter again finds the next one.")
        self.find_field.setClearButtonEnabled(True)
        self.find_field.setMaximumWidth(260)
        self._find_model = QStringListModel(self)
        completer = QCompleter(self._find_model, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.activated.connect(self._find)
        self.find_field.setCompleter(completer)
        self.find_field.returnPressed.connect(lambda: self._find(self.find_field.text()))
        QShortcut(QKeySequence.StandardKey.Find, self, lambda: (self.find_field.setFocus(),
                                                               self.find_field.selectAll()))
        top = QHBoxLayout()
        top.addWidget(self.progress_label)
        top.addStretch()
        top.addWidget(self.find_field)
        vbox.addLayout(top)
        self.word_label = QLabel()
        # The app's style sheet sets every widget's font, so a bigger one has to be a style too
        self.word_label.setStyleSheet("font-family: Georgia; font-size: 20pt; font-weight: bold;")
        self.word_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self.word_label)
        self.current_label = QLabel()
        self.current_label.setObjectName("Meta")
        self.current_label.setFont(QFont("Segoe UI", 10))
        self.current_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self.current_label)

        form = QFormLayout()
        self.sounds_field = QLineEdit()
        self.sounds_field.setPlaceholderText("leave empty if it sounds right; else e.g. fanner uh ZOH ik")
        self.sounds_field.setToolTip("Spell it how it should sound, with the stressed part in CAPITALS. "
                                     "Press Enter to hear it.")
        self.sounds_field.textEdited.connect(self._on_sounds_edited)
        self.sounds_field.returnPressed.connect(lambda: self._play(with_change=True))
        self.entry_field = QLineEdit()
        self.entry_field.setFont(QFont("Segoe UI", 10))
        self.entry_field.setPlaceholderText("the dictionary line, filled in from Sounds like")
        self.entry_field.setToolTip("What goes in the dictionary. You can edit it, e.g. to move a stress "
                                    "mark ˈ in phonemes.")
        self.entry_field.textChanged.connect(self._update_buttons)
        phonemes_btn = QPushButton("Get Phonemes")
        phonemes_btn.setToolTip("Turn the respelling (or the word) into exact phonemes to fine-tune")
        phonemes_btn.clicked.connect(self._get_phonemes)
        entry_row = QHBoxLayout()
        entry_row.addWidget(self.entry_field)
        entry_row.addWidget(phonemes_btn)
        self.sentence_field = QLineEdit()
        self.sentence_field.setPlaceholderText("(optional) a sentence using the word, to hear it in context")
        form.addRow("Sounds like:", self.sounds_field)
        form.addRow("Entry:", entry_row)
        form.addRow("Test with:", self.sentence_field)
        vbox.addLayout(form)

        self.voice = QComboBox()
        self.voice.setToolTip("The voice words are tried with. Voices differ in what "
                              "dictionary entries they can use: Kokoro and Google Chirp take phonemes, Edge and "
                              "Gemini only respellings.")
        for i in range(self.win.voice.count()):
            self.voice.addItem(self.win.voice.itemText(i), self.win.voice.itemData(i))
        self.voice.setCurrentIndex(self.win.voice.currentIndex())
        self.voice.currentIndexChanged.connect(self._voice_changed)
        form.addRow("Voice:", self.voice)
        self.engine_note = QLabel()
        self.engine_note.setObjectName("Meta")
        self.engine_note.setWordWrap(True)
        self.engine_note.setStyleSheet("color: #b4572e;")
        self.entry_field.textChanged.connect(self._update_engine_note)

        row = QHBoxLayout()
        self.play_btn = QPushButton("▶ &Play")
        self.play_btn.setToolTip("Hear the word as it's said now (Alt+P)")
        self.play_btn.clicked.connect(lambda: self._play(with_change=False))
        self.play_change_btn = QPushButton("▶ With &Change")
        self.play_change_btn.setToolTip("Hear it with your respelling (Alt+C, or Enter in Sounds like)")
        self.play_change_btn.clicked.connect(lambda: self._play(with_change=True))
        self.autoplay = QCheckBox("Play each word as it comes up")
        self.autoplay.setChecked(True)
        row.addWidget(self.play_btn)
        row.addWidget(self.play_change_btn)
        row.addStretch()
        row.addWidget(self.autoplay)
        vbox.addLayout(row)
        vbox.addWidget(self.engine_note)
        vbox.addStretch()

        self.status_label = QLabel()
        self.status_label.setObjectName("Meta")
        self.status_label.setWordWrap(True)
        vbox.addWidget(self.status_label)
        row = QHBoxLayout()
        self.back_btn = QPushButton("◀ &Back")
        self.back_btn.clicked.connect(lambda: self._show_word(self.index - 1))
        self.done_btn = QPushButton("&Done")
        self.done_btn.setToolTip("Stop here. Words you've accepted are already saved.")
        self.done_btn.clicked.connect(self._finish)
        self.skip_btn = QPushButton("&Skip")
        self.skip_btn.setToolTip("It sounds fine: leave it out of the dictionary (Alt+S)")
        self.skip_btn.clicked.connect(self._skip)
        self.accept_btn = QPushButton("✓ &Accept")
        self.accept_btn.setToolTip("Add this entry to the dictionary and go on to the next word (Alt+A)")
        self.accept_btn.clicked.connect(self._accept_word)
        row.addWidget(self.back_btn)
        row.addWidget(self.done_btn)
        self.remove_btn = QPushButton("&Remove")
        self.remove_btn.setToolTip("Take this word out of the dictionary (Alt+R)")
        self.remove_btn.clicked.connect(self._remove_word)
        self.remove_btn.hide()
        row.addSpacing(16)
        row.addWidget(self.remove_btn)
        row.addStretch()
        row.addWidget(self.skip_btn)
        row.addWidget(self.accept_btn)
        vbox.addLayout(row)
        return w

    @property
    def word(self) -> str:
        return self.words[self.index]

    def _voice_changed(self, i: int):
        self.win.voice.setCurrentIndex(i)      # the Dictionaries window speaks with its Voice choice
        self._update_engine_note()

    def _update_engine_note(self, *_):
        """Say when the entry won't do anything with this voice."""
        try:
            info = engine_info(self.win._tts().engine)
        except Exception:
            self.engine_note.setText("")
            return
        phonemes, respelling = parse_value(self.entry_field.text().partition("=")[2])
        text = ""
        if phonemes and info.pronunciations == "respell" and not respelling:
            text = (f"{info.short} voices can't use phonemes, so this entry does nothing with them. Add a "
                    f"respelling after a bar ({self.word} = /{phonemes}/ | how it sounds), or type one in "
                    "Sounds like and click Get Phonemes (that keeps both).")
        elif phonemes and info.pronunciations == "respell":
            text = f"{info.short} uses this entry's respelling ({respelling}); Kokoro and Google Chirp its phonemes."
        self.engine_note.setText(text)

    def _find(self, text: str):
        """Go to the word matching text: the whole word, else one starting with it, else one containing
        it, looking from the word after this one (so Enter again finds the next)."""
        t = text.strip().lower()
        if not t or not self.words:
            return
        n = len(self.words)
        order = [(self.index + 1 + k) % n for k in range(n)]
        for test in (lambda w: w == t, lambda w: w.startswith(t), lambda w: t in w):
            hit = next((i for i in order if test(self.words[i].lower())), None)
            if hit is not None:
                self._show_word(hit)
                self.find_field.setFocus()
                return
        self.status_label.setText(f"No word with “{text.strip()}” in it.")

    def _show_word(self, index: int):
        if index < 0:
            return
        if index >= len(self.words):
            self._finish()
            return
        self.index = index
        if self._find_model.stringList() != self.words:
            self._find_model.setStringList(self.words)
        self.word_label.setText(self.word)
        self.progress_label.setText(f"Word {index + 1} of {len(self.words)}")
        value = self.current[index].partition("=")[2].strip() if self.edit else ""
        self.current_label.setText(f"Removed from the dictionary (was {value}). Accept puts it back, at the end."
                                   if index in self.removed else
                                   f"In the dictionary: {value}" if self.edit else "")
        self.sounds_field.setText(self.sounds.get(index, ""))
        self.entry_field.setText(self.accepted.get(index, ""))
        if not self.entry_field.text():
            self._on_sounds_edited()
        self.sentence_field.clear()
        self.sounds_field.setFocus()
        self._update_buttons()
        self._update_engine_note()
        if self.autoplay.isChecked() and index not in self.accepted and index not in self.removed:
            self._play(with_change=self.edit)

    def _on_sounds_edited(self, *_):
        sounds = self.sounds_field.text().strip()
        self.sounds[self.index] = sounds
        # Lowercased: CAPITALS only mark stress for Get Phonemes, and "ZOH" might be read as letters
        self.entry_field.setText(f"{self.word} = {sounds.lower()}" if sounds
                                 else self.current.get(self.index, ""))

    def _entry(self) -> str:
        word, _, value = self.entry_field.text().partition("=")
        return f"{word.strip()} = {value.strip()}" if word.strip() and value.strip() else ""

    def _update_buttons(self, *_):
        has_entry = bool(self._entry())
        self.accept_btn.setEnabled(has_entry)
        self.play_change_btn.setEnabled(has_entry)
        self.back_btn.setEnabled(self.index > 0)
        self.remove_btn.setEnabled(self.index not in self.removed)
        state = ("removed" if self.index in self.removed else
                 "accepted" if self.index in self.accepted else
                 "skipped" if self.index in self.skipped else "")
        self.status_label.setText(
            f"{len(self.accepted)} {'changed' if self.edit else 'accepted'}, "
            + (f"{len(self.removed)} removed, " if self.edit else "") + f"{len(self.skipped)} skipped"
            f" · saving to {self.target.name}" + (f" · this word was {state}" if state else ""))

    def _test_text(self) -> str:
        return self.sentence_field.text().strip() or self.word

    def _play(self, with_change: bool):
        entry = self._entry() if with_change else None
        if with_change and not entry:
            return
        if not self.win.speak_entry(self._test_text(), entry):
            self.status_label.setText("Busy – try again in a moment.")

    def _get_phonemes(self):
        # A respelling already in the Entry line is a better start than the word's spelling
        value = self.entry_field.text().partition("=")[2].strip()
        word = self.word
        source = self.sounds_field.text().strip() or (value if value and not value.startswith("/") else word)
        index = self.index
        old_backup = parse_value(value)[1] if value.startswith("/") else None
        respelling = self.sounds_field.text().strip().lower() or (value if value and not value.startswith("/")
                                                                  else old_backup)
        backup = f" | {respelling}" if respelling else ""   # for voices that can't take phonemes

        def done(ps):
            if self.index == index:
                self.entry_field.setText(f"{word} = /{ps}/{backup}")
        self.win.respelling_to_phonemes(source, done)

    def _accept_word(self):
        entry = self._entry()
        if not entry:
            return
        if self.edit and entry == self.current[self.index] and self.index not in self.removed:  # nothing to save
            self._skip()
            return
        try:
            if not self.target.exists():
                self.target.write_text(NEW_DICTIONARY, encoding="utf-8")
            set_entry(str(self.target), entry, self.word if self.edit else None)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            QMessageBox.warning(self, "Couldn't Save", f"{self.target.name}: {e}")
            return
        self.accepted[self.index] = entry
        self.skipped.discard(self.index)
        self.removed.discard(self.index)
        if self.edit:  # the entry may have a new word, and Back should find it
            self.current[self.index] = entry
            self.words[self.index] = entry.partition("=")[0].strip()
        self.win._note(f"{'Saved in' if self.edit else 'Added to'} {self.target.name}: {entry}")
        self._show_word(self.index + 1)

    def _remove_word(self):
        word = self.word
        try:
            remove_entry(str(self.target), word)
        except (OSError, UnicodeDecodeError) as e:
            QMessageBox.warning(self, "Couldn't Remove", f"{self.target.name}: {e}")
            return
        self.removed.add(self.index)
        self.accepted.pop(self.index, None)
        self.skipped.discard(self.index)
        self.win._note(f"Removed from {self.target.name}: {self.current[self.index]}")
        self._show_word(self.index + 1)

    def _skip(self):
        if self.index not in self.accepted and self.index not in self.removed:
            self.skipped.add(self.index)
        self._show_word(self.index + 1)

    def _finish(self):
        n = len(self.accepted)
        if self.target is not None and self.pages.currentIndex() == 1:
            if self.edit:
                self.win._note(f"Finished editing {self.target.name}: {n} entr{'ies' if n != 1 else 'y'} changed, "
                               f"{len(self.removed)} removed")
            elif n:
                self.win._note(f"Word list done: {n} word{'s' if n != 1 else ''} added to {self.target.name}")
            elif self.new_file:
                self.win._note(f"Word list done: nothing accepted, so {self.target.name} wasn't created")
        self.accept()
