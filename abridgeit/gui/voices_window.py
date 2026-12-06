"""Named voices: sets of speech settings (engine, voice and blend, language, speed, pauses, how a book is
narrated) that the narrator and bridge voices use by name, with a box of text to try them on. Ported from
NarrateIt's Conversion Settings window; the voices themselves are kept by voice_sets.py.

open_window(settings) shows it (one window for the app); `signals.changed` tells voice editors to refresh.
"""
from __future__ import annotations

import copy
import hashlib
import tempfile
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QSizePolicy, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from .. import bridge_audio, voice_sets, voices
from . import theme as th
from .common import WindowMemory, app_settings, button, edit_books, icon, show_tool_window

LANGUAGE_NAMES = {
    "a": ("en-us", "American English"),
    "b": ("en-gb", "British English"),
    "e": ("es", "Spanish"),
    "f": ("fr-fr", "French"),
    "h": ("hi", "Hindi"),
    "i": ("it", "Italian"),
    "j": ("ja", "Japanese"),
    "p": ("pt-br", "Brazilian Portuguese"),
    "z": ("cmn", "Mandarin Chinese"),
}
PREVIEW_TEXT = "Hello! This is how I sound reading your books."
PREVIEW_CHARS = 220
PREVIEW_DIR = Path(tempfile.gettempdir()) / "abridgeit-voice-previews"


class _Signals(QObject):
    changed = Signal()          # a named voice was added, renamed, deleted, edited, or made the default


signals = _Signals()
_window: "VoicesWindow | None" = None


def open_window(settings, name: str = "", parent=None) -> "VoicesWindow":
    """Show the Named voices window (one for the app), on the named voice if one is given."""
    global _window
    if _window is None:
        _window = VoicesWindow(app_settings(settings))
    _window.show_voice(name)
    show_tool_window(_window)
    return _window


# ── Small helpers ────────────────────────────────────────────────────────────

def note(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setObjectName("DropHint")
    return lbl


def hbox(*items) -> QWidget:
    """A row of widgets; an int is spacing, None a stretch."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    for it in items:
        if it is None:
            row.addStretch()
        elif isinstance(it, int):
            row.addSpacing(it)
        else:
            row.addWidget(it)
    return w


def select_data(combo: QComboBox, data) -> None:
    i = combo.findData(data)
    if i >= 0:
        combo.setCurrentIndex(i)


def kokoro_voice_label(voice: str) -> str:
    lang = LANGUAGE_NAMES.get(voice[:1], (None, "?"))[1]
    gender = {"f": "female", "m": "male"}.get(voice[1:2], "")
    return f"{voice}  ({lang}, {gender})" if gender else f"{voice}  ({lang})"


def locale_name(code: str) -> str:
    """'en-US' -> 'English (United States)', or the code if Qt doesn't know it."""
    loc = QLocale(code.replace("-", "_"))
    if loc.language() == QLocale.Language.C:
        return code
    lang = QLocale.languageToString(loc.language())
    territory = QLocale.territoryToString(loc.territory()) if "-" in code else ""
    return f"{lang} ({territory})" if territory else lang


def _spin(lo, hi, step, decimals, suffix="", tip="") -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    spin.setSuffix(suffix)
    spin.setToolTip(tip)
    return spin


class _Task(QThread):
    """func() in the background: `done` carries its result, `failed` the last line of the error."""
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, func):
        super().__init__()
        self._func = func

    def run(self):
        try:
            self.done.emit(self._func())
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")


# ── Picking a voice from an online engine's list ─────────────────────────────

