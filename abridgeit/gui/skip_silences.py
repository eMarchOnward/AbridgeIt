"""Skip silences controls: the app's (a Settings tab) and a book's (a Book settings tab)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QSlider, QVBoxLayout,
                               QWidget)

from .. import skipsilence as ss
from .common import button

KIND_LABELS = {"audiobook": "The audiobook",
               "kokoro": "Kokoro narration"}
KIND_TIPS = {"audiobook": "The book's own recording",
             "kokoro": "Spoken bridges, summaries and recaps, and chapters AbridgeIt narrated"}


def _note(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setObjectName("DropHint")
    return lbl


class _Slider(QWidget):
    """A slider over a range of option values, with its value shown beside it."""

    def __init__(self, lo: float, hi: float, step: float, fmt, tip: str):
        super().__init__()
        self.lo, self.step, self.fmt = lo, step, fmt
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, round((hi - lo) / step))
        self.slider.setToolTip(tip)
        self.label = QLabel()
        self.label.setMinimumWidth(110)
        self.slider.valueChanged.connect(lambda _v: self.label.setText(self.fmt(self.value())))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider, 1)
        row.addWidget(self.label)

    def value(self) -> float:
        return round(self.lo + self.slider.value() * self.step, 4)

    def set_value(self, v: float):
        self.slider.setValue(round((v - self.lo) / self.step))
        self.label.setText(self.fmt(self.value()))


def _num(opts: dict[str, str], key: str, default: float) -> float:
    try:
        return float(opts.get(key, default))
    except ValueError:
        return default


class SkipOptions(QWidget):
    """The options most worth changing; the rest are in the file."""

    def __init__(self, opts: dict[str, str]):
        super().__init__()
        self.threshold = _Slider(-60, -20, 1, lambda v: f"{v:g} dB",
                                 "How quiet counts as silence. Higher (towards -20) speeds through more, "
                                 "including soft speech; lower only through true silence.")
        self.speed = _Slider(1.25, 8, 0.25, lambda v: f"{v:g}× your speed",
                             "The fastest a pause plays, as a multiple of your listening speed")
        self.min_len = _Slider(0.05, 1.5, 0.01, lambda v: f"{v:g} s",
                               "Pauses shorter than this play as they are")
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Silence is below", self.threshold)
        form.addRow("Pauses play up to", self.speed)
        form.addRow("Shortest pause sped up", self.min_len)
        self.show_values(opts)

    def show_values(self, opts: dict[str, str]):
        self.opts = dict(opts)
        self.threshold.set_value(_num(opts, ss.THRESHOLD, -30))
        self.speed.set_value(_num(opts, ss.SPEED_MAX, 4))
        self.min_len.set_value(_num(opts, ss.min_silence_key(opts), 0.1))
        self.start = self.values()

    def values(self) -> dict[str, str]:
        return {ss.THRESHOLD: f"{self.threshold.value():g}", ss.SPEED_MAX: f"{self.speed.value():g}",
                ss.min_silence_key(self.opts): f"{self.min_len.value():g}"}

    def changed(self) -> dict[str, str]:
        """Only what was moved, so lines edited in the file meanwhile aren't overwritten."""
        return {k: v for k, v in self.values().items() if self.start.get(k) != v}


def _missing() -> QLabel | None:
    if ss.available():
        return None
    return _note(f"Skip silences needs mpv's skipsilence script, which isn't part of AbridgeIt (it's GPL-2.0). "
                 f"Put skipsilence.lua in {ss.SCRIPT.parent} (see README: Skip silences).")


