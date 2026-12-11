"""Comments on notes, written in Markdown: shown formatted (comment_html), and edited with a preview beside
the text (CommentDialog). What's saved is the Markdown as it was typed or pasted."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QSplitter, QTextBrowser,
                               QVBoxLayout)

from . import theme as th

FENCE = re.compile(r"\s{0,3}(```|~~~)")
BULLET = re.compile(r"^(\s*)[•◦▪‣·]\s+")       # bullets copied from a page rather than written as Markdown

ITEM = re.compile(r"\s*([-*+•◦▪‣·]|\d+[.)])\s")


def _markdown(text: str) -> str:
    """The text with every line break kept (Markdown runs single ones together) and • bullets as list items."""
    out, fence = [], ""
    lines = text.replace("\r\n", "\n").split("\n")
    for line, after in zip(lines, [*lines[1:], ""]):
        m = FENCE.match(line)
        if m and fence in ("", m.group(1)):
            fence = "" if fence else m.group(1)
        elif not fence:
            line = BULLET.sub(r"\1- ", line)
            if line.strip() and after.strip() and not ITEM.match(after):
                line = line.rstrip() + "  "            # a hard line break
        out.append(line)
    return "\n".join(out)


def comment_html(text: str, size: float, line_height: int) -> str:
    """Markdown as HTML to put in a page. HTML written in the text shows as text; images aren't loaded."""
    doc = QTextDocument()
    doc.setMarkdown(_markdown(text), QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML)
    html = re.search(r"<body[^>]*>(.*)</body>", doc.toHtml(), re.S).group(1).strip()
    html = re.sub(r"<img [^>]*>", "", html)
    # Qt's own sizes and colours, made the page's
    html = re.sub(r"font-size:(?:xx-large|x-large|large)", f"font-size:{size * 1.12:.1f}pt", html)
    html = re.sub(r"(<a [^>]*>)<span style=\"[^\"]*\bcolor:[^\"]*\">(.*?)</span>", r"\1\2", html)
    html = re.sub(r"font-family:'[^']*'", "font-family:'Consolas'", html)      # code, the only font it names

    def spaced(m: re.Match) -> str:
        gap = size * (.15 if m.group(2) == "li" else .4)
        return f"{m.group(1)}margin-top:0px; margin-bottom:{gap:.0f}px; line-height:{line_height}%;"

    return re.sub(r"(<(p|li) style=\" )margin-top:\d+px; margin-bottom:\d+px;", spaced, html)


class CommentDialog(QDialog):
    def __init__(self, about: str, text: str, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Comment")
        label = QLabel(about)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        self.edit = QPlainTextEdit(text)
        self.edit.setPlaceholderText("Type or paste. Markdown works: **bold**, *italic*, - bullets, # headings")
        self.preview = QTextBrowser()
        self.preview.setObjectName("Reader")
        self.preview.setOpenLinks(False)
        self.preview.document().setDocumentMargin(12)
        split = QSplitter()
        split.addWidget(self.edit)
        split.addWidget(self.preview)
        split.setSizes([450, 450])
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(label)
        lay.addWidget(split, 1)
        lay.addWidget(box)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.accept)
        self.edit.textChanged.connect(self._show)
        self._show()
        self.resize(900, 480)
        self.edit.setFocus()

    def text(self) -> str:
        return self.edit.toPlainText().strip("\n").rstrip()

    def _show(self):
        s = self.settings
        t = th.get(s.theme)
        bar = self.preview.verticalScrollBar()
        at = bar.value()
        self.preview.setHtml(
            f"<html><body style='font-family:{th.css_family(s.reader_font)}; font-size:{s.reader_font_size}pt; "
            f"color:{t.reader_text};'><style>a {{ color:{t.accent}; text-decoration:none; }}</style>"
            + comment_html(self.text(), s.reader_font_size, s.reader_line_height) + "</body></html>")
        bar.setValue(at)