class VoicePicker(QWidget):
    """A language list and the voices in it, for an engine with a voices() list (Edge, Google…)."""
    changed = Signal()

    def __init__(self, engine, preview, report):
        super().__init__()
        self.engine, self._report = engine, report
        self._voices = None                 # fetched the first time the picker is shown
        self._locale, self._voice = "en-US", ""
        self.locale = QComboBox()
        self.locale.setToolTip(f"Language and region of the {engine.short or engine.label} voices to list")
        self.voice = QComboBox()
        self.voice.setMinimumWidth(200)
        self.preview_btn = button("", tip="Hear this voice (the first sentences of the text below)")
        self.preview_btn.setIcon(icon("play", th.current().text, 14))
        self.preview_btn.clicked.connect(preview)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for w in (self.locale, self.voice, self.preview_btn):
            row.addWidget(w)
        row.addStretch()
        self.locale.currentIndexChanged.connect(self._on_locale)
        self.voice.currentIndexChanged.connect(lambda *_: self.changed.emit())

    @property
    def loaded(self) -> bool:
        return self._voices is not None

    def set_value(self, locale: str, voice: str):
        self._locale, self._voice = locale or "-".join(voice.split("-")[:2]) or "en-US", voice
        if self.loaded:
            self._fill_locales()

    def value(self) -> tuple[str, str]:
        """(locale, voice id)"""
        if not self.loaded:
            return self._locale, self._voice
        return self.locale.currentData() or self._locale, self.voice.currentData() or self._voice

    def load(self, refresh: bool = False):
        """Fetch the voice list (cached for a week by the engine) and fill the lists."""
        if self.loaded and not refresh:
            return
        try:
            self._voices = self.engine.voices(refresh)
        except Exception as e:
            self._report(f"Couldn't get the {self.engine.short or self.engine.label} voice list: {e}\n")
            self._voices = []           # just the saved voice, for now
            self._fill_locales()
            self._voices = None         # try again next time (once there's a key, say)
            return
        self._fill_locales()

    def _fill_locales(self):
        locales = {v.locale for v in self._voices} | {self._locale}
        self.locale.blockSignals(True)
        self.locale.clear()
        for code in sorted(locales, key=locale_name):
            self.locale.addItem(f"{locale_name(code)} ({code})", code)
        select_data(self.locale, self._locale)
        self.locale.blockSignals(False)
        self._fill_voices(self._voice)

    def _fill_voices(self, select: str = ""):
        locale = self.locale.currentData()
        self.voice.blockSignals(True)
        self.voice.clear()
        for v in self._voices:
            if v.locale == locale:
                self.voice.addItem(f"{v.name}  ({v.gender})" if v.gender else v.name, v.id)
        if select and self.voice.findData(select) < 0 and locale == self._locale:
            self.voice.addItem(select.rsplit("-", 1)[-1], select)
        select_data(self.voice, select)
        self.voice.blockSignals(False)

    def _on_locale(self, *_):
        self._fill_voices()
        self.changed.emit()


# ── One named voice's settings ───────────────────────────────────────────────

