"""The deep summary's stages, with Claude's replies faked."""
import json
from types import SimpleNamespace as NS

import pytest

from abridgeit import summary as sm
from abridgeit.audiotools import Stopped
from abridgeit.library import Chapter
from abridgeit.store import BookStore


def _book(tmp_path):
    folder = tmp_path / "book"
    (folder / "chapters").mkdir(parents=True)
    for n, t in ((1, "Alpha"), (2, "Beta"), (3, "Index")):
        paras = "\n\n".join(" ".join(f"{t} sentence {p}-{k} says one plain thing about the subject here." for k in range(5))
                            for p in range(6))
        (folder / "chapters" / f"{n} {t}.md").write_text(f"# {t}\n\n{paras}\n", encoding="utf-8")
    book = NS(folder=folder, title="T", author="A", instructions="", display_title="T", audio_files=[],
              chapters=lambda: [Chapter(p) for p in sorted((folder / "chapters").glob("*.md"))])
    book.store = BookStore(book)
    return book


def _fake(calls):
    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0, json_reply=True):
        calls.append(purpose)
        if purpose.startswith("summary notes"):
            return json.dumps({"gist": f"About {chapter}.", "ideas": [
                {"name": "I", "explanation": "E", "support": ["S1-S2: x"], "limits": "", "passages": [[3, 5], ["S900", "S901"]]}]})
        if purpose.startswith("summary terms"):
            return json.dumps({"terms": []})
        if purpose.startswith("summary outline"):
            return json.dumps({"thesis": "Th", "takeaways": ["a"], "connections": "c", "concepts": [
                {"title": "One", "line": "l", "sources": ["C1.1", "C9.9"], "share": 50},
                {"title": "Two", "line": "l", "sources": ["C2.1", "C1.1"], "share": 50}]})
        return json.dumps({"body": [{"p": "He says “these words are not anywhere in it”."}, {"x": "C1:S3-S5"},
                                    {"x": "C2:S0-S2"}, {"x": "C7:S1"}]})
    return ask


def test_summary_is_made_from_the_authors_exact_words(tmp_path, monkeypatch):
    book, calls = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(calls))
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    s = sm.make(book, sm.Options())
    assert calls.count("summary notes") == 2                              # the index isn't read
    xs = [p["x"] for c in s["concepts"] for p in c["body"] if "x" in p]
    text = (book.folder / "chapters" / "1 Alpha.md").read_text(encoding="utf-8")
    assert xs[0]["text"].split("\n\n")[0] in text
    assert [x["chapter"] for x in xs] == ["1 Alpha", "2 Beta"]            # no passage twice, none invented
    assert xs[1]["first"] == 1                                             # the heading isn't quoted
    assert len(s["warnings"]) == 2                                         # a typed "quotation" is reported
    assert s["words"] > 0 and "> " in sm.markdown(book, s)

    calls.clear()                                                          # all of it is saved
    sm.make(book, sm.Options())
    assert calls == []
    sm.make(book, sm.Options(), fresh="writing")
    assert "summary notes" not in calls and calls.count("summary concept") == 2


def test_summary_carries_on_after_a_stop(tmp_path, monkeypatch):
    book, calls = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(calls))
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    with pytest.raises(Stopped):
        sm.make(book, sm.Options(), should_stop=lambda: len(calls) >= 1)
    assert sm.started(book) == 1 and not sm.exists(book)
    calls.clear()
    sm.make(book, sm.Options())
    assert calls.count("summary notes") == 1 and sm.exists(book)


def test_summary_asks_again_for_a_bad_reply(tmp_path, monkeypatch):
    book, calls = _book(tmp_path), []
    good = _fake(calls)
    first = [True]

    def ask(prompt, *a, **k):
        if first.pop() if first else False:
            return "sorry, no"
        return good(prompt, *a, **k)
    monkeypatch.setattr(sm, "ask_claude", ask)
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    sm.make(book, sm.Options())
    assert "summary notes (retry)" in calls


