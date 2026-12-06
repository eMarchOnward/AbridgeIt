"""The margin bar: a thin rounded pill in the left margin, as tall as the sentence being spoken, that glides to the
next one. One widget per page, laid over the text view; it follows the page as it scrolls and never takes a click.

The pill spans from the top of the capitals on the sentence's first line to the baseline of its last, so a
one-line sentence stays compact and a long one is bracketed whole."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QRect, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import QTextEdit, QWidget

GLIDE_MS = 220
WIDTH = 3.0          # the pill's width, px
GUTTER = 14          # from the text's left edge to the pill's centre, px


def _glide() -> QEasingCurve:
    """cubic-bezier(0.22, 1, 0.36, 1): quick to leave, landing softly."""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.22, 1.0), QPointF(0.36, 1.0), QPointF(1.0, 1.0))
    return c


def span_extent(view: QTextEdit, span: tuple[int, int]) -> tuple[float, float] | None:
    """(top, bottom) of a stretch of text in document pixels: the cap height of its first line to the baseline of
    its last."""
    doc, layout = view.document(), view.document().documentLayout()
    top = bottom = None
    block = doc.findBlock(span[0])
    while block.isValid() and block.position() < span[1]:
        origin = layout.blockBoundingRect(block).topLeft()
        tl = block.layout()
        for i in range(tl.lineCount()):
            line = tl.lineAt(i)
            a = max(span[0] - block.position(), line.textStart())
            b = min(span[1] - block.position(), line.textStart() + line.textLength())
            if a >= b:
                continue
            if top is None:
                cur = QTextCursor(doc)
                cur.setPosition(block.position() + a + 1)
                cap = QFontMetricsF(cur.charFormat().font()).capHeight()
                top = origin.y() + line.y() + max(0.0, line.ascent() - cap)
            bottom = origin.y() + line.y() + line.ascent()
        block = block.next()
    return (top, bottom) if top is not None and bottom > top else None


def text_left(view: QTextEdit) -> float:
    """The left edge of the text column, in document pixels."""
    doc = view.document()
    return doc.documentMargin() + doc.rootFrame().frameFormat().leftMargin()


LINE_QUIET, LINE_SPOKEN = 0.55, 0.9   # the opacity of the line beside a bridge or quote; darker while it's spoken


def side_line(painter: QPainter, x: float, top: float, bottom: float, color: str, spoken: bool):
    """The thin line beside a bridge (player) or a quote (summary)."""
    c = QColor(color)
    c.setAlphaF(LINE_SPOKEN if spoken else LINE_QUIET)
    pen = QPen(c, 3)
    pen.setCapStyle(Qt.FlatCap)
    painter.setPen(pen)
    painter.drawLine(QPointF(x, top), QPointF(x, bottom))


class MarginPill(QWidget):
    def __init__(self, view: QTextEdit):
        super().__init__(view)
        self.view = view
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.color = QColor("#888888")
        self.target: tuple[float, float] | None = None    # (top, bottom) in document pixels
        self.at: QPointF | None = None                   # where it is now (top, bottom), mid-glide too
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(GLIDE_MS)
        self.anim.setEasingCurve(_glide())
        self.anim.valueChanged.connect(self._moved)
        view.verticalScrollBar().valueChanged.connect(self.place)
        self.hide()

    def set_color(self, color: str):
        self.color = QColor(color)
        self.update()

    def move_to(self, extent: tuple[float, float] | None, glide: bool = True):
        """To a sentence's (top, bottom), gliding there from where it is; None hides it."""
        self.target = extent
        self.anim.stop()
        if extent is None:
            self.at = None
            self.hide()
            return
        end = QPointF(*extent)
        if glide and self.at is not None and self.isVisible():
            self.anim.setStartValue(self.at)
            self.anim.setEndValue(end)
            self.anim.start()
        else:
            self._moved(end)

    def _moved(self, value: QPointF):
        self.at = value
        self.place()

    def place(self, *_):
        """Where the pill is on screen, as the page scrolls; clipped to the page."""
        if self.at is None:
            return
        vp = self.view.viewport().geometry()
        dy = vp.y() - self.view.verticalScrollBar().value()
        y0 = max(vp.top(), round(self.at.x() + dy))
        y1 = min(vp.bottom(), round(self.at.y() + dy))
        if y1 - y0 < 2:
            self.hide()
            return
        x = round(vp.x() + text_left(self.view) - self.view.horizontalScrollBar().value() - GUTTER - WIDTH / 2)
        self.setGeometry(QRect(max(1, x), y0, int(WIDTH + 1), y1 - y0))
        if not self.isVisible():
            self.show()
            self.raise_()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, 0), WIDTH / 2, WIDTH / 2)
        p.end()
