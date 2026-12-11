"""Book-page jobs (abridging, matching, summaries) write their start, steps and end to the Queue & Log log."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication


class FakeWorker(QObject):
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, book, steps, end, ok=True):
        super().__init__()
        self.book, self.steps, self.end, self.ok = book, steps, end, ok

    def run(self):
        for msg, f in self.steps:
            self.progress.emit(msg, f)
        self.finished.emit(self.end, self.ok)


def test_a_book_page_job_is_logged(tmp_path, monkeypatch):
    from abridgeit.gui.book_view import BookView
    from abridgeit.gui.queue_window import hub
    from abridgeit.library import Book
    from test_booknotes import _book
    app = QApplication.instance() or QApplication([])
    book = _book(tmp_path)
    v = BookView(60)
    v.book = book
    hub().lines.clear()
    w = FakeWorker(book, [("Transcribing 1:00 of 9:00", .1), ("Transcribing 2:00 of 9:00", .2),
                          ("Planning with Claude…", .5)], "Abridged 1 of 2 chapter(s).\n\nCh 2: failed: Boom", False)
    from abridgeit.gui import book_view
    monkeypatch.setattr(book_view.QMessageBox, "warning", lambda *a, **k: None)     # the problems' dialog
    v._run(w)
    for _ in range(200):
        app.processEvents()
        if v.thread is None:
            break
    lines = [l[7:] for l in hub().lines]
    assert lines[0] == f"{book.display_title}: FakeWorker…"
    assert lines[1:3] == [f"{book.display_title}:   Transcribing 1:00 of 9:00",
                          f"{book.display_title}:   Planning with Claude…"]          # not every number
    assert lines[3] == f"{book.display_title}: [FAILED] Abridged 1 of 2 chapter(s).\n      Ch 2: failed: Boom"


def test_job_names():
    from types import SimpleNamespace as NS
    from abridgeit.gui.book_view import AbridgeWorker, BookView
    ch = NS(title="Arrival", path=NS(stem="c1"))
    w = AbridgeWorker.__new__(AbridgeWorker)
    w.chapters, w.keeps, w.keep, w.speak_only = [ch, ch], {"a": 60, "b": 60}, {"a": 60, "b": 60}, False
    assert BookView._job_name(w) == "Abridging 2 chapters to 60%"
    w.keep, w.keeps = None, None
    assert BookView._job_name(w) == "Matching 2 chapters"
