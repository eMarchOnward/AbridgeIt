"""Finding moved files: one file located shows where its folder went, and every book's missing files from
that folder are looked for there (as when the library is copied to a laptop with the files elsewhere)."""
from __future__ import annotations

import json
import os
import shutil
import time
import zipfile
from pathlib import Path

from abridgeit.library import Book, _under, moved_folder, scan_library


def test_moved_folder_is_what_differs_before_the_shared_end():
    assert moved_folder(r"Z:\audio\B\01.mp3", Path(r"D:\Z\audio\B\01.mp3")) == ("Z:\\", r"D:\Z")
    assert moved_folder(r"Z:\audio\B\01.mp3", Path(r"Z:\sound\B\01.mp3")) == (r"Z:\audio", r"Z:\sound")
    assert moved_folder(r"Z:\Audio\B\01.MP3", Path(r"E:\audio\b\01.mp3")) == ("Z:\\", "E:\\")   # case aside
    assert moved_folder(r"Z:\audio\B\01.mp3", Path(r"Z:\audio\B\02.mp3")) is None                 # another name
    assert moved_folder(r"Z:\audio\B\01.mp3", Path(r"z:\audio\b\01.mp3")) is None                 # same place


def test_under():
    assert _under(r"Z:\audio\B\01.mp3", "Z:\\") == r"audio\B\01.mp3"
    assert _under(r"Z:\audio\B\01.mp3", r"z:\AUDIO") == r"B\01.mp3"
    assert _under(r"Z:\audiobooks\01.mp3", r"Z:\audio") is None                                  # not a prefix word
    assert _under(r"Y:\audio\01.mp3", "Z:\\") is None


def _file(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _link(p: Path) -> dict:
    return {"path": str(p.resolve()), "size": p.stat().st_size, "mtime": 0}


def _linked_book(root: Path, name: str, epub: Path | None, audio: list[Path]) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    meta = {"title": name, "author": "Someone", "added": 1,
            "links": {"epub": _link(epub) if epub else None, "audio": [_link(a) for a in audio]}}
    (folder / "book.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def _setup(tmp_path):
    """Three books linking into drive/ (audio in folders, EPUBs elsewhere), one linking somewhere else."""
    drive, root = tmp_path / "drive", tmp_path / "library"
    a = [_file(drive / "audio" / "Book A" / f"0{i}.mp3") for i in (1, 2)]
    b = [_file(drive / "audio" / "Book B" / "Part 1" / "01.mp3"), _file(drive / "audio" / "Book B" / "Part 2" / "02.mp3")]
    epub_b = _file(drive / "books" / "Science" / "b.epub")
    c = [_file(drive / "audio" / "Book C" / "c.m4b")]
    other = [_file(tmp_path / "elsewhere" / "d.mp3")]
    _linked_book(root, "Book A", None, a)
    _linked_book(root, "Book B", epub_b, b)
    _linked_book(root, "Book C", None, c)
    _linked_book(root, "Book D", None, other)
    return drive, root


def test_repointing_every_book_after_the_folder_moved(tmp_path):
    drive, root = _setup(tmp_path)
    new = tmp_path / "laptop" / "Z"
    shutil.move(str(drive), str(new))
    (new / "audio" / "Book C" / "c.m4b").unlink()            # not copied to the laptop
    books = {b.title: b for b in scan_library(root)}
    assert [t for t, b in books.items() if b.missing] == ["Book A", "Book B", "Book C"]

    old_file = books["Book A"].missing[0]
    move = moved_folder(old_file, (new / "audio" / "Book A" / "01.mp3").resolve())
    assert move == (str(drive.resolve()), str(new.resolve()))
    assert all(books[t].missing_under(move[0]) for t in ("Book A", "Book B", "Book C"))
    assert not books["Book D"].missing_under(move[0])

    assert books["Book A"].repoint(*move) == 2
    assert books["Book B"].repoint(*move) == 3                # its EPUB and both parts, in other folders
    assert books["Book C"].repoint(*move) == 0
    again = {b.title: b for b in scan_library(root)}          # saved in book.json
    assert not again["Book A"].missing and not again["Book B"].missing
    assert again["Book B"].epub == (new / "books" / "Science" / "b.epub").resolve()
    assert again["Book B"].audio_files[1] == (new / "audio" / "Book B" / "Part 2" / "02.mp3").resolve()
    assert again["Book C"].missing and not again["Book D"].missing


def test_locating_one_file_offers_to_find_the_rest(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from abridgeit.gui import locate
    QApplication.instance() or QApplication([])
    drive, root = _setup(tmp_path)
    new = tmp_path / "laptop" / "Z"
    shutil.move(str(drive), str(new))
    books = scan_library(root)
    a = next(b for b in books if b.title == "Book A")
    asked, told = [], []
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *args: (str(new / "audio" / "Book A" / "02.mp3"), "")))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda p, t, text: asked.append(text) or QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda p, t, text: told.append(text)))
    assert locate.locate_missing(None, a, books)
    assert "2 other books have missing files" in asked[0]
    assert "Found 4 files: 2 of 2 books complete again." in told[0]
    assert not any(b.missing for b in scan_library(root))

    # cancelled: nothing happens
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *args: ("", "")))
    b = next(b for b in scan_library(root) if b.title == "Book C")
    shutil.move(str(new / "audio" / "Book C"), str(tmp_path / "gone"))
    b.refresh()
    assert not locate.locate_missing(None, b, books)


