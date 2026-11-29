"""The Settings dialog: General, Playback, Skip silences, AI and Voices (text-to-speech) tabs."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QSpinBox, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import bridge_audio, styles, voices
from ..settings import Settings
from . import theme as th
from .common import button
from .voice_editor import VoiceEditor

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
        form = QFormLayout()
        form.addRow("Library folder", root_row)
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
        self.follow = _combo({"underline": "Underline", "highlight": "Highlight", "none": "None"},
                             s.follow_style)
        self.follow.setToolTip("Colours are in the player's Aa menu")
        self.bridge_mode = _combo({"voice": "Speak it with the bridge voice", "pause": "Pause so I can read it"},
                                  s.bridge_mode)
        self.bridge_pause = _spin(0, 15, int(round(s.bridge_pause)), " s")
        self.bridge_pause.setSpecialValueText("No pause")
        form = QFormLayout()
        form.addRow("Jump back (←)", self.jump_back)
        form.addRow("Jump forward (→)", self.jump_forward)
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
        self.provider = _combo({"claude": "Claude Code (claude -p, your Claude subscription)"}, s.ai_provider)
        self.claude_model = QLineEdit(s.claude_model)
        self.claude_model.setPlaceholderText("opus, sonnet, haiku, or a full model name")
        self.book_pass_model = QLineEdit(s.book_pass_model)
        self.book_pass_model.setPlaceholderText("sonnet")
        self.style = _combo({name: f"{name}: {st.description}" for name, st in styles.STYLES.items()}, s.style)
        self.wording = _combo({"author": "“The author describes…”", "plain": "Plain summary"}, s.bridge_voice)
        self.keep = _spin(10, 100, s.keep_percent, " %", 5)
        form = QFormLayout()
        form.addRow("AI", self.provider)
        form.addRow("Model: chapter plans", self.claude_model)
        form.addRow("Model: book pass", self.book_pass_model)
        form.addRow("Abridgment style", self.style)
        form.addRow("Bridge wording", self.wording)
        form.addRow("Default share to keep", self.keep)
        return _page(form, _note(
            "Chapter plans pick the sentences to keep and write the bridges; the book pass reads the whole "
            "book once to propose chapter targets. Each book page shows the tokens used so far. A book can "
            "override the style and default share in its Book settings."))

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
        nl.addWidget(_note("Reads a book's own text when AbridgeIt makes the audiobook for a book without "
                           "one (Make audiobook on the book page). A book can use its own voice: Book settings → "
                           "Voices."))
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
        bl.addWidget(_note("Reads the bridge summaries, so they sound apart from the book. Changes apply to "
                           "bridges spoken from now on; to re-voice chapters, select them on the book page, "
                           "right-click, Create TTS bridges."))
        bl.addWidget(self.editors["bridge"])
        bl.addLayout(gaps)
        bl.addWidget(self.loudness)
        bl.addWidget(self.auto)
        bl.addStretch(1)

        inner = QTabWidget()
        inner.addTab(narr, "Narrator")
        inner.addTab(bridge, "Bridges")
        w = QWidget()
        QVBoxLayout(w).addWidget(inner)
        return w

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
        s.import_mode = self.mode.currentData()
        s.dict_pause = self.dict_pause.isChecked()
        s.theme = self.theme.currentText()
        s.jump_back = self.jump_back.value()
        s.jump_forward = self.jump_forward.value()
        s.speed_step = self.speed_step.currentData()
        s.reader_width = self.reader_width.value()
        if self.follow.currentData() != s.follow_style:
            s.follow_style, s.follow_color = self.follow.currentData(), ""
        s.auto_scroll = self.auto_scroll.isChecked()
        s.bridge_mode = self.bridge_mode.currentData()
        s.global_hotkeys = self.global_keys.isChecked()
        s.hotkey_modifier = self.hotkey_mod.currentData()
        s.media_keys = self.media_keys.isChecked()
        s.bridge_pause = float(self.bridge_pause.value())
        self.skip_tab.apply()
        s.ai_provider = self.provider.currentData()
        s.claude_model = self.claude_model.text().strip() or "opus"
        s.book_pass_model = self.book_pass_model.text().strip() or "sonnet"
        s.style = self.style.currentData()
        s.bridge_voice = self.wording.currentData()
        s.keep_percent = self.keep.value()
        if self.tts_ok:
            for role, editor in self.editors.items():
                voices.set_app_profile(s, role, editor.profile())
            s.tts_gap_before = self.gap_before.value()
            s.tts_gap_after = self.gap_after.value()
            s.tts_match_loudness = self.loudness.isChecked()
            s.tts_auto = self.auto.isChecked()
        s.save()
