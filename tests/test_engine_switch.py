"""Moving from one file to the next: a file opened at a time isn't sought there again once it's loaded (that
threw away what mpv had begun playing, so the first word after a quote was heard twice)."""
from __future__ import annotations

from pathlib import Path

from abridgeit.store import Segment


def test_a_file_opened_where_it_should_play_is_not_sought_again():
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui.playback import SegmentEngine
    app = QApplication.instance() or QApplication([])

    class Fake(SegmentEngine):
        def __init__(self, opens_at: bool):
            super().__init__()
            self.calls, self.opens_at, self.at, self.t = [], opens_at, None, 0.0
        def _b_open(self, path, file_time):
            self.calls.append(("open", path.name, file_time))
            self.at = file_time if self.opens_at else None
        def _b_opened_at(self):
            return self.at
        def _b_ready(self): return True
        def _b_seek(self, t): self.calls.append(("seek", t))
        def _b_time(self): return self.t
        def _b_play(self): pass
        def _b_pause(self): pass
        def _b_playing(self): return False
        def _b_rate(self, r): pass

    for opens_at, seeks in ((True, []), (False, [("seek", 0.0)])):
        e = Fake(opens_at)
        e.load([Path("quote.m4b"), Path("para.flac")], [Segment(0, 10.0, 12.0), Segment(1, 0.0, 5.0)])
        e._media_loaded()
        e.calls.clear()
        e.index = 0
        e._advance()                                  # the quote ends: the paragraph's file opens at 0
        e._media_loaded()
        assert e.calls[0] == ("open", "para.flac", 0.0) and e.calls[1:] == seeks
        e.calls.clear()
        e._go(1, 2.0)                                 # a seek within the open file still seeks
        assert e.calls == [("seek", 2.0)]
    app.processEvents()
