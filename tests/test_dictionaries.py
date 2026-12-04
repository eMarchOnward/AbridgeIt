"""The dictionaries folder, which voices use which dictionaries, and the Dictionaries window's list changes."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from abridgeit import dictionary_files as df
from abridgeit.gui.dictionaries_window import combined_in, uses_all, without
from abridgeit.settings import Settings

app = QApplication.instance() or QApplication([])


def test_the_folder_is_narrateits_until_one_is_chosen(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    s = Settings()
    assert df.folder(s) == "" and df.files(s) == []
    theirs = tmp_path / "theirs"
    theirs.mkdir()
    (theirs / "b.txt").write_text("", encoding="utf-8")
    (theirs / "A.txt").write_text("", encoding="utf-8")
    (theirs / "notes.md").write_text("", encoding="utf-8")
    (tmp_path / "NarrateIt").mkdir()
    (tmp_path / "NarrateIt" / "settings.json").write_text(json.dumps({"dictionaries_folder": str(theirs)}),
                                                          encoding="utf-8")
    assert df.folder(s) == str(theirs)
    assert [p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in df.files(s)] == ["A.txt", "b.txt"]
    mine = tmp_path / "mine"
    mine.mkdir()
    s.dictionaries_folder = str(mine)
    assert df.folder(s) == str(mine) and df.files(s) == []
    s.dictionaries_folder = str(tmp_path / "gone")
    assert df.folder(s) == ""                                     # the chosen folder is gone: none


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