def test_the_library_offers_it_when_books_have_missing_files(tmp_path):
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui.library_view import LibraryView
    QApplication.instance() or QApplication([])
    drive, root = _setup(tmp_path)
    view = LibraryView()
    view.set_books(scan_library(root), root)
    assert view.moved.isHidden()
    shutil.move(str(drive), str(tmp_path / "moved"))
    view.set_books(scan_library(root), root)
    assert not view.moved.isHidden() and view.moved.text() == "Find moved files (3 books)…"
    view.finish_loading()
    view.deleteLater()


def _linked_epub_book(tmp_path):
    from abridgeit.library import import_paths
    from test_library import make_epub
    src, root = tmp_path / "books", tmp_path / "library"
    src.mkdir(parents=True)
    root.mkdir()
    epub = make_epub(src / "book.epub")
    old = time.time() - 3600                                 # linked an hour ago
    os.utime(epub, (old, old))
    import_paths(root, [epub], "link")
    [book] = scan_library(root)
    return epub, book


def _rewrite(epub: Path, change: dict[str, bytes]):
    """Write the EPUB again with some files changed or added, the rest as they were (dates included)."""
    items = []
    with zipfile.ZipFile(epub) as z:
        for i in z.infolist():
            items.append((i, change.pop(i.filename, None) or z.read(i)))
    with zipfile.ZipFile(epub, "w") as z:
        for i, data in items:
            z.writestr(i, data)
        for name, data in change.items():
            z.writestr(name, data)


def test_a_reader_bookmark_in_the_epub_is_not_a_change(tmp_path):
    epub, book = _linked_epub_book(tmp_path)
    assert book.linked_epub.get("content")
    with zipfile.ZipFile(epub, "a") as z:
        z.writestr("META-INF/calibre_bookmarks.txt", "encoding=json+base64:\neyJwb3MiOiAxfQ==")
    book.refresh()
    assert not book.changed
    assert json.loads(book.meta_path.read_text(encoding="utf-8"))["links"]["epub"]["size"] == epub.stat().st_size


def test_a_changed_chapter_is_a_change(tmp_path):
    epub, book = _linked_epub_book(tmp_path)
    with zipfile.ZipFile(epub) as z:
        name = next(n for n in z.namelist() if n.endswith((".xhtml", ".html")))
        text = z.read(name)
    _rewrite(epub, {name: text.replace(b"</body>", b"<p>A new paragraph.</p></body>")})
    book.refresh()
    assert book.changed == [book.linked_epub["path"]]


def _age(epub: Path):
    """Date the files inside the EPUB years back, as in a real one."""
    with zipfile.ZipFile(epub) as z:
        items = [(i, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(epub, "w") as z:
        for i, data in items:
            i.date_time = (2011, 5, 28, 7, 8, 30)
            z.writestr(i, data)


def test_links_saved_before_fingerprints_go_by_the_dates_inside(tmp_path):
    epub, book = _linked_epub_book(tmp_path)
    _age(epub)
    book.linked_epub.pop("content")
    book.linked_epub["mtime"] = time.time() - 60             # linked a minute ago: the EPUB's files are older
    with zipfile.ZipFile(epub, "a") as z:
        z.writestr("META-INF/calibre_bookmarks.txt", "bookmarks")      # dated now
    book.refresh()
    assert not book.changed and book.linked_epub.get("content")        # accepted, and fingerprinted from now on

    epub2, book2 = _linked_epub_book(tmp_path / "two")
    book2.linked_epub.pop("content")
    book2.linked_epub["mtime"] = time.time() - 60
    with zipfile.ZipFile(epub2) as z:
        names = z.namelist()
        files = {n: z.read(n) for n in names}
    with zipfile.ZipFile(epub2, "w") as z:                   # a tool wrote it all again: everything dated now
        for n in names:
            z.writestr(n, files[n] + (b" " if n.endswith((".xhtml", ".html")) else b""))
        z.writestr("META-INF/calibre_bookmarks.txt", "bookmarks")
    book2.refresh()
    assert book2.changed