class NamedVoiceEditor(QWidget):
    """The controls for one named voice."""
    changed = Signal()

    def __init__(self, settings, preview, report):
        super().__init__()
        from ..speech.engines import REGISTRY
        self.settings, self._preview, self._report = settings, preview, report
        self._loading = False
        self._engine_options: dict = {}
        self._extra: dict = {}             # values this editor doesn't show (NarrateIt's output settings)

        self.engine = QComboBox()
        for key, info in REGISTRY.items():
            self.engine.addItem(info.label, key)
        self.engine.setToolTip("Kokoro runs on this computer. The others need an internet connection; "
                               "Google's charge for what they read beyond any free allowance.")
        self.phonemizer = QComboBox()
        self.phonemizer.addItem("Misaki", "misaki")
        self.phonemizer.addItem("espeak", "espeak")
        self.phonemizer.setToolTip(
            "How English text is turned into sounds before Kokoro reads it.\n"
            "Misaki is what Kokoro was trained with: better at words like read/read and at numbers.\n"
            "espeak is what older versions used. Other languages always use espeak.")

        self.voice = QComboBox()
        self.voice.setMinimumWidth(220)
        self.preview_btn = button("", tip="Hear this voice (the first sentences of the text below)")
        self.preview_btn.setIcon(icon("play", th.current().text, 14))
        self.preview_btn.clicked.connect(preview)
        self.blend = QComboBox()
        self.blend.setToolTip("Mix a second voice into the first")
        self.blend_amount = QSpinBox()
        self.blend_amount.setRange(0, 100)
        self.blend_amount.setSuffix(" %")
        self.blend_amount.setToolTip("How much of the blend voice to mix in")
        self.lang = QComboBox()
        self.lang.addItem("Auto (from voice)", "")
        for code, name in LANGUAGE_NAMES.values():
            self.lang.addItem(f"{name} ({code})", code)
        self.lang.setToolTip("Language used to turn text into sounds")

        # engines with a list of voices to pick from (Edge, Google…), and their own options
        self.pickers = {key: VoicePicker(info, preview, report)
                        for key, info in REGISTRY.items() if info.voices is not None}
        for picker in self.pickers.values():     # hidden from the start: measured all at once before the
            picker.hide()                        # engine hid the others, they opened the window far too wide
        self.option_fields: dict[tuple[str, str], QLineEdit] = {}
        for key, info in REGISTRY.items():
            for o in info.options:
                if o.kind == "text":
                    field = QLineEdit()
                    field.setPlaceholderText(o.placeholder)
                    field.setToolTip(o.tip)
                    field.editingFinished.connect(self._changed)
                    self.option_fields[key, o.key] = field
        self.price = note("")
        self.price.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.price.setMinimumWidth(480)    # else the form sizes it for a narrow width: tall, with gaps
        self.pitch = QSpinBox()
        self.pitch.setRange(-50, 50)
        self.pitch.setSuffix(" Hz")
        self.pitch.setToolTip("Raise or lower the voice")

        self.speed = _spin(0.5, 2.0, 0.05, 2, "×", "Reading speed")
        self.sentence_pause = _spin(0, 5, 0.05, 2, " s", "Extra pause after . ! ?")
        self.clause_pause = _spin(0, 5, 0.05, 2, " s", "Extra pause after , ; :")
        self.paragraph_pause = _spin(0, 10, 0.1, 1, " s", "Pause after each paragraph")
        self.chapter_pause = _spin(0, 30, 0.5, 1, " s", "Pause at the end of each chapter")
        self.read_titles = QCheckBox("Read chapter titles")
        self.trim = QCheckBox("Trim silence")
        self.trim.setToolTip("Trim the model's own silence where long text is split into batches")

        # how a book is narrated with this voice
        self.paragraphs = QCheckBox("Speak a paragraph at a time")
        self.paragraphs.setToolTip(
            "On: each paragraph is spoken in one go, so the voice carries its tone and rhythm from sentence to\n"
            "sentence (most noticeable with Gemini and Chirp). The reader's sentence times are found in the audio\n"
            "afterwards: close, though not exact.\n"
            "Off: each sentence is spoken on its own, so every sentence's time is exact.\n"
            "Short paragraphs (lines of dialogue) are joined to the next, up to the longest piece.")
        self.piece_chars = QSpinBox()
        self.piece_chars.setRange(200, 4000)
        self.piece_chars.setSingleStep(100)
        self.piece_chars.setSuffix(" characters")
        self.piece_chars.setToolTip("A longer paragraph is split between sentences into pieces about this long "
                                    "or shorter, of even size.\nAbout 1,000 characters is 5–8 sentences. Gemini "
                                    "can drift on long pieces, and fixing a word speaks its whole piece again.")

        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.phonemizer_row = hbox(QLabel("Phonemizer"), self.phonemizer)
        form.addRow("Engine", hbox(self.engine, 16, self.phonemizer_row, None))
        self.kokoro_row = hbox(self.voice, self.preview_btn, None)
        self.blend_row = hbox(self.blend, self.blend_amount, None)
        self.lang_row = hbox(self.lang, None)
        self.pitch_row = hbox(self.pitch, None)
        form.addRow("Voice", hbox(self.kokoro_row, *self.pickers.values()))
        form.addRow("", self.price)
        for (key, okey), field in self.option_fields.items():
            label = next(o.label for o in REGISTRY[key].options if o.key == okey)
            form.addRow(label, field)
        form.addRow("Blend with", self.blend_row)
        form.addRow("Language", self.lang_row)
        form.addRow("Pitch", self.pitch_row)
        form.addRow("Speed", hbox(self.speed, None))
        self.onnx_pauses = hbox(QLabel("Sentence"), self.sentence_pause, 12, QLabel("Clause"), self.clause_pause)
        form.addRow("Pauses", hbox(self.onnx_pauses, 12, QLabel("Paragraph"), self.paragraph_pause, 12,
                                   QLabel("Chapter"), self.chapter_pause, None))
        form.addRow("", hbox(self.read_titles, 16, self.trim, None))
        form.addRow("Narrating", hbox(self.paragraphs, 16, QLabel("Longest piece"), self.piece_chars, None))
        self.form = form

        for w in (self.engine, self.phonemizer, self.voice, self.blend, self.lang):
            w.currentIndexChanged.connect(self._changed)
        for picker in self.pickers.values():
            picker.changed.connect(self._changed)
        self.engine.currentIndexChanged.connect(self._update_engine_ui)
        self.blend.currentIndexChanged.connect(self._update_blend_ui)
        self.paragraphs.toggled.connect(self.piece_chars.setEnabled)
        for w in (self.blend_amount, self.pitch, self.speed, self.sentence_pause, self.clause_pause,
                  self.paragraph_pause, self.chapter_pause, self.piece_chars):
            w.valueChanged.connect(self._changed)
        for w in (self.read_titles, self.trim, self.paragraphs):
            w.toggled.connect(self._changed)
        self.populate_voices()

    def _row_visible(self, field: QWidget, visible: bool):
        field.setVisible(visible)
        label = self.form.labelForField(field)
        if label is not None:
            label.setVisible(visible)

    def populate_voices(self):
        try:
            names = bridge_audio.voice_names(self.settings)
        except Exception:
            names = []
        for combo, allow_none in ((self.voice, False), (self.blend, True)):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if allow_none:
                combo.addItem("(none)", "")
            for v in names:
                combo.addItem(kokoro_voice_label(v), v)
            if current is not None:
                select_data(combo, current)
            combo.blockSignals(False)

    def _ensure_voice(self, combo: QComboBox, voice: str):
        """A voice that isn't in the voices file: keep it selectable."""
        if voice and combo.findData(voice) < 0:
            combo.addItem(kokoro_voice_label(voice), voice)
        select_data(combo, voice)

    def set_values(self, c: dict):
        from ..speech.engines import engine_info
        c = voice_sets.complete(c)
        self._loading = True
        self._extra = {k: c[k] for k in ("output_mode", "bitrate")}
        select_data(self.engine, c["engine"])
        select_data(self.phonemizer, c["phonemizer"])
        self._ensure_voice(self.voice, c["voice"])
        select_data(self.blend, c["blend_voice"])
        self.blend_amount.setValue(int(c["blend_amount"]))
        select_data(self.lang, c["lang"])
        self._engine_options = copy.deepcopy(c["engine_options"])
        for key, picker in self.pickers.items():
            if key == "edge":
                picker.set_value(c["edge_locale"], c["edge_voice"])
            else:
                voice = self._options(key).get("voice", "")
                picker.set_value("-".join(voice.split("-")[:2]), voice)
        for (key, okey), field in self.option_fields.items():
            field.setText(str(self._options(key).get(okey, "")))
        self.pitch.setValue(int(c["edge_pitch"]))
        self._speed_range(engine_info(c["engine"]))
        self.speed.setValue(c["speed"])
        self.sentence_pause.setValue(c["sentence_pause"])
        self.clause_pause.setValue(c["clause_pause"])
        self.paragraph_pause.setValue(c["paragraph_pause"])
        self.chapter_pause.setValue(c["chapter_pause"])
        self.read_titles.setChecked(c["read_titles"])
        self.trim.setChecked(c["trim"])
        self.paragraphs.setChecked(bool(c["paragraphs"]))
        self.piece_chars.setValue(int(c["piece_chars"]))
        self.piece_chars.setEnabled(bool(c["paragraphs"]))
        self._loading = False
        self._update_engine_ui()
        self._update_blend_ui()

    def _options(self, engine: str) -> dict:
        from ..speech.engines import REGISTRY
        return {**REGISTRY[engine].option_defaults(), **(self._engine_options.get(engine) or {})}

    def values(self) -> dict:
        from ..speech.engines import REGISTRY
        edge_locale, edge_voice = self.pickers["edge"].value()
        options = copy.deepcopy(self._engine_options)
        for key, info in REGISTRY.items():
            if not info.options:
                continue
            mine = self._options(key)
            if key in self.pickers and any(o.kind == "voice" for o in info.options):
                mine["voice"] = self.pickers[key].value()[1] or mine.get("voice", "")
            for o in info.options:
                if (key, o.key) in self.option_fields:
                    mine[o.key] = self.option_fields[key, o.key].text().strip()
            options[key] = mine
        return voice_sets.complete({
            **self._extra,
            "engine": self.engine.currentData(),
            "voice": self.voice.currentData() or voice_sets.DEFAULTS["voice"],
            "blend_voice": self.blend.currentData() or "",
            "blend_amount": self.blend_amount.value(),
            "lang": self.lang.currentData() or "",
            "phonemizer": self.phonemizer.currentData(),
            "edge_locale": edge_locale,
            "edge_voice": edge_voice,
            "edge_pitch": self.pitch.value(),
            "speed": round(self.speed.value(), 2),
            "sentence_pause": round(self.sentence_pause.value(), 2),
            "clause_pause": round(self.clause_pause.value(), 2),
            "paragraph_pause": round(self.paragraph_pause.value(), 2),
            "chapter_pause": round(self.chapter_pause.value(), 2),
            "trim": self.trim.isChecked(),
            "read_titles": self.read_titles.isChecked(),
            "paragraphs": self.paragraphs.isChecked(),
            "piece_chars": self.piece_chars.value(),
            "engine_options": options,
        })

    def _changed(self, *_):
        if not self._loading:
            self.changed.emit()

    def _speed_range(self, info):
        lo, hi = info.speed or (0.5, 2.0)
        self.speed.blockSignals(True)
        self.speed.setRange(lo, hi)
        self.speed.blockSignals(False)
        self.speed.setEnabled(info.speed is not None)
        self.speed.setToolTip(f"Reading speed ({info.short or info.label} accepts {lo:g}–{hi:g})" if info.speed else
                              f"{info.short or info.label} can't change its speed; ask for it in the style instead")

    def _update_engine_ui(self, *_):
        from ..speech import credentials
        from ..speech.engines import engine_info
        engine = self.engine.currentData()
        info = engine_info(engine)
        self.kokoro_row.setVisible(info.kokoro_voices)
        for key, picker in self.pickers.items():
            picker.setVisible(key == engine)
            if key == engine and self.isVisible():
                picker.load()
        for (key, _o), field in self.option_fields.items():
            self._row_visible(field, key == engine)
        self._row_visible(self.blend_row, info.kokoro_voices)
        self._row_visible(self.lang_row, info.kokoro_voices)
        self._row_visible(self.pitch_row, info.pitch)
        self.phonemizer_row.setVisible(info.phonemizer)
        self.onnx_pauses.setVisible(info.sentence_pauses)
        self.trim.setVisible(info.sentence_pauses)
        old = self.speed.value()
        self._speed_range(info)
        if self.speed.value() != old:
            self._changed()
        text = info.price_note[:1].upper() + info.price_note[1:] if info.paid else ""
        if text:
            text += ". What's spoken is kept once it's made, so speaking it again doesn't pay twice."
        if info.account and not credentials.get(info.account):
            text += (" " if text else "") + "<b>Add your API key in Settings first.</b>"
        self.price.setText(text)
        self._row_visible(self.price, bool(text))

    def showEvent(self, e):
        super().showEvent(e)
        engine = self.engine.currentData()
        if engine in self.pickers:
            self.pickers[engine].load()

    def _update_blend_ui(self, *_):
        self.blend_amount.setEnabled(bool(self.blend.currentData()))


