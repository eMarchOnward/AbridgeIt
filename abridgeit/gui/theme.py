"""Colour themes. "Sand" (the default) is the Osaka Jade palette from video_metadata_tools."""
from __future__ import annotations

from dataclasses import dataclass

DEFAULT_THEME = "Sand"
SERIF = "Georgia"


@dataclass(frozen=True)
class Theme:
    name: str
    dark: bool
    bg: str            # window
    header: str        # header bar, table headers
    surface: str       # cards, tables, inputs
    hover: str         # card hover
    border: str
    text: str
    muted: str         # secondary text
    accent: str        # primary buttons, focus, progress
    accent_hover: str
    accent_text: str   # text on accent
    selection: str     # selected rows
    warn: str
    ok: str
    reader_bg: str     # the reading page
    reader_text: str
    highlight: str     # sentence being spoken
    bridge: str        # bridge text (not the author's words)


THEMES: dict[str, Theme] = {t.name: t for t in [
    Theme("Sand", False, bg="#f1eee8", header="#e8e4dd", surface="#ebe8e3", hover="#e3dfd8",
          border="#d8d4cd", text="#40463e", muted="#7d8a80", accent="#197160", accent_hover="#1e8670",
          accent_text="#f6f4ef", selection="#d8d5d0", warn="#9e5723", ok="#02532a",
          reader_bg="#f6f3ee", reader_text="#363b34", highlight="#d9e6dc", bridge="#6f7a71"),
    Theme("Paper", False, bg="#fafafa", header="#f0f0f0", surface="#ffffff", hover="#f3f6fa",
          border="#dfe1e5", text="#24292f", muted="#6e7781", accent="#2f6fdb", accent_hover="#4a84e6",
          accent_text="#ffffff", selection="#dbe7fb", warn="#b25e09", ok="#1a7f37",
          reader_bg="#ffffff", reader_text="#1f2328", highlight="#fff1b8", bridge="#6e7781"),
    Theme("Navy", True, bg="#111827", header="#161e2e", surface="#1a2233", hover="#212b40",
          border="#2c3750", text="#e8edf5", muted="#94a0b8", accent="#5bc8dc", accent_hover="#74d6e8",
          accent_text="#0d1520", selection="#2b4a63", warn="#e8b45b", ok="#6fcf97",
          reader_bg="#131b2b", reader_text="#dfe6f0", highlight="#24405a", bridge="#9fb0c8"),
    Theme("Night", True, bg="#1b1b1d", header="#222225", surface="#252528", hover="#2e2e33",
          border="#38383e", text="#dddddd", muted="#8e8e94", accent="#d9a55b", accent_hover="#e6b874",
          accent_text="#1b1b1d", selection="#3d3a33", warn="#e0a050", ok="#7bc88f",
          reader_bg="#1f1f21", reader_text="#d6d3cc", highlight="#43391f", bridge="#a3a09a"),
]}


def _mix(a: str, b: str, t: float) -> str:
    """Colour a moved t of the way towards b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


# Light reading palettes: six colours each; the rest are derived as in Sand.
READING_THEMES = {
    "Warm Alabaster": {"bg": "#F4F1EA", "surface": "#EBE6DC", "border": "#D5CEC0", "text": "#2B2927",
                       "muted": "#6E6961", "accent": "#4A6B82"},
    "E-Ink Mist": {"bg": "#E8E8E6", "surface": "#DEDEDC", "border": "#C6C6C2", "text": "#222322",
                   "muted": "#5F615E", "accent": "#3B6E5C"},
    "Warm Stone": {"bg": "#E2DFD7", "surface": "#D7D3C9", "border": "#BDB8AC", "text": "#262522",
                   "muted": "#615E56", "accent": "#8C5A3C", "warn": "#9C3B2A"},
    "Oatmeal": {"bg": "#EFECE4", "surface": "#E4E0D5", "border": "#CCC6B8", "text": "#2E2C28",
                "muted": "#6B665D", "accent": "#526478"},
}


def _reading_theme(name: str, p: dict) -> Theme:
    bg, surface, border, text, muted, accent = (p[k].lower() for k in
                                                ("bg", "surface", "border", "text", "muted", "accent"))
    reader_bg = _mix(bg, "#ffffff", 0.25)
    return Theme(name, False, bg=bg, header=_mix(bg, surface, 0.6), surface=surface,
                 hover=_mix(surface, border, 0.4), border=border, text=text, muted=muted, accent=accent,
                 accent_hover=_mix(accent, "#ffffff", 0.15), accent_text=_mix(bg, "#ffffff", 0.5),
                 selection=_mix(surface, border, 0.7), warn=p.get("warn", "#9a4f1f").lower(), ok="#2e6b3f",
                 reader_bg=reader_bg, reader_text=_mix(text, "#000000", 0.1),
                 highlight=_mix(reader_bg, accent, 0.18), bridge=_mix(muted, text, 0.15))


THEMES.update({name: _reading_theme(name, p) for name, p in READING_THEMES.items()})


def mark_color(t: Theme, chosen: str = "") -> str:
    """The colour that marks what's being spoken (margin bar, underline, the lines beside bridges and quotes):
    the one chosen in Aa → Accent colour, else the theme's accent toned down towards the page."""
    return chosen or _mix(t.accent, t.reader_bg, 0.35)