def test_narration_speaks_the_quotes_too_and_they_can_play_from_the_audiobook(tmp_path, monkeypatch):
    from pathlib import Path
    from abridgeit import summary_audio as sa
    from abridgeit.store import Segment
    book = _book(tmp_path)
    s = {"thesis": "One.\n\nTwo.", "takeaways": ["T"], "connections": "C.", "chapters": [{"title": "Alpha", "gist": "G."}],
         "concepts": [{"title": "Big", "line": "l", "body": [{"p": "Para."}, {"x": {"text": "Heard."}},
                                                             {"x": {"text": "Not heard."}}]}]}
    its = sa.items(s)
    assert [i.section for i in its] == sorted(i.section for i in its) and its[-1].section == 3
    sources = [([Path("book.m4b")], [Segment(0, 5, 9)]), ([], [])]
    assert sa.track(book, its, sources) is None
    d = sa.folder(book)
    d.mkdir(parents=True)
    made = {sa.text_id(i): {"file": f"{n}.flac", "seconds": 2.0} for n, i in enumerate(its) if i.excerpt != 0}
    for c in made.values():
        (d / c["file"]).touch()
    sm._write(sm.folder(book) / "speech.json", {"voice": "V", "clips": made})
    files, segments, owner = sa.track(book, its, sources)
    assert owner == list(range(len(its)))                                  # everything once, in order
    heard = next(n for n, i in enumerate(its) if i.excerpt == 0)
    assert files[segments[heard].file].name == "book.m4b" and segments[heard].start == 5
    # the voice reads every quote too; the audiobook fills in for one spoken before quotes were
    assert sa._to_speak(book, its) == its and sa.unspoken(book, its) == 1
    files, segments, _ = sa.track(book, its, sources, from_book=False)
    assert files[segments[heard].file].name == "book.m4b"
    made[sa.text_id(its[heard])] = {"file": "q.flac", "seconds": 3.0}
    (d / "q.flac").touch()
    sm._write(sm.folder(book) / "speech.json", {"voice": "V", "clips": made})
    assert sa.unspoken(book, its) == 0
    files, segments, _ = sa.track(book, its, sources, from_book=False)
    assert files[segments[heard].file].name == "q.flac" and segments[heard].end == 3.0
    files, segments, _ = sa.track(book, its, sources)                     # and back: from the audiobook
    assert files[segments[heard].file].name == "book.m4b"
    its[1].text = "Changed."                                               # never a clip made from other text
    assert sa.track(book, its, sources) is None


def test_sentence_starts_are_found_at_the_pauses(tmp_path):
    import numpy as np
    import soundfile as sf
    from abridgeit import summary_audio as sa
    rng = np.random.default_rng(1)
    sr, parts, at, want = 24000, [], 0.15, []
    texts = ["x" * n for n in (40, 90, 15, 70)]
    parts.append(np.zeros(int(.15 * sr)))
    for t in texts:
        want.append(at)
        half = len(t) / 15 / 2
        for piece in (rng.normal(0, .1, int(half * sr)), np.zeros(int(.15 * sr)), rng.normal(0, .1, int(half * sr)),
                      np.zeros(int(.5 * sr))):               # a comma's pause inside, a longer one after
            parts.append(piece)
            at += len(piece) / sr
    sf.write(tmp_path / "a.wav", np.concatenate(parts).astype("float32"), sr)
    got = sa.clip_sentences(tmp_path / "a.wav", texts)
    assert all(abs(a - b) < .05 for a, b in zip(got, want))


def test_styles_change_only_the_writing(tmp_path, monkeypatch):
    book, seen = _book(tmp_path), []
    fake = _fake([])

    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0, json_reply=True):
        seen.append((purpose, prompt))
        return "- Short sentences." if purpose == "summary style" else fake(prompt, model, purpose, chapter)
    monkeypatch.setattr(sm, "ask_claude", ask)
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    sm.make(book, sm.Options())
    assert not any("STYLE:" in p for _, p in seen)
    seen.clear()
    s = sm.make(book, sm.Options(style="match"))
    assert [p for p, _ in seen] == ["summary style", "summary outline", "summary concept", "summary concept",
                                     "summary terms"]
    assert all("- Short sentences." in p for _, p in seen[1:]) and s["options"]["style"] == "match"
    seen.clear()
    sm.make(book, sm.Options(style="match"))
    assert seen == []
    sm.make(book, sm.Options(style="simpler"))
    assert "summary notes" not in [p for p, _ in seen] and "more simply" in seen[-1][1]
    from abridgeit import summary_style as ss
    assert ss.copied("And then one two three four five came", ss.runs("zero one two three four five six", 5), 5) \
        == ["one two three four five"]