# ── The window ───────────────────────────────────────────────────────────────

class VoicesWindow(QWidget):
    """The named voices, with a box of text to try them on."""

    def __init__(self, settings):
        super().__init__(None, Qt.Window)
        self.settings = settings
        self.sets, self.default = voice_sets.load_all()
        self._current = ""
        self._task: _Task | None = None
        self._stop: threading.Event | None = None
        self._player = None
        self._book_cache: list | None = None
        self.setWindowTitle("Named voices – AbridgeIt")
        self.memory = WindowMemory(self, settings, "voices_geometry", (980, 700))

        # the named voices
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_selected)
        new_btn = button("New…", tip="A new voice, starting from the one selected")
        new_btn.clicked.connect(self._new)
        self.rename_btn = button("Rename…")
        self.rename_btn.clicked.connect(self._rename)
        self.delete_btn = button("Delete")
        self.delete_btn.clicked.connect(self._delete)
        self.default_btn = button("Make default", tip="New voices start from the default; it's listed first")
        self.default_btn.clicked.connect(self._make_default)
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Named voices</b>"))
        left.addWidget(self.list, 1)
        left.addWidget(hbox(new_btn, self.rename_btn, self.delete_btn))
        left.addWidget(self.default_btn)
        left.addWidget(note("Use one for the narrator or the bridges in Settings → Voices (or a book's own "
                            "settings): Voice from."))
        left_w = QWidget()
        left_w.setLayout(left)

        # the editor
        self.heading = QLabel()
        self.heading.setObjectName("DetailTitle")
        self.used_by = note("")
        self.output = QPlainTextEdit()
        self.editor = NamedVoiceEditor(settings, self.preview, self._say)
        self.editor.changed.connect(self._save_current)

        # try it
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type or paste text to try this voice on. Blank lines separate paragraphs.")
        self.text.setPlainText(settings.try_text)
        self.text.textChanged.connect(self._text_changed)
        self.play_btn = button("Play", accent=True, tip="Speak the text with this voice (Ctrl+Enter)")
        self.play_btn.setIcon(icon("play", th.current().accent_text, 14))
        self.play_btn.clicked.connect(self.play_text)
        self.stop_btn = button("Stop", tip="Stop making the sample (after the current paragraph) and stop playing")
        self.stop_btn.clicked.connect(self._stop_all)
        self.phonemes_btn = button("Show phonemes", tip="Show the sounds Kokoro would be given (copy them into a "
                                   "dictionary)")
        self.phonemes_btn.clicked.connect(self.show_phonemes)
        self.save_btn = button("Save sample…", tip="Save the text spoken with this voice as an audio file, named "
                               "after its settings")
        self.save_btn.clicked.connect(self.save_sample)
        self.format = QComboBox()
        self.format.addItems(["wav", "mp3", "m4a"])
        self.format.setCurrentText(settings.sample_format)
        self.format.currentIndexChanged.connect(self._format_changed)
        self.output.setReadOnly(True)
        self.output.setMaximumHeight(110)
        self.output.setStyleSheet("font-family: Consolas; font-size: 9pt;")
        self.output.setPlaceholderText("Phonemes and messages appear here")

        right = QVBoxLayout()
        right.addWidget(self.heading)
        right.addWidget(self.used_by)
        right.addSpacing(6)
        right.addWidget(self.editor)
        right.addSpacing(10)
        right.addWidget(QLabel("<b>Try it</b>"))
        right.addWidget(self.text, 1)
        right.addWidget(hbox(self.play_btn, self.stop_btn, self.phonemes_btn, None, QLabel("Format"), self.format,
                             self.save_btn))
        right.addWidget(self.output)
        right_w = QWidget()
        right_w.setLayout(right)

        split = QSplitter()
        split.addWidget(left_w)
        split.addWidget(right_w)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 720])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.addWidget(split)

        QShortcut(QKeySequence("Ctrl+Return"), self, self.play_text)
        self._fill_list(self.default)
        self._update_buttons()

    # ── The list ─────────────────────────────────────────────────────────────

    def show_voice(self, name: str = ""):
        self.sets, self.default = voice_sets.load_all()      # changed elsewhere since, perhaps
        self._book_cache = None
        self._fill_list(name if name in self.sets else self._current or self.default)

    def _names(self) -> list[str]:
        return [self.default] + sorted((n for n in self.sets if n != self.default), key=str.lower)

    def _fill_list(self, select: str):
        self.list.blockSignals(True)
        self.list.clear()
        for name in self._names():
            item = QListWidgetItem(name + ("  (default)" if name == self.default else ""))
            item.setData(Qt.UserRole, name)
            item.setToolTip(voices.describe({"conversion": name}) if name in self.sets else "")
            self.list.addItem(item)
        self.list.blockSignals(False)
        names = self._names()
        self.list.setCurrentRow(names.index(select) if select in names else 0)
        self._on_selected()

    def _users(self, name: str) -> list[str]:
        """Who uses the named voice: the app's narrator and bridges, and books with a voice of their own."""
        out = [label for role, label in (("narrator", "the narrator"), ("bridge", "the bridges"))
               if voices.app_profile(self.settings, role).get("conversion") == name]
        for book in self._books():
            if any((p or {}).get("conversion") == name for p in (book.voices or {}).values()):
                out.append(f"“{book.title}”")
        return out

    def _books(self) -> list:
        """The library's books (read once each time the window is shown)."""
        if self._book_cache is None:
            from ..library import scan_library
            root = self.settings.root
            try:
                self._book_cache = scan_library(root) if root else []
            except Exception:
                self._book_cache = []
        return self._book_cache

    def _on_selected(self, *_):
        item = self.list.currentItem()
        if item is None:
            return
        self._current = item.data(Qt.UserRole)
        self.heading.setText(self._current)
        users = self._users(self._current)
        self.used_by.setText(("Used by " + ", ".join(users[:6]) + (f" and {len(users) - 6} more"
                                                                   if len(users) > 6 else "") + ".")
                             if users else "Nothing uses this voice yet.")
        self.editor.set_values(self.sets[self._current])
        self._update_buttons()
        self._update_sample_name()

    def _save(self):
        voice_sets.save_all(self.sets, self.default)
        signals.changed.emit()

    def _save_current(self):
        if self._current in self.sets:
            values = self.editor.values()
            self.sets[self._current] = values
            self._save()
            item = self.list.currentItem()
            if item is not None:
                item.setToolTip(voices.describe({"conversion": self._current}))
        self._update_sample_name()

    def _ask_name(self, title: str, text: str = "") -> str:
        name, ok = QInputDialog.getText(self, title, "Name:", text=text)
        name = name.strip()
        if not ok or not name:
            return ""
        if name in self.sets or name.startswith("_"):
            QMessageBox.warning(self, title, f"There's already a voice called “{name}”." if name in self.sets
                                else "A name can't start with _.")
            return ""
        return name

    def _new(self):
        name = self._ask_name("New named voice")
        if name:
            self.sets[name] = self.editor.values()
            self._save()
            self._fill_list(name)

    def _rename(self):
        old = self._current
        if old not in self.sets:
            return
        name = self._ask_name("Rename named voice", old)
        if not name:
            return
        self.sets = {(name if k == old else k): v for k, v in self.sets.items()}
        if self.default == old:
            self.default = name
        self._save()
        self._repoint(old, name)
        self._fill_list(name)

    def _repoint(self, old: str, new: str):
        """Voices that used old use new ("" = the voice's own settings, from the named voice's values)."""
        for role in ("narrator", "bridge"):
            p = voices.app_profile(self.settings, role)
            if p.get("conversion") == old:
                voices.set_app_profile(self.settings, role, {**p, "conversion": new})
                self.settings.save()
        def change(book):
            changed = False
            for role, p in (book.voices or {}).items():
                if (p or {}).get("conversion") == old:
                    p["conversion"] = new
                    changed = True
            return changed
        edit_books(self._books(), change)

    def _delete(self):
        name = self._current
        if name not in self.sets:
            return
        if len(self.sets) == 1:
            QMessageBox.warning(self, "Delete", "This is the only named voice, so it can't be deleted.")
            return
        users = self._users(name)
        extra = (f"\n\nIt's used by {', '.join(users)}: they keep its settings as their own." if users else "")
        if QMessageBox.question(self, "Delete", f"Delete the named voice “{name}”?{extra}") \
                != QMessageBox.StandardButton.Yes:
            return
        # whoever used it keeps sounding the same: its values become their own settings
        for role in ("narrator", "bridge"):
            p = voices.app_profile(self.settings, role)
            if p.get("conversion") == name:
                voices.set_app_profile(self.settings, role, {**p, "conversion": ""})
                self.settings.save()
        def change(book):
            changed = False
            for role, p in list((book.voices or {}).items()):
                if (p or {}).get("conversion") == name:
                    book.voices[role] = {**voices.with_named_voice(p), "conversion": ""}
                    changed = True
            return changed
        edit_books(self._books(), change)
        del self.sets[name]
        if self.default == name:
            self.default = sorted(self.sets, key=str.lower)[0]
        self._save()
        self._fill_list(self.default)

    def _make_default(self):
        if self._current in self.sets:
            self.default = self._current
            self._save()
            self._fill_list(self._current)

    def _update_buttons(self):
        named = self._current in self.sets
        self.rename_btn.setEnabled(named)
        self.delete_btn.setEnabled(named and len(self.sets) > 1)
        self.default_btn.setEnabled(named and self._current != self.default)
        busy = self._task is not None
        for b in (self.play_btn, self.phonemes_btn, self.save_btn, self.editor.preview_btn,
                  *(p.preview_btn for p in self.editor.pickers.values())):
            b.setEnabled(not busy)
        self.stop_btn.setEnabled(busy or self._playing())

    # ── Trying the voice ─────────────────────────────────────────────────────

    def _text_changed(self):
        self.settings.try_text = self.text.toPlainText()
        self.settings.save()
        self._update_sample_name()

    def _format_changed(self, *_):
        self.settings.sample_format = self.format.currentText()
        self.settings.save()
        self._update_sample_name()

    def _dictionaries(self) -> list[str]:
        """The app's narrator and bridge dictionaries, narrator's first."""
        out: list[str] = []
        for role in ("narrator", "bridge"):
            for d in voices.app_profile(self.settings, role).get("dictionaries") or []:
                if d and d not in out:
                    out.append(d)
        return out

    def _tts(self):
        """The voice being edited, as TtsSettings."""
        from ..speech.settings import TtsSettings
        c = self.editor.values()
        model, voices_file = bridge_audio.model_files(self.settings)
        return TtsSettings(
            model_path=model, voices_path=voices_file, provider=getattr(self.settings, "tts_provider", ""),
            engine=c["engine"], voice=c["voice"], edge_voice=c["edge_voice"], edge_pitch=c["edge_pitch"],
            blend_voice=c["blend_voice"], blend_amount=c["blend_amount"] / 100, lang=c["lang"],
            speed=c["speed"], sentence_pause=c["sentence_pause"], clause_pause=c["clause_pause"],
            trim=c["trim"], paragraph_pause=c["paragraph_pause"], chapter_pause=c["chapter_pause"],
            read_titles=c["read_titles"], phonemizer=c["phonemizer"], dictionaries=self._dictionaries(),
            engine_options=c["engine_options"])

    def _ready(self, tts) -> bool:
        why = bridge_audio.unavailable()
        if why:
            self._say(why + "\n")
            return False
        from ..speech.engines import missing_files
        missing = missing_files(tts)
        if missing:
            QMessageBox.warning(self, "Files missing", "Not found:\n" + "\n".join(missing) +
                                "\n\nCheck the model files and dictionaries in Settings → Voices.")
        return not missing

    def _say(self, text: str):
        self.output.moveCursor(self.output.textCursor().MoveOperation.End)
        self.output.insertPlainText(text)
        self.output.ensureCursorVisible()

    def _update_sample_name(self):
        from ..speech.render import sample_paragraphs
        from ..speech.settings import sample_stem
        try:
            name = f"{sample_stem(self._tts(), len(sample_paragraphs(self.text.toPlainText())))}.{self.format.currentText()}"
        except Exception:
            return
        self.save_btn.setToolTip(f"Save the text spoken with this voice as {name}")

    def _run(self, func, on_done=None, stop: threading.Event | None = None) -> bool:
        if self._task is not None:
            return False
        self._task, self._stop = _Task(func), stop

        def finished(value):
            self._task, self._stop = None, None
            self._update_buttons()
            if on_done is not None:
                on_done(value)

        def failed(message: str):
            self._task, self._stop = None, None
            self._say(message + "\n")
            self._update_buttons()

        self._task.done.connect(finished)
        self._task.failed.connect(failed)
        self._task.start()
        self._update_buttons()
        return True

    def preview(self):
        """The first sentence or two of the text, to hear the voice."""
        from ..speech.render import sample_paragraphs
        tts = self._tts()
        if self._task is not None or not self._ready(tts):
            return
        text = (sample_paragraphs(self.text.toPlainText())[:1] or [PREVIEW_TEXT])[0]
        if len(text) > PREVIEW_CHARS:
            cut = text[:PREVIEW_CHARS]
            end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
            text = cut[:end + 1] if end > 40 else cut.rsplit(" ", 1)[0] + "."
        self._speak(tts, text, "preview")

    def play_text(self):
        from ..speech.render import sample_paragraphs
        tts = self._tts()
        text = self.text.toPlainText()
        if self._task is not None or not self._ready(tts):
            return
        if not sample_paragraphs(text):
            self._say("Type some text to play first.\n")
            return
        self._speak(tts, text, "sandbox")

    def _speak(self, tts, text: str, kind: str):
        key = hashlib.sha1(f"{tts.audio_key()}\n{text}".encode("utf-8")).hexdigest()[:16]
        path = PREVIEW_DIR / f"{kind}_{key}.wav"
        if path.exists():           # heard before with these settings
            self._play(path)
            return
        stop = threading.Event()

        def run():
            import soundfile as sf
            from ..speech.model import SAMPLE_RATE, Stopped
            from ..speech.render import speak_sample
            from ..speech.text import ensure_punkt
            ensure_punkt()
            try:
                audio = speak_sample(tts, text, stop)
            except Stopped:
                return None
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
            return path
        self._say("Speaking…\n")
        self._run(run, on_done=lambda p: p and self._play(p), stop=stop)

    def show_phonemes(self):
        from ..speech.engines import engine_info
        from ..speech.render import sample_paragraphs
        tts = self._tts()
        text = self.text.toPlainText()
        if self._task is not None:
            return
        info = engine_info(tts.engine)
        if not info.phonemes:
            self._say(f"{info.short or info.label} voices don't use phonemes: use 'word = respelling' "
                      "dictionary entries with them.\n")
            return
        if not sample_paragraphs(text):
            self._say("Type some text first.\n")
            return
        if not self._ready(tts):
            return

        def run():
            from ..speech.engines import make_speaker
            from ..speech.text import ensure_punkt
            ensure_punkt()
            speaker = make_speaker(tts)
            return "\n".join(speaker.phonemes(p) for p in sample_paragraphs(text))
        self.output.clear()
        self._run(run, on_done=lambda ps: self._say((ps or "") + "\n"))

    def save_sample(self):
        from ..speech.render import sample_paragraphs
        tts = self._tts()
        text = self.text.toPlainText()
        if self._task is not None:
            return
        if not sample_paragraphs(text):
            self._say("Type some text to save first.\n")
            return
        if not self._ready(tts):
            return
        folder = QFileDialog.getExistingDirectory(self, "Save the sample in", self.settings.samples_base())
        if not folder:
            return
        self.settings.samples_folder = folder
        self.settings.save()
        fmt, bitrate = self.format.currentText(), self.editor.values()["bitrate"]
        stop = threading.Event()

        def run():
            from ..speech.model import Stopped
            from ..speech.render import render_sample
            from ..speech.text import ensure_punkt
            ensure_punkt()
            try:
                return render_sample(tts, text, Path(folder), fmt, bitrate, stop)
            except Stopped:
                return None

        def saved(path):
            if path:
                self._say(f"Saved {path}\n")
                self._play(path)
        self._say("Speaking…\n")
        self._run(run, on_done=saved, stop=stop)

    # ── Playing ──────────────────────────────────────────────────────────────

    def _play(self, path):
        if self._player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(QAudioOutput(self._player))
            self._player.playbackStateChanged.connect(lambda *_: self._update_buttons())
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def _playing(self) -> bool:
        if self._player is None:
            return False
        from PySide6.QtMultimedia import QMediaPlayer
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def _stop_all(self):
        if self._stop is not None:
            self._stop.set()
        if self._player is not None:
            self._player.stop()
        self._update_buttons()

    def closeEvent(self, e):
        self._stop_all()
        super().closeEvent(e)