def highlight_color(t: Theme, chosen: str = "") -> str:
    """A highlighter's pale wash of that colour."""
    return _mix(chosen, t.reader_bg, 0.78) if chosen else t.highlight


def get(name: str) -> Theme:
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def qss(t: Theme) -> str:
    return f"""
QWidget {{ background: {t.bg}; color: {t.text}; font-family: "Segoe UI"; font-size: 10pt; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; }}
#Header {{ background: {t.header}; border-bottom: 1px solid {t.border}; }}
#Header QLabel {{ background: transparent; }}
#AppTitle {{ font-family: {SERIF}; font-size: 20pt; font-style: italic; font-weight: bold; }}
#AppSubtitle {{ color: {t.accent}; font-size: 9pt; letter-spacing: 1px; }}
#RootLabel {{ color: {t.muted}; font-size: 9pt; }}
#BookTitle {{ font-family: {SERIF}; font-size: 15pt; font-weight: bold; background: transparent; }}
#DetailTitle {{ font-family: {SERIF}; font-size: 18pt; font-weight: bold; background: transparent; }}
#PlayerTitle {{ font-family: {SERIF}; font-size: 14pt; font-weight: bold; background: transparent; }}
#Meta, #DropHint, #Empty {{ color: {t.muted}; background: transparent; }}
#DropHint {{ font-size: 9pt; }}
#Empty {{ font-size: 12pt; }}
#Card {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 10px; }}
#Card[hover="true"], #Card[dropTarget="true"] {{ background: {t.hover}; border-color: {t.accent}; }}
#Card QLabel {{ background: transparent; }}
QPushButton, QToolButton {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px;
    padding: 6px 14px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {t.accent}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t.muted}; }}
QPushButton:checked, QToolButton:checked {{ background: {t.selection}; border-color: {t.accent}; }}
QPushButton[accent="true"] {{ background: {t.accent}; color: {t.accent_text}; border: none; }}
QPushButton[accent="true"]:hover {{ background: {t.accent_hover}; }}
QPushButton[flat="true"] {{ background: transparent; border: none; padding: 4px 8px; font-size: 13pt; }}
QPushButton[flat="true"]:hover {{ color: {t.accent}; }}
QPushButton[round="true"] {{ background: {t.accent}; color: {t.accent_text}; border: none;
    border-radius: 24px; font-size: 16pt; min-width: 48px; max-width: 48px; min-height: 48px; max-height: 48px;
    padding: 0; }}
QPushButton[round="true"]:hover {{ background: {t.accent_hover}; }}
QPushButton[round="true"]:disabled {{ background: {t.border}; }}
QScrollArea {{ border: none; }}
#NotePanel {{ background: {t.surface}; color: {t.reader_text}; border-top: 2px solid {t.accent};
    padding: 10px 18px; font-family: {SERIF}; font-size: 11pt; }}
QTableWidget, QListWidget {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px;
    gridline-color: {t.border}; selection-background-color: {t.selection}; selection-color: {t.text}; }}
QTextBrowser {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; }}
#Reader {{ background: {t.reader_bg}; color: {t.reader_text}; border: none; }}
#PlayerBar {{ background: {t.header}; border-top: 1px solid {t.border}; }}
#PlayerBar QLabel {{ background: transparent; }}
#ReaderBar {{ background: {t.bg}; border-bottom: 1px solid {t.border}; }}
#Time {{ color: {t.muted}; font-family: "Consolas"; font-size: 9pt; background: transparent; }}
QHeaderView::section {{ background: {t.header}; color: {t.muted}; border: none; border-bottom: 1px solid {t.border};
    padding: 6px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {t.muted}; padding: 8px 16px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {t.text}; border-bottom-color: {t.accent}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {t.surface}; border: 1px solid {t.border};
    border-radius: 6px; padding: 4px 6px; }}
QComboBox QAbstractItemView {{ background: {t.surface}; selection-background-color: {t.selection}; }}
QMenu {{ background: {t.surface}; border: 1px solid {t.border}; }}
QMenu::item {{ padding: 6px 20px; }}
QMenu::item:selected {{ background: {t.selection}; }}
QSplitter::handle {{ background: {t.bg}; }}
QProgressBar {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 4px; height: 8px; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 4px; }}
QSlider::groove:horizontal {{ height: 6px; background: {t.border}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {t.accent}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {t.border}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


_current = THEMES[DEFAULT_THEME]


def current() -> Theme:
    return _current


def apply(app, name: str) -> Theme:
    """Restyle the whole application."""
    global _current
    _current = get(name)
    app.setStyleSheet(qss(_current))
    return _current
