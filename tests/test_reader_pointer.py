"""The reader's pointer says what a click would do: an arrow; Ctrl, an open hand that closes while
dragging; Alt, a pointing hand."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from abridgeit.gui import find_bar
from abridgeit.gui.reader import ReaderView

app = QApplication.instance() or QApplication([])


def test_pointer(monkeypatch):
    held = {"mods": Qt.NoModifier}

    class App:
        @staticmethod
        def queryKeyboardModifiers():
            return held["mods"]
    r = ReaderView()
    monkeypatch.setattr(find_bar, "QApplication", App)
    away = QPoint(-50, -50)
    assert r._pointer(away) == Qt.ArrowCursor
    held["mods"] = Qt.ControlModifier
    assert r._pointer(away) == Qt.OpenHandCursor
    r._hand = (0.0, 0)
    assert r._pointer(away) == Qt.ClosedHandCursor
    r._hand = None
    held["mods"] = Qt.AltModifier
    assert r._pointer(away) == Qt.PointingHandCursor
    held["mods"] = Qt.ControlModifier | Qt.AltModifier       # Ctrl wins: it's the drag
    assert r._pointer(away) == Qt.OpenHandCursor
