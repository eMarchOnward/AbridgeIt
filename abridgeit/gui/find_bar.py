"""Find in the page (Ctrl+F), in the player and the summary window."""
from __future__ import annotations

import time
import unicodedata
from typing import Callable

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QKeySequence, QPainter, QPen, QShortcut,
                           QTextCursor)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QMenu, QTextBrowser, QTextEdit,
                               QToolTip, QWidget)

from .common import button

MANY = 2000              # more matches than this aren't all marked


def fold(text: str) -> str:
    """The text without case or accents, curly quotes made straight. As long as the text in UTF-16 units, which
    is how Qt counts positions."""
    out = []
    for ch in text:
        if ch in "’‘":
            ch = "'"
        elif ch in "“”":
            ch = '"'
        elif ch in "   \n":
            ch = " "
        elif ord(ch) > 0xFFFF:
            ch = "��"
        elif ord(ch) > 127:
            ch = unicodedata.normalize("NFKD", ch)[0].lower()[:1] or ch
        else:
            ch = ch.lower()
        out.append(ch)
    return "".join(out)


def places(text: str, query: str) -> list[int]:
    """Where the query is in a folded text. A phrase may run over a line's end."""
    q = fold(query)
    out, i = [], text.find(q) if q.strip() else -1
    while i >= 0:
        out.append(i)
        i = text.find(q, i + len(q))
    return out


def _cx(line, pos: int) -> float:
    r = line.cursorToX(pos)
    return r[0] if isinstance(r, tuple) else r


