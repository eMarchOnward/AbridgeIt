"""The Settings dialog: General, Playback, Skip silences, AI, Voices (text-to-speech) and Accounts tabs."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QSpinBox, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import ai, bridge_audio, styles, voices
from ..settings import Settings
from . import theme as th
from .common import button
from .voice_editor import VoiceEditor

MODELS_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0"
GOOGLE_KEYS_URL = "https://console.cloud.google.com/apis/credentials"


def onnx_providers() -> list[str]:
    """ONNX Runtime's execution providers on this computer (not Azure's, which runs remotely)."""
    try:
        import onnxruntime
        skip = ("AzureExecutionProvider", "CPUExecutionProvider")      # remote; and the default
        return [p for p in onnxruntime.get_available_providers() if p not in skip]
    except Exception:  # noqa: BLE001 - not installed, or a broken build: just the default
        return []

def _note(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setObjectName("DropHint")
    return lbl


def _spin(lo: int, hi: int, value: int, suffix: str = "", step: int = 1) -> QSpinBox:
    box = QSpinBox()
    box.setRange(lo, hi)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _dspin(lo: float, hi: float, value: float, step: float, suffix: str = "", decimals: int = 2):
    box = QDoubleSpinBox()
    box.setRange(lo, hi)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _combo(items: dict[str, str], current: str) -> QComboBox:
    box = QComboBox()
    for data, label in items.items():
        box.addItem(label, data)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


class _Background(QObject):
    """Runs fn on a thread; done(result, error) arrives back on the window's thread."""
    done = Signal(object, str)

    def start(self, fn):
        def run():
            try:
                self.done.emit(fn(), "")
            except Exception as exc:
                self.done.emit(None, str(exc))
        threading.Thread(target=run, daemon=True).start()


def _model_box(current: str) -> QComboBox:
    box = QComboBox()
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.NoInsert)
    box.setEditText(current)
    box.lineEdit().setPlaceholderText("e.g. anthropic/claude-sonnet-5.5, google/gemini-2.5-pro")
    return box


def _model_of(box: QComboBox) -> str:
    """The model id: the chosen list entry's, or what was typed."""
    text = box.currentText().strip()
    i = box.findText(text)
    return (box.itemData(i) or text) if i >= 0 else text


def _model_of_text(found, text: str) -> str:
    """A typed or listed model, shown as its list entry when it's in the list."""
    for m in found:
        if text in (m.id, m.label()):
            return m.label()
    return text


