"""Small helpers shared by the views."""
from __future__ import annotations

import subprocess
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QPushButton

from ..audio import AUDIO_EXTS

DROPPABLE = AUDIO_EXTS | {".epub", ".txt", ".md", ".markdown"}


class WindowMemory(QObject):
    """Restores a window's size and place from a settings field, and saves them half a second after
    each move or resize (and on close), so they survive even if the app is killed."""

    def __init__(self, window, settings, field: str, default_size: tuple[int, int]):
        super().__init__(window)
        self.window, self.settings, self.field = window, settings, field
        geo = getattr(settings, field, "")
        if not (geo and window.restoreGeometry(QByteArray.fromBase64(geo.encode()))):
            window.resize(*default_size)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.save)
        window.installEventFilter(self)

    def eventFilter(self, obj, e):
        if obj is self.window:
            if e.type() in (QEvent.Move, QEvent.Resize, QEvent.WindowStateChange) and obj.isVisible():
                self.timer.start()
            elif e.type() == QEvent.Close:
                self.save()
        return False

    def save(self):
        self.timer.stop()
        geo = bytes(self.window.saveGeometry().toBase64()).decode()
        if geo != getattr(self.settings, self.field, ""):
            setattr(self.settings, self.field, geo)
            self.settings.save()


def dropped_paths(mime) -> list[Path]:
    """Local files/folders in a drag that AbridgeIt can import."""
    if not mime.hasUrls():
        return []
    paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
    return [p for p in paths if p.is_dir() or p.suffix.lower() in DROPPABLE]


