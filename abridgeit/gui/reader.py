"""The reading page: chapter text in a centred column, the spoken sentence underlined or highlighted.

Content is a list of blocks: ("heading" | "para" | "bridge", [(sentence id | None, text), ...]).
Clicking a sentence asks the player to jump there.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QPointF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QPainter, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import QTextBrowser, QTextEdit

from .find_bar import Findable
from .theme import Theme

Block = tuple[str, list[tuple[int | None, str]]]
UNDERLINE_GAP = 0.33         # how far into the space between lines the underline sits
MANUAL_SCROLL_HOLD = 6.0      # seconds auto-scroll waits after the reader scrolls by hand


class ReaderView(Findable):
    sentence_clicked = Signal(int)        # Alt+click: jump there
    word_lookup = Signal(str, object)     # double-click: the word, and where (global QPoint) to show it

    def __init__(self):
        super().__init__()
        self.setObjectName("Reader")
        self.setOpenLinks(False)
        self.setFrameShape(QTextBrowser.NoFrame)
        self.setFocusPolicy(Qt.NoFocus)          # keys belong to the player
        self.viewport().setCursor(Qt.PointingHandCursor)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.blocks: list[Block] = []
        self.message = ""
        self.spans: dict[int, tuple[int, int]] = {}
        self.current: int | None = None
        self.last_manual_scroll = 0.0
        self._auto_scrolling = False
        self._top: tuple[int, int] | None = None    # (scroll value, text position at the top) after a restyle
        self.theme: Theme | None = None
        self.font_family, self.font_size, self.line_height, self.column = "Georgia", 15, 160, 760
        self.follow_style, self.follow_color = "underline", ""   # "" = the theme's colour
        self.auto_scroll = True       # off: the page only moves when the reader scrolls or jumps
        # Only real user scrolling pauses auto-follow: wheel (below) and scroll-bar actions.
        self.verticalScrollBar().actionTriggered.connect(self._on_scroll)

    # ------------------------------------------------------------ content & style
    def set_style(self, theme: Theme, family: str, size: int, line_height: int, column: int,
                  follow_style: str = "underline", follow_color: str = "", auto_scroll: bool = True):
        self.theme, self.font_family, self.font_size = theme, family, size
        self.line_height, self.column = line_height, column
        self.follow_style, self.follow_color = follow_style, follow_color
        self.auto_scroll = auto_scroll
        sb = self.verticalScrollBar()
        if not self.blocks or not sb.value():
            self._render()
            return
        if self._top is None or self._top[0] != sb.value():       # not where the last change of style left it
            self._top = (sb.value(), self._at_top())
        at = self._top[1]                                          # the line at the top stays there
        self._render()
        cur = QTextCursor(self.document())
        cur.setPosition(min(at, max(0, self.document().characterCount() - 1)))
        self._auto_scrolling = True
        sb.setValue(sb.value() + self.cursorRect(cur).top())
        self._auto_scrolling = False
        self._top = (sb.value(), at)

    def _at_top(self) -> int:
        """The text position of the first line that's (mostly) in view."""
        return self.cursorForPosition(QPoint(0, self.font_size)).position()

    def top_sentence(self) -> tuple[int | None, float]:
        """The sentence at the top of the page, and how far through the text that is (1: its end is in view)."""
        at = self._at_top()
        sid = max(((a, s) for s, (a, _) in self.spans.items() if s >= 0 and a <= at), default=(0, None))[1]
        end = QTextCursor(self.document())
        end.movePosition(QTextCursor.End)
        if self.cursorRect(end).bottom() <= self.viewport().height():
            return sid, 1.0
        return sid, at / max(1, self.document().characterCount())

    def show_sentence(self, sid: int):
        """Bring a sentence to the top of the page (or, if this version lacks it, the one before it)."""
        sid = max((s for s in self.spans if 0 <= s <= sid), default=None)
        if sid is None or self.spans[sid][0] == 0:
            return
        cur = QTextCursor(self.document())
        cur.setPosition(self.spans[sid][0])
        sb = self.verticalScrollBar()
        sb.setValue(sb.value() + self.cursorRect(cur).top())

    def set_blocks(self, blocks: list[Block]):
        self.blocks, self.message, self.current, self._top = blocks, "", None, None
        self._render()
        self._auto_scrolling = True
        self.verticalScrollBar().setValue(0)
        self._auto_scrolling = False
        self.last_manual_scroll = 0.0

    def set_message(self, text: str):
        self.blocks, self.message, self.current = [], text, None
        self._render()

    def _render(self):
        t = self.theme
        if t is None:
            return
        self._auto_scrolling = True       # rebuilding moves the scroll bar; that isn't the reader
        scroll = self.verticalScrollBar().value()
        doc = self.document()
        doc.clear()
        doc.setDocumentMargin(0)
        root = doc.rootFrame().frameFormat()
        root.setTopMargin(28)
        root.setBottomMargin(self.viewport().height() // 2)   # room to scroll the last lines up
        doc.rootFrame().setFrameFormat(root)
        self.spans = {}
        cur = QTextCursor(doc)

        base = QTextCharFormat()
        base.setFont(QFont(self.font_family, self.font_size))
        base.setForeground(QColor(t.reader_text))

        def block_fmt(top: float, bottom: float, indent: float = 0) -> QTextBlockFormat:
            f = QTextBlockFormat()
            f.setLineHeight(self.line_height, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            f.setTopMargin(top)
            f.setBottomMargin(bottom)
            f.setLeftMargin(indent)
            f.setRightMargin(indent)
            return f

        para_gap = self.font_size * 0.9
        first = True
        items = self.blocks or [("message", [(None, self.message)])]
        for kind, sentences in items:
            fmt = QTextCharFormat(base)
            if kind == "heading":
                fmt.setFontPointSize(self.font_size * 1.45)
                fmt.setFontWeight(QFont.Weight.Bold)
                bf = block_fmt(para_gap * (0.4 if first else 1.6), para_gap * 0.8)
            elif kind == "bridge":
                fmt.setFontItalic(True)
                fmt.setForeground(QColor(t.bridge))
                fmt.setFontPointSize(self.font_size * 0.95)
                bf = block_fmt(para_gap * 0.4, para_gap * 1.2, indent=self.font_size * 2.2)
            elif kind == "notes_heading":
                fmt.setForeground(QColor(t.muted))
                fmt.setFontPointSize(self.font_size * 0.8)
                fmt.setFontWeight(QFont.Weight.Bold)
                fmt.setFontCapitalization(QFont.AllUppercase)
                bf = block_fmt(para_gap * 3, para_gap * 0.4)
            elif kind == "note":
                fmt.setForeground(QColor(t.bridge))
                fmt.setFontPointSize(self.font_size * 0.85)
                bf = block_fmt(0, para_gap * 0.6, indent=self.font_size * 1.2)
            elif kind == "message":
                fmt.setForeground(QColor(t.bridge))
                fmt.setFontItalic(True)
                bf = block_fmt(para_gap * 3, 0)
                bf.setAlignment(Qt.AlignHCenter)
            else:
                bf = block_fmt(0, para_gap)
            if first:
                cur.setBlockFormat(bf)
                first = False
            else:
                cur.insertBlock(bf)
            if kind == "bridge":
                mark = QTextCharFormat(fmt)
                mark.setFontItalic(False)
                cur.insertText("⟡  ", mark)
            for n, (sid, text) in enumerate(sentences):
                text = text.strip().replace("\n", " ")
                if n:
                    cur.insertText(" ", fmt)
                start = cur.position()
                cur.insertText(text, fmt)
                if sid is not None:
                    self.spans[sid] = (start, cur.position())
        # Building the text leaves the widget's own cursor at the very end, and Qt keeps that cursor
        # in view, which scrolled every chapter to its last page. Park it at the start.
        start = QTextCursor(doc)
        start.movePosition(QTextCursor.Start)
        self.setTextCursor(start)
        self._apply_highlight(scroll_to=False)
        self._update_margins()
        self.verticalScrollBar().setValue(scroll)
        self._auto_scrolling = False

    # ------------------------------------------------------------ column width
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_margins()

    def _update_margins(self):
        """Centre a column of at most `column` pixels by giving the document wide side margins."""
        side = max(28, (self.viewport().width() - self.column) // 2)
        root = self.document().rootFrame()
        fmt = root.frameFormat()
        if int(fmt.leftMargin()) != side:
            fmt.setLeftMargin(side)
            fmt.setRightMargin(side)
            root.setFrameFormat(fmt)

    # ------------------------------------------------------------ highlight
    def highlight(self, sid: int | None):
        if sid == self.current:
            return
        self.current = sid
        self._apply_highlight(scroll_to=True)

    def _apply_highlight(self, scroll_to: bool):
        sel = []
        span = self.spans.get(self.current) if self.current is not None else None
        if span and self.theme and self.follow_style == "highlight":
            s = QTextEdit.ExtraSelection()
            s.cursor = QTextCursor(self.document())
            s.cursor.setPosition(span[0])
            s.cursor.setPosition(span[1], QTextCursor.KeepAnchor)
            s.format.setBackground(QColor(self.follow_color or self.theme.highlight))
            s.format.setProperty(QTextFormat.FullWidthSelection, False)
            sel.append(s)
        self.setExtraSelections(sel)
        self.viewport().update()                  # the underline is painted in paintEvent
        if span and scroll_to and self.auto_scroll and not self.finding and time.time() - self.last_manual_scroll > MANUAL_SCROLL_HOLD:
            self._scroll_into_view(span)

    def _scroll_into_view(self, span: tuple[int, int]):
        c = QTextCursor(self.document())
        c.setPosition(span[0])
        top = self.cursorRect(c).top()
        c.setPosition(span[1])
        bottom = self.cursorRect(c).bottom()
        h = self.viewport().height()
        if top < h * 0.15 or bottom > h * 0.75:
            bar = self.verticalScrollBar()
            self._auto_scrolling = True
            bar.setValue(bar.value() + top - int(h * 0.3))
            self._auto_scrolling = False

    def _on_scroll(self, _action):
        self.last_manual_scroll = time.time()

    def follow(self):
        """Resume auto-scroll now (e.g. after a jump)."""
        self.last_manual_scroll = 0.0
        if self.current is not None and self.current in self.spans:
            self._scroll_into_view(self.spans[self.current])
        else:
            self._auto_scrolling = True
            self.verticalScrollBar().setValue(0)
            self._auto_scrolling = False

    # ------------------------------------------------------------ clicks
    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() != Qt.LeftButton or not (e.modifiers() & Qt.AltModifier):
            return                                   # a plain click does nothing: Alt+click jumps
        pos = self.cursorForPosition(e.position().toPoint()).position()
        for sid, (a, b) in self.spans.items():
            if a <= pos <= b:
                self.sentence_clicked.emit(sid)
                return

    def mouseDoubleClickEvent(self, e):
        """Double-click a word to look it up (the whole word: "don't", "well-known", "cats’")."""
        if e.button() != Qt.LeftButton or e.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return super().mouseDoubleClickEvent(e)
        c = self.cursorForPosition(e.position().toPoint())
        text, at = c.block().text(), c.positionInBlock()
        is_word = lambda ch: ch.isalnum() or ch in "'’-"
        a = at
        while a > 0 and is_word(text[a - 1]):
            a -= 1
        b = at
        while b < len(text) and is_word(text[b]):
            b += 1
        word = text[a:b].strip("'’-")
        if not any(ch.isalpha() for ch in word):
            return
        sel = QTextCursor(c.block())
        sel.setPosition(c.block().position() + a)
        sel.setPosition(c.block().position() + b, QTextCursor.KeepAnchor)
        self.setTextCursor(sel)                      # show which word was looked up
        rect = self.cursorRect(sel)
        self.word_lookup.emit(word, self.viewport().mapToGlobal(rect.bottomLeft()))

    def clear_selection(self):
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)

    # ------------------------------------------------------------ underline
    def paintEvent(self, e):
        super().paintEvent(e)
        span = self.spans.get(self.current) if self.current is not None else None
        if not span or not self.theme or self.follow_style != "underline":
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)
        thickness = max(1.5, self.font_size / 9)
        pen = QPen(QColor(self.follow_color or self.theme.accent), thickness)
        pen.setCapStyle(Qt.FlatCap)
        painter.setPen(pen)
        for x1, x2, y in self._underline_runs(span):
            painter.drawLine(QPointF(x1, y), QPointF(x2, y))
        painter.end()

    def _underline_runs(self, span: tuple[int, int]) -> list[tuple[float, float, float]]:
        """(x1, x2, y) in viewport pixels for each visual line of the span. The line sits below the
        descenders, UNDERLINE_GAP of the way into the space before the next line, so it moves down
        as the line height grows."""
        doc, layout_ = self.document(), self.document().documentLayout()
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        runs = []
        block = doc.findBlock(span[0])
        while block.isValid() and block.position() < span[1]:
            origin = layout_.blockBoundingRect(block).topLeft()
            tl = block.layout()
            for i in range(tl.lineCount()):
                line = tl.lineAt(i)
                a = max(span[0] - block.position(), line.textStart())
                b = min(span[1] - block.position(), line.textStart() + line.textLength())
                if a >= b:
                    continue
                text = block.text()[a:b]
                b -= len(text) - len(text.rstrip())       # no underline under a trailing space
                if a >= b:
                    continue
                natural = line.ascent() + line.descent()
                extra = max(0.0, natural * (self.line_height / 100 - 1))
                y = line.y() + line.ascent() + line.descent() + extra * UNDERLINE_GAP
                x1, x2 = _x(line, a), _x(line, b)
                runs.append((origin.x() + x1 + dx, origin.x() + x2 + dx, origin.y() + y + dy))
            block = block.next()
        return runs

    def wheelEvent(self, e):
        self.last_manual_scroll = time.time()
        super().wheelEvent(e)


def _x(line, pos: int) -> float:
    r = line.cursorToX(pos)
    return r[0] if isinstance(r, tuple) else r
