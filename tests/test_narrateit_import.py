"""Importing NarrateIt's library: books from its chapter text, voices, dictionaries, left-out chapters, settings."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from abridgeit import narrateit_import as ni
from abridgeit import voice_sets
from abridgeit.library import Book, import_paths, scan_library
from abridgeit.settings import Settings

from test_library import make_epub


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    lib, out, dicts = tmp_path / "nlib", tmp_path / "outputs", tmp_path / "dicts"
    dicts.mkdir()
    (dicts / "names.txt").write_text("Kimeu = ki MAY oo\n", encoding="utf-8")
    (dicts / "book.txt").write_text("Tiktaalik = tik TAH lik\n", encoding="utf-8")
    _write(appdata / "NarrateIt" / "settings.json", {
        "library_folder": str(lib), "outputs_folder": str(out), "dictionaries_folder": str(dicts),
        "default_dictionaries": [str(dicts / "names.txt")], "default_conversion": "Default"})
    _write(appdata / "NarrateIt" / "conversion_settings.json", {
        "Default": {"voice": "am_michael"}, "Fast British": {"voice": "bf_emma", "speed": 1.2}})

    a = lib / "Fish Tales - Ann Author"
    _write(a / "01 Preface.txt", "# Preface\n\nWhy fish.\n")
    _write(a / "02 Gills.txt", "# Part One\n\n## Gills\n\nFish breathe water.\n")
    _write(a / "03 Contents.txt", "# Contents\n\nPreface\nGills\n")
    _write(a / "04 Notes.txt", "# Notes\n\n1. Romer (1966), p. 12.\n")
    (a / "cover.png").write_bytes(b"png")
    _write(a / "book.json", {"title": "Fish Tales", "author": "Ann Author", "conversion": "Fast British",
                             "dictionaries": [str(dicts / "book.txt"), str(dicts / "names.txt")],
                             "not_narrated": ["01 Preface.txt"], "output_folder": "Fishy",
                             "source": {"path": str(tmp_path / "fish.epub"), "kind": "epub"}})
    b = lib / "Own Voice - Bo Writer"
    _write(b / "01 Only.txt", "Just one chapter, with no heading.\n")
    _write(b / "book.json", {"title": "Own Voice", "author": "Bo Writer",
                             "custom_conversion": {"voice": "af_bella", "speed": 0.9}})
    c = lib / "The Test Book - Jane Doe"
    _write(c / "01 One.txt", "# One\n\nText.\n")
    _write(c / "book.json", {"title": "The Test Book", "author": "Jane Doe"})
    (lib / "empty folder").mkdir()

    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")     # "The Test Book", already here
    return lib, root, out, dicts


def test_find_and_import_books(setup):
    lib, root, out, dicts = setup
    found = ni.find(lib, root)
    assert [f.title for f in found] == ["Fish Tales", "Own Voice", "The Test Book"]
    assert found[2].existing is not None and found[0].existing is None
    assert found[0].epub is not None

    s = Settings(root_folder=str(root))
    report = ni.import_books(found, root, s)
    assert any("Skipped “The Test Book" in r for r in report)
    assert any("isn't linked" in r for r in report)

    fish = next(b for b in scan_library(root) if b.title == "Fish Tales")
    assert [c.title for c in fish.chapters()] == ["Preface", "Part One. Gills", "Contents", "Notes"]
    assert (fish.folder / "cover.png").exists() and (fish.folder / "text" / "02 Gills.txt").exists()
    assert fish.voices["narrator"] == {"conversion": "Fast British",
                                       "dictionaries": [str(dicts / "book.txt"), str(dicts / "names.txt")]}
    assert Path(fish.output_folder) == out / "Fishy"
    choices = fish.store._state()["narrate_choices"]
    stems = [c.path.stem for c in fish.chapters()]
    assert choices[stems[0]] == "skip"                 # left out in NarrateIt
    assert choices[stems[3]] == "full"                 # notes NarrateIt narrated: still narrated
    assert stems[2] not in choices or choices[stems[2]] != "skip"   # contents it narrated
    from abridgeit.gui.narrate_dialog import choice
    assert choice(fish, fish.chapters()[2], choices)[0] == "full"

    own = next(b for b in scan_library(root) if b.title == "Own Voice")
    assert [c.title for c in own.chapters()] == ["Only"]
    assert own.voices["narrator"]["conversion"] == "Own Voice"
    assert voice_sets.get("Own Voice")["voice"] == "af_bella"
    assert voice_sets.path().exists()                  # AbridgeIt's own named voices now

    assert all(f.existing for f in ni.find(lib, root))   # a second import has nothing to do
    nb = json.loads((lib / "Fish Tales - Ann Author" / "book.json").read_text(encoding="utf-8"))
    assert nb["not_narrated"] == ["01 Preface.txt"]     # NarrateIt's files are left alone


def test_a_book_with_narrateits_default_voice_has_none_of_its_own(setup):
    lib, root, out, dicts = setup
    s = Settings(root_folder=str(root), narrator_voice={"conversion": "Default",
                                                         "dictionaries": [str(dicts / "names.txt")]})
    f = ni.Found(lib / "x", "Plain", "", [], {"conversion": ""})
    book = Book(root / "Plain")
    assert ni._narrator(f, book, s) == {}               # NarrateIt's default, its default dictionaries


def test_settings_come_over_where_abridgeit_has_none(setup):
    lib, root, out, dicts = setup
    s = Settings()
    assert ni.import_settings(Settings(), dry=True)
    assert not voice_sets.path().exists()              # dry: nothing written
    report = ni.import_settings(s)
    assert s.outputs_folder == str(out) and s.dictionaries_folder == str(dicts)
    assert s.narrator_voice["dictionaries"] == [str(dicts / "names.txt")]
    assert voice_sets.path().exists() and "Fast British" in voice_sets.names()
    assert len(report) >= 4
    assert ni.import_settings(s, dry=True) == []        # all taken now

    mine = Settings(outputs_folder="X:/mine", dictionaries_folder=str(dicts))
    ni.import_settings(mine)
    assert mine.outputs_folder == "X:/mine"            # AbridgeIt's own settings stay
