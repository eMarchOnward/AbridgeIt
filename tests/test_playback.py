"""The playback engine's own bookkeeping, with a stand-in for the audio backend."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from abridgeit.gui.playback import SegmentEngine
from abridgeit.store import Segment


class FakeEngine(SegmentEngine):
    """Opens files when asked; the first `fail` opens don't."""

    def __init__(self, fail=0):
        super().__init__()
        self.fail, self.opened, self.loading, self.on, self.t = fail, [], None, False, 0.0

    def _b_open(self, path, file_time):
        self.opened.append((path.name, file_time))
        self.loading = file_time

    def finish(self):
        """The backend's answer to the last open."""
        t, self.loading = self.loading, None
        if self.fail:
            self.fail -= 1
            self._load_failed()
        else:
            self.t = t
            self._media_loaded()

    def _b_ready(self): return self.loading is None
    def _b_seek(self, t): self.t = t
    def _b_time(self): return self.t
    def _b_play(self): self.on = True
    def _b_pause(self): self.on = False
    def _b_playing(self): return self.on and self.loading is None
    def _b_rate(self, rate): pass


def test_play_tries_again_after_a_file_failed_to_open():
    app = QApplication.instance() or QApplication([])
    e = FakeEngine(fail=1)
    e.load([Path("a.mp3"), Path("b.mp3")], [Segment(0, 0, 10), Segment(1, 5, 20)], start=12)
    e.play()
    e.finish()                                   # b.mp3 didn't open (a drive waking up, say)
    assert not e.on and not e.want_play and not e.active
    e.toggle()                                   # Play: opens it again, at the same place
    assert e.opened == [("b.mp3", 7.0), ("b.mp3", 7.0)] and e.want_play
    e.finish()
    assert e.on and e.playing and e.position() == 12
    e.toggle()
    assert not e.playing
    e.toggle()                                   # a file that's open just carries on
    assert e.playing and len(e.opened) == 2
    e.timer.stop()
    app.processEvents()
