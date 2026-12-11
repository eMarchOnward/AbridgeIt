"""A summary of some of the book's chapters: what's read, what's said, and how it's chosen."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from abridgeit import summary as sm  # noqa: E402
from test_summary import _book  # noqa: E402

app = QApplication.instance() or QApplication([])


def _ask(prompts):
    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0, json_reply=True):
        prompts.append((purpose, prompt))
        if purpose.startswith("summary notes"):
            return json.dumps({"gist": f"About {chapter}.", "ideas": [
                {"name": "I", "explanation": "E", "support": ["S1-S2: x"], "limits": "", "passages": [[3, 5]]}]})
        if purpose.startswith("summary glossary"):
            return json.dumps({"entries": []})
        if purpose.startswith("summary outline"):
            return json.dumps({"thesis": "Th", "takeaways": ["a"], "connections": "c", "concepts": [
                {"title": "One", "line": "l", "sources": ["C1.1"], "share": 100}]})
        return json.dumps({"body": [{"p": "It says a thing."}, {"x": "C1:S3-S5"}]})
    return ask


def test_a_summary_of_the_first_chapters_reads_only_those_and_says_so(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _ask(prompts))
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    s = sm.make(book, sm.Options(chapters=["1 Alpha"]))
    assert [p for p, _ in prompts if p.startswith("summary notes")] == ["summary notes"]
    outline = next(t for p, t in prompts if p.startswith("summary outline"))
    assert "THIS SUMMARY COVERS PART OF THE BOOK: 1 of its 2 chapters" in outline
    assert sm.coverage(book, s) == "Chapter 1 of 2"
    assert sm.next_chapter(book, s).title == "Beta"
    assert sm.estimate(book, "standard", ["1 Alpha"])["chapters"] == 1

    # the whole book afterwards: the first chapter's notes are kept, only the rest is read
    prompts.clear()
    s = sm.make(book, sm.Options(), fresh="writing")
    assert len([p for p, _ in prompts if p.startswith("summary notes")]) == 1
    assert "COVERS PART" not in next(t for p, t in prompts if p.startswith("summary outline"))
    assert sm.coverage(book, s) == "" and sm.next_chapter(book, s) is None


def test_coverage_names_a_run_or_a_count():
    every = [type("C", (), {"path": type("P", (), {"stem": f"{n}"})(), "title": f"T{n}"})() for n in range(1, 6)]
    book = object()
    sm_reads = sm.reads
    try:
        sm.reads = lambda b: every
        assert sm.coverage(book, {"options": {"chapters": ["1", "2", "3"]}}) == "Chapters 1–3 of 5"
        assert sm.coverage(book, {"options": {"chapters": ["1", "3"]}}) == "2 of 5 chapters"
        assert sm.coverage(book, {"options": {"chapters": []}}) == ""
        assert sm.coverage(book, {"options": {}}) == ""                       # summaries made before this
        assert sm.next_chapter(book, {"options": {"chapters": ["1", "3"]}}).title == "T4"
        assert sm.next_chapter(book, {"options": {"chapters": ["5"]}}) is None
    finally:
        sm.reads = sm_reads


def test_the_dialog_offers_whole_book_through_a_chapter_or_a_chosen_set(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))                 # never the real settings
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    from abridgeit.gui import summary_view as sv
    book = _book(tmp_path)
    book.genre, book.voices, book.store.speed = "nonfiction", {}, lambda: None
    dlg = sv.SummaryDialog(book)
    labels = [dlg.chapters.itemText(n) for n in range(dlg.chapters.count())]
    assert labels == ["Whole book", "Through chapter 1: Alpha", "Choose chapters…"]
    assert dlg.stems() == [] and dlg.options().chapters == []
    dlg.chapters.setCurrentIndex(1)
    assert dlg.options().chapters == ["1 Alpha"]
    assert "Reads 1 chapters" in dlg.cost.text()

    # a hand-picked set that isn't a run from the start gets its own entry
    monkeypatch.setattr(sv.ChaptersDialog, "pick", classmethod(lambda cls, ch, checked, parent=None: ["2 Beta"]))
    dlg.chapters.setCurrentIndex(dlg.chapters.count() - 1)
    assert dlg.chapters.currentText() == "1 chosen chapters" and dlg.options().chapters == ["2 Beta"]

    # a fiction recap goes by the reader's place instead: no chapter choice
    dlg.kind.setCurrentIndex(1)
    assert dlg.options().chapters == []
