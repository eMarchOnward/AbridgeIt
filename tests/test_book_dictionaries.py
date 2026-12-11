"""A dictionary made from a book's fixed words is that book's, in both its voices, from the moment it's made."""
from __future__ import annotations


def test_a_dictionary_made_while_book_settings_are_open_is_kept_and_shown(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from abridgeit import pronounce, voices
    from abridgeit.gui import book_view as bv
    from abridgeit.library import Book
    from abridgeit.settings import Settings
    app = QApplication.instance() or QApplication([])
    folder, dicts = tmp_path / "lib" / "B", tmp_path / "lib" / "_dictionaries"
    (folder / "chapters").mkdir(parents=True)
    dicts.mkdir()
    (folder / "chapters" / "1 One.md").write_text("# One\n\nText.\n", encoding="utf-8")
    Book(folder, title="Quorn Tales", author="A").save_meta()
    book = Book.load(folder)
    view = bv.BookView()
    view.show_book(book)
    dlg = bv.BookSettingsDialog(book, 40, view)
    assert all(e.book_dicts_note.isHidden() for e in dlg.voice_editors.values())

    other = Book.load(folder)                        # e.g. the summary window's copy of the book
    made = pronounce.new_dictionary(book, str(dicts))  # Pronunciations…: "A new dictionary"
    assert [str(p) for p in map(str, book.dictionaries)] == [str(made)]
    for role in voices.ROLES:                        # both voices use it straight away, in every copy of the book
        assert str(made) in voices.profile(other, Settings(), role)["dictionaries"]

    dlg._take_new_dicts()                            # (done when the Pronunciations window closes)
    assert made.stem in dlg.dicts_label.text()
    for e in dlg.voice_editors.values():
        assert not e.book_dicts_note.isHidden() and made.stem in e.book_dicts_note.text()
    dlg._save()                                      # saving the window doesn't drop it
    assert [str(d) for d in Book.load(folder).dictionaries] == [str(made)]

    book.dictionaries = []                           # made while the window was open, without its knowing
    book.save_meta()
    dlg2 = bv.BookSettingsDialog(book, 40, view)
    made2 = pronounce.new_dictionary(book, str(dicts), "second")
    dlg2._save()
    assert [str(d) for d in Book.load(folder).dictionaries] == [str(made2)]
    view.close()
    app.processEvents()
