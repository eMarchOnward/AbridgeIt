"""Books from .txt/.md text, chapters left out of narration, and a book's spoken forms."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from abridgeit import library, spoken_forms
from abridgeit.textbook import apparatus_reason, read_source, split_text


def test_text_is_split_at_headings():
    title, author, chs = split_text(
        "Title: A Book\nAuthor: Ann Writer\n\nSome opening words.\n\n# Part One\n\n## Chapter 1\n\nIt *began*.\n\n"
        "```\n# not a heading\n```\n\n# Empty\n\n# Chapter 2\nMore.\n", "file")
    assert (title, author) == ("A Book", "Ann Writer")
    assert [t for t, _ in chs] == ["file", "Part One. Chapter 1", "Chapter 2"]
    assert chs[1][1].startswith("# Part One\n\n## Chapter 1\n\nIt *began*.")      # Markdown kept as written
    assert "# not a heading" in chs[1][1]


def test_a_folder_is_a_book(tmp_path):
    folder = tmp_path / "Kim Author - Folder Book"
    folder.mkdir()
    (folder / "10 End.txt").write_text("The end.", encoding="utf-8")
    (folder / "2 Opening.txt").write_text("No heading here.", encoding="utf-8")
    title, author, chs = read_source(folder)
    assert (title, author) == ("Folder Book", "Kim Author")
    assert [t for t, _ in chs] == ["Opening", "End"]                  # natural order, numbers dropped
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        read_source(empty)


def test_text_books_are_imported_linked_or_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "send2trash", lambda p: None)
    src = tmp_path / "Solo.md"
    src.write_text("# One\nFirst.\n\n# Index\nfoo, 1999.\n", encoding="utf-8")
    for mode in ("link", "copy"):
        report = library.import_paths(tmp_path / mode, [src], mode)
        book = library.scan_library(tmp_path / mode)[0]
        assert book.has_text and book.source_name == "text" and not book.epub
        assert [c.title for c in book.chapters()] == ["One", "Index"]
        assert (book.text_source == src) == (mode == "link")
        assert len(book.extract_chapters(replace=True)) == 2
    assert "Added the text" in report.messages[0]
    assert apparatus_reason(book.chapters()[1].path) == "front or back matter"
    again = library.add_to_book(book, [src], "copy")
    assert "already has its text" in again.messages[0]


def test_front_and_back_matter_isnt_narrated_unless_chosen(tmp_path, monkeypatch):
    from abridgeit.gui.narrate_dialog import choice, set_choices
    monkeypatch.setattr(library, "send2trash", lambda p: None)
    src = tmp_path / "Solo.md"
    src.write_text("# One\nFirst.\n\n# Index\nfoo, 1999.\n", encoding="utf-8")
    library.import_paths(tmp_path / "lib", [src], "link")
    book = library.scan_library(tmp_path / "lib")[0]
    one, index = book.chapters()
    assert choice(book, one) == ("full", "") and choice(book, index) == ("skip", "front or back matter")
    set_choices(book, [index], None)
    set_choices(book, [one], "skip")
    assert choice(book, one) == ("skip", "") and choice(book, index) == ("full", "")


def test_spoken_forms_change_what_the_voice_says(tmp_path, monkeypatch):
    from abridgeit.speech import speakable
    line = "Henry VIII measured 11 mm."
    assert speakable(line) == "Henry the Eighth measured 11 millimeters."
    forms = {"roman|VIII|the Eighth": "VIII", "unit|11 mm|11 millimeters": "eleven mils"}
    assert speakable(line, forms) == "Henry VIII measured eleven mils."

    monkeypatch.setattr(library, "send2trash", lambda p: None)
    src = tmp_path / "Solo.md"
    src.write_text(f"# One\n\n{line}\n\n[^1]: Henry VIII again, in a note.\n", encoding="utf-8")
    library.import_paths(tmp_path / "lib", [src], "link")
    book = library.scan_library(tmp_path / "lib")[0]
    found = spoken_forms.groups(spoken_forms.scan(book, book.chapters()))
    assert list(found) == list(forms)          # not the footnote's
    spoken_forms.save(book, forms)
    assert spoken_forms.load(library.Book.load(book.folder)) == forms
