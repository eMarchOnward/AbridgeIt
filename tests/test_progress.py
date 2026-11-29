"""Book progress for the library: earlier chapters count as done, the current one by how far in, weighted by words."""
from __future__ import annotations

import pytest

from abridgeit.library import Book, import_paths

from test_library import make_epub


def test_progress(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    chs = book.chapters()
    store = book.store
    words = [c.words() for c in chs]
    assert store.progress(chs) is None                              # never opened

    store.save_position(chs[1], "full", 30.0, fraction=0.5)
    assert store.progress(chs) == pytest.approx((words[0] + words[1] / 2) / sum(words))

    store.save_position(chs[2], "keep40", 0.0, fraction=1.0, finished=True)
    assert store.progress(chs) == 1.0                               # the last chapter ended
    store.save_position(chs[0], "full", 12.0, fraction=0.1)         # listening again
    assert store.progress(chs) == pytest.approx(words[0] * 0.1 / sum(words))


def test_reading_place(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    chs, store = book.chapters(), book.store
    assert not store.has_audio(chs) and store.reading_place(chs[1]) is None
    store.save_reading_place(chs[1], "full", 7, 0.5)
    words = [c.words() for c in chs]
    assert store.reading_place(chs[1]) == 7 and store.last_chapter() == chs[1].path.stem and store.last_played()
    assert store.progress(chs) == pytest.approx((words[0] + words[1] / 2) / sum(words))
    store.clear_positions(chs[1])
    assert store.reading_place(chs[1]) is None


def test_archive(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    assert not book.store.is_archived()
    book.store.set_archived(True)
    book.store.forget_text()                       # a new EPUB doesn't change whether it's archived
    assert Book.load(book.folder).store.is_archived()
    book.store.set_archived(False)
    assert not book.store.is_archived()
    state = book.store._state()
    state["read_on"] = 1                           # marked before it was called archiving
    book.store._save_state(state)
    assert book.store.is_archived()
    book.store.set_archived(False)
    assert not book.store.is_archived()