def test_brief_alone_then_full_then_from_full(tmp_path, monkeypatch):
    from abridgeit import summary_doc as sd
    book, seen = _book(tmp_path), []
    fake = _fake([])

    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0, json_reply=True):
        seen.append(purpose)
        if purpose.startswith("summary brief"):
            ref = "X1" if "\nX1  " in prompt else "C1:S3-S5"
            rows = [{"n": 1, "p": "One."}, {"n": 2, "p": "Two."}]
            return json.dumps({"concepts": rows if seen.count("summary brief") != 1 or "retry" in purpose else rows[:1],
                               "do": ["Act."], "excerpt": ref})
        return fake(prompt, model, purpose, chapter)
    monkeypatch.setattr(sm, "ask_claude", ask)
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    b = sm.make(book, sm.Options(), what="brief")
    assert "summary concept" not in seen and "summary brief (retry)" in seen      # a missing concept is asked for again
    assert sm.exists(book) and not sm.has_full(book) and sm.load(book) is None
    assert b["x"]["first"] == 3 and [c["p"] for c in b["concepts"]] == ["One.", "Two."]
    assert sd.brief(b, False)[-1].blocks[1].text == "Act."
    seen.clear()
    s = sm.make(book, sm.Options(), what="both")
    assert "summary notes" not in seen and "summary outline" not in seen          # expanding reads nothing again
    b2 = sm.load_brief(book)
    assert b2["x"]["text"] == s["concepts"][0]["body"][1]["x"]["text"]
    assert [x.href for x in sd.brief(b2, True)[2].blocks[1:]] == ["full:c1", "full:c2"]
    seen.clear()
    sm.make(book, sm.Options(), what="brief")
    assert seen == []
    sm.make(book, sm.Options(), what="full")
    assert sm.load_brief(book) is None                                            # it was of the summary before


def test_key_terms(tmp_path, monkeypatch):
    from abridgeit import summary_audio as sa, summary_doc as sd
    book, fake, fail = _book(tmp_path), _fake([]), []

    def ask(prompt, model="", purpose="", chapter="", log=None, timeout=0, json_reply=True):
        if purpose.startswith("summary terms"):
            if fail:
                raise RuntimeError("limit")
            return json.dumps({"terms": [{"name": "Beta sentence", "def": "d2", "concept": 9, "core": False},
                                         {"name": "Alpha sentences", "def": "d1", "concept": 1, "core": True},
                                         {"name": "Nowhere", "def": "d", "concept": 1, "core": True}]})
        return fake(prompt, model, purpose, chapter)
    monkeypatch.setattr(sm, "ask_claude", ask)
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    s = sm.make(book, sm.Options())
    terms = sm.load_terms(book)
    assert [t["name"] for t in terms] == ["Alpha sentences", "Beta sentence"]       # only the book's own words
    assert terms[0]["at"][0] == "1 Alpha" and terms[1]["concept"] is None
    doc = sd.ideas(s, terms)
    assert sa.flatten(doc) and [i.text for i in sa.flatten(doc)] == [i.text for i in sa.items(s)]   # not read aloud
    assert [x.title for x in doc][-2:] == ["Key terms", "Chapter by chapter"]
    assert len(sd._terms(terms, s["concepts"], True)[0].blocks) == 2               # the brief: only the core ones
    fail.append(1)
    sm.make(book, sm.Options(instructions="new"))                                  # the summary doesn't depend on them
    assert sm.load_terms(book) is None and sm.has_full(book)


def test_a_terms_definition_is_found():
    from types import SimpleNamespace as N
    body = [N(id=i, kind="text", text=t) for i, t in enumerate(
        ["Containment matters here.", "Nobody knows.", "By containment I mean control.", "Containment is hard."])]
    assert sm._defined("containment", {"a": body}) == ["a", 2]
    assert sm._defined("Containments (control)", {"a": body[1:2]}) is None
    assert sm._defined("nobody", {"a": body}) == ["a", 1]


def test_a_voice_that_times_its_words_says_where_the_summarys_sentences_start(tmp_path, monkeypatch):
    import numpy as np
    from types import SimpleNamespace as NS
    pytest.importorskip("soundfile")
    import abridgeit.speech.engines as engines
    from abridgeit import summary_audio as sa
    from abridgeit.bridge_audio import SR
    from abridgeit.library import Book, import_paths
    from abridgeit.settings import Settings
    from test_library import make_epub
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    spoken = []

    class Timed:                       # each sentence 0.1 s a word, a long pause inside it, a short one after
        def __init__(self, *_):
            pass

        def speak(self, text):
            spoken.append([text])
            return np.full(int(len(text.split()) * 0.1 * SR), 0.05, np.float32)

        def speak_timed(self, sentences):
            spoken.append(sentences)
            parts, spans, at = [], [], 0.0
            for s in sentences:
                half = np.full(int(len(s.split()) * 0.05 * SR), 0.05, np.float32)
                parts += [half, np.zeros(int(0.7 * SR), np.float32), half, np.zeros(int(0.2 * SR), np.float32)]
                spans.append((at, at + len(s.split()) * 0.1 + 0.7))
                at += len(s.split()) * 0.1 + 0.9
            return np.concatenate(parts), spans

    monkeypatch.setattr(engines, "make_speaker", Timed)
    monkeypatch.setattr(engines, "engine_info", lambda _e: NS(word_timings=True))
    para = sa.Item("para", "The first one is here. A second, longer one is there too. Third", 0)
    its = [sa.Item("heading", "Ideas", 0), para]
    sa.generate(book, Settings(), its=its)
    assert spoken == [["Ideas."], ["The first one is here.", "A second, longer one is there too.", "Third."]]
    clip = sa.folder(book) / sa._manifest(book)["clips"][sa.text_id(para)]["file"]
    starts = sa.clip_sentences(clip, sa.split_sentences(para.text))
    assert starts == pytest.approx([0.15, 0.15 + 1.4, 0.15 + 1.4 + 1.6], abs=0.01)
    spoken.clear()
    sa.generate(book, Settings(), its=its)
    assert spoken == []                                                    # kept, with its timings


