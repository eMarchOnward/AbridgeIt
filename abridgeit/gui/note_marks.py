"""Notes on the page: finding a note's words in a page that shows them, and telling every window when a book's
notes change (the player and the summary mark them; the Notes window lists them)."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRegularExpression, Signal
from PySide6.QtGui import QTextCursor, QTextDocument

from .. import booknotes as bn


class _Hub(QObject):
    changed = Signal(object)          # Book: its notes were added to, edited or deleted


_hub: _Hub | None = None


def hub() -> _Hub:
    global _hub
    if _hub is None:
        _hub = _Hub()
    return _hub


def changed(book):
    hub().changed.emit(book)


def same(a, b) -> bool:
    return a is not None and b is not None and a.folder == b.folder


def warn(parent, n: int, what: str) -> bool:
    """Before making again something that n notes are on: go ahead?"""
    if not n:
        return True
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(QMessageBox.Warning, "Notes", f"{n} of your notes {'is' if n == 1 else 'are'} on {what}. "
                      "Making it again rewrites it: a note is kept either way, linked again if its words are in "
                      "the new version, otherwise listed as unlinked in Notes.", parent=parent)
    go = box.addButton("Continue", QMessageBox.AcceptRole)
    box.addButton(QMessageBox.Cancel)
    box.exec()
    return box.clickedButton() is go


def tip(note: dict) -> str:
    """What hovering over a noted passage shows."""
    words = note.get("comment") or ""
    if not words and note.get("ai"):
        words = note["ai"] if len(note["ai"]) < 160 else note["ai"][:157].rstrip() + "…"
    return (words + "\n\n" if words else "") + "Note · right-click to open it"


def _text(doc: QTextDocument, a: int, b: int) -> str:
    c = QTextCursor(doc)
    c.setPosition(max(0, a))
    c.setPosition(max(0, min(b, doc.characterCount() - 1)), QTextCursor.KeepAnchor)
    return c.selectedText().replace(" ", " ")


def locate(doc: QTextDocument, note: dict, lo: int = 0, hi: int | None = None) -> tuple[int, int] | None:
    """Where the note's words are on the page, starting between lo and hi; of several places, the one whose
    surroundings agree best with the note's."""
    rx = QRegularExpression(bn.pattern(note["text"]), QRegularExpression.CaseInsensitiveOption
                            | QRegularExpression.UseUnicodePropertiesOption)
    if not rx.isValid():
        return None
    best, at = None, max(0, lo)
    while True:
        c = doc.find(rx, at)
        if c.isNull() or (hi is not None and c.selectionStart() > hi):
            break
        a, b = c.selectionStart(), c.selectionEnd()
        score = bn._agree(_text(doc, a - bn.EDGE, a), note.get("before", ""), reverse=True) \
            + bn._agree(_text(doc, b, b + bn.EDGE), note.get("after", ""))
        if best is None or score > best[0]:
            best = (score, (a, b))
        at = b if b > a else a + 1
    return best[1] if best else None