def button(text: str, accent: bool = False, flat: bool = False, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if accent:
        b.setProperty("accent", True)
    if flat:
        b.setProperty("flat", True)
    if tip:
        b.setToolTip(tip)
    return b


def open_path(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def show_in_explorer(path: Path) -> None:
    if path.is_file():
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        open_path(path)


def main_window():
    """The library window (None before it's made, or in tests)."""
    from PySide6.QtWidgets import QApplication
    return next((w for w in QApplication.topLevelWidgets() if type(w).__name__ == "MainWindow"), None)


def app_settings(fallback):
    """The Settings the library window holds and saves: a tool window that changes settings changes these, so
    a later save from the library window doesn't put the old values back."""
    return getattr(main_window(), "settings", None) or fallback


def open_books() -> list:
    """The Book objects open in the library window and the player (they save themselves now and then)."""
    w = main_window()
    found = [getattr(getattr(w, "book_view", None), "book", None),
             getattr(getattr(getattr(w, "player", None), "view", None), "book", None)]
    return [b for b in found if b is not None]


def edit_books(books, change) -> list:
    """change(book) changes a book and says whether it did. The changed books are saved, and the same change is
    made to their copies open in the library window and the player, which would otherwise save the old values."""
    changed = []
    live = open_books()
    for b in books:
        if change(b):
            b.save_meta()
            changed.append(b)
            for o in live:
                if o is not b and o.folder == b.folder:
                    change(o)
    return changed


def show_tool_window(window) -> None:
    """Show (or bring up) a tool window. Opened from a settings dialog, it's modal too: a dialog that's
    waiting for an answer takes the keyboard and mouse from every window that isn't."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    modal = QApplication.activeModalWidget()
    want = Qt.ApplicationModal if modal is not None and modal is not window else Qt.NonModal
    if window.windowModality() != want:
        window.hide()
        window.setWindowModality(want)
    if window.isMinimized():
        window.showNormal()
    window.show()
    window.raise_()
    window.activateWindow()


def restyle(widget) -> None:
    """Re-apply the stylesheet after a dynamic property change."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def icon(kind: str, color: str, size: int = 22):
    """Transport icons drawn with QPainter (the Unicode symbols render as colour emoji on Windows)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(scale, scale)
    c = QColor(color)
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    s = size

    def tri(x0, x1, y0, y1, left=False):
        path = QPainterPath()
        if left:
            path.moveTo(x1, y0); path.lineTo(x0, (y0 + y1) / 2); path.lineTo(x1, y1)
        else:
            path.moveTo(x0, y0); path.lineTo(x1, (y0 + y1) / 2); path.lineTo(x0, y1)
        path.closeSubpath()
        p.drawPath(path)

    if kind == "play":
        tri(s * .30, s * .80, s * .18, s * .82)
    elif kind in ("pin", "pinned"):
        # a push pin: round head, collar, needle. Unpinned: tilted and hollow, lying loose;
        # pinned: upright and solid, pushed in, with the surface it's stuck into
        pinned = kind == "pinned"
        if not pinned:
            p.translate(s * .5, s * .5)
            p.rotate(40)
            p.translate(-s * .5, -s * .5)
            p.setPen(QPen(c, s * .07))
            p.setBrush(Qt.NoBrush)
        top = s * .14 if pinned else s * .10
        p.drawEllipse(QRectF(s * .30, top, s * .40, s * .34))
        p.drawRoundedRect(QRectF(s * .22, top + s * .32, s * .56, s * .10), 1.5, 1.5)
        pen = QPen(c, s * .08)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        needle_end = s * .78 if pinned else s * .88
        p.drawLine(QPointF(s * .5, top + s * .42), QPointF(s * .5, needle_end))
        if pinned:
            p.drawLine(QPointF(s * .16, s * .86), QPointF(s * .84, s * .86))
        p.setPen(Qt.NoPen)
        p.setBrush(c)
    elif kind == "match":
        # a sound wave beside lines of text: "match the text to the audio"
        for i, h in enumerate((.22, .46, .70, .38, .56)):
            x = s * (.08 + i * .085)
            p.drawRoundedRect(QRectF(x, s * (.5 - h / 2), s * .055, s * h), 1, 1)
        for j, w in enumerate((.36, .30, .36)):
            p.drawRoundedRect(QRectF(s * .56, s * (.30 + j * .17), s * w, s * .07), 1, 1)
    elif kind == "search":
        pen = QPen(c, s * .11)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(s * .16, s * .16, s * .46, s * .46))
        p.drawLine(QPointF(s * .57, s * .57), QPointF(s * .84, s * .84))
    elif kind in ("expand", "shrink"):
        # two diagonal arrows: pointing out to the corners (expand), or in to the middle (shrink)
        pen = QPen(c, s * .09)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        for d in (1, -1):
            out, mid = s * (.5 + d * .34), s * (.5 + d * .09)
            tip, tail = (out, mid) if kind == "expand" else (mid, out)
            head = s * .22 * (d if kind == "shrink" else -d)
            # from the top right corner to the bottom left one: y runs opposite to x
            p.drawLine(QPointF(tail, s - tail), QPointF(tip, s - tip))
            p.drawLine(QPointF(tip, s - tip), QPointF(tip + head, s - tip))
            p.drawLine(QPointF(tip, s - tip), QPointF(tip, s - tip - head))
    elif kind == "summary":
        # a four-pointed star (✦)
        path = QPainterPath()
        path.moveTo(s * .5, s * .08)
        for x, y in ((.92, .5), (.5, .92), (.08, .5), (.5, .08)):
            path.quadTo(s * .5, s * .5, s * x, s * y)
        p.drawPath(path)
    elif kind == "notes":
        # a page of notes: an outlined sheet with a few lines of writing
        pen = QPen(c, s * .08)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(s * .22, s * .13, s * .56, s * .74), s * .08, s * .08)
        for y, x1 in ((.36, .66), (.50, .66), (.64, .54)):
            p.drawLine(QPointF(s * .34, s * y), QPointF(s * x1, s * y))
    elif kind == "pause":
        p.drawRoundedRect(QRectF(s * .25, s * .2, s * .17, s * .6), 1.5, 1.5)
        p.drawRoundedRect(QRectF(s * .58, s * .2, s * .17, s * .6), 1.5, 1.5)
    elif kind in ("prev", "next"):
        left = kind == "prev"
        bar_x = s * .22 if left else s * .70
        p.drawRect(QRectF(bar_x, s * .25, s * .08, s * .5))
        if left:
            tri(s * .32, s * .78, s * .25, s * .75, left=True)
        else:
            tri(s * .22, s * .68, s * .25, s * .75)
    elif kind in ("back", "forward"):
        pen = QPen(c, s * .09)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        rect = QRectF(s * .14, s * .14, s * .72, s * .72)
        if kind == "back":
            p.drawArc(rect, 100 * 16, 260 * 16)
        else:
            p.drawArc(rect, 80 * 16, -260 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        head = QPainterPath()
        if kind == "back":
            head.moveTo(s * .30, s * .02); head.lineTo(s * .50, s * .14); head.lineTo(s * .30, s * .27)
        else:
            head.moveTo(s * .70, s * .02); head.lineTo(s * .50, s * .14); head.lineTo(s * .70, s * .27)
        head.closeSubpath()
        p.drawPath(head)
    p.end()
    return QIcon(pm)
