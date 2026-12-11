"""The reading page: chapter text in a centred column, the spoken sentence underlined or highlighted.

Content is a list of blocks: ("heading" | "para" | "bridge", [(sentence id | None, text), ...]), and
pictures and section breaks: ("picture", [(None, path in the EPUB)]) and ("divider", [(None, "image:" + an
image's path, or the book's ornament text, or "" for a rule)]). Alt+clicking a sentence asks the player to jump there;
clicking a picture shows it full size.
"""
from __future__ import annotations

import re
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFont, QImage, QPainter, QPen, QPixmap, QTextBlockFormat, QTextCharFormat,
                           QTextCursor, QTextDocument, QTextFormat, QTextImageFormat)
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QScrollArea, QTextBrowser, QTextEdit, QToolButton, QVBoxLayout

from .common import icon
from .find_bar import Findable
from .margin_pill import MarginPill, side_line, span_extent
from .theme import Theme, highlight_color, mark_color

Block = tuple[str, list[tuple[int | None, str]]]
UNDERLINE_GAP = 0.33         # how far into the space between lines the underline sits
MANUAL_SCROLL_HOLD = 6.0      # seconds auto-scroll waits after the reader scrolls by hand
BOLD = re.compile(r"\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*", re.S)
ITALIC = re.compile(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", re.S)


def emphasis(texts: list[str]) -> list[list[tuple[str, bool]]]:
    """A paragraph's sentences as runs of (text, italic), the book's *italics* and **bold** markers
    taken out. Italics show as italics (they may run across sentences); bold shows as plain text.
    A lone asterisk (a footnote mark, say) stays as it is."""
    joined = " ".join(texts)
    drop, italic = set(), [False] * len(joined)
    for m in BOLD.finditer(joined):
        drop.update((m.start(), m.start() + 1, m.end() - 2, m.end() - 1))
    view = "".join("\x01" if i in drop else c for i, c in enumerate(joined))
    for m in ITALIC.finditer(view):
        drop.update((m.start(), m.end() - 1))
        italic[m.start(1):m.end(1)] = [True] * (m.end(1) - m.start(1))
    out, at = [], 0
    for text in texts:
        runs: list[tuple[str, bool]] = []
        for i in range(at, at + len(text)):
            if i in drop:
                continue
            if runs and runs[-1][1] == italic[i]:
                runs[-1] = (runs[-1][0] + joined[i], italic[i])
            else:
                runs.append((joined[i], italic[i]))
        out.append(runs)
        at += len(text) + 1
    return out


class ReaderView(Findable):
    sentence_clicked = Signal(int)        # Alt+click: jump there

    def __init__(self):
        super().__init__()
        self.setObjectName("Reader")
        self.setOpenLinks(False)
        self.setFrameShape(QTextBrowser.NoFrame)
        self.setFocusPolicy(Qt.NoFocus)          # keys belong to the player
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
        self.bridge_style = "italic"  # or "accented": sans-serif, softer ink, an accent line down the left
        self._accented: list[int] = []              # block numbers of accented bridges, for their line
        self._bridge_of: dict[int, int] = {}         # an accented bridge's sentence id: its block number
        self._speaking_bridge: int | None = None     # the accented bridge being spoken: its line is darker
        self.pill = MarginPill(self)                 # the margin bar beside the sentence being spoken
        self.summary_font = ""        # bridges' font: "" = sans-serif when accented, else the main font
        self.image_source = lambda src: None     # a picture's bytes, by its path in the EPUB
        self._images: dict[str, QImage] = {}
        self._tints: dict[tuple[str, str], QImage] = {}
        self.anchorClicked.connect(self._open_picture)
        # Only real user scrolling pauses auto-follow: wheel (below) and scroll-bar actions.
        self.verticalScrollBar().actionTriggered.connect(self._on_scroll)

    # ------------------------------------------------------------ content & style
    def set_style(self, theme: Theme, family: str, size: int, line_height: int, column: int,
                  follow_style: str = "underline", follow_color: str = "", auto_scroll: bool = True,
                  bridge_style: str = "italic", summary_font: str = ""):
        self.theme, self.font_family, self.font_size = theme, family, size
        self.bridge_style, self.summary_font = bridge_style, summary_font
        self.line_height, self.column = line_height, column
        self.follow_style, self.follow_color = follow_style, follow_color
        self.pill.set_color(mark_color(theme, follow_color))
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
        self._accented = []
        self._bridge_of = {}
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
            elif kind == "bridge" and self.bridge_style == "accented":
                # editorial, not the author's: a plain sans-serif in slightly softer ink, an accent line
                # down the left (painted in paintEvent) and no box around it
                fmt.setFontFamilies([self.summary_font or QApplication.font().family()])
                fmt.setForeground(_mix(QColor(t.reader_text), QColor(t.reader_bg), 0.15))
                bf = block_fmt(para_gap * 0.3, para_gap * 1.1)
                bf.setLeftMargin(self.font_size * 1.35)
                bf.setLineHeight(max(100, self.line_height - 15),
                                 QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            elif kind == "bridge":
                if self.summary_font:
                    fmt.setFontFamilies([self.summary_font])
                fmt.setFontItalic(True)
                fmt.setForeground(QColor(t.bridge))
                fmt.setFontPointSize(self.font_size * 0.95)
                bf = block_fmt(para_gap * 0.4, para_gap * 1.2, indent=self.font_size * 2.2)
            elif kind == "notes_heading":
                fmt.setForeground(QColor(t.page_muted))
                fmt.setFontPointSize(self.font_size * 0.8)
                fmt.setFontWeight(QFont.Weight.Bold)
                fmt.setFontCapitalization(QFont.AllUppercase)
                bf = block_fmt(para_gap * 3, para_gap * 0.4)
            elif kind == "note":
                fmt.setForeground(QColor(t.bridge))
                fmt.setFontPointSize(self.font_size * 0.85)
                bf = block_fmt(0, para_gap * 0.6, indent=self.font_size * 1.2)
            elif kind in ("picture", "divider"):
                bf = block_fmt(para_gap * (0.6 if kind == "divider" else 0.8), para_gap * 1.2)
                bf.setAlignment(Qt.AlignHCenter)
                bf.setLineHeight(100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)   # no gap under it
                fmt.setForeground(QColor(t.page_muted))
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
            if kind == "bridge" and self.bridge_style == "accented":
                self._accented.append(cur.block().blockNumber())
            elif kind == "bridge":
                mark = QTextCharFormat(fmt)
                mark.setFontItalic(False)
                cur.insertText("⟡  ", mark)
            if kind in ("picture", "divider"):
                self._insert_figure(cur, kind, sentences[0][1], fmt)
                continue
            texts = [text.strip().replace("\n", " ") for _, text in sentences]
            if kind == "bridge":                           # Claude's *emphasis* round the whole bridge
                runs = [[(re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", t), False)] for t in texts]
            else:
                runs = emphasis(texts)
            slanted = QTextCharFormat(fmt)
            slanted.setFontItalic(not fmt.fontItalic())    # the same font, its italic
            for n, ((sid, _), parts) in enumerate(zip(sentences, runs)):
                if n:
                    cur.insertText(" ", fmt)
                start = cur.position()
                for text, it in parts:
                    cur.insertText(text, slanted if it else fmt)
                if sid is not None:
                    self.spans[sid] = (start, cur.position())
                    if kind == "bridge" and self.bridge_style == "accented":
                        self._bridge_of[sid] = cur.block().blockNumber()
        # Building the text leaves the widget's own cursor at the very end, and Qt keeps that cursor
        # in view, which scrolled every chapter to its last page. Park it at the start.
        start = QTextCursor(doc)
        start.movePosition(QTextCursor.Start)
        self.setTextCursor(start)
        self._update_margins()
        self.verticalScrollBar().setValue(scroll)
        self._apply_highlight(scroll_to=False, glide=False)
        self._auto_scrolling = False

    # ------------------------------------------------------------ pictures
    def _image(self, src: str) -> QImage | None:
        if src not in self._images:
            data = self.image_source(src) if src else None
            img = QImage.fromData(data) if data else QImage()
            self._images[src] = img
        img = self._images[src]
        return None if img.isNull() else img

    def _insert_figure(self, cur: QTextCursor, kind: str, src: str, fmt: QTextCharFormat):
        image = kind == "picture" or src.startswith("image:")
        src = src[len("image:"):] if src.startswith("image:") else src
        img = self._image(src) if image else None
        if img is None:
            if kind == "divider":
                cur.insertText(src if src and not image else "*   *   *", fmt)
            return
        name = f"figure:{kind}:{src}:{self.theme.page_muted if kind == 'divider' else ''}"
        if kind == "divider":                               # an ornament in the page's own colour
            key = (src, self.theme.page_muted)
            if key not in self._tints:
                self._tints[key] = _tinted(img, QColor(self.theme.page_muted))
            img = self._tints[key]
        self.document().addResource(QTextDocument.ImageResource, QUrl(name), img)
        f = QTextImageFormat()
        f.setName(name)
        width = min(img.width(), max(40, self.column - 8))
        f.setWidth(width)
        f.setHeight(img.height() * width / max(1, img.width()))
        if kind == "picture":
            f.setAnchor(True)
            f.setAnchorHref("picture:" + src)
            f.setToolTip("Click to see it full size")
        cur.insertImage(f)

    def _open_picture(self, url: QUrl):
        src = url.toString()
        if src.startswith("picture:"):
            img = self._image(src[len("picture:"):])
            if img is not None:
                PictureDialog(img, self.window()).exec()

    # ------------------------------------------------------------ column width
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_margins()
        QTimer.singleShot(0, lambda: self._place_pill(glide=False))    # re-wrapped: the bar jumps to its place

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

    def _apply_highlight(self, scroll_to: bool, glide: bool = True):
        sel = []
        span = self.spans.get(self.current) if self.current is not None else None
        bridge = self._bridge_of.get(self.current) if span else None
        if bridge != self._speaking_bridge:
            self._speaking_bridge = bridge
            self.viewport().update()
        self._place_pill(glide)
        if span and self.theme and self.follow_style == "highlight":
            s = QTextEdit.ExtraSelection()
            s.cursor = QTextCursor(self.document())
            s.cursor.setPosition(span[0])
            s.cursor.setPosition(span[1], QTextCursor.KeepAnchor)
            s.format.setBackground(QColor(highlight_color(self.theme, self.follow_color)))
            s.format.setProperty(QTextFormat.FullWidthSelection, False)
            sel.append(s)
        self.setExtraSelections(sel)
        self.viewport().update()                  # the underline is painted in paintEvent
        if span and scroll_to and self.auto_scroll and not self.finding and not self.textCursor().hasSelection()                 and time.time() - self.last_manual_scroll > MANUAL_SCROLL_HOLD:
            self._scroll_into_view(span)

    def _place_pill(self, glide: bool = True):
        """The margin bar beside the sentence being spoken; an accented bridge has its own line instead."""
        span = self.spans.get(self.current) if self.current is not None else None
        show = span and self.theme and self.follow_style == "margin" and self._speaking_bridge is None
        self.pill.move_to(span_extent(self, span) if show else None, glide)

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

    # ------------------------------------------------------------ underline
    def paintEvent(self, e):
        super().paintEvent(e)
        if self._accented and self.theme:
            self._paint_accent_lines()
        span = self.spans.get(self.current) if self.current is not None else None
        if not span or not self.theme or self.follow_style != "underline":
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)
        thickness = max(1.5, self.font_size / 9)
        pen = QPen(QColor(mark_color(self.theme, self.follow_color)), thickness)
        pen.setCapStyle(Qt.FlatCap)
        painter.setPen(pen)
        for x1, x2, y in self._underline_runs(span):
            painter.drawLine(QPointF(x1, y), QPointF(x2, y))
        painter.end()

    def _paint_accent_lines(self):
        """The thin line down the left of each accented bridge, in the marking colour, kept faint; a little darker
        while that bridge is spoken."""
        doc, layout_ = self.document(), self.document().documentLayout()
        dx, dy = -self.horizontalScrollBar().value(), -self.verticalScrollBar().value()
        painter = QPainter(self.viewport())
        h = self.viewport().height()
        for n in self._accented:
            block = doc.findBlockByNumber(n)
            if not block.isValid():
                continue
            lay = block.layout()
            if not lay.lineCount():
                continue
            first, last = lay.lineAt(0), lay.lineAt(lay.lineCount() - 1)
            y0 = lay.position().y()                    # from the text's first line to its last
            top = y0 + first.y() + dy
            bottom = y0 + last.y() + last.ascent() + last.descent() + dy
            if bottom < 0 or top > h:
                continue
            x = layout_.blockBoundingRect(block).left() + dx + 1.5
            side_line(painter, x, top + 1, bottom, mark_color(self.theme, self.follow_color),
                      n == self._speaking_bridge)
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


def _tinted(img: QImage, color: QColor) -> QImage:
    """An ornament redrawn in one colour: dark parts solid, light parts (a JPEG's white ground) clear."""
    src = img.convertToFormat(QImage.Format_ARGB32)
    out = QImage(src.size(), QImage.Format_ARGB32)
    r, g, b = color.red(), color.green(), color.blue()
    for y in range(src.height()):
        for x in range(src.width()):
            c = src.pixelColor(x, y)
            ink = (255 - (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000) * c.alpha() // 255
            out.setPixelColor(x, y, QColor(r, g, b, ink))
    return out


class PictureDialog(QDialog):
    """A picture at full size (scaled down to fit the screen). Click or Esc to close.

    The button in the corner makes it fill the window, keeping its shape and following the window's
    size; pressed again, the picture goes back to full size."""

    def __init__(self, img: QImage, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Picture")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self._img = img
        screen = (parent.screen() if parent else self.screen()).availableGeometry()
        pix = QPixmap.fromImage(img)
        if pix.width() > screen.width() * 0.9 or pix.height() > screen.height() * 0.85:
            pix = pix.scaled(int(screen.width() * 0.9), int(screen.height() * 0.85), Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        self._actual = pix
        self.label = label = QLabel()
        label.setPixmap(pix)
        label.setAlignment(Qt.AlignCenter)
        self.area = area = QScrollArea()
        area.setWidget(label)
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(area)
        self.fill_btn = QToolButton(self)
        self.fill_btn.setCheckable(True)
        self.fill_btn.setFocusPolicy(Qt.NoFocus)
        self.fill_btn.setCursor(Qt.PointingHandCursor)
        self.fill_btn.setIconSize(QSize(20, 20))
        self.fill_btn.setFixedSize(34, 34)
        self.fill_btn.setStyleSheet(
            "QToolButton { background: rgba(0, 0, 0, 130); border: none; border-radius: 6px; padding: 0; }"
            "QToolButton:hover { background: rgba(0, 0, 0, 190); }")
        self.fill_btn.toggled.connect(self._set_fill)
        area.viewport().installEventFilter(self)
        self._set_fill(False)
        self.resize(pix.width() + 4, pix.height() + 4)

    def _set_fill(self, on: bool):
        self.fill_btn.setIcon(icon("shrink" if on else "expand", "#ffffff", 20))
        self.fill_btn.setToolTip("Actual size" if on else "Fill the window")
        bars = Qt.ScrollBarAlwaysOff if on else Qt.ScrollBarAsNeeded
        self.area.setHorizontalScrollBarPolicy(bars)
        self.area.setVerticalScrollBarPolicy(bars)
        self._fit()

    def _fit(self):
        view = self.area.viewport().size()
        self.fill_btn.move(max(0, view.width() - self.fill_btn.width() - 8), 8)
        self.fill_btn.raise_()
        if not self.fill_btn.isChecked():
            self.label.setPixmap(self._actual)
        elif not view.isEmpty():
            ratio = self.devicePixelRatioF()
            pix = QPixmap.fromImage(self._img.scaled(view * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            pix.setDevicePixelRatio(ratio)
            self.label.setPixmap(pix)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and obj is self.area.viewport():
            self._fit()
        return super().eventFilter(obj, e)

    def mouseReleaseEvent(self, e):
        self.accept()


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """a moved t of the way towards b (text softened towards the page)."""
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t))