def test_reading_a_summary_counts_as_reading_the_book(tmp_path, monkeypatch):
    import os
    import time
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui.summary_view import SummaryWindow
    from abridgeit.settings import Settings
    app = QApplication.instance() or QApplication([])
    book, calls = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(calls))
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    sm.make(book, sm.Options())
    book.epub = None
    assert book.store.last_played() == 0
    w = SummaryWindow(Settings())
    w.open_book(book)
    assert time.time() - book.store.last_played() < 5
    state = book.store._state()
    state["last_played"] = 1
    book.store._save_state(state)
    w._save_place()                                                         # scrolling through it, too
    assert book.store.last_played() > 1
    w.close()
    app.processEvents()


def test_a_voice_without_word_times_has_its_sentences_timed_by_what_whisper_hears(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    from abridgeit import audiotools, summary_audio as sa
    sr = 16000
    tone = lambda s: 0.3 * np.sin(np.arange(int(s * sr)) * 0.2).astype(np.float32)
    hush = lambda s: np.zeros(int(s * sr), np.float32)
    # a pause inside the first sentence, longer than the ones between sentences
    audio = np.concatenate([hush(0.15), tone(1.0), hush(0.6), tone(1.2), hush(0.3), tone(1.0), hush(0.3), tone(0.5),
                            hush(0.5)])
    clip = tmp_path / "c.flac"
    sf.write(clip, audio, sr)
    texts = ["First one, said slowly — with a pause.", "Second one here.", "Third."]
    words = [("First", .15), ("one,", .4), ("said", .7), ("slowly", .9), ("with", 1.75), ("a", 2.0), ("pause.", 2.4),
             ("Second", 3.27), ("one", 3.6), ("here.", 3.9), ("Third.", 4.6)]
    seg = NS(words=[NS(word=w, start=t, end=t + 0.25) for w, t in words])
    monkeypatch.setattr(audiotools, "_model", lambda: NS(transcribe=lambda *a, **k: ([seg], None)))
    monkeypatch.setattr(audiotools, "decode", lambda path, a, b, sr=sr: sf.read(path, dtype="float32")[0])
    starts = sa.heard_starts(clip, texts)
    assert starts[1:] == [3.25, 4.55]                    # moved to where the speech starts again
    seg.words = seg.words[:3]                           # most of it not heard: the pauses decide
    assert sa.heard_starts(clip, texts) == []


def test_a_double_clicked_word_finds_the_key_term_its_part_of():
    terms = [{"name": "Mandate of Heaven", "def": "m"}, {"name": "Golden Road", "def": "g"}, {"name": "Road", "def": "r"},
             {"name": "stupa", "def": "s"}, {"name": "Esoteric Buddhism (Vajrayana)", "def": "e"}]

    def at(text, word):
        a = text.index(word)
        return (sm.term_at(terms, text, a, a + len(word)) or {}).get("def")
    assert at("He held the Mandate of Heaven firmly.", "Heaven") == "m"
    assert at("the mandate was his", "mandate") is None                  # only the whole term
    assert at("along the golden road east", "road") == "g"               # the longest term round it
    assert at("a long road", "road") == "r"
    assert at("many stupas stood", "stupas") == "s" and at("Indra’s stupa’s dome", "stupa’s") == "s"
    assert at("a stupendous view", "stupendous") is None
    assert at("Esoteric Buddhism spread", "Buddhism") == "e"             # (an aside in the name isn't needed)
    assert sm.term_at(None, "road", 0, 4) is None