def _page(form: QFormLayout, *extra) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.addLayout(form)
    for x in extra:
        lay.addWidget(x) if isinstance(x, QWidget) else lay.addLayout(x)
    lay.addStretch(1)
    return w


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(600)
        self.settings = settings

        tabs = QTabWidget()
        tabs.addTab(self._general_tab(), "General")
        tabs.addTab(self._playback_tab(), "Playback")
        tabs.addTab(self._ai_tab(), "AI")
        tabs.addTab(self._voices_tab(), "Voices")
        tabs.addTab(self._accounts_tab(), "Accounts")
        from .skip_silences import AppSkipTab
        self.skip_tab = AppSkipTab(settings)
        tabs.insertTab(2, self.skip_tab, "Skip silences")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs, 1)
        layout.addWidget(buttons)

    # ------------------------------------------------------------ General
    def _general_tab(self) -> QWidget:
        s = self.settings
        self.root = QLineEdit(s.root_folder)
        browse = button("Browse…")
        browse.clicked.connect(self._browse_root)
        root_row = QHBoxLayout()
        root_row.addWidget(self.root, 1)
        root_row.addWidget(browse)
        self.mode = _combo({"link": "Leave them where they are (link)", "move": "Move them into the library",
                            "copy": "Copy them into the library"}, s.import_mode)
        self.theme = QComboBox()
        self.theme.addItems(list(th.THEMES))
        self.theme.setCurrentText(th.get(s.theme).name)
        from .. import dictionary
        meta = dictionary.info()
        self.dict_status = QLabel(f"English Wiktionary: {int(meta.get('entries', 0)):,} entries, built "
                                  f"{meta.get('built', '?')}" if meta else "Not downloaded yet")
        self.dict_status.setWordWrap(True)
        dict_btn = button("Update…" if meta else "Download…")
        dict_btn.clicked.connect(self._dictionary)
        dict_row = QHBoxLayout()
        dict_row.addWidget(self.dict_status, 1)
        dict_row.addWidget(dict_btn)
        self.dict_pause = QCheckBox("Pause playback while a word's definition is open")
        self.dict_pause.setChecked(s.dict_pause)
        self.outputs = QLineEdit(s.outputs_folder)
        self.outputs.setPlaceholderText("(the folder the last audiobook was exported to)")
        form = QFormLayout()
        form.addRow("Library folder", root_row)
        form.addRow("Outputs folder", self._browse_row(self.outputs, folder=True))
        form.addRow("", _note("Exported audiobooks are saved here by default, each in a folder (or file) of its "
                              "own; voice samples in its “samples” folder. Not inside the library folder, where "
                              "every folder is a book."))
        form.addRow("Files you drop in", self.mode)
        form.addRow("Theme", self.theme)
        form.addRow("Dictionary", dict_row)
        form.addRow("", self.dict_pause)
        return _page(form, _note(
            "Linking keeps your EPUB and audiobook where they are; the library folder then holds only "
            "AbridgeIt's own files. Moving or copying makes the library self-contained."))

    def _dictionary(self):
        """The download window: Settings' own while it's open (a modal Settings keeps any other window
        behind it and unclickable), handed to the main window if Settings closes while it works."""
        from .dictionary_dialog import DictionaryDialog
        if getattr(self, "_dict_dlg", None) is None:
            self._dict_dlg = DictionaryDialog(self)
        self._dict_dlg.show()
        self._dict_dlg.raise_()
        self._dict_dlg.activateWindow()

    def _browse_row(self, field: QLineEdit, filter_str: str = "", folder: bool = False) -> QHBoxLayout:
        b = button("Browse…")

        def browse():
            start = field.text().strip() or field.placeholderText().strip("()") or os.path.expanduser("~")
            if folder:
                chosen = QFileDialog.getExistingDirectory(self, "Choose a folder", start)
            else:
                chosen, _ = QFileDialog.getOpenFileName(self, "Choose a file", start, filter_str)
            if chosen:
                field.setText(os.path.normpath(chosen))
        b.clicked.connect(browse)
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(b)
        return row

    def _browse_root(self):
        folder = QFileDialog.getExistingDirectory(self, "Library folder", self.root.text())
        if folder:
            self.root.setText(folder)

    # ------------------------------------------------------------ Playback
    def _playback_tab(self) -> QWidget:
        s = self.settings
        self.jump_back = _spin(1, 120, s.jump_back, " s")
        self.jump_forward = _spin(1, 120, s.jump_forward, " s")
        self.speed_step = _combo({step: f"{step:.2f}×" for step in (0.05, 0.1, 0.25, 0.5)}, s.speed_step)
        self.reader_width = _spin(400, 1600, s.reader_width, " px", 20)
        self.follow = _combo({"margin": "Margin bar", "underline": "Underline", "highlight": "Highlight",
                              "none": "None"}, s.follow_style)
        self.follow.setToolTip("The accent colour is in the player's Aa menu")
        self.bridge_mode = _combo({"voice": "Speak it with the bridge voice", "pause": "Pause so I can read it"},
                                  s.bridge_mode)
        self.bridge_pause = _dspin(0, 15, s.bridge_pause, 0.5, " s", 1)
        self.bridge_pause.setSpecialValueText("No pause")
        form = QFormLayout()
        form.addRow("Jump back (←)", self.jump_back)
        form.addRow("Jump forward (→)", self.jump_forward)
        self.jump_scale = QCheckBox("Scale with playback speed")
        self.jump_scale.setChecked(s.jump_scale)
        self.jump_scale.setToolTip("Jumps cover the same listening time at any speed: at 2×, a 10 s jump moves 20 s "
                                   "of the audiobook")
        form.addRow("", self.jump_scale)
        form.addRow("Speed step (↑/↓)", self.speed_step)
        form.addRow("Text column width", self.reader_width)
        form.addRow("Spoken sentence", self.follow)
        self.auto_scroll = QCheckBox("Scroll the text along with the audio")
        self.auto_scroll.setChecked(s.auto_scroll)
        form.addRow("", self.auto_scroll)
        form.addRow("At bridge text", self.bridge_mode)
        form.addRow("Pause length", self.bridge_pause)
        from . import hotkeys
        self.global_keys = QCheckBox("While the player is pinned on top, its keys work from any program")
        self.global_keys.setChecked(s.global_hotkeys)
        self.hotkey_mod = _combo({k: v[0] for k, v in hotkeys.MODIFIERS.items()}, s.hotkey_modifier)
        self.hotkey_mod.setToolTip("Hold this with Space (play/pause), ←/→ (jump) and ↑/↓ (speed)")
        self.media_keys = QCheckBox("Also the keyboard's media keys (Play/Pause, Previous, Next)")
        self.media_keys.setChecked(s.media_keys)
        form.addRow("Global hotkeys", self.global_keys)
        form.addRow("Hold", self.hotkey_mod)
        form.addRow("", self.media_keys)
        why = hotkeys.unavailable_reason()
        if why:
            for w in (self.global_keys, self.hotkey_mod, self.media_keys):
                w.setEnabled(False)
            form.addRow("", _note(why))
        return _page(form, _note(
            "Bridges are spoken once their audio has been made (Voices tab, or right-click chapters "
            "→ Create TTS bridges). Until then, and with \"Pause\", playback waits at each bridge for the pause "
            "length."))

    # ------------------------------------------------------------ AI
    def _ai_tab(self) -> QWidget:
        s = self.settings
        self.provider = _combo({p: v[0] for p, v in ai.PROVIDERS.items()}, s.ai_provider)
        self.provider.currentIndexChanged.connect(lambda _: self._provider_changed())
        # your own key: OpenRouter or another OpenAI-compatible endpoint
        self.api_base = QLineEdit(s.api_base)
        self.api_base.setPlaceholderText("https://…/v1, e.g. https://api.openai.com/v1")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.forget_key = button("Forget", tip="Remove the saved key from Windows Credential Manager")
        self.forget_key.clicked.connect(self._forget_key)
        key_row = QHBoxLayout()
        key_row.addWidget(self.api_key, 1)
        key_row.addWidget(self.forget_key)
        self.api_model = _model_box(s.api_model)
        self.api_pass_model = _model_box(s.api_pass_model)
        self.api_pass_model.lineEdit().setPlaceholderText("the same as for chapter plans")
        load = button("Load models", tip="List the endpoint's models (OpenRouter also shows context and prices)")
        load.clicked.connect(self._load_models)
        test = button("Test", tip="Send a one-word request with the chapter-plans model")
        test.clicked.connect(self._test_api)
        # sent only when set: some models refuse a temperature, and each has its own output limit
        self.api_max_tokens = _spin(0, 1_000_000, s.api_max_tokens, " tokens", 1000)
        self.api_max_tokens.setSpecialValueText("Endpoint default")
        self.api_max_tokens.setToolTip("The longest reply asked for. Leave it at the endpoint's default unless "
                                       "replies get cut off; a reasoning model's thinking counts toward it.")
        self.api_temperature = _dspin(-0.1, 2.0, s.api_temperature if s.api_temperature >= 0 else -0.1, 0.1,
                                      decimals=1)
        self.api_temperature.setSpecialValueText("Endpoint default")
        self.api_temperature.setToolTip("Lower is steadier (0.3–0.5 suits picking sentences). Some reasoning "
                                        "models refuse any temperature: leave it at the default for those.")
        reset = button("Reset to defaults", tip="Back to the endpoint's own max tokens and temperature")
        reset.clicked.connect(self._reset_api)
        tuning = QHBoxLayout()
        tuning.addWidget(QLabel("Max output"))
        tuning.addWidget(self.api_max_tokens)
        tuning.addSpacing(12)
        tuning.addWidget(QLabel("Temperature"))
        tuning.addWidget(self.api_temperature)
        tuning.addStretch(1)
        for box in (self.api_max_tokens, self.api_temperature):
            box.setMinimumWidth(170)
        self.tuning = tuning
        self.api_status = QLabel()
        self.api_status.setObjectName("Meta")
        self.api_status.setWordWrap(True)
        self.api_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        api_buttons = QHBoxLayout()
        api_buttons.addWidget(load)
        api_buttons.addWidget(test)
        api_buttons.addWidget(reset)
        api_buttons.addWidget(self.api_status, 1)
        self.claude_model = QLineEdit(s.claude_model)
        self.claude_model.setPlaceholderText("opus, sonnet, haiku, or a full model name")
        self.book_pass_model = QLineEdit(s.book_pass_model)
        self.book_pass_model.setPlaceholderText("sonnet")
        self.style = _combo({name: f"{name}: {st.description}" for name, st in styles.STYLES.items()}, s.style)
        self.wording = _combo({"author": "“The author describes…”", "plain": "Plain summary"}, s.bridge_voice)
        self.keep = _spin(10, 100, s.keep_percent, " %", 5)
        self.general_instructions = QPlainTextEdit(s.abridge_instructions)
        self.general_instructions.setPlaceholderText(
            "Optional, for every book, e.g. Keep all dialogue.\nWrite bridges in one or two sentences.")
        self.general_instructions.setFixedHeight(70)
        self.general_instructions.setToolTip(
            "Followed when proposing targets and choosing what to keep, in every book, on top of the usual rules.\n"
            "A book's own instructions (Book settings) come after these and win where the two disagree.\n"
            "They apply to chapters abridged from now on.")
        form = self.ai_form = QFormLayout()
        form.addRow("AI", self.provider)
        form.addRow("Model: chapter plans", self.claude_model)
        form.addRow("Model: book pass", self.book_pass_model)
        form.addRow("Endpoint URL", self.api_base)
        form.addRow("API key", key_row)
        self.key_row = key_row
        form.addRow("Model: chapter plans", self.api_model)
        form.addRow("Model: book pass", self.api_pass_model)
        form.addRow("Tuning", tuning)
        form.addRow("", api_buttons)
        self.api_buttons = api_buttons
        form.addRow("Abridgment style", self.style)
        form.addRow("Bridge wording", self.wording)
        form.addRow("Default share to keep", self.keep)
        form.addRow("Instructions for\nevery book", self.general_instructions)
        self.ai_note = _note("")
        page = _page(form, self.ai_note, _note(
            "Chapter plans pick the sentences to keep and write the bridges (summaries use the same model); "
            "the book pass reads the whole book once to propose chapter targets. Each book page shows the "
            "tokens used so far. A book can override the style and default share in its Book settings."))
        self._provider_changed()
        return page

    def _provider_changed(self):
        p = self.provider.currentData()
        api, f = p != "claude", self.ai_form
        f.setRowVisible(self.claude_model, not api)
        f.setRowVisible(self.book_pass_model, not api)
        f.setRowVisible(self.api_base, p == "openai")
        for row in (self.key_row, self.api_model, self.api_pass_model, self.tuning, self.api_buttons):
            f.setRowVisible(row, api)
        self.api_status.setText("")
        self._key_hint()
        self.ai_note.setVisible(api)
        self.ai_note.setText(
            "Your key is kept in Windows Credential Manager, not in AbridgeIt's settings file, and is sent only "
            "to this endpoint. You pay the provider for each call; each book page shows what it has cost. The "
            "book pass sends the whole book in one request (often 150–250k tokens), so its model needs a context "
            "window that large. The prompts were written for Claude: other models may need more retries or "
            "follow the rules less well. Replies are asked for as JSON (JSON mode) wherever the model has it.")

    def _key_hint(self):
        p = self.provider.currentData()
        if p == "claude":
            return
        env = ai.PROVIDERS[p][2]
        saved = ai.saved_key(p)
        self.api_key.setPlaceholderText(
            "Saved (type a new key to replace it)" if saved else
            f"Using {env} from the environment" if env and os.environ.get(env) else "Paste your API key")
        self.forget_key.setEnabled(saved)

    def _forget_key(self):
        ai.set_key(self.provider.currentData(), "")
        self.api_key.clear()
        self._key_hint()

    def _endpoint(self) -> ai.Endpoint:
        """The endpoint as the dialog has it now, saved or not."""
        p = self.provider.currentData()
        base = ai.PROVIDERS[p][1] or self.api_base.text().strip()
        return ai.Endpoint(p, base.rstrip("/"), self.api_key.text().strip() or ai.get_key(p))

    def _background(self, fn, then, busy: str):
        self.api_status.setText(busy)
        job = _Background(self)
        job.done.connect(lambda result, error: (then(result) if not error else
                                                self.api_status.setText(f"⚠ {error}")))
        job.start(fn)

    def _load_models(self):
        def show(found):
            for box in (self.api_model, self.api_pass_model):
                text = box.currentText()
                box.clear()
                for m in found:
                    box.addItem(m.label(), m.id)
                box.setEditText(_model_of_text(found, text))
            self.api_status.setText(f"{len(found)} models. Type to search the list.")
        self._background(lambda: ai.models(self._endpoint()), show, "Loading models…")

    def _reset_api(self):
        self.api_max_tokens.setValue(0)
        self.api_temperature.setValue(self.api_temperature.minimum())

    def _temperature(self) -> float:
        v = self.api_temperature.value()
        return -1.0 if v < 0 else round(v, 1)

    def _test_api(self):
        model, temp = _model_of(self.api_model), self._temperature()
        max_tokens = self.api_max_tokens.value()
        self._background(lambda: ai.test(self._endpoint(), model, max_tokens, temp if temp >= 0 else None),
                         self.api_status.setText,
                         f"Asking {model or 'the endpoint'}…")

    # ------------------------------------------------------------ Voices (TTS)
    def _voices_tab(self) -> QWidget:
        s = self.settings
        missing = bridge_audio.unavailable()
        self.tts_ok = not missing
        if missing:
            w = QWidget()
            QVBoxLayout(w).addWidget(_note(missing))
            return w
        self.editors = {role: VoiceEditor(s, role, voices.app_profile(s, role)) for role in voices.ROLES}

        narr = QWidget()
        nl = QVBoxLayout(narr)
        nl.addWidget(_note("The narrator: reads a book's own text when AbridgeIt makes the audiobook for a book "
                           "without one (Make audiobook on the book page), and every book's summary (✦ Summary). "
                           "A book can use its own voice: Book settings → Voices."))
        nl.addWidget(self.editors["narrator"])
        nl.addStretch(1)

        self.gap_before = _dspin(0, 3, s.tts_gap_before, 0.1, " s", 1)
        self.gap_after = _dspin(0, 3, s.tts_gap_after, 0.1, " s", 1)
        gaps = QHBoxLayout()
        gaps.addWidget(QLabel("Silence before"))
        gaps.addWidget(self.gap_before)
        gaps.addSpacing(12)
        gaps.addWidget(QLabel("after"))
        gaps.addWidget(self.gap_after)
        gaps.addStretch(1)
        self.loudness = QCheckBox("Match the narrator's loudness")
        self.loudness.setChecked(s.tts_match_loudness)
        self.auto = QCheckBox("Speak the bridges right after abridging a chapter")
        self.auto.setChecked(s.tts_auto)
        bridge = QWidget()
        bl = QVBoxLayout(bridge)
        bl.addWidget(_note("The bridge voice: reads the bridges, the short summaries that stand in for what an "
                           "abridged chapter leaves out, so they sound apart from the book. Changes apply to "
                           "bridges spoken from now on; to re-voice chapters, select them on the book page, "
                           "right-click, Create TTS bridges."))
        bl.addWidget(self.editors["bridge"])
        bl.addLayout(gaps)
        bl.addWidget(self.loudness)
        bl.addWidget(self.auto)
        bl.addStretch(1)

        inner = QTabWidget()
        inner.addTab(narr, "Narrate / Summary")
        inner.addTab(bridge, "Abridge")
        inner.addTab(self._speech_tab(), "Kokoro && dictionaries")
        w = QWidget()
        QVBoxLayout(w).addWidget(inner)
        return w

    def _speech_tab(self) -> QWidget:
        """The Kokoro model files and ONNX Runtime provider, and the dictionaries folder."""
        s = self.settings
        default_model, default_voices = bridge_audio.model_files(Settings())
        self.tts_model = QLineEdit(s.tts_model_path)
        self.tts_model.setPlaceholderText(f"({default_model or 'models folder not found'})")
        self.tts_voices = QLineEdit(s.tts_voices_path)
        self.tts_voices.setPlaceholderText(f"({default_voices or 'models folder not found'})")
        self.tts_provider = QComboBox()
        self.tts_provider.addItem("Default (CPU)", "")
        for p in onnx_providers():
            self.tts_provider.addItem(p.replace("ExecutionProvider", ""), p)
        if s.tts_provider and self.tts_provider.findData(s.tts_provider) < 0:
            self.tts_provider.addItem(s.tts_provider.replace("ExecutionProvider", "") + " (not available)",
                                      s.tts_provider)
        self.tts_provider.setCurrentIndex(max(0, self.tts_provider.findData(s.tts_provider)))
        self.tts_provider.setToolTip("ONNX Runtime execution provider for Kokoro (CPU, CUDA, DirectML…)")
        named = button("Named voices…", tip="Make, rename and change named voices, and try them")
        named.clicked.connect(self._named_voices)
        dicts = button("Dictionaries…", tip="The pronunciation dictionaries: build entries, check word lists, "
                       "combine and edit them")
        dicts.clicked.connect(self._dictionaries)
        provider_row = QHBoxLayout()
        provider_row.addWidget(self.tts_provider)
        provider_row.addStretch(1)
        windows = QHBoxLayout()
        windows.addWidget(named)
        windows.addWidget(dicts)
        windows.addStretch(1)
        form = QFormLayout()
        form.addRow("Kokoro model", self._browse_row(self.tts_model, "ONNX model (*.onnx)"))
        form.addRow("Voices file", self._browse_row(self.tts_voices, "Voices (*.bin *.npz)"))
        form.addRow("", _note(f'Empty: the files in AbridgeIt\'s <code>models</code> folder. Download both from '
                              f'<a href="{MODELS_URL}">kokoro-onnx\'s releases</a>; the smaller '
                              '<code>kokoro-v1.0.int8.onnx</code> is faster but sounds a little worse.'))
        form.addRow("Provider", provider_row)
        form.addRow("", _note("Default runs Kokoro on the CPU. GPU providers appear only with a GPU build of ONNX "
                              "Runtime (such as onnxruntime-directml)."))
        form.addRow("", _note("Pronunciation dictionaries (.txt) live here."))
        form.addRow("", windows)
        page = _page(form)
        for lbl in page.findChildren(QLabel):
            lbl.setOpenExternalLinks(True)
        return page

    def _named_voices(self):
        from .voices_window import open_window
        open_window(self.settings)

    def _dictionaries(self):
        from .dictionaries_window import open_window
        open_window(self.settings)

    # ------------------------------------------------------------ Accounts
    def _accounts_tab(self) -> QWidget:
        from ..speech import credentials
        try:
            key = credentials.get("google")
        except Exception:  # noqa: BLE001 - no keyring: the field is just empty
            key = ""
        self._google_before = key
        self.google_key = QLineEdit(key)
        self.google_key.setEchoMode(QLineEdit.Password)
        self.google_key.setPlaceholderText("(none)")
        self.google_key.setMinimumWidth(300)
        show = button("Show", tip="Show or hide the key")
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.google_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        test = button("Test", tip="Ask Google for its voice list with this key (free)")
        test.clicked.connect(self._test_google)
        self.google_result = _note("")
        row = QHBoxLayout()
        row.addWidget(self.google_key, 1)
        row.addWidget(show)
        row.addWidget(test)
        form = QFormLayout()
        form.addRow("Google API key", row)
        form.addRow("", self.google_result)
        env = credentials.from_environment("google")
        form.addRow("", _note(
            "For the Google Chirp 3 HD and Gemini TTS voices. Make a key in a Google Cloud project with the Cloud "
            f'Text-to-Speech API enabled (<a href="{GOOGLE_KEYS_URL}">APIs &amp; Services → Credentials</a>), and '
            "restrict it to that API. The key is kept in Windows Credential Manager, not in AbridgeIt's settings "
            "files; one NarrateIt kept is used too."
            + (" <b>GOOGLE_API_KEY is set in the environment, and that wins over the key here.</b>" if env else "")))
        form.addRow("", _note("The key for an AI other than Claude is on the AI tab."))
        # what AbridgeIt has sent to each paid voice this month, set by hand if it's out of step with Google
        from ..speech import usage
        from ..speech.engines import REGISTRY
        self.usage_spins = {}
        for e in REGISTRY.values():
            if e.paid:
                spin = _spin(0, 2_000_000_000, usage.used(e.id), " characters", 1000)
                spin.setGroupSeparatorShown(True)
                spin.setToolTip(f"Characters sent to {e.short or e.label} in {usage.month_name()}, as AbridgeIt "
                                "counts them (asked about before each job). Set it to Google's figure if the key "
                                "was used elsewhere or the count is off.")
                self.usage_spins[e.id] = (spin, spin.value())
                form.addRow(f"{e.short or e.label} in {usage.month_name()}", spin)
        form.addRow("", _note(
            "Counted as AbridgeIt sends text to these voices, and asked about before each job that would use "
            + " or ".join(f"{e.short or e.label}" for e in REGISTRY.values() if e.paid)
            + ". Chirp 3 HD's first 1,000,000 characters each month are free. Google's billing page (or the "
              "Text-to-Speech API's metrics) has the true figure: set it here if they differ."))
        page = _page(form)
        for lbl in page.findChildren(QLabel):
            lbl.setOpenExternalLinks(True)
        return page

    def _test_google(self):
        from PySide6.QtWidgets import QApplication
        from ..speech.engines.google import check_key
        key = self.google_key.text().strip()
        if not key:
            self.google_result.setText("Paste a key first.")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.google_result.setText(check_key(key))
        except Exception as e:  # noqa: BLE001 - shown, whatever it is
            self.google_result.setText(f"<b>That didn't work.</b> {e}")
        finally:
            QApplication.restoreOverrideCursor()

    def _save_usage(self):
        from ..speech import usage
        for engine, (spin, before) in getattr(self, "usage_spins", {}).items():
            if spin.value() != before:
                usage.set_used(engine, spin.value())

    def _save_google_key(self):
        from ..speech import credentials
        key = self.google_key.text().strip()
        if key == self._google_before or credentials.from_environment("google"):
            return
        try:
            credentials.store("google", key)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Couldn't save the key",
                                f"The Google API key couldn't be saved in Credential Manager: {e}")

    def done(self, r):
        for e in getattr(self, "editors", {}).values():
            e.shutdown()
        dlg = getattr(self, "_dict_dlg", None)
        if dlg is not None and dlg.thread is not None and self.parent() is not None:
            dlg.setParent(self.parent(), dlg.windowFlags())   # keep downloading after Settings closes
            dlg.show()
        super().done(r)

    # ------------------------------------------------------------ apply
    def apply(self):
        s = self.settings
        s.root_folder = self.root.text().strip()
        s.outputs_folder = self.outputs.text().strip()
        s.tts_model_path = self.tts_model.text().strip()
        s.tts_voices_path = self.tts_voices.text().strip()
        s.tts_provider = self.tts_provider.currentData() or ""
        self._save_google_key()
        self._save_usage()
        s.import_mode = self.mode.currentData()
        s.dict_pause = self.dict_pause.isChecked()
        s.theme = self.theme.currentText()
        s.jump_back = self.jump_back.value()
        s.jump_forward = self.jump_forward.value()
        s.jump_scale = self.jump_scale.isChecked()
        s.speed_step = self.speed_step.currentData()
        s.reader_width = self.reader_width.value()
        if self.follow.currentData() != s.follow_style:
            s.follow_style = self.follow.currentData()
        s.auto_scroll = self.auto_scroll.isChecked()
        s.bridge_mode = self.bridge_mode.currentData()
        s.global_hotkeys = self.global_keys.isChecked()
        s.hotkey_modifier = self.hotkey_mod.currentData()
        s.media_keys = self.media_keys.isChecked()
        s.bridge_pause = float(self.bridge_pause.value())
        self.skip_tab.apply()
        s.ai_provider = self.provider.currentData()
        s.api_base = self.api_base.text().strip()
        s.api_model = _model_of(self.api_model)
        s.api_pass_model = _model_of(self.api_pass_model)
        s.api_max_tokens = self.api_max_tokens.value()
        s.api_temperature = self._temperature()
        if s.ai_provider != "claude" and self.api_key.text().strip():
            ai.set_key(s.ai_provider, self.api_key.text().strip())
        s.claude_model = self.claude_model.text().strip() or "opus"
        s.book_pass_model = self.book_pass_model.text().strip() or "sonnet"
        s.style = self.style.currentData()
        s.bridge_voice = self.wording.currentData()
        s.keep_percent = self.keep.value()
        s.abridge_instructions = self.general_instructions.toPlainText().strip()
        if self.tts_ok:
            for role, editor in self.editors.items():
                voices.set_app_profile(s, role, editor.profile())
            s.tts_gap_before = self.gap_before.value()
            s.tts_gap_after = self.gap_after.value()
            s.tts_match_loudness = self.loudness.isChecked()
            s.tts_auto = self.auto.isChecked()
        s.save()
