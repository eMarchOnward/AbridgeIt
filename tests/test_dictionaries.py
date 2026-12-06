"""The dictionaries folder, which voices use which dictionaries, and the Dictionaries window's list changes."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from abridgeit import dictionary_files as df
from abridgeit.gui.dictionaries_window import combined_in, uses_all, without
from abridgeit.settings import Settings

app = QApplication.instance() or QApplication([])


def test_the_dictionaries_folder_is_the_librarys_own(tmp_path):
    s = Settings()
    assert df.folder(s) == "" and df.files(s) == []               # no library: none
    lib = tmp_path / "lib"
    lib.mkdir()
    s.root_folder = str(lib)
    mine = lib / "_dictionaries"
    assert df.folder(s) == str(mine) and mine.is_dir()            # made when it's first needed
    (mine / "b.txt").write_text("", encoding="utf-8")
    (mine / "A.txt").write_text("", encoding="utf-8")
    (mine / "notes.md").write_text("", encoding="utf-8")
    assert [p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in df.files(s)] == ["A.txt", "b.txt"]
    from abridgeit.library import scan_library
    assert scan_library(lib) == []                                # not a book


def test_dictionaries_are_saved_by_name_and_move_with_the_library(tmp_path, monkeypatch):
    from abridgeit import settings as settings_module
    from abridgeit.library import Book
    monkeypatch.setattr(settings_module, "settings_path", lambda: tmp_path / "settings.json")
    lib = tmp_path / "lib"
    (lib / "_dictionaries").mkdir(parents=True)
    inside, outside = str(lib / "_dictionaries" / "India.txt"), str(tmp_path / "elsewhere.txt")
    s = Settings(root_folder=str(lib))
    df.set_app_list(s, "narrator", [inside, outside])
    df.set_app_list(s, "bridge", [inside])
    s.save()
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["narrator_voice"]["dictionaries"] == ["India.txt", outside] and saved["tts_dictionaries"] == ["India.txt"]
    assert df.app_lists(Settings.load()) == {"bridge": [inside], "narrator": [inside, outside]}

    folder = lib / "A Book"
    folder.mkdir()
    book = Book(folder)
    book.dictionaries, book.voices = [inside], {"narrator": {"voice": "af_heart", "dictionaries": [outside, inside]}}
    book.save_meta()
    meta = json.loads((folder / "book.json").read_text(encoding="utf-8"))
    assert meta["dictionaries"] == ["India.txt"] and meta["voices"]["narrator"]["dictionaries"] == [outside, "India.txt"]
    moved = tmp_path / "moved"
    lib.rename(moved)                                             # the library moves: its dictionaries go with it
    again = Book.load(moved / "A Book")
    assert again.dictionaries == [str(moved / "_dictionaries" / "India.txt")]
    assert again.voices["narrator"]["dictionaries"] == [outside, str(moved / "_dictionaries" / "India.txt")]


def test_each_app_voice_has_its_own_list():
    s = Settings()
    df.set_app_list(s, "narrator", ["n1.txt", "n2.txt"])
    df.set_app_list(s, "bridge", ["b.txt"])
    assert df.app_lists(s) == {"bridge": ["b.txt"], "narrator": ["n1.txt", "n2.txt"]}
    assert s.tts_dictionaries == ["b.txt"]                        # the bridge voice's own setting


def test_list_changes(tmp_path):
    a, b, c, t = (str(tmp_path / f"{n}.txt") for n in "abct")
    assert without([a, b, c], str(tmp_path / "." / "b.txt")) == [a, c]
    assert uses_all([c, a, b], [a, b]) and not uses_all([b, a], [a, b]) and not uses_all([a], [a, b])
    assert combined_in([c, a, b], [a, b], t) == [c, t]
    assert combined_in([a, t, b], [a, b], t) == [t]               # already there: once


def test_a_book_editor_takes_the_windows_changes_quietly():
    from abridgeit import voices
    from abridgeit.gui.dictionaries_window import signals
    from abridgeit.gui.voice_editor import VoiceEditor
    s = Settings()
    editor = VoiceEditor(s, "narrator", {**voices.app_profile(s, "narrator"), "dictionaries": ["a.txt", "b.txt"]})
    edits = []
    editor.edited.connect(lambda: edits.append(1))
    editor.where = lambda: "book-folder"
    signals.lists_changed.emit(lambda where, role, lst: [p for p in lst if p != "a.txt"] if where == "book-folder"
                               else lst)
    assert editor.profile()["dictionaries"] == ["b.txt"] and edits == []
    signals.lists_changed.emit(lambda where, role, lst: lst + ["x.txt"] if where == "app" else lst)
    assert editor.profile()["dictionaries"] == ["b.txt"]          # not this editor's
    editor.shutdown()
