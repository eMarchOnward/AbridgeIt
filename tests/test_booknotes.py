"""A book's notes: saved, found again by their words, grouped, written as Markdown, sent to the AI."""
from __future__ import annotations

import json

from abridgeit import booknotes as bn
from abridgeit.library import Book, import_paths
from test_library import make_epub


def _book(tmp_path, extra: str = ""):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    if extra:
        ch = book.chapters()[1]
        ch.path.write_text(ch.path.read_text(encoding="utf-8") + "\n\n" + extra + "\n", encoding="utf-8")
    return book


def _note(book, ch, words, before="", after="", **where):
    text, starts = bn._chapter_text(book, ch)
    a = text.index(words)
    return bn.new(words, before or text[max(0, a - 40):a], after or text[a + len(words):a + len(words) + 40],
                  text[max(0, a - 80):a + len(words) + 80],
                  {"in": "book", "chapter": ch.path.stem, "first": 0, "last": 0, **where})


def test_find_prefers_matching_surroundings_and_is_easy_on_quotes():
    text = "The cat sat. Then the cat ran away. A cat’s life."
    n = {"text": "the cat", "before": "sat. Then ", "after": " ran away"}
    assert text[slice(*bn.find(text, n))] == "the cat"
    assert bn.find(text, n)[0] == text.index("the cat ran") - 0
    assert bn.find(text, {"text": "A cat's life"}) is not None
    assert bn.find(text, {"text": "no such words"}) is None


def test_saved_and_reloaded_and_deleted(tmp_path):
    book = _book(tmp_path)
    assert bn.load(book) == []
    n = bn.add(book, bn.new("words", "", "", "", {"in": "summary", "doc": "Summary"}))
    bn.update(book, n["id"], comment="Mine")
    assert bn.load(book)[0]["comment"] == "Mine" and bn.count(book) == 1
    bn.delete(book, n["id"])
    assert bn.count(book) == 0


def test_a_note_finds_its_sentences_and_moves_with_its_words(tmp_path):
    book = _book(tmp_path, "Quorvanthe met Zorblax by the sea. They talked for hours.")
    ch = book.chapters()[1]
    n = bn.add(book, _note(book, ch, "Zorblax by the sea"))
    places = bn.resolve(book, bn.load(book))
    p = places[n["id"]]
    assert p["linked"] and p["group"] == ch.title
    saved = bn.load(book)[0]["where"]
    sents = {s.id: s.text for s in bn._sentences(book, ch)}
    assert "Zorblax" in sents[saved["first"]]
    # the words now in another chapter (say, the book was re-added with chapters split differently)
    other = book.chapters()[2]
    ch.path.write_text(ch.path.read_text(encoding="utf-8").replace("Quorvanthe met Zorblax by the sea. ", ""),
                       encoding="utf-8")
    other.path.write_text(other.path.read_text(encoding="utf-8") + "\n\nQuorvanthe met Zorblax by the sea.\n",
                          encoding="utf-8")
    p = bn.resolve(book, bn.load(book))[n["id"]]
    assert p["linked"] and p["chapter"].path.stem == other.path.stem
    assert bn.load(book)[0]["where"]["chapter"] == other.path.stem


def test_unfound_notes_are_kept_unlinked(tmp_path):
    book = _book(tmp_path)
    n = bn.add(book, bn.new("words nowhere in it", "", "", "a paragraph with words nowhere in it",
                            {"in": "summary", "doc": "Summary"}))
    notes, places = bn.ordered(book)
    assert [x["id"] for x in notes] == [n["id"]]
    assert places[n["id"]]["group"] == "Unlinked" and not places[n["id"]]["linked"]


def test_summary_notes_group_after_the_book(tmp_path):
    from abridgeit import summary as sm
    book = _book(tmp_path, "Quorvanthe met Zorblax by the sea.")
    ch = book.chapters()[1]
    f = sm.folder(book)
    f.mkdir(parents=True, exist_ok=True)
    (f / "summary.json").write_text(json.dumps({"overview": "A tale of the great migration north."}),
                                    encoding="utf-8")
    s = bn.add(book, bn.new("the great migration", "A tale of ", " north.", "A tale of the great migration north.",
                            {"in": "summary", "doc": "Summary"}))
    b = bn.add(book, _note(book, ch, "Zorblax by the sea"))
    notes, places = bn.ordered(book)
    assert [x["id"] for x in notes] == [b["id"], s["id"]]
    assert places[s["id"]]["group"] == "From the summary" and places[s["id"]]["linked"]
    md = bn.markdown(book)
    assert md.startswith("# Notes on ")
    assert f"## {ch.title}" in md and "## From the summary" in md
    assert "A tale of **the great migration** north." in md


def test_explaining_sends_surroundings_and_saves_replies(tmp_path):
    book = _book(tmp_path, "Quorvanthe met Zorblax by the sea. They talked for hours.")
    ch = book.chapters()[1]
    n = bn.add(book, _note(book, ch, "Zorblax by the sea"))
    bn.update(book, n["id"], comment="Who is Zorblax?")
    notes, places = bn.ordered(book)
    prompt = bn.explain_prompt(book, notes, places)
    assert n["id"] in prompt and "They talked for hours." in prompt and "Who is Zorblax?" in prompt
    assert bn.apply_explanations(book, {"notes": [{"id": n["id"], "explanation": "A friend."}]}) == 1
    assert bn.load(book)[0]["ai"] == "A friend."


def test_what_making_again_would_touch(tmp_path):
    book = _book(tmp_path)
    for doc in ("Summary", "Brief"):
        bn.add(book, bn.new(doc, "", "", "", {"in": "summary", "doc": doc}))
    bn.add(book, bn.new("b", "", "", "", {"in": "bridge", "chapter": "c1", "keep": 60, "after": 3}))
    assert (bn.on_summary(book), bn.on_summary(book, "full"), bn.on_summary(book, "brief")) == (2, 1, 1)
    assert bn.on_bridges(book, {"c1": 60}) == 1
    assert bn.on_bridges(book, {"c1": 40, "c2": 60}) == 0
