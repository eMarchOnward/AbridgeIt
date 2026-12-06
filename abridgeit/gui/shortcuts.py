"""Help (F1 anywhere, or ? in the player): the Keyboard & mouse sheet, every key and click by window; and
Narrating & voices, the guide that came from NarrateIt (help.py)."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTabWidget, QTextBrowser, QVBoxLayout

from . import hotkeys
from . import theme as th


def _sections(settings) -> list[tuple[str, list[tuple[str, str]]]]:
    s = settings
    mod = hotkeys.MODIFIERS.get(s.hotkey_modifier, hotkeys.MODIFIERS["ctrl"])[0]
    pinned = []
    if hotkeys.available() and s.global_hotkeys:
        pinned = [(f"{mod}+Space", "Play / pause, from any program"),
                  (f"{mod}+← / {mod}+→", f"Jump back {s.jump_back} s / forward {s.jump_forward} s, from any program"),
                  (f"{mod}+↑ / {mod}+↓", "Faster / slower, from any program")]
        if s.media_keys:
            pinned.append(("Media keys", "Play/Pause; Previous and Next jump back and forward"))
    elif not hotkeys.available():
        pinned = [("—", "Global hotkeys work on Windows only")]
    else:
        pinned = [("—", "Global hotkeys are off (Settings → Playback)")]
    return [
        ("Everywhere", [
            ("F1", "This sheet"),
        ]),
        ("Player: listening", [
            ("Space", "Play / pause"),
            ("← / →", f"Jump back {s.jump_back} s / forward {s.jump_forward} s (Settings → Playback)"),
            ("↑ / ↓", f"Faster / slower, in {s.speed_step:g}× steps"),
            ("F2", "Skip silences on / off for this book (Settings → Skip silences)"),
            ("Drag the progress bar", "Go anywhere in the chapter"),
            ("Scroll the text", f"Look around; following the audio pauses for a few seconds"),
        ]),
        ("Player: the text", [
            ("Alt+click a sentence", "Jump there and play"),
            ("Alt+click a bridge", "Hear the bridge again (when it's spoken)"),
            ("Double-click a word", "Its dictionary entry and pronunciation; playback pauses while it's open"),
            ("Ctrl+drag", "Move the page up or down with the mouse, like a hand"),
            ("Ctrl++ / Ctrl+-", "Larger / smaller text (also in Aa, with the font)"),
            ("Esc or click elsewhere", "Close the word's entry"),
            ("Ctrl+F, F3 / Shift+F3", "Find in the chapter, next / previous match; Esc closes"),
            ("Select words, right-click", "Search Google for them, or Add to notes (also in the summary)"),
            ("Ctrl+Shift+N", "Add the selected words to the book's notes"),
            ("Right-click a noted passage", "Open or delete its note (hover for its comment)"),
        ]),
        (f"Player: pinned on top ({mod} set in Settings → Playback)", pinned),
        ("Summary", [
            ("Space, ← / →, ↑ / ↓", "Play / pause, jump, faster / slower, as in the player"),
            ("F2", "Skip silences on / off in this book's Kokoro narration"),
            ("Alt+click a sentence", "Play from there (when the summary is narrated)"),
            ("Ctrl++ / Ctrl+-", "Larger / smaller text, as in the player"),
            ("Page Up / Page Down, mouse wheel, Ctrl+drag", "Scroll"),
            ("Ctrl+F, F3 / Shift+F3", "Find on the page, next / previous match (a person's entry comes first)"),
        ]),
        ("Library", [
            ("Ctrl+F", "Search titles and authors"),
            ("Esc", "Clear the search"),
            ("Click a book", "Open it"),
            ("▶ on a book", "Read & listen where you left off (text only if it isn't matched yet)"),
            ("Right-click a book", "More: archive, skip silences, export, propose targets, match, delete…"),
            ("Drop files on the window", "Add books (EPUBs, audiobooks, folders)"),
            ("Drop files on a book", "Add them to that book"),
        ]),
        ("Book page", [
            ("Double-click a chapter", "Resume it in the player"),
            ("Double-click its Audio / Abridged", "Play the full / the abridged chapter"),
            ("Ctrl+click, Shift+click, Ctrl+A", "Select several chapters"),
            ("Right-click chapters", "Targets, matching, bridges, start over…"),
            ("Delete", "Remove the selected chapters (to the Recycle Bin)"),
        ]),
        ("Export EPUB, Export audiobook and Make audiobook", [
            ("A / F / L", "Export: selected chapters Abridged / Full / Leave out"),
            ("A / F / S", "Make audiobook: selected chapters Abridged / Full / Skip"),
            ("Double-click a chapter", "Export EPUB or audiobook: cycle its choice"),
            ("Right-click", "Choose for the selected chapters"),
        ]),
    ]


def html(settings) -> str:
    t = th.get(settings.theme)
    out = [f"<style>td {{ padding: 3px 14px 3px 0; vertical-align: top; }} "
           f"h3 {{ margin: 14px 0 4px 0; color: {t.accent}; }} .k {{ font-weight: bold; white-space: nowrap; }}</style>"]
    for title, rows in _sections(settings):
        out.append(f"<h3>{escape(title)}</h3><table>")
        out += [f"<tr><td class='k' width='230'>{escape(k)}</td><td>{escape(v)}</td></tr>" for k, v in rows]
        out.append("</table>")
    return "".join(out)


class ShortcutsDialog(QDialog):
    _open: "ShortcutsDialog | None" = None

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        from . import help as guide
        self.setWindowTitle("Help")
        keys = QTextBrowser()
        keys.setHtml(html(settings))
        self.guide = QTextBrowser()
        self.guide.setOpenExternalLinks(True)
        self.guide.setHtml(guide.html(settings.theme))
        self.tabs = QTabWidget()
        self.tabs.addTab(keys, "Keyboard && mouse")
        self.tabs.addTab(self.guide, "Narrating && voices")
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(buttons)
        self.resize(760, 760)

    @classmethod
    def show_for(cls, settings, parent=None):
        """One sheet at a time, brought to the front if it's already open."""
        if cls._open is None or not cls._open.isVisible():
            cls._open = cls(settings, parent)
            cls._open.setAttribute(Qt.WA_DeleteOnClose)
            cls._open.destroyed.connect(lambda *_: setattr(cls, "_open", None))
        cls._open.show()
        cls._open.raise_()
        cls._open.activateWindow()