class Findable(QTextBrowser):
    """A page whose find marks live beside its own highlighting, and whose words are looked up on a double-click."""
    word_lookup = Signal(str, object)     # double-click: the word, and where (global QPoint) to show it
    note_add = Signal()                   # Add to notes (the selection is what's noted)
    note_open = Signal(str)               # a noted passage's menu: its note's id
    note_delete = Signal(str)

    def __init__(self):
        super().__init__()
        self._own: list = []
        self._found: list = []
        self.finding = False          # the find bar is open: the page doesn't follow the audio
        self._hand: tuple[float, int] | None = None    # Ctrl+drag: (mouse y, scroll value) where it began
        self.lookup_context: tuple[str, int, int] | None = None   # the last looked-up word's paragraph, start, end
        self.noted: list[tuple[int, int, str, str]] = []   # passages with notes: (start, end, note id, tip)
        self.note_color = ""                                # their faint underline; "" = none drawn
        self.can_note = False                               # Add to notes is offered
        self.viewport().setCursor(Qt.ArrowCursor)
        QApplication.instance().installEventFilter(self)     # Ctrl and Alt change the pointer as they're pressed

    # The pointer says what a click would do: an arrow normally; holding Ctrl, an open hand (drag to move
    # the page) that closes while dragging; holding Alt, a pointing hand (click a sentence to play from it).
    def _pointer(self, pos=None) -> Qt.CursorShape:
        if self._hand is not None:
            return Qt.ClosedHandCursor
        mods = QApplication.queryKeyboardModifiers()
        if mods & Qt.ControlModifier:
            return Qt.OpenHandCursor
        if mods & Qt.AltModifier:
            return Qt.PointingHandCursor
        if pos is not None and self.anchorAt(pos):              # a link or a picture: clicking opens it
            return Qt.PointingHandCursor
        return Qt.ArrowCursor

    def _update_pointer(self):
        pos = self.viewport().mapFromGlobal(QCursor.pos())
        if self._hand is not None or self.viewport().rect().contains(pos):
            self.viewport().setCursor(self._pointer(pos))

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.KeyPress, QEvent.KeyRelease) and e.key() in (Qt.Key_Control, Qt.Key_Alt) \
                and self.isVisible():
            QTimer.singleShot(0, self._update_pointer)          # once the key's state has changed
        elif t == QEvent.ApplicationStateChange and self.isVisible():
            QTimer.singleShot(0, self._update_pointer)          # Alt+Tab away and back: no key left held
        return False

    def viewportEvent(self, e):
        if e.type() == QEvent.Enter:
            self.viewport().setCursor(self._pointer(self.viewport().mapFromGlobal(QCursor.pos())))
        elif e.type() == QEvent.ToolTip and self.noted:
            hit = self.note_at(e.pos())
            if hit is not None:
                QToolTip.showText(e.globalPos(), hit[3], self.viewport())
                return True
        return super().viewportEvent(e)

    # ------------------------------------------------------------ selection menu and notes
    def note_at(self, pos) -> tuple[int, int, str, str] | None:
        """The noted passage under a point of the page, if any."""
        at = self.cursorForPosition(pos).position()
        return next((n for n in self.noted if n[0] <= at <= n[1]), None)

    def selection_parts(self, edge: int = 40) -> tuple[int, int, str, str, str, str] | None:
        """The selection as a note needs it: (start, end, its words, a little before, a little after, the
        paragraph(s) round it)."""
        c = self.textCursor()
        if not c.hasSelection():
            return None
        a, b = c.selectionStart(), c.selectionEnd()
        doc = self.document()

        def text(x, y):
            t = QTextCursor(doc)
            t.setPosition(max(0, x))
            t.setPosition(min(y, doc.characterCount() - 1), QTextCursor.KeepAnchor)
            return t.selectedText().replace("\u2029", " ").replace("\u2028", " ").replace("\ufffc", "")
        first, last = doc.findBlock(a), doc.findBlock(b)
        context = text(first.position(), last.position() + last.length() - 1)
        return a, b, text(a, b), text(a - edge, a), text(b, b + edge), context

    def add_note(self):
        if self.can_note and self.textCursor().hasSelection():
            self.note_add.emit()

    def contextMenuEvent(self, e):
        menu = self.createStandardContextMenu(e.pos())
        first = menu.actions()[0] if menu.actions() else None
        mine = []
        words = " ".join(self.textCursor().selectedText().replace("\u2029", " ").split())
        if words:
            short = words if len(words) <= 28 else words[:26].rstrip() + "…"
            g = menu.addAction(f"Search Google for “{short}”")
            g.triggered.connect(lambda: self.search_google(words))
            mine.append(g)
            if self.can_note:
                n = menu.addAction("Add to notes")
                n.setShortcut(QKeySequence("Ctrl+Shift+N"))
                n.triggered.connect(self.note_add.emit)
                mine.append(n)
        hit = self.note_at(e.pos())
        if hit is not None:
            o = menu.addAction("Open note")
            o.triggered.connect(lambda: self.note_open.emit(hit[2]))
            d = menu.addAction("Delete note")
            d.triggered.connect(lambda: self.note_delete.emit(hit[2]))
            mine += [o, d]
        if mine and first is not None:
            for act in mine:
                menu.removeAction(act)
            menu.insertActions(first, mine)
            menu.insertSeparator(first)
        menu.exec(e.globalPos())

    @staticmethod
    def search_google(words: str):
        url = QUrl("https://www.google.com/search")
        q = QUrlQuery()
        q.addQueryItem("q", words)
        url.setQuery(q)
        QDesktopServices.openUrl(url)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.noted and self.note_color:
            self._paint_noted()

    def _paint_noted(self):
        """A hairline under each noted passage, faint: it's there when looked for, and otherwise out of the way."""
        c = QColor(self.note_color)
        c.setAlphaF(0.4)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(c, 1))
        doc, layout_ = self.document(), self.document().documentLayout()
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        h = self.viewport().height()
        for a, b, _id, _tip in self.noted:
            block = doc.findBlock(a)
            while block.isValid() and block.position() < b:
                r = layout_.blockBoundingRect(block)
                if r.top() + dy > h:
                    break
                if r.bottom() + dy >= 0:
                    tl = block.layout()
                    for i in range(tl.lineCount()):
                        line = tl.lineAt(i)
                        x0 = max(a - block.position(), line.textStart())
                        x1 = min(b - block.position(), line.textStart() + line.textLength())
                        t = block.text()[x0:x1]
                        x1 -= len(t) - len(t.rstrip())
                        if x0 >= x1:
                            continue
                        y = r.top() + line.y() + line.ascent() + max(1.5, line.descent() * 0.45) + dy
                        y = round(y) + 0.5                       # on a pixel row: a crisp one-pixel line
                        painter.drawLine(QPointF(r.left() + _cx(line, x0) + dx, y),
                                         QPointF(r.left() + _cx(line, x1) + dx, y))
                block = block.next()
        painter.end()

    # Ctrl+drag moves the page with the mouse, like Acrobat's hand; it stops when the mouse does.
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.modifiers() & Qt.ControlModifier:
            self._hand = (e.position().y(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._hand is not None:
            y, value = self._hand
            self.verticalScrollBar().setValue(round(value - (e.position().y() - y)))
            self.last_manual_scroll = time.time()       # the page waits before following the audio again
            e.accept()
            return
        super().mouseMoveEvent(e)                       # (QTextBrowser sets its own pointer over links)
        self.viewport().setCursor(self._pointer(e.position().toPoint()))

    def mouseReleaseEvent(self, e):
        if self._hand is not None:
            if e.button() == Qt.LeftButton:
                self._hand = None
                self.viewport().setCursor(self._pointer(e.position().toPoint()))
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        """Double-click a word to look it up (the whole word: "don't", "well-known", "cats’")."""
        if e.modifiers() & Qt.ControlModifier:
            self.mousePressEvent(e)       # a quick second Ctrl+press is another grab, not a word to look up
            return
        if e.button() != Qt.LeftButton or e.modifiers() & Qt.AltModifier:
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
        self.lookup_context = (text, a, b)           # the paragraph round it, for a key term of several words
        self.word_lookup.emit(word, self.viewport().mapToGlobal(rect.bottomLeft()))

    def clear_selection(self):
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)


    def setExtraSelections(self, selections):
        self._own = list(selections)
        super().setExtraSelections(self._own + self._found)

    def set_found(self, selections):
        self._found = list(selections)
        super().setExtraSelections(self._own + self._found)


class FindBar(QWidget):
    def __init__(self, page: Findable, window: QWidget, prefer: Callable[[str], int | None] = lambda q: None,
                 elsewhere: Callable[[str], str] = lambda q: ""):
        """prefer(query): a position whose match to start at. elsewhere(query): a note on matches not shown."""
        super().__init__()
        self.page, self.prefer, self.elsewhere = page, prefer, elsewhere
        self.setObjectName("ReaderBar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.matches: list[int] = []
        self.current = -1
        self._length = 0
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Find on this page")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMaximumWidth(320)
        self.edit.textChanged.connect(lambda _: self._search(True))
        self.edit.installEventFilter(self)
        self.count = QLabel()
        self.count.setObjectName("Meta")
        prev = button("‹", tip="Previous (Shift+F3)")
        prev.clicked.connect(lambda: self.step(-1))
        nxt = button("›", tip="Next (F3)")
        nxt.clicked.connect(lambda: self.step(1))
        close = button("✕", flat=True, tip="Close (Esc)")
        close.clicked.connect(self.close_bar)
        for b in (prev, nxt, close):
            b.setFocusPolicy(Qt.NoFocus)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.addWidget(self.edit, 1)
        lay.addWidget(prev)
        lay.addWidget(nxt)
        lay.addWidget(self.count)
        lay.addStretch(1)
        lay.addWidget(close)
        self.hide()
        page.viewport().installEventFilter(self)
        self._again = QTimer(self)                   # the page was drawn anew: find again, without moving it
        self._again.setSingleShot(True)
        self._again.setInterval(0)
        self._again.timeout.connect(lambda: self._search(False))
        page.document().contentsChanged.connect(self._changed)
        QShortcut(QKeySequence.Find, window, self.open)
        QShortcut(QKeySequence(Qt.Key_F3), window, lambda: self.step(1))
        QShortcut(QKeySequence(Qt.SHIFT | Qt.Key_F3), window, lambda: self.step(-1))

    def open(self):
        selected = self.page.textCursor().selectedText().strip()
        self.show()
        self.page.finding = True
        if selected and len(selected) < 80:
            self.edit.setText(selected)
        self.edit.setFocus()
        self.edit.selectAll()
        self._search(False)

    def close_bar(self):
        self.hide()
        self.page.finding = False
        self.page.set_found([])
        self.edit.clearFocus()

    def toggle(self):
        self.close_bar() if self.isVisible() else self.open()

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.KeyPress:
            if e.key() == Qt.Key_Escape:
                self.close_bar()
                return True
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.step(-1 if e.modifiers() & Qt.ShiftModifier else 1)
                return True
        elif e.type() == QEvent.MouseButtonPress and obj is not self.edit:
            self.edit.clearFocus()                   # back to the player's keys
        return False

    def _changed(self):
        if self.isVisible():
            self._again.start()

    def _search(self, move: bool):
        query = self.edit.text()
        at = self.matches[self.current] if 0 <= self.current < len(self.matches) else -1
        self._length = len(fold(query))
        self.matches = places(fold(self.page.toPlainText()), query)
        self.current = -1
        if self.matches and move:
            start = self.prefer(query)
            if start is None:
                start = self.page.cursorForPosition(self.page.viewport().rect().topLeft()).position()
            self.current = next((i for i, m in enumerate(self.matches) if m >= start), 0)
            self._show()
        elif at in self.matches:
            self.current = self.matches.index(at)
        self._mark()

    def step(self, d: int):
        if not self.isVisible():
            self.open()
            if not self.edit.text():
                return
        if not self.matches:
            return
        if self.current < 0:
            top = self.page.cursorForPosition(self.page.viewport().rect().topLeft()).position()
            after = next((i for i, m in enumerate(self.matches) if m >= top), 0)
            self.current = after if d > 0 else (after - 1) % len(self.matches)
        else:
            self.current = (self.current + d) % len(self.matches)
        self._show()
        self._mark()

    def _cursor(self, at: int) -> QTextCursor:
        c = QTextCursor(self.page.document())
        c.setPosition(at)
        c.setPosition(at + self._length, QTextCursor.KeepAnchor)
        return c

    def _show(self):
        c = QTextCursor(self.page.document())
        c.setPosition(self.matches[self.current])
        top, h = self.page.cursorRect(c).top(), self.page.viewport().height()
        if top < h * 0.08 or top > h * 0.85:
            sb = self.page.verticalScrollBar()
            sb.setValue(sb.value() + top - int(h * 0.35))

    def _mark(self):
        marks = []
        for i, at in enumerate(self.matches[:MANY]):
            if i != self.current:
                marks.append(self._selection(at, QColor(255, 196, 0, 80)))
        if self.current >= 0:
            marks.append(self._selection(self.matches[self.current], QColor(255, 140, 0, 190)))
        self.page.set_found(marks)
        query = self.edit.text()
        n = len(self.matches)
        text = "" if not query.strip() else "Not found" if not n else \
            f"{self.current + 1} of {n}" if self.current >= 0 else f"{n} found"
        more = self.elsewhere(query) if query.strip() else ""
        self.count.setText(" · ".join(x for x in (text, more) if x))

    def _selection(self, at: int, color: QColor):
        s = QTextEdit.ExtraSelection()
        s.cursor = self._cursor(at)
        s.format.setBackground(color)
        return s
