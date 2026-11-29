"""The story recap's stages, with Claude's replies faked."""
import json
import re
from types import SimpleNamespace as NS

import pytest

from abridgeit import recap as rc, summary as sm, summary_audio as sa, summary_doc as sd
from abridgeit.audiotools import Stopped
from abridgeit.library import Chapter
from abridgeit.store import BookStore

NAMES = ["Anna", "Boris", "Clara", "Dmitri"]


@pytest.fixture(autouse=True)
def _apart(monkeypatch):
    monkeypatch.setattr(rc, "TOGETHER", 0)


def _book(tmp_path):
    (tmp_path / "chapters").mkdir()
    for n, who in enumerate(NAMES, 1):
        paras = "\n\n".join(" ".join(f"{who} walked to the {who.lower()}house on day {p}{k} and said very little."
                                     for k in range(4)) for p in range(6))
        (tmp_path / "chapters" / f"{n} Chapter {n}.md").write_text(f"# Chapter {n}\n\n{paras}\n", encoding="utf-8")
    book = NS(folder=tmp_path, title="Secret Title", author="Famous Author", instructions="", display_title="T", epub=None,
              audio_files=[], genre="fiction",
              chapters=lambda: [Chapter(p) for p in sorted((tmp_path / "chapters").glob("*.md"))])
    book.store = BookStore(book)
    return book


def _fake(prompts, leak=None, stop_at=None):
    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0):
        prompts.append((purpose, prompt))
        if purpose == "recap whole":
            return json.dumps({"stands": ["End."], "arcs": [{"title": "All", "body": [{"p": "x"}, {"x": "P2"}, {"x": "P9"}]}],
                               "characters": [{"name": "Anna", "who": "w", "end": "e"}], "open": ["o"]})
        n = int(chapter.split()[0])
        if stop_at == n:
            raise Stopped()
        d = {"story": True, "line": f"Part {n} line.", "recap": [f"Part {n} happens."], "so_far": [f"So far {n}."],
             "characters": [{"name": NAMES[n - 1], "who": f"someone met in part {n}", "last": "walking"}], "scene": [3, 5]}
        if n == 2:
            d["characters"].append({"id": "C1", "name": "Anna", "who": "someone changed in part 2"})
            d["threads"] = [{"text": "Who built the house?", "status": "open"}]
        if n == 3:
            d["same"] = [{"a": "C1", "b": "C2", "how": "they confess"}, {"a": "C1", "b": "C77", "how": "?"}]
            d["threads"] = [{"id": "Q1", "text": "Who built the house?", "status": "resolved", "note": "Clara"}]
        if leak and n == 1:
            d["recap"] = ["Anna walks. Later the traitor Dmitri will come. She rests."]
        return json.dumps(d)
    return ask


def test_each_part_is_written_from_what_came_before_only(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(prompts))
    s = rc.make(book, sm.Options())
    for n, (purpose, prompt) in enumerate(prompts[:4], 1):
        assert all(x not in prompt for x in NAMES[n:]), f"part {n} saw later text"
        assert "Secret Title" not in prompt and "Famous" not in prompt
    assert "someone changed in part 2" in prompts[2][1]
    prompts.clear()
    rc.make(book, sm.Options())
    assert prompts == []                                                    # all saved

    def shown(n):
        return " ".join(b.spoken() for sec in sd.story(s, n) for b in sec.blocks) + " ".join(x.title for x in sd.story(s, n))
    for n in range(0, 5):
        assert all(x not in shown(n) for x in NAMES[n:])
        assert all(f"art {k}" not in shown(n) for k in range(n + 1, 5))
    assert "met in part 1" in shown(1) and "changed in part 2" in shown(2)
    assert "confess" not in shown(2) and "confess" in shown(3)              # an identity is known once revealed
    assert "Clara" not in shown(2) and rc.state(s["parts"], 3)["threads"]["Q1"]["status"] == "settled"
    assert len(s["parts"][2]["same"]) == 1
    assert [b.kind for b in sd.whole(s)[1].blocks] == ["h", "p", "x"]       # only scenes that exist
    assert sa.flatten(sd.story(s, 4))[0].kind == "heading"


