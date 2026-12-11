"""Colour themes. "Sand" (the default) is the Osaka Jade palette from video_metadata_tools."""
from __future__ import annotations

from dataclasses import dataclass, replace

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
    reader_muted: str = ""       # secondary text on the reading page, if not muted
    reader_accent: str = ""      # links and marks there, if not accent
    title: str = ""              # the library's big titles, if not text

    @property
    def page_muted(self) -> str:
        return self.reader_muted or self.muted

    @property
    def page_accent(self) -> str:
        return self.reader_accent or self.accent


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
    # aged paper: the page keeps its own colour (page: as bg), and brown text cuts the blue light
    "Warm Sepia": {"bg": "#F4ECD8", "surface": "#EADFC6", "border": "#D3C4A3", "text": "#3B3228",
                   "muted": "#74675A", "accent": "#8B5A2B", "warn": "#9C3B2A", "page": "bg"},
}


def _reading_theme(name: str, p: dict) -> Theme:
    bg, surface, border, text, muted, accent = (p[k].lower() for k in
                                                ("bg", "surface", "border", "text", "muted", "accent"))
    reader_bg = bg if p.get("page") == "bg" else _mix(bg, "#ffffff", 0.25)
    return Theme(name, False, bg=bg, header=_mix(bg, surface, 0.6), surface=surface,
                 hover=_mix(surface, border, 0.4), border=border, text=text, muted=muted, accent=accent,
                 accent_hover=_mix(accent, "#ffffff", 0.15), accent_text=_mix(bg, "#ffffff", 0.5),
                 selection=_mix(surface, border, 0.7), warn=p.get("warn", "#9a4f1f").lower(), ok="#2e6b3f",
                 reader_bg=reader_bg, reader_text=text if p.get("page") == "bg" else _mix(text, "#000000", 0.1),
                 highlight=_mix(reader_bg, accent, 0.18), bridge=_mix(muted, text, 0.15))


THEMES.update({name: _reading_theme(name, p) for name, p in READING_THEMES.items()})


def _contrast(a: str, b: str) -> float:
    def lum(h: str) -> float:
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _solar_theme(name: str, bg: str, bg1: str, bg2: str, dim: str, fg: str, strong: str,
                 blue: str, yellow: str, orange: str, green: str) -> Theme:
    """A Solarized-style light scheme: bg (the page), bg1 (raised), bg2 (borders), dim (comments), fg (text),
    strong (emphasised text) and four of its accents."""
    border = _mix(bg1, bg2, 0.8)
    step = 0.0
    while _contrast(_mix(blue, strong, step), bg) < 4.5 and step < 0.6:     # readable text on the buttons
        step += 0.05
    blue = _mix(blue, strong, step)
    return Theme(name, False, bg=bg, header=_mix(bg, bg1, 0.7), surface=_mix(bg, bg1, 0.45),
                 hover=_mix(bg1, bg2, 0.35), border=border, text=fg, muted=_mix(fg, dim, 0.55),
                 accent=blue, accent_hover=_mix(blue, "#ffffff", 0.15), accent_text=bg, selection=_mix(bg1, bg2, 0.6),
                 warn=orange, ok=green, reader_bg=bg, reader_text=_mix(fg, strong, 0.5),
                 highlight=_mix(bg, yellow, 0.22), bridge=_mix(fg, dim, 0.45))


# OKSolar (meat.io/oksolar) and Selenized (github.com/jan-warchol/selenized), light variants
THEMES["OKSolar Light"] = _solar_theme(
    "OKSolar Light", bg="#fbf7ef", bg1="#f1e9d2", bg2="#dcd3bb", dim="#98a8a8", fg="#657377", strong="#093946",
    blue="#2b90d8", yellow="#ac8300", orange="#d56500", green="#819500")
# Its own text is faint at the size of menus and lists: darker there, the same on the reading page
_ok = THEMES["OKSolar Light"]
THEMES["OKSolar Light"] = replace(
    _ok, text="#2a4850", muted="#516267", accent="#1a628f", accent_hover="#2176ac", warn="#9e4b00", ok="#586600",
    title="#43606a", reader_muted=_ok.muted, reader_accent=_ok.accent)
THEMES["Selenized Light"] = _solar_theme(
    "Selenized Light", bg="#fbf3db", bg1="#ece3cc", bg2="#d5cdb6", dim="#909995", fg="#53676d", strong="#3a4d53",
    blue="#0072d4", yellow="#ad8900", orange="#c25d1e", green="#489100")

# Flexoki (stephango.com/flexoki), light: paper, its base greys and the 600 accents; text in base-850, softer
# than its ink black (#100f0f), which read too stark
THEMES["Flexoki Light"] = Theme(
    "Flexoki Light", False, bg="#fffcf0", header="#f2f0e5", surface="#f7f5ea", hover="#e6e4d9",
    border="#dad8ce", text="#343331", muted="#6f6e69", accent="#24837b", accent_hover="#1c6c66",
    accent_text="#fffcf0", selection="#e6e4d9", warn="#bc5215", ok="#66800b",
    reader_bg="#fffcf0", reader_text="#343331", highlight="#faeec6", bridge="#6f6e69")


def mark_color(t: Theme, chosen: str = "") -> str:
    """The colour that marks what's being spoken (margin bar, underline, the lines beside bridges and quotes):
    the one chosen in Aa → Accent colour, else the theme's accent toned down towards the page."""
    return chosen or _mix(t.page_accent, t.reader_bg, 0.35)


def highlight_color(t: Theme, chosen: str = "") -> str:
    """A highlighter's pale wash of that colour."""
    return _mix(chosen, t.reader_bg, 0.78) if chosen else t.highlight


def css_family(name: str) -> str:
    """A font family for a page's style, quoted: unquoted, Qt reads some names wrongly ("Sitka Text" became
    "Sitka 65", and the page fell back to Tahoma)."""
    return '"' + name.replace('"', "").replace("'", "&#39;").replace("<", "").replace(">", "") + '"'


def get(name: str) -> Theme:
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def qss(t: Theme) -> str:
    return f"""
QWidget {{ background: {t.bg}; color: {t.text}; font-family: "Segoe UI"; font-size: 10pt; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; }}
#Header {{ background: {t.header}; border-bottom: 1px solid {t.border}; }}
#Header QLabel {{ background: transparent; }}
#AppTitle {{ color: {t.title or t.text}; font-family: {SERIF}; font-size: 20pt; font-style: italic; font-weight: bold; }}
#AppSubtitle {{ color: {t.accent}; font-size: 9pt; letter-spacing: 1px; }}
#RootLabel {{ color: {t.muted}; font-size: 9pt; }}
#BookTitle {{ color: {t.title or t.text}; font-family: {SERIF}; font-size: 15pt; font-weight: bold; background: transparent; }}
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
