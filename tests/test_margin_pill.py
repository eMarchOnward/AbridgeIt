"""The margin bar beside the sentence being spoken, and the darker line beside a bridge while it's spoken."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

LONG = "The river ran on past the old mill, where the wheel had not turned in forty years, and the town slept. " * 2


def test_the_bar_brackets_the_sentence_and_steps_aside_for_a_bridge():
    app = QApplication.instance() or QApplication([])
    from abridgeit.gui import theme as th
    from abridgeit.gui.reader import ReaderView
    r = ReaderView()
    r.resize(760, 620)
    r.show()
    r.set_style(th.get("Sand"), "Georgia", 15, 160, 600, "margin", "", True, "accented", "")
    r.set_blocks([("text", [(0, "It was late."), (1, LONG.strip()), (2, "Nobody came.")]),
                  ("bridge", [(-1, "Meanwhile the brothers quarrel.")]),
                  ("text", [(3, "Then the bell rang.")])])
    app.processEvents()
    r.pill.anim.setDuration(0)
    r.highlight(0)
    one = r.pill.geometry()
    r.highlight(1)
    app.processEvents()
    many = r.pill.geometry()
    assert r.pill.isVisible() and many.height() > 2 * one.height()     # as tall as the sentence
    from abridgeit.gui.margin_pill import text_left
    left = r.viewport().x() + text_left(r)
    assert left - 20 < one.x() < left - 8                                # in the margin, clear of the text
    r.highlight(-1)
    assert not r.pill.isVisible() and r._speaking_bridge is not None    # the bridge's own line darkens
    r.highlight(3)
    assert r.pill.isVisible() and r._speaking_bridge is None
    r.set_style(th.get("Sand"), "Georgia", 15, 160, 600, "underline", "", True, "accented", "")
    assert not r.pill.isVisible()
    assert th.mark_color(th.get("Sand")) != th.get("Sand").accent                 # softened by default
    assert th.mark_color(th.get("Sand"), "#123456") == "#123456"
