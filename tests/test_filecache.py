"""Values kept until their files change: the cache itself, and what uses it (word counts, chapter lists, the
book's state, the library's cards made a few at a time)."""
from __future__ import annotations

import os
import time

import pytest

from abridgeit import filecache
from abridgeit.library import Book, import_paths

from test_library import make_epub


@pytest.fixture(autouse=True)
def settled_at_once(monkeypatch):
    """The files here are all just written: trust them at once (one test checks the wait itself)."""
    monkeypatch.setattr(filecache, "RECENT", -60.0)      # (a file's time can be a tick ahead of the clock)


def test_a_file_just_written_is_read_afresh(tmp_path, monkeypatch):
    monkeypatch.setattr(filecache, "RECENT", 60.0)
    f = tmp_path / "a.txt"
    f.write_text("same", encoding="utf-8")
    assert filecache.get(f, "v", lambda: 1) == 1
    assert filecache.get(f, "v", lambda: 2) == 2           # not kept: it might change again unseen
    old = time.time() - 120
    os.utime(f, (old, old))
    assert filecache.get(f, "v", lambda: 3) == 3
    assert filecache.get(f, "v", lambda: 4) == 3           # settled: kept


def _touch(path, text):
    """Rewrite a file so its time surely changes (some file systems keep times coarsely)."""
    before = os.stat(path).st_mtime_ns if path.exists() else 0
    path.write_text(text, encoding="utf-8")
    if os.stat(path).st_mtime_ns == before:
        os.utime(path, ns=(before + 1_000_000, before + 1_000_000))


def test_a_value_is_kept_until_its_file_changes(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("one", encoding="utf-8")
    calls = []
    work = lambda: calls.append(1) or f.read_text(encoding="utf-8").upper()
    assert filecache.get(f, "up", work) == "ONE"
    assert filecache.get(f, "up", work) == "ONE" and len(calls) == 1
    _touch(f, "two!")
    assert filecache.get(f, "up", work) == "TWO!" and len(calls) == 2
    assert filecache.get(tmp_path / "gone.txt", "up", lambda: "computed") == "computed"


def test_several_files_and_a_missing_one_make_the_key(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text("1", encoding="utf-8")
    calls = []
    work = lambda: calls.append(1) or len(calls)
    assert filecache.get([a, b], "n", work) == 1
    assert filecache.get([a, b], "n", work) == 1
    b.write_text("2", encoding="utf-8")                 # the missing one appears: worked out again
    assert filecache.get([a, b], "n", work) == 2


def test_it_is_saved_and_read_back_and_a_deleted_folder_is_forgotten(tmp_path, monkeypatch):
    f = tmp_path / "book" / "a.txt"
    f.parent.mkdir()
    f.write_text("x", encoding="utf-8")
    filecache.get(f, "v", lambda: 41)
    filecache.save()
    assert filecache.path().exists()
    monkeypatch.setattr(filecache, "_data", None)        # as if the app started again
    assert filecache.get(f, "v", lambda: 99) == 41
    filecache.forget(tmp_path / "book")
    assert filecache.get(f, "v", lambda: 99) == 99


def test_memo_follows_the_file(tmp_path):
    f = tmp_path / "s.json"
    f.write_text("{}", encoding="utf-8")
    assert filecache.memo(f, lambda: "first") == "first"
    assert filecache.memo(f, lambda: "second") == "first"
    _touch(f, '{"a": 1}')
    assert filecache.memo(f, lambda: "third") == "third"


def _book(tmp_path, title="The Test Book"):
    root = tmp_path / "lib"
    root.mkdir(exist_ok=True)
    import_paths(root, [make_epub(tmp_path / f"{title}.epub", title=title)], "copy")
    return Book.load(next(d for d in root.iterdir() if title.lower() in d.name.lower()))


def test_word_counts_and_chapter_lists_follow_the_files(tmp_path):
    book = _book(tmp_path)
    chapters = book.chapters()
    ch = chapters[1]
    n = ch.words()
    _touch(ch.path, ch.path.read_text(encoding="utf-8") + "\n\nFour more words here.")
    assert ch.words() == n + 4
    (book.chapters_dir / "99 Epilogue.md").write_text("# Epilogue\n\nThe end.", encoding="utf-8")
    assert [c.path.name for c in book.chapters()][-1] == "99 Epilogue.md"
    assert len(book.chapters()) == len(chapters) + 1


def test_the_state_read_many_times_is_shared_but_changes_are_copies(tmp_path):
    book = _book(tmp_path)
    store, ch = book.store, book.chapters()[1]
    store.set_active(ch, None)
    state = store._state()
    state["junk"] = 1                                    # a copy: nothing changes until it's saved
    assert "junk" not in store._peek()
    (store.chapter_dir(ch)).mkdir(parents=True, exist_ok=True)
    (store.chapter_dir(ch) / "keep40.json").write_text("{}", encoding="utf-8")
    store.set_active(ch, 40)
    assert store.active(ch) == 40
    assert book.abridged_count() == 1
    (store.chapter_dir(ch) / "keep40.json").unlink()
    assert store.active(ch) is None                      # the version's file is gone


def test_the_library_makes_its_cards_a_few_at_a_time(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui import library_view as lv
    app = QApplication.instance() or QApplication([])
    for i in range(5):
        _book(tmp_path, f"Book {chr(65 + i)}")
    from abridgeit.library import scan_library
    books = scan_library(tmp_path / "lib")
    monkeypatch.setattr(lv, "FIRST_CARDS", 2)
    monkeypatch.setattr(lv, "MORE_MS", 0)                # one card each time
    view = lv.LibraryView(sort="title")
    view.set_books(books, tmp_path / "lib")
    assert len(view.cards) == 2 and view.count.text() == "Loading… 2 of 5"
    deadline = time.time() + 20
    while view._todo and time.time() < deadline:
        app.processEvents()
    assert len(view.cards) == 5 and view.count.text() == "5 books"
    order = [view.list_layout.itemAt(i).widget() for i in range(view.list_layout.count() - 1)]
    assert [c.book.display_title for c in order] == [f"Book {chr(65 + i)}" for i in range(5)]
    view.search.setText("book c")
    assert view.count.text() == "1 of 5"
    view.set_books(books, tmp_path / "lib")              # again (a refresh), then all at once
    view.finish_loading()
    assert len(view.cards) == 5 and not view._todo
    view.deleteLater()
