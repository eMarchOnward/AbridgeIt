"""The picture viewer's fill button."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from abridgeit.gui.reader import PictureDialog  # noqa: E402


def test_fill_button_scales_to_the_window_and_back():
    app = QApplication.instance() or QApplication([])
    img = QImage(200, 100, QImage.Format_RGB32)
    img.fill(Qt.red)
    d = PictureDialog(img)
    d.show()

    def size():
        for _ in range(5):
            app.processEvents()
        s = d.label.pixmap().deviceIndependentSize()
        return round(s.width()), round(s.height())

    d.resize(600, 500)
    assert size() == (200, 100)
    QTest.mouseClick(d.fill_btn, Qt.LeftButton)
    assert size() == (600, 300)
    d.resize(800, 250)          # follows the window, larger or smaller
    assert size() == (500, 250)
    d.resize(160, 160)
    assert size() == (160, 80)
    d.resize(600, 500)
    assert size() == (600, 300)
    QTest.mouseClick(d.fill_btn, Qt.LeftButton)
    assert size() == (200, 100)
    assert d.isVisible()        # the button doesn't count as the click that closes it
    QTest.mouseClick(d.label, Qt.LeftButton)
    assert not d.isVisible()
