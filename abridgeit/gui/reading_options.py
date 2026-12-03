"""The Aa menu, the same in the player and the summary window: text size, font, line height, theme, and how what's
being spoken is marked and followed. Both windows use the same settings. The player, which shows bridges, also has
a font and a look for them (Summary font, Summary text)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QColorDialog, QMenu, QPushButton

from . import theme as th
from .common import button

# Soft highlighter colours (readable under dark text) and stronger ones for underlines.
HIGHLIGHTS = [("Yellow", "#fbe9a6"), ("Green", "#cdeccd"), ("Blue", "#cfe3f7"), ("Pink", "#f6d3e0"),
              ("Orange", "#fad9b5"), ("Lavender", "#e1d8f3"), ("Grey", "#e2e0db")]
UNDERLINES = [("Jade", "#197160"), ("Blue", "#2563eb"), ("Red", "#c2410c"), ("Purple", "#7c3aed"),
              ("Gold", "#b7791f"), ("Grey", "#6b7280")]
# Those that are installed are offered.
FONTS = [["Georgia", "Palatino Linotype", "Cambria", "Sitka Text"],                 # serif
         ["Segoe UI", "Calibri", "Verdana", "Candara"]]                            # sans serif
FONT_MIN, FONT_MAX = 9, 32
LINE_HEIGHTS = [120, 135, 150, 160, 175, 190, 210, 230]


def swatch(hex_: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor(hex_))
    return QIcon(pm)


BRIDGE_STYLES = [
    ("italic", "Italic", "Indented italics, as the book's own text"),
    ("accented", "Accented", "Set apart as editorial notes: a plain sans-serif in slightly softer ink, with a thin "
                             "accent line down the left"),
]


class ReadingOptions:
    """For a window with settings, apply_style(), theme_changed(str) and style_changed() signals."""
    SUMMARY_TEXT = False         # the window shows bridges, so offers how they look

    def _view_button(self) -> QPushButton:
        btn = button("Aa", tip="Text size, font, line height and theme (Ctrl+plus and Ctrl+minus: text size)")
        self.view_menu = QMenu(self)
        self.view_menu.aboutToShow.connect(self._fill_view_menu)
        btn.setMenu(self.view_menu)
        for keys, d in (("Ctrl++", 1), ("Ctrl+=", 1), ("Ctrl+-", -1)):       # + with or without Shift
            QShortcut(QKeySequence(keys), self, lambda d=d: self._font_step(d))
        return btn

    def _more_options(self, menu: QMenu):
        """A window's own additions to the menu."""

    def _scrolling_changed(self):
        """The audio is to be followed from now on, or not."""

    def _fill_view_menu(self):
        m, s = self.view_menu, self.settings
        m.clear()
        size = s.reader_font_size
        m.addAction(f"Larger text ({size + 1} pt)	Ctrl++", lambda: self._font_step(1)).setEnabled(size < FONT_MAX)
        m.addAction(f"Smaller text ({size - 1} pt)	Ctrl+-", lambda: self._font_step(-1)).setEnabled(size > FONT_MIN)
        have = set(QFontDatabase.families())
        fonts = m.addMenu("Main font" if self.SUMMARY_TEXT else "Font")
        self._font_list(fonts, have, s.reader_font, self._set_font)
        if self.SUMMARY_TEXT:
            summary = m.addMenu("Summary font")
            a = summary.addAction("Automatic (sans-serif when accented)", lambda: self._set_summary_font(""))
            a.setCheckable(True)
            a.setChecked(not s.summary_font)
            self._font_list(summary, have, s.summary_font, self._set_summary_font)
        lines = m.addMenu("Line height")
        for lh in LINE_HEIGHTS:
            a = lines.addAction(f"{lh / 100:.2f}", lambda lh=lh: self._set_line_height(lh))
            a.setCheckable(True)
            a.setChecked(lh == s.reader_line_height)
        themes = m.addMenu("Theme")
        for name in th.THEMES:
            a = themes.addAction(name, lambda name=name: self.theme_changed.emit(name))
            a.setCheckable(True)
            a.setChecked(name == th.get(s.theme).name)
        if self.SUMMARY_TEXT:
            looks = m.addMenu("Summary text")
            looks.setToolTipsVisible(True)
            for style, label, tip in BRIDGE_STYLES:
                a = looks.addAction(label, lambda style=style: self._set_bridge_style(style))
                a.setToolTip(tip)
                a.setCheckable(True)
                a.setChecked(s.bridge_style == style)
        m.addSeparator()
        for style, label in (("underline", "Underline the spoken sentence"),
                             ("highlight", "Highlight the spoken sentence"),
                             ("none", "Don't mark the spoken sentence")):
            a = m.addAction(label, lambda style=style: self._set_follow(style=style))
            a.setCheckable(True)
            a.setChecked(s.follow_style == style)
        colours = m.addMenu("Underline colour" if s.follow_style == "underline" else "Highlight colour")
        colours.menuAction().setVisible(s.follow_style in ("underline", "highlight"))
        a = colours.addAction("Theme colour", lambda: self._set_follow(color=""))
        a.setCheckable(True)
        a.setChecked(not s.follow_color)
        palette = HIGHLIGHTS if s.follow_style == "highlight" else UNDERLINES
        for name, hex_ in palette:
            a = colours.addAction(swatch(hex_), name, lambda hex_=hex_: self._set_follow(color=hex_))
            a.setCheckable(True)
            a.setChecked(s.follow_color.lower() == hex_.lower())
        colours.addSeparator()
        colours.addAction("Other colour…", self._pick_follow_color)
        a = m.addAction("Scroll along with the audio", self._toggle_auto_scroll)
        a.setCheckable(True)
        a.setChecked(s.auto_scroll)
        self._more_options(m)

    @staticmethod
    def _font_list(menu: QMenu, have: set[str], current: str, choose):
        for names in FONTS:
            menu.addSeparator()
            for name in names:
                if name in have or name == current:
                    a = menu.addAction(name, lambda name=name: choose(name))
                    a.setFont(QFont(name, 11))
                    a.setCheckable(True)
                    a.setChecked(name == current)

    def _set_summary_font(self, family: str):
        self.settings.summary_font = family
        self._restyle()

    def _restyle(self):
        self.settings.save()
        self.apply_style()
        self.style_changed.emit()

    def _font_step(self, d: int):
        size = min(FONT_MAX, max(FONT_MIN, self.settings.reader_font_size + d))
        if size != self.settings.reader_font_size:
            self.settings.reader_font_size = size
            self._restyle()

    def _set_font(self, family: str):
        self.settings.reader_font = family
        self._restyle()

    def _set_line_height(self, lh: int):
        self.settings.reader_line_height = lh
        self._restyle()

    def _set_bridge_style(self, style: str):
        self.settings.bridge_style = style
        self._restyle()

    def _toggle_auto_scroll(self):
        self.settings.auto_scroll = not self.settings.auto_scroll
        self._restyle()
        self._scrolling_changed()

    def _set_follow(self, style: str | None = None, color: str | None = None):
        s = self.settings
        if style is not None and style != s.follow_style:
            s.follow_style, s.follow_color = style, ""    # each style starts from the theme's colour
        if color is not None:
            s.follow_color = color
        self._restyle()

    def _pick_follow_color(self):
        s = self.settings
        start = QColor(s.follow_color or (th.get(s.theme).highlight if s.follow_style == "highlight"
                                          else th.get(s.theme).accent))
        c = QColorDialog.getColor(start, self, "Colour for the spoken sentence")
        if c.isValid():
            self._set_follow(color=c.name())
