"""Editing one voice profile (voices.py): one of NarrateIt's conversion settings, or engine, voice and blend,
speed, pauses and pronunciation set here; dictionaries; preview."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QSlider, QVBoxLayout, QWidget)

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

        # where the voice comes from: one of NarrateIt's named conversion settings, or set here
        self.api = voices.narrateit()
        self.source = QComboBox()
        self.source.addItem("Set here", "")
        try:
            names = self.api.conversion_names() if self.api else []
        except Exception:
            names = []
        for name in names:
            self.source.addItem(f"NarrateIt: {name}", name)
        self.source.setToolTip("Use one of NarrateIt's conversion settings: every option and engine NarrateIt has, "
                               "kept in step when you change it there.\nOr set the voice here.")
        self._source = ""
        self.source.currentIndexChanged.connect(self._source_changed)
        self.conversion_note = note("")
        open_btn = button("Open NarrateIt", tip="Change NarrateIt's conversion settings there")
        open_btn.clicked.connect(self._open_narrateit)
        self.conversion_row = QHBoxLayout()
        self.conversion_row.addWidget(self.conversion_note, 1)
        self.conversion_row.addWidget(open_btn)
        self.source.setEnabled(bool(names))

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
        self.dicts = QListWidget()
        self.dicts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.dicts.setMaximumHeight(64)
        add, remove = button("Add…"), button("Remove")
        add.clicked.connect(self._add_dict)
        remove.clicked.connect(lambda: [self.dicts.takeItem(self.dicts.row(i)) for i in self.dicts.selectedItems()])
        dict_btns = QVBoxLayout()
        dict_btns.addWidget(add)
        dict_btns.addWidget(remove)
        dict_btns.addStretch(1)
        dict_row = QHBoxLayout()
        dict_row.addWidget(self.dicts, 1)
        dict_row.addLayout(dict_btns)

        self.form = form = QFormLayout()
        form.addRow("Voice from", self.source)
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
        form.addRow("Dictionaries", dict_row)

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
        for w in (self.blend_amount, self.speed, self.sentence_pause, self.clause_pause, self.paragraph_pause):
            w.valueChanged.connect(self.edited)
        self.dicts.model().rowsInserted.connect(self.edited)
        self.dicts.model().rowsRemoved.connect(self.edited)

    # ------------------------------------------------------------ values
    def set_profile(self, p: dict):
        self.source.blockSignals(True)
        i = self.source.findData(p.get("conversion") or "")
        if p.get("conversion") and i < 0:            # a set NarrateIt no longer has
            self.source.addItem(f"NarrateIt: {p['conversion']} (not found)", p["conversion"])
            i = self.source.count() - 1
        self.source.setCurrentIndex(max(0, i))
        self._source = self.source.currentData() or ""
        self.source.blockSignals(False)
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
                "dictionaries": [self.dicts.item(i).text() for i in range(self.dicts.count())]}

    def _engine_changed(self, *_):
        engine = self.engine.currentData()
        kokoro = engine in ("onnx", "torch")
        for w in (self.voice, self.blend, self.blend_amount, self.blend_label):
            w.setEnabled(kokoro)
        # a NarrateIt conversion: its own settings stand in for all of the voice's rows
        conv = self.source.currentData() or ""
        own = not conv
        for w in (self.engine, self.voice, self.blend_row, self.speed):
            self.form.setRowVisible(w, own)
        self.form.setRowVisible(self.edge_voice, own and engine == "edge")
        for w in (self.sentence_pause, self.clause_pause, self.phonemizer):
            self.form.setRowVisible(w, own and engine == "onnx")
        self.form.setRowVisible(self.paragraph_pause, own and self.role == "narrator")
        self.form.setRowVisible(self.conversion_row, bool(conv))
        if conv:
            self.conversion_note.setText(voices.describe({"conversion": conv})
                                         + ". Changes made to it in NarrateIt are used here too.")

    def _source_changed(self, *_):
        new = self.source.currentData() or ""
        if not new and self._source:                 # set here, starting from the conversion it was
            self.set_profile({**voices.from_narrateit({**self.profile(), "conversion": self._source}), "conversion": ""})
        self._source = new
        self._engine_changed()

    def _open_narrateit(self):
        try:
            self.api.launch()
        except Exception as exc:
            self.status.setText(f"Couldn't open NarrateIt: {exc}")

    def _add_dict(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Pronunciation dictionaries", "", "Text (*.txt);;All files (*)")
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
