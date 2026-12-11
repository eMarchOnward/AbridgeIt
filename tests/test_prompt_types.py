"""Kinds of nonfiction for abridging, and the prompts kept with each book (prompt_record)."""
from __future__ import annotations

import json

from abridgeit import planner, prompt_record, styles
from abridgeit import summary as sm
from abridgeit.styles import get as get_style
from abridgeit.textprep import Sent


def _prompt(monkeypatch, **kw) -> str:
    seen = []

    def fake(prompt, *a, **k):
        seen.append(prompt)
        return '{"keep": [[0, 3]], "bridges": []}'
    monkeypatch.setattr(planner, "ask_claude", fake)
    sents = [Sent(0, 0, "heading", "Chapter 1"),
             *[Sent(i, 1, "para", f"Sentence number {i} has a few words in it.") for i in range(1, 8)]]
    planner.make_plan(sents, 50, get_style("Balanced"), "author", attempts=1, **kw)
    return seen[0]


def test_each_kind_of_nonfiction_has_its_own_guidance_and_general_is_unchanged(monkeypatch):
    general = _prompt(monkeypatch)
    assert _prompt(monkeypatch, kind="") == general == _prompt(monkeypatch, kind="general")
    assert styles.genre("nonfiction", "general") is styles.GENRE_TEXT["nonfiction"]
    seen = {general}
    for kind in styles.TYPE_TEXT:
        p = _prompt(monkeypatch, kind=kind)
        assert p not in seen and "{" not in p.split("Reply with JSON only:")[0]      # its own, every slot filled
        seen.add(p)
        assert kind in styles.NONFICTION_TYPES
    assert "the stories are the substance" in _prompt(monkeypatch, kind="history")
    assert "every method, step" in _prompt(monkeypatch, kind="practical")
    fiction = _prompt(monkeypatch, genre="fiction", kind="history")                  # a novel ignores the kind
    assert fiction == _prompt(monkeypatch, genre="fiction")
    assert styles.type_name("nonfiction", "memoir") == "Memoir and essays"
    assert styles.type_name("nonfiction", "") == "Nonfiction" and styles.type_name("fiction", "memoir") == "Fiction"


def test_a_books_kind_is_saved(tmp_path):
    from abridgeit.library import Book
    folder = tmp_path / "B"
    folder.mkdir()
    b = Book(folder, title="T")
    b.kind = "history"
    b.save_meta()
    assert Book.load(folder).kind == "history"


def test_collapse_keeps_the_instructions_not_the_book():
    p = "Rules here.\n\n[P0] (heading)\n(S0) Title\n\n[P1]\n(S1) One.\n(S2) Two.\nReply with JSON."
    assert prompt_record.collapse(p) == ("Rules here.\n\n[… the book's text: 3 numbered sentences …]\n"
                                         "Reply with JSON.")
    bp = "Decide.\n\n=== C1: Intro (900 words) ===\nLong text.\n\nMore.\n\n=== C2: Two (50 words) FIXED at 40% ===\nX"
    assert prompt_record.collapse(bp) == ("Decide.\n\n=== C1: Intro (900 words) ===\n[… the chapter's text …]\n"
                                          "=== C2: Two (50 words) FIXED at 40% ===\n[… the chapter's text …]")


def test_a_summary_keeps_the_prompts_it_was_made_with(tmp_path, monkeypatch):
    from test_summary import _book, _fake
    book, calls = _book(tmp_path), []
    fake = _fake(calls)
    monkeypatch.setattr(planner, "_claude_code", lambda prompt, model, purpose, chapter, log, timeout:
                        fake(prompt, model, purpose, chapter))
    monkeypatch.setattr(sm, "ask_claude", planner.ask_claude)
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    sm.make(book, sm.Options())
    path = sm.folder(book) / "prompts.json"
    kept = prompt_record.load(path)
    kinds = [(e["purpose"], e["chapter"]) for e in kept]
    assert ("summary notes", "1 Alpha") in kinds and ("summary notes", "2 Beta") in kinds    # each chapter's notes
    assert sum(p == "summary concept" for p, _ in kinds) == 1                          # one of each other kind
    notes = next(e for e in kept if e["purpose"] == "summary notes")
    assert "numbered sentences …]" in notes["prompt"] and "says one plain thing" not in notes["prompt"]
    before = {e["chapter"]: e["time"] for e in kept if e["purpose"] == "summary notes"}
    sm.make(book, sm.Options(), fresh="writing")                                       # the notes aren't asked again
    again = prompt_record.load(path)
    assert {e["chapter"]: e["time"] for e in again if e["purpose"] == "summary notes"} == before
    text = prompt_record.text([("The summary", path)])
    assert text.startswith("=" * 78) and "--- summary notes · 1 Alpha" in text
    calls.clear()
    planner.ask_claude("x", "", "chapter plan", "c")                                   # nothing recording: no file
    assert json.loads(path.read_text(encoding="utf-8")) == {"prompts": again}


def test_book_settings_offer_the_kinds_and_save_one(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from abridgeit.gui import book_view as bv
    from abridgeit.gui import prompts_dialog
    from abridgeit.library import Book
    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "B"
    (folder / "chapters").mkdir(parents=True)
    (folder / "chapters" / "1 One.md").write_text("# One\n\nText.\n", encoding="utf-8")
    book = Book(folder, title="T")
    book.kind = "memoir"
    book.save_meta()
    book = Book.load(folder)
    view = bv.BookView()
    view.show_book(book)
    dlg = bv.BookSettingsDialog(book, 40, view)
    names = [dlg.genre.itemText(i) for i in range(dlg.genre.count())]
    assert names[0] == "Nonfiction: General" and names[-1] == "Fiction" and len(names) == 6
    assert dlg.genre.currentText() == "Nonfiction: Memoir and essays" and "writing" in dlg.genre_about.text()
    dlg.genre.setCurrentIndex(dlg.genre.findData("nonfiction|history"))
    dlg._save()
    assert (book.genre, book.kind) == ("nonfiction", "history")
    dlg.genre.setCurrentIndex(dlg.genre.findData("fiction|"))
    dlg._save()
    assert (book.genre, book.kind) == ("fiction", "")
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    view.show_prompts(book.chapters()[0])                       # nothing kept yet: it says so
    assert told and "from now on" in told[0]
    dlg.close()
    view.close()
    app.processEvents()
