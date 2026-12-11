"""Editing one voice profile (voices.py): one of the named voices, or engine, voice and blend,
speed, pauses and pronunciation set here; dictionaries; preview."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QSlider, QSpinBox, QVBoxLayout,
                               QWidget)

from .. import bridge_audio, voices
from .common import button

ENGINES = {"onnx": "Kokoro (ONNX Runtime, offline)", "torch": "Kokoro (PyTorch, offline)",
           "edge": "Microsoft Edge voices (online)"}
SAMPLES = {
    "narrator": "Misty slowly walked into the room, her tail held high. Cats communicate with far more than "
                "meows: posture, scent and the position of their ears all carry meaning.",
    "bridge": "The author describes how Amazon, Duolingo and others adopted similar policies, and how the "
              "drive to build AI proficiency pulls employees into constant offloading.",
}


def note(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setObjectName("DropHint")
    return lbl


def _combo(items: dict, current) -> QComboBox:
    box = QComboBox()
    for data, label in items.items():
        box.addItem(label, data)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def _dspin(lo, hi, value, step, suffix="", decimals=2) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(lo, hi)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


class _Preview(QObject):
    done = Signal(str, str)        # wav path, error

    def __init__(self, settings, profile: dict, text: str):
        super().__init__()
        self.settings, self.profile, self.text = settings, profile, text

    def run(self):
        try:
            import soundfile as sf
            audio = bridge_audio.speak(self.settings, self.text, self.profile)
            path = Path(tempfile.gettempdir()) / "abridgeit_voice_preview.wav"
            sf.write(path, audio, bridge_audio.SR, subtype="PCM_16")
            self.done.emit(str(path), "")
        except Exception as exc:
            self.done.emit("", f"{type(exc).__name__}: {exc}")


class VoiceEditor(QWidget):
    """One voice. profile() returns what's set; set_profile() fills the controls; edited: any change."""
    edited = Signal()

    def __init__(self, settings, role: str, profile: dict, parent=None):
        super().__init__(parent)
        self.settings, self.role = settings, role
        self._thread: QThread | None = None
        self._player = None
        try:
            names = bridge_audio.voice_names(settings)
        except Exception:
            names = [profile.get("voice", "af_heart")]
        labels = {v: bridge_audio.voice_label(v) for v in names}

        # where the voice comes from: one of the named voices, or set here
        self.source = QComboBox()
        self.source.setToolTip("Use one of the named voices: every option and engine (Kokoro, Edge, Google), "
                               "kept in step when it's changed.\nOr set the voice here.")
        self._source = ""
        self._fill_sources("")
        self.source.currentIndexChanged.connect(self._source_changed)
        named_btn = button("Named voices…", tip="Make, change and try named voices")
        named_btn.clicked.connect(self._open_named)
        self.source_row = QHBoxLayout()
        self.source_row.addWidget(self.source, 1)
        self.source_row.addWidget(named_btn)
        self.conversion_note = note("")
        self.conversion_row = QHBoxLayout()
        self.conversion_row.addWidget(self.conversion_note, 1)
        from .voices_window import signals
        signals.changed.connect(self._named_changed)

        self.engine = _combo(ENGINES, profile.get("engine", "onnx"))
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.voice = _combo(labels, profile.get("voice"))
        self.blend = _combo({"": "No blend", **labels}, profile.get("blend_voice", ""))
        self.blend_amount = QSlider(Qt.Horizontal)
        self.blend_amount.setRange(0, 100)
        self.blend_label = QLabel()
        self.blend_label.setMinimumWidth(40)
        self.blend_amount.valueChanged.connect(lambda v: self.blend_label.setText(f"{v}%"))
        self.blend_row = blend_row = QHBoxLayout()
        blend_row.addWidget(self.blend, 1)
        blend_row.addWidget(self.blend_amount, 1)
        blend_row.addWidget(self.blend_label)
        self.edge_voice = QComboBox()
        self.edge_voice.setEditable(True)
        self.speed = _dspin(0.5, 2.0, 1.0, 0.05, "×")
        self.sentence_pause = _dspin(0, 2, 0.25, 0.05, " s")
        self.clause_pause = _dspin(0, 2, 0.1, 0.05, " s")
        self.paragraph_pause = _dspin(0, 3, 0.6, 0.1, " s", 1)
        self.phonemizer = _combo({"misaki": "Misaki (best for English)", "espeak": "espeak-ng"}, "misaki")
        self.paragraphs = QCheckBox("Speak a paragraph at a time")
        self.paragraphs.setToolTip(
            "On: each paragraph is spoken in one go, so the voice carries its tone and rhythm from sentence to\n"
            "sentence. The reader's sentence times are found in the audio afterwards: close, though not exact.\n"
            "Off: each sentence is spoken on its own, so every sentence's time is exact.")
        self.piece_chars = QSpinBox()
        self.piece_chars.setRange(200, 4000)
        self.piece_chars.setSingleStep(100)
        self.piece_chars.setSuffix(" characters")
        self.piece_chars.setToolTip("Longest piece spoken at once: a longer paragraph is split between sentences "
                                    "into even pieces")
        self.paragraphs.toggled.connect(self.piece_chars.setEnabled)
        self.narrating_row = QHBoxLayout()
        self.narrating_row.addWidget(self.paragraphs)
        self.narrating_row.addWidget(QLabel("  Longest piece"))
        self.narrating_row.addWidget(self.piece_chars)
        self.narrating_row.addStretch(1)
        self.dicts = QListWidget()
        self.dicts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.dicts.setMaximumHeight(96)
        self.dicts.setToolTip("In order of priority: where a word is in more than one, the one nearest the top wins")
        self.dicts.itemDoubleClicked.connect(lambda it: self._open_dictionaries(it.text()))
        choose = button("Choose…", tip="Tick the dictionaries in the dictionaries folder to use, and put them in order")
        choose.clicked.connect(self._choose_dicts)
        add = button("Add…", tip="Add a dictionary from any folder")
        add.clicked.connect(self._add_dict)
        remove = button("Remove")
        remove.clicked.connect(lambda: [self.dicts.takeItem(self.dicts.row(i)) for i in self.dicts.selectedItems()])
        manage = button("Dictionaries…", tip="Make and edit dictionaries: try words, respell them, add entries")
        manage.clicked.connect(lambda: self._open_dictionaries(
            self.dicts.currentItem().text() if self.dicts.currentItem() else ""))
        dict_btns = QVBoxLayout()
        for b in (choose, add, remove, manage):
            dict_btns.addWidget(b)
        dict_btns.addStretch(1)
        # where this voice is kept, for changes the Dictionaries window makes: "app" or a book's folder
        self.where = lambda: "app"
        self.book = None                 # the book whose voice this is (its settings), for reviewing dictionaries
        from .dictionaries_window import signals as dict_signals
        dict_signals.lists_changed.connect(self._lists_changed)
        dict_row = QHBoxLayout()
        dict_row.addWidget(self.dicts, 1)
        dict_row.addLayout(dict_btns)

        self.form = form = QFormLayout()
        form.addRow("Voice from", self.source_row)
        form.addRow("", self.conversion_row)
        form.addRow("Engine", self.engine)
        form.addRow("Voice", self.voice)
        form.addRow("Blend with", blend_row)
        form.addRow("Edge voice", self.edge_voice)
        form.addRow("Speed", self.speed)
        form.addRow("Pause after a sentence", self.sentence_pause)
        form.addRow("Pause after a comma", self.clause_pause)
        form.addRow("Pause between paragraphs", self.paragraph_pause)
        form.addRow("Pronunciation", self.phonemizer)
        form.addRow("Narrating", self.narrating_row)
        # a book's own dictionaries, used ahead of this list (set in the book's settings, not here)
        self.book_dicts_note = QLabel()
        self.book_dicts_note.setWordWrap(True)
        self.book_dicts_note.setObjectName("DropHint")
        self.book_dicts_note.setVisible(False)
        form.addRow("Dictionaries", dict_row)
        form.addRow("", self.book_dicts_note)

        self.sample = QPlainTextEdit(SAMPLES.get(role, SAMPLES["bridge"]))
        self.sample.setMaximumHeight(54)
        self.preview_btn = button("▶  Preview", accent=True)
        self.preview_btn.clicked.connect(self._preview)
        self.status = note("")
        row = QHBoxLayout()
        row.addWidget(self.preview_btn)
        row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(form)
        layout.addWidget(self.sample)
        layout.addLayout(row)
        layout.addWidget(self.status)
        self.set_profile(profile)
        for box in (self.source, self.engine, self.voice, self.blend, self.phonemizer):
            box.currentIndexChanged.connect(self.edited)
        self.edge_voice.editTextChanged.connect(self.edited)
        for w in (self.blend_amount, self.speed, self.sentence_pause, self.clause_pause, self.paragraph_pause,
                  self.piece_chars):
            w.valueChanged.connect(self.edited)
        self.paragraphs.toggled.connect(self.edited)
        self.dicts.model().rowsInserted.connect(self.edited)
        self.dicts.model().rowsRemoved.connect(self.edited)

    # ------------------------------------------------------------ values
    def _fill_sources(self, select: str):
        """'Set here' and the named voices, select chosen (kept, marked "not found", if it's gone)."""
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("Set here", "")
        try:
            names = voices.named_voices().names()
        except Exception:
            names = []
        for name in names:
            self.source.addItem(f"Named voice: {name}", name)
        i = self.source.findData(select or "")
        if select and i < 0:
            self.source.addItem(f"Named voice: {select} (not found)", select)
            i = self.source.count() - 1
        self.source.setCurrentIndex(max(0, i))
        self._source = self.source.currentData() or ""
        self.source.blockSignals(False)

    def _named_changed(self):
        """The named voices changed (Named voices window): refresh the list and the description."""
        current = self.source.currentData() or ""
        self._fill_sources(current)
        if (self.source.currentData() or "") != current:
            self.edited.emit()
        self._engine_changed()

    def _open_named(self):
        from .voices_window import open_window
        open_window(self.settings, self.source.currentData() or "")

    def set_profile(self, p: dict):
        self._fill_sources(p.get("conversion") or "")
        self.engine.setCurrentIndex(max(0, self.engine.findData(p.get("engine", "onnx"))))
        for box, value in ((self.voice, p.get("voice")), (self.blend, p.get("blend_voice", "")),
                           (self.phonemizer, p.get("phonemizer", "misaki"))):
            i = box.findData(value)
            if i >= 0:
                box.setCurrentIndex(i)
        self.blend_amount.setValue(int(p.get("blend_amount") or 0))
        self.blend_label.setText(f"{self.blend_amount.value()}%")
        self.edge_voice.setEditText(p.get("edge_voice") or voices.DEFAULT_NARRATOR["edge_voice"])
        self.speed.setValue(float(p.get("speed", 1.0)))
        self.sentence_pause.setValue(float(p.get("sentence_pause", 0.25)))
        self.clause_pause.setValue(float(p.get("clause_pause", 0.1)))
        self.paragraph_pause.setValue(float(p.get("paragraph_pause", 0.6)))
        self.paragraphs.setChecked(bool(p.get("paragraphs", True)))
        self.piece_chars.setValue(int(p.get("piece_chars") or 1000))
        self.piece_chars.setEnabled(self.paragraphs.isChecked())
        self.dicts.clear()
        self.dicts.addItems([d for d in p.get("dictionaries") or [] if d])
        self._engine_changed()

    def profile(self) -> dict:
        blend = self.blend.currentData() or ""
        return {"conversion": self.source.currentData() or "",
                "engine": self.engine.currentData(), "voice": self.voice.currentData(), "blend_voice": blend,
                "blend_amount": self.blend_amount.value() if blend else 0,
                "edge_voice": self.edge_voice.currentText().strip() or voices.DEFAULT_NARRATOR["edge_voice"],
                "speed": self.speed.value(), "sentence_pause": self.sentence_pause.value(),
                "clause_pause": self.clause_pause.value(), "paragraph_pause": self.paragraph_pause.value(),
                "phonemizer": self.phonemizer.currentData(),
                "paragraphs": self.paragraphs.isChecked(), "piece_chars": self.piece_chars.value(),
                "dictionaries": [self.dicts.item(i).text() for i in range(self.dicts.count())]}

    def _engine_changed(self, *_):
        engine = self.engine.currentData()
        kokoro = engine in ("onnx", "torch")
        for w in (self.voice, self.blend, self.blend_amount, self.blend_label):
            w.setEnabled(kokoro)
        # a named voice: its own settings stand in for all of the voice's rows
        conv = self.source.currentData() or ""
        own = not conv
        for w in (self.engine, self.voice, self.blend_row, self.speed):
            self.form.setRowVisible(w, own)
        self.form.setRowVisible(self.edge_voice, own and engine == "edge")
        for w in (self.sentence_pause, self.clause_pause, self.phonemizer):
            self.form.setRowVisible(w, own and engine == "onnx")
        self.form.setRowVisible(self.paragraph_pause, own and self.role == "narrator")
        self.form.setRowVisible(self.narrating_row, own and self.role == "narrator")
        self.form.setRowVisible(self.conversion_row, bool(conv))
        if conv:
            self.conversion_note.setText(voices.describe({"conversion": conv}) + ". Changes made to it are used here too.")

    def _source_changed(self, *_):
        new = self.source.currentData() or ""
        if not new and self._source:                 # set here, starting from the conversion it was
            self.set_profile({**voices.with_named_voice({**self.profile(), "conversion": self._source}), "conversion": ""})
        self._source = new
        self._engine_changed()

    def show_book_dictionaries(self, paths: list[str]) -> None:
        """Say which of a book's own dictionaries this voice uses ahead of its list ("" if it has none)."""
        from pathlib import Path as _P
        names = [_P(d).stem for d in paths if d]
        self.book_dicts_note.setText("Also used, ahead of these: this book's own " + ("dictionary " if len(names) == 1
                                     else "dictionaries ") + ", ".join(names) + " (above the voice tabs)")
        self.book_dicts_note.setVisible(bool(names))

    def _dict_list(self) -> list[str]:
        return [self.dicts.item(i).text() for i in range(self.dicts.count())]

    def _set_dict_list(self, dictionaries: list[str]):
        self.dicts.clear()
        self.dicts.addItems([d for d in dictionaries if d])

    def _choose_dicts(self):
        from .. import dictionary_files
        from .dictpicker import DictionaryPickerDialog
        dialog = DictionaryPickerDialog(self, dictionary_files.files(self.settings), self._dict_list(),
                                        review=lambda path, chosen: self._review(dialog, path, chosen))
        dialog.setWindowTitle("Pronunciation dictionaries")
        if dialog.exec():
            self._set_dict_list(dialog.chosen())

    def _review(self, parent, path: str, chosen: list[str]):
        """A dictionary's words in the Pronunciations window, played by this voice as it's set here (with the
        dictionaries ticked) or any named voice, to edit or take out."""
        from .pronunciation_dialog import PronunciationDialog
        dlg = PronunciationDialog(self.book, self.settings, parent, dictionary=path, role=self.role,
                                  profile={**self.profile(), "dictionaries": list(chosen)},
                                  custom=self.where() != "app")
        dlg.exec()

    def _open_dictionaries(self, path: str = ""):
        from .dictionaries_window import open_window
        open_window(self.settings, path)

    def _lists_changed(self, change):
        """The Dictionaries window changed dictionary lists: make the same change here (quietly: it's saved
        already, so it doesn't make a book's voice its own)."""
        try:
            old = self._dict_list()
        except RuntimeError:            # this editor's widgets are gone
            return
        new = change(self.where(), self.role, old)
        if new != old:
            self.blockSignals(True)
            try:
                self._set_dict_list(new)
            finally:
                self.blockSignals(False)

    def _add_dict(self):
        from .. import dictionary_files
        files, _ = QFileDialog.getOpenFileNames(self, "Pronunciation dictionaries", dictionary_files.folder(self.settings), "Text (*.txt);;All files (*)")
        for f in files:
            if not self.dicts.findItems(f, Qt.MatchExactly):
                self.dicts.addItem(f)

    # ------------------------------------------------------------ preview
    def _preview(self):
        if self._thread:
            return
        self.preview_btn.setEnabled(False)
        self.status.setText("Speaking… (the first time takes up to a minute while the voice loads)")
        self._worker = _Preview(self.settings, self.profile(), self.sample.toPlainText().strip()
                                or SAMPLES.get(self.role, SAMPLES["bridge"]))
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.done.connect(self._preview_done)
        self._thread.start()

    def _preview_done(self, path: str, error: str):
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        self.preview_btn.setEnabled(True)
        if error:
            self.status.setText(f"Couldn't speak: {error}")
            return
        self.status.setText("Playing the preview.")
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._out = QAudioOutput(self)
            self._player.setAudioOutput(self._out)
        self._player.stop()
        self._player.setSource(QUrl())
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    def shutdown(self):
        if self._player:
            self._player.stop()
        if self._thread:
            self._thread.quit()
            self._thread.wait()
