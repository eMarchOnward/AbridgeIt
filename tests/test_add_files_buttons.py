"""The book page offers Add EPUB… / Add audiobook… for whichever the book lacks, and adds what's picked."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from abridgeit.library import Book, import_paths
from test_library import HAS_FFMPEG, make_audio, make_epub


def _shown(v):
    return v.add_epub_btn.isVisibleTo(v), v.add_audio_btn.isVisibleTo(v)


def test_a_book_with_only_its_epub_offers_the_audiobook(tmp_path, monkeypatch):
    from abridgeit.gui import book_view
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    v = book_view.BookView(60)
    v.show_book(book)
    assert _shown(v) == (False, True)
    got = []
    v.files_dropped.connect(lambda b, paths: got.append((b, paths)))
    monkeypatch.setattr(book_view.QFileDialog, "getOpenFileNames",
                        staticmethod(lambda *a, **k: ([str(tmp_path / "a.m4b")], "")))
    v.add_audio_btn.click()
    assert got == [(book, [tmp_path / "a.m4b"])]                  # added as if dropped on the page
    app.processEvents()


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_a_book_with_only_its_audiobook_offers_the_epub(tmp_path):
    from abridgeit.gui import book_view
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "lib"
    root.mkdir()
    src = tmp_path / "The Test Book"
    src.mkdir()
    make_audio(src / "01.mp3", "The Test Book", "Jane Writer")
    import_paths(root, [src], "copy")
    book = Book.load(next(root.iterdir()))
    assert book.audio_files and not book.has_text
    v = book_view.BookView(60)
    v.show_book(book)
    assert _shown(v) == (True, False)
    app.processEvents()


def test_a_drop_that_plainly_is_another_book_is_questioned():
    from types import SimpleNamespace as N
    from abridgeit.library import looks_like
    book = N(title="The Golden Road: How Ancient India Transformed the World", author="William Dalrymple",
             folder=Path("x"))
    assert looks_like("The Golden Road", "William Dalrymple", book)
    assert looks_like("Golden Road (Unabridged)", "", book)                   # tags without the author
    assert looks_like("The Golden Road - How Ancient India", "Dalrymple, William", book)
    assert looks_like("", "", book)                                            # nothing to go on: no question
    assert not looks_like("The Coming Wave", "Mustafa Suleyman", book)
    assert not looks_like("The Anarchy", "William Dalrymple", book)            # same author, another book
    assert not looks_like("The Golden Road", "Someone Else", book)             # another author


def test_dropping_another_book_on_a_card_can_add_it_as_its_own(tmp_path, monkeypatch):
    from types import SimpleNamespace as N
    from PySide6.QtWidgets import QMessageBox, QWidget
    from abridgeit.gui import main_window as mw
    QApplication.instance() or QApplication([])
    epub = make_epub(tmp_path / "other.epub", title="Another Book Entirely", author="Nobody Here")
    book = N(title="The Test Book", author="Jane Q. Writer", folder=tmp_path, display_title="The Test Book")

    class Window(QWidget):
        dropped_on_book = mw.MainWindow.dropped_on_book

        def __init__(self):
            super().__init__()
            self.calls = []

        def import_files(self, paths):
            self.calls.append(("own", paths))

        def add_files_to_book(self, b, paths):
            self.calls.append(("here", paths))

    choice = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: choice.append(box.text()) or 0)
    for pick, expected in (("Add as its own book", "own"), ("Add to this book", "here"), (None, None)):
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box, pick=pick: next(
            (b for b in box.buttons() if b.text() == pick), None))
        w = Window()
        w.dropped_on_book(book, [epub])
        assert w.calls == ([(expected, [epub])] if expected else [])
    assert "“Another Book Entirely” by Nobody Here doesn't look like The Test Book" in choice[0]
    w = Window()
    w.dropped_on_book(book, [make_epub(tmp_path / "same.epub")])               # the same book: no question
    assert w.calls[0][0] == "here" and len(choice) == 3