def test_names_from_later_on_are_taken_out(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(prompts, leak=True))
    s = rc.make(book, sm.Options())
    assert prompts[1][0] == "recap part (names)"                            # asked again first
    assert s["parts"][0]["recap"] == ["Anna walks. She rests."] and s["removed"] == 1


def test_stopping_keeps_parts_and_place_is_found(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(prompts, stop_at=3))
    with pytest.raises(Stopped):
        rc.make(book, sm.Options())
    assert not sm.exists(book)
    prompts.clear()
    monkeypatch.setattr(sm, "ask_claude", _fake(prompts))
    s = rc.make(book, sm.Options())
    assert len(prompts) == 3                                                # parts 3 and 4, and the recap
    assert rc.find_words(book, s, "Clara walked to the clarahouse") == 2    # reading part 3: two are finished
    assert rc.find_words(book, s, "nowhere to be found here") is None
    assert rc.through(book, s) is None
    rc.set_through(book, 4, True)
    assert rc.finished(book, s)
    rc.set_through(book, 2, False)
    assert rc.through(book, s) == 2 and not rc.finished(book, s)


def test_long_chapters_are_divided_at_scene_breaks(monkeypatch):
    body = [NS(id=i, para=i, kind="text", text=f"Paragraph {i} " + "word " * 98) for i in range(150)]
    starts = {rc._norm(body[i].text)[:40] for i in (44, 47, 103)}
    assert rc._divide(body, starts) == [(0, 46), (47, 102), (103, 149)]
    assert len(rc._divide(body, set())) == 3 and rc._divide(body[:70], starts) == [(0, 69)]


def test_short_chapters_are_read_together(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(rc, "TOGETHER", 600)                                # two of the 260-word chapters
    real = _fake(prompts)
    monkeypatch.setattr(sm, "ask_claude", real)
    s = rc.make(book, sm.Options())
    assert [len(p["place"]["pieces"]) for p in s["parts"]] == [2, 2]
    assert "Boris" in prompts[0][1] and "Clara" not in prompts[0][1]
    ids = [int(x) for x in re.findall(r"\(S(\d+)\)", prompts[0][1].split("=== THIS PART")[1])]
    assert ids == list(range(len(ids)))                                     # numbered straight through
    assert s["parts"][0]["title"] == "Chapter 1 – Chapter 2"
    assert rc.find_words(book, s, "Boris walked to the borishouse") == 0
    assert rc.find_words(book, s, "Dmitri walked to the dmitri") == 1
    st = book.store._state()
    st.update(last_chapter="3 Chapter 3", last_fraction=1.0)
    book.store._save_state(st)
    assert rc.from_player(book, s) == 1
    n = len(rc._sents(book.chapters()[0]))
    p = rc.divide(book)[0][0]
    body, origin = rc._renumbered(p, rc.divide(book)[1])
    assert origin[n] == ("2 Chapter 2", 0)


def test_no_part_is_longer_than_the_limit():
    from abridgeit.divide import even_cuts
    for words, allowed in (([100] * 400, []), ([7000, 7000, 7000], [1, 2]), ([50] * 900, list(range(5, 900, 300)))):
        edges = [0, *even_cuts(words, allowed, set()), len(words)]
        assert all(sum(words[a:b]) <= 7500 for a, b in zip(edges, edges[1:]))


def test_a_brief_recap_shows_nothing_later(tmp_path, monkeypatch):
    book, prompts = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(prompts))
    s = rc.make(book, sm.Options())
    n_calls = len(prompts)
    for n in range(5):
        text = " ".join(b.spoken() + b.lead for sec in sd.story_brief(s, n) for b in sec.blocks)
        assert all(x not in text for x in NAMES[n:]) and all(f"art {k}" not in text for k in range(n + 1, 5))
    assert "Part 3 line." in text and sd.whole_brief(s)[1].blocks[1].lead == "Anna" and len(prompts) == n_calls