class AppSkipTab(QWidget):
    """Settings → Skip silences."""

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.audiobook = QCheckBox("Skip silences in the audiobook")
        self.audiobook.setChecked(settings.skip_silences)
        self.audiobook.setToolTip(KIND_TIPS["audiobook"])
        self.kokoro = QCheckBox("Also in Kokoro narration (spoken bridges, summaries and recaps, narrated chapters)")
        self.kokoro.setChecked(settings.skip_silences_kokoro)
        self.options = SkipOptions(ss.options())
        edit = button("Edit all options…", tip="Open AbridgeIt's skipsilence.conf in your text editor. "
                      "Saved changes apply at once, even while playing.")
        edit.clicked.connect(self._edit)
        row = QHBoxLayout()
        row.addWidget(edit)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        for w in (self.audiobook, self.kokoro):
            lay.addWidget(w)
        lay.addSpacing(8)
        lay.addWidget(self.options)
        lay.addLayout(row)
        lay.addWidget(_note(
            "Pauses play faster; speech plays at your speed. Each book can have its own choice and options "
            "(Book settings → Playback), and F2 in the player turns it on or off for the book you're "
            "listening to. The options are mpv's skipsilence script's, in the same format."))
        missing = _missing()
        if missing:
            lay.addWidget(missing)
            for w in (self.audiobook, self.kokoro, self.options, edit):
                w.setEnabled(False)
        lay.addStretch(1)

    def _edit(self):
        self.apply()                    # the sliders' values first, so the file shows them
        self.options.show_values(ss.options())
        ss.open_in_editor(ss.app_conf())

    def apply(self):
        self.settings.skip_silences = self.audiobook.isChecked()
        self.settings.skip_silences_kokoro = self.kokoro.isChecked()
        if ss.available() and self.options.changed():
            ss.write_values(ss.app_conf(), self.options.changed())


class BookSkipTab(QWidget):
    """Book settings → Playback: this book's choice and options."""

    def __init__(self, book, settings):
        super().__init__()
        self.book, self.settings, self.store = book, settings, book.store
        form = QFormLayout()
        self.switches: dict[str, QComboBox] = {}
        for kind in ss.KINDS:
            box = QComboBox()
            app = "on" if ss.app_switch(settings, kind) else "off"
            box.addItem(f"App setting ({app})", None)
            box.addItem("On", True)
            box.addItem("Off", False)
            box.setCurrentIndex(max(0, box.findData(ss.book_switch(self.store, kind))))
            box.setToolTip(KIND_TIPS[kind])
            self.switches[kind] = box
            form.addRow(f"Skip silences: {KIND_LABELS[kind].lower()}" if kind == "audiobook" else
                        f"Skip silences: {KIND_LABELS[kind]}", box)
        self.own = QCheckBox("Own options for this book")
        own_values = ss.read(ss.book_conf(self.store))
        self.own.setChecked(bool(own_values))
        self.own.setToolTip("For a narrator with a noisy background, or long dramatic pauses, say. "
                            "Without this, the app's options apply (Settings → Skip silences).")
        self.options = SkipOptions(ss.options(self.store))
        self.edit = button("Edit this book's options file…",
                           tip="Only lines that differ from the app's options; saved changes apply at once")
        self.edit.clicked.connect(self._edit)
        self.own.toggled.connect(self._own_toggled)
        row = QHBoxLayout()
        row.addWidget(self.edit)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addSpacing(8)
        lay.addWidget(self.own)
        lay.addWidget(self.options)
        lay.addLayout(row)
        lay.addWidget(_note("F2 in the player also turns skipping on or off for this book."))
        missing = _missing()
        if missing:
            lay.addWidget(missing)
            self.setEnabled(False)
        lay.addStretch(1)
        self._own_toggled(self.own.isChecked())

    def _own_toggled(self, on: bool):
        self.options.setEnabled(on)
        self.edit.setEnabled(on)
        if not on:
            self.options.show_values(ss.options())

    def _edit(self):
        self._write_options()
        self.options.show_values(ss.options(self.store))
        ss.open_in_editor(ss.ensure_book_conf(self.store))

    def _write_options(self):
        app = ss.options()
        changed = self.options.changed()
        if changed:
            # a value the same as the app's isn't kept: the book then follows the app's
            ss.write_values(ss.ensure_book_conf(self.store),
                            {k: (None if app.get(k) == v else v) for k, v in changed.items()}, ss.HEADER)

    def apply(self):
        if not ss.available():
            return
        for kind, box in self.switches.items():
            ss.set_book_switch(self.store, kind, box.currentData())
        path = ss.book_conf(self.store)
        if self.own.isChecked():
            self._write_options()
        elif path.exists():
            path.unlink()
