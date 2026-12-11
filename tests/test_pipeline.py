"""Pipeline pieces that don't need audio models: text prep, locating by title, cut placement, plans."""
from pathlib import Path

from abridgeit.align import cut_between
from abridgeit.audio import AudioPart
from abridgeit.audiotools import Word
from abridgeit.locate import by_title, by_votes, by_words
from abridgeit.bookpass import rescale
from abridgeit.planner import _parse, check, repair
from abridgeit.styles import get as get_style
from abridgeit.textprep import chapter_sentences, norm_words


def test_sentences_keep_abbreviations_and_drop_footnotes():
    sents = chapter_sentences("## Chapter 1 The Collision\n\nIt ranked No. 1 says John A. Smith.2 Then it ended.")
    assert [s.text for s in sents] == ["Chapter 1 The Collision", "It ranked No. 1 says John A. Smith.",
                                       "Then it ended."]
    assert sents[0].kind == "heading"


def test_numbers_are_spoken():
    assert [w for w, _ in norm_words("In 1980, 45% of 3,000")] == \
        ["in", "nineteen", "eighty", "forty", "five", "percent", "of", "three", "thousand"]


def test_locate_by_title_includes_part_heading():
    f = Path("book.m4b")
    parts = [AudioPart(f, "Introduction", 0, 700), AudioPart(f, "Part 1: Why Is AI Alluring?", 700, 706),
             AudioPart(f, "Chapter 1: The Collision", 706, 2500), AudioPart(f, "Chapter 2: AI Gravity", 2500, 4600)]
    span = by_title("Chapter 1 The Collision", ["Part 1 Why Is AI Alluring?", "Chapter 1 The Collision"],
                    parts, [f])
    assert len(span) == 1 and span[0].start == 700 and span[0].end == 2500
    assert by_title("Contents", [], parts, [f]) is None


def test_locate_by_title_takes_every_part_of_a_split_chapter():
    """The Golden Road's M4B splits long chapters: "4. The Sea of Jewels… Part One", "… Part Two". Only Part One
    was taken, so the chapter's end was missing and the next chapters were looked for in the wrong place."""
    f = Path("book.m4b")
    parts = [AudioPart(f, "3. The Great King", 0, 100),
             AudioPart(f, "4. The Sea of Jewels: Exploring the Great Library of Nalanda Part One", 100, 200),
             AudioPart(f, "4. The Sea of Jewels: Exploring the Great Library of Nalanda Part Two", 200, 260),
             AudioPart(f, "5. The Fifth Concubine", 260, 400),
             AudioPart(f, "9. The Treasury of the Books of Wisdom Part One", 400, 450),
             AudioPart(f, "9. The Treasury of the Books of Wisdom (Part 2)", 450, 500),
             AudioPart(f, "10. Fruits of the Science of Numbers Part I", 500, 600),
             AudioPart(f, "10. Fruits of the Science of Numbers Part II", 600, 700)]
    span = lambda t: [(s.start, s.end) for s in by_title(t, [], parts, [f])]
    assert span("4 The Sea of Jewels Exploring the Great Library of Nalanda") == [(100, 260)]
    assert span("9 The Treasury of the Books of Wisdom") == [(400, 500)]
    assert span("10 Fruits of the Science of Numbers") == [(500, 700)]
    assert span("5 The Fifth Concubine") == [(260, 400)]
    assert by_title("Part One", [], [AudioPart(f, "Part One", 0, 9), AudioPart(f, "Part Two", 9, 20)], [f])         is not None                                         # a part named just that is still found


def test_locate_by_words():
    book = "the quick brown fox jumps over the lazy dog and then it runs far away into the woods".split()
    heard = [Word(w, 0, 100 + i, 100.5 + i) for i, w in
             enumerate("music intro the quick brown fox jumps over the lazy dog and then it runs far away into the woods credits".split())]
    span = by_words(book, heard, [500.0])
    assert span and span[0].start < 102 and span[0].end >= 119


def test_locate_by_words_with_whisper_style_words():
    """Whisper writes ' Quick,' with spaces, capitals, punctuation and digits; the book side is normalized."""
    from abridgeit.textprep import norm_words
    text = "The quick brown fox, in 1959, jumps over the lazy dog. And then it runs far away into the woods."
    book = [w for w, _ in norm_words(text)]
    raw = " Music. Intro. The quick brown fox, in 1959, jumps over the lazy dog. And then it runs far away into the woods. Credits."
    heard = [Word(" " + w, 3, 100 + i, 100.5 + i) for i, w in enumerate(raw.split())]
    span = by_words(book, heard, [0, 0, 0, 500.0])
    assert span and span[0].file == 3 and span[0].start < 103 and span[0].end >= 121


def test_cut_lands_in_pause():
    stop, resume = cut_between(10.0, 10.9, [(10.05, 10.85)])
    assert 10.05 <= stop <= 10.351 and 10.549 <= resume <= 10.85
    stop, resume = cut_between(10.0, 10.1, [])        # no pause: cut midway
    assert stop == resume == 10.05


def test_plan_parse():
    sents = chapter_sentences("One two three. Four five. Six seven eight nine.")
    ids, bridges = _parse('Sure! {"keep": [[0, 0], [2, 2]], "bridges": [{"after": 0, "text": "Skipped."}]}', sents)
    assert ids == {0, 2} and bridges == [{"after": 0, "text": "Skipped."}]


def _para(n_sent: int, words: int = 12) -> str:
    return " ".join(" ".join(["word"] * (words - 1)) + f" s{i}." for i in range(n_sent))


def test_repair_fills_tiny_cut_and_drops_stray_sentence():
    md = "# Title\n\n" + _para(6, 8) + "\n\n" + _para(6) + "\n\n" + _para(4)
    sents = chapter_sentences(md)                     # 0 heading, 1-6, 7-12, 13-16
    ids = {1, 2, 4, 5, 6} | {9} | {13, 14, 15, 16}     # S3 is a tiny cut; S9 is a lone stray sentence
    bridges = [{"after": 9, "text": "Skipped bits."}]
    new_ids, new_bridges = repair(sents, ids, bridges, get_style("Balanced"))
    assert 3 in new_ids and 0 in new_ids              # tiny cut filled, heading always kept
    assert 9 not in new_ids                            # stray sentence dropped
    assert new_bridges == [{"after": 6, "text": "Skipped bits."}]   # bridge re-anchored before the cut


def test_check_flags_picked_apart_paragraph_and_missing_bridge():
    md = _para(10, 20) + "\n\n" + _para(10, 20)
    sents = chapter_sentences(md)                     # 0-9, 10-19
    ids = set(range(0, 10)) | {10}                     # second paragraph keeps 1 of 10, rest cut without bridge
    issues = check(sents, ids, [], get_style("Balanced"), 55)
    assert any("P1 keeps only 1 of 10" in i for i in issues)
    assert any("has no bridge" in i for i in issues)
    assert not any("target" in i for i in issues)       # 11/20 sentences of equal length = 55%


def test_rescale_hits_overall_and_keeps_fixed():
    words = [1000, 4000, 4000, 1000]
    out = rescale(words, [100, 40, 40, 90], [True, False, False, False], 40)
    assert out[0] == 100
    overall = sum(w * p for w, p in zip(words, out)) / sum(words)
    assert abs(overall - 40) < 1.5


def _captured_prompt(monkeypatch, **kw):
    from abridgeit import planner
    from abridgeit.textprep import Sent
    seen = []

    def fake(prompt, *a, **k):
        seen.append(prompt)
        return '{"keep": [[0, 3]], "bridges": []}'
    monkeypatch.setattr(planner, "ask_claude", fake)
    sents = [Sent(0, 0, "heading", "Chapter 1"),
             *[Sent(i, 1, "para", f"Sentence number {i} has a few words in it.") for i in range(1, 8)]]
    planner.make_plan(sents, 50, get_style("Balanced"), "author", attempts=1, **kw)
    return seen[0]


def test_prompt_genres_and_instructions(monkeypatch):
    nf = _captured_prompt(monkeypatch)
    assert "nonfiction book" in nf and '"the author"' in nf and "READER'S OWN" not in nf
    fic = _captured_prompt(monkeypatch, genre="fiction", instructions="Keep every scene with the dog.")
    assert "fiction book" in fic and "half\n  of an exchange" in fic and '"the author"' not in fic
    assert "READER'S OWN INSTRUCTIONS" in fic and "Keep every scene with the dog." in fic
    assert "{" not in fic.split("Reply with JSON only:")[0]      # every slot was filled


def test_bridges_written_to_be_heard_or_read(monkeypatch):
    from abridgeit import summary
    heard = _captured_prompt(monkeypatch)
    assert "Bridges will also be read aloud" in heard and "and/or" in heard
    read = _captured_prompt(monkeypatch, listening=False)
    assert "read aloud" not in read and "{" not in read.split("Reply with JSON only:")[0]
    assert summary.listening_text(summary.Options()) == ""          # summaries made before the option
    assert "read aloud" in summary.listening_text(summary.Options(listening=True))
    # turning it on or off doesn't throw saved summary work away
    from abridgeit import planner
    prompt = "Write the recap.\nTHE READER'S OWN INSTRUCTIONS:\nBe brief.\n{}Reply with JSON."
    for rule in (summary.listening_text(summary.Options(listening=True)),
                 "\n" + planner.listening_rule("The recap and its notes (not the quoted excerpts)")):
        assert summary._key("part", prompt.format(rule), "m") == summary._key("part", prompt.format(""), "m")


def test_instructions_for_every_book(monkeypatch):
    from abridgeit import bookpass, planner
    only = _captured_prompt(monkeypatch, general_instructions="Keep all dialogue.")
    assert "READER'S OWN INSTRUCTIONS" in only and "Keep all dialogue." in only and "For every book" not in only
    both = _captured_prompt(monkeypatch, instructions="Cut the statistics.", general_instructions="Keep all dialogue.")
    assert both.index("For every book:\nKeep all dialogue.") < both.index("For this book") < both.index("Cut the statistics.")
    assert planner.reader_instructions("", "") == "" and planner.reader_instructions(" x ", "") == "x"
    assert "Keep all dialogue." in bookpass._instructions("", "Keep all dialogue.")
    assert bookpass._instructions("", "") == ""


def test_locate_by_words_end_notes_read_mid_chapter():
    """A chapter whose text ends with its notes, which the narrator reads where they're referenced:
    the chapter must still end where its last narrated words are, not at the note read mid-chapter."""
    import random
    rng = random.Random(1)
    vocab = [f"w{i}" for i in range(20000)]          # like prose: three-word runs rarely repeat
    body = [rng.choice(vocab) for _ in range(3000)]
    note = [rng.choice(vocab) for _ in range(120)]      # a footnote of a realistic length
    book = body + note                                  # the notes come last in the text
    spoken = body[:1500] + note + body[1500:] + "next chapter begins here".split() + body[:200]
    heard = [Word(w, 0, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(spoken)]
    span = by_words(book, heard, [len(spoken) * 0.4])
    end_of_body = (len(body) + len(note)) * 0.4
    assert span and abs(span[0].end - end_of_body) < 5


def test_stretch_between_neighbours_across_files():
    from abridgeit.pipeline import _stretch
    lengths = [600.0, 900.0, 300.0]
    assert [(s.file, s.start, s.end) for s in _stretch((0, 450.0), (2, 120.0), lengths)] == \
        [(0, 450.0, 600.0), (1, 0.0, 900.0), (2, 0.0, 120.0)]
    assert [(s.file, s.start, s.end) for s in _stretch((1, 10.0), (1, 70.0), lengths)] == [(1, 10.0, 70.0)]


def test_transcript_pieces_never_stand_in_for_another_file(tmp_path, monkeypatch):
    """Audio named 1.mp3, 2.mp3… : the 11th file (position 10) must not get 10.mp3's saved transcript."""
    import json
    import numpy as np
    from abridgeit import audiotools
    saved = [{"w": " Chapter", "file": 9, "start": 0.0, "end": 0.4}]
    (tmp_path / "10_0.00_1800.00_tiny.en.json").write_text(json.dumps(saved), encoding="utf-8")

    class Model:
        def transcribe(self, *a, **k):
            return iter([]), None

    monkeypatch.setattr(audiotools, "_model", lambda: Model())
    monkeypatch.setattr(audiotools, "decode", lambda *a, **k: np.zeros(16000, dtype=np.float32))
    assert audiotools.transcribe(tmp_path, tmp_path / "11.mp3", 10, 0.0, 1800.0) == []   # its own, not 10's
    again = audiotools.transcribe(tmp_path, tmp_path / "10.mp3", 3, 0.0, 1800.0)       # saved: read back
    assert [(w.w, w.file) for w in again] == [(" Chapter", 3)]                           # with today's position


def test_locate_by_votes_changed_opening_and_unread_ending():
    import random
    rng = random.Random(1)
    vocab = ["".join(rng.choice("abcdefghijklmnoprstuvw") for _ in range(rng.randint(3, 9))) for _ in range(3000)]
    words = lambda n: [rng.choice(vocab) for _ in range(n)]
    before, chapter, after = words(2000), words(1500), words(2000)
    book = words(300) + chapter + words(900)                  # an epigraph and notes nobody reads
    spoken = [w for w in chapter if rng.random() > 0.1]       # a tenth misheard or skipped
    heard = [Word(w, 0, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(before + spoken + after)]
    start, end = len(before) * 0.4, (len(before) + len(spoken)) * 0.4
    assert by_words(book, heard, [len(heard) * 0.4]) is None
    (seg,) = by_votes(book, heard, [len(heard) * 0.4])
    assert abs(seg.start - start) < 10 and abs(seg.end - end) < 10
    assert by_votes(words(1500), heard, [len(heard) * 0.4]) is None      # not in this audiobook


def test_unread_captions_are_left_out_of_matching():
    from abridgeit.align import without_unread_captions
    sents = chapter_sentences("The plain was dry for most of the year.\n\n"
                              "**XIV** Jade mosaic vase with a portrait head of the Maize God.\n\n"
                              "**2** Write down the three things you want most this year.")
    heard = [Word(w, 0, i, i + 0.5) for i, w in enumerate(
        "the plain was dry for most of the year two write down the three things you want most this year".split())]
    assert [s.para for s in without_unread_captions(sents, heard)] == [0, 2]


def test_export_finds_a_moved_passage():
    from types import SimpleNamespace as NS
    from pathlib import Path as P
    import tempfile
    from abridgeit.epub_export import _book_tokens
    moved = "This long closing passage is read before the box by the narrator."
    chunks = [NS(text="Opening words.\n\n"), NS(text="Boxed text here.\n\n" + moved)]
    with tempfile.TemporaryDirectory() as d:
        a, b = P(d, "1 A.md"), P(d, "2 B.md")
        a.write_text("Opening words.\n\n" + moved, encoding="utf-8")
        b.write_text("Boxed text here.", encoding="utf-8")
        toks = _book_tokens(NS(chapters=lambda: [NS(number="1", path=a), NS(number="2", path=b)]), chunks)
    assert [w for w, _, _ in toks] == "opening words boxed text here".split() + moved.lower().rstrip(".").split()
    assert {c for w, c, _ in toks[5:]} == {0}                  # still the first chapter's


def test_export_stays_in_step_past_a_passage_placed_elsewhere():
    from types import SimpleNamespace as NS
    from abridgeit.epub_export import _align
    import random
    rng = random.Random(2)
    vocab = [f"w{n}" for n in range(60)]                        # few words: chance three-word matches abound
    part = lambda n: [rng.choice(vocab) for _ in range(n)]
    a, plates, rest = part(800), part(700), part(6000)
    book = [(w, 0, i) for i, w in enumerate(a + plates + rest)]
    pages = [NS(word=w, owner=None) for w in a + rest + plates]
    _align(book, pages)
    right = sum(t.owner == (0, 1500 + k) for k, t in enumerate(pages[800:6800]))
    assert right > 5900


def test_cuts_around_lines_nobody_reads(monkeypatch):
    from types import SimpleNamespace as NS
    from abridgeit import align, audiotools, pipeline
    from abridgeit.audiotools import Word  # noqa: F401
    from abridgeit.store import Alignment, Segment, Sentence

    def no_aligner():
        raise RuntimeError
    monkeypatch.setattr(align, "CtcAligner", no_aligner)
    monkeypatch.setattr(audiotools, "decode", lambda *a: None)
    monkeypatch.setattr(audiotools, "pauses", lambda *a: [])
    sent = lambda i, t=None: Sentence(i, i, "x", "text", *((0, t, t + 9.0) if t is not None else (None,) * 3))
    al = Alignment(files=["a.mp3"], span=[Segment(0, 0.0, 60.0)],
                   sentences=[sent(0, 0.0), sent(1, 10.0), sent(2), sent(3), sent(4, 20.0), sent(5, 30.0)])
    book = NS(resolve_audio=lambda files: files)
    cuts = lambda keep: [(s.start, s.end) for s in pipeline.refine_cuts(book, al, keep)]
    assert cuts([[0, 2]]) == cuts([[0, 1]]) == cuts([[0, 3]])       # the unread lines change nothing
    assert cuts([[3, 5]]) == cuts([[4, 5]])
    assert cuts([[2, 3]]) == []


def test_heading_of_a_cut_section_goes_too():
    sec = lambda level, title: f"{'#' * level} {title}\n\n" + _para(8, 25) + "\n\n"
    md = "# Title\n\n" + _para(6) + "\n\n" + sec(2, "A") + sec(2, "B") + sec(3, "C")
    sents = chapter_sentences(md)       # 0 title, 1-6, 7 A, 8-15, 16 B, 17-24, 25 C, 26-33
    levels = {s.para: n for s, n in zip([s for s in sents if s.kind == "heading"], (1, 2, 2, 3))}
    style = get_style("Balanced")
    # everything after the opening is cut: one bridge covers it, and no heading is left on its own
    ids, br = repair(sents, set(range(7)), [{"after": 6, "text": "A, B and C."}], style, levels)
    assert ids == set(range(7)) and br == [{"after": 6, "text": "A, B and C."}]
    assert not any("has no bridge" in i for i in check(sents, ids, br, style, 10))
    # C is kept, so B (the section C is in) keeps its heading; A goes
    ids, _ = repair(sents, set(range(7)) | set(range(26, 34)), [], style, levels)
    assert {16, 25} <= ids and 7 not in ids
    # a section whose heading stays but whose start is cut keeps the bridge written before the heading
    ids, br = repair(sents, set(range(16)) | set(range(21, 25)), [{"after": 15, "text": "Start of B."}], style, levels)
    assert br == [{"after": 16, "text": "Start of B."}]


def test_a_cut_may_be_declared_not_to_need_a_bridge():
    sents = chapter_sentences(_para(10, 20) + "\n\n" + _para(10, 20))
    ids, br = _parse('{"keep": [[0, 9]], "bridges": [{"after": 9, "text": ""}]}', sents)
    ids, br = repair(sents, ids, br, get_style("Balanced"))
    assert not any("has no bridge" in i for i in check(sents, ids, br, get_style("Balanced"), 50))


def test_no_audio_mark(tmp_path):
    from types import SimpleNamespace as NS
    from abridgeit.store import Alignment, BookStore, Segment
    import pytest
    from abridgeit import pipeline
    book = NS(folder=tmp_path)
    book.store = BookStore(book)
    ch = NS(path=tmp_path / "9 Index.md", title="Index")
    book.store.save_alignment(ch, Alignment(["a.mp3"], [Segment(0, 0, 1)], []))
    book.store.set_no_audio([ch], True)
    assert book.store.no_audio(ch) and book.store.alignment(ch) is None
    with pytest.raises(pipeline.NotReady):
        pipeline.prepare_chapter(book, ch)
    book.store.set_no_audio([ch], False)
    assert book.store.alignment(ch) is not None            # the timing comes back


def test_unmatched_runs_finds_a_box_read_elsewhere():
    import random
    from abridgeit.audio_gaps import MIN_WORDS, unmatched_runs
    rng = random.Random(3)
    vocab = [f"w{n}" for n in range(400)]
    part = lambda n: [rng.choice(vocab) for _ in range(n)]
    a, box, b = part(900), part(300), part(900)
    heard = [w for w in a + b + box if rng.random() > 0.08]       # the box read at the end, some words misheard
    (run,) = unmatched_runs(a + box + b, heard)
    assert run[1] - run[0] > 250 and run[1] > len(heard) - 5
    assert unmatched_runs(a + box + b, [w for w in a + box + b if rng.random() > 0.08]) == []
    assert unmatched_runs(a + box + b, a + b) == []               # text nobody reads isn't unmatched audio
    assert MIN_WORDS < 300


def test_settings_windows_dont_load_the_speech_engine(tmp_path):
    import subprocess
    import sys
    import pytest
    from abridgeit import bridge_audio
    if bridge_audio.unavailable():
        pytest.skip("text-to-speech isn't installed")
    code = ("import sys; from pathlib import Path; from types import SimpleNamespace as NS\n"
            "from abridgeit import bridge_audio as b, pronounce; from abridgeit.settings import Settings\n"
            f"book = NS(folder=Path({str(tmp_path)!r}))\n"
            "pronounce.save(book, 'Nguyen', 'wIn'); assert pronounce.entries(book) == {'nguyen': '/wIn/'}\n"
            "pronounce.remove(book, 'Nguyen'); assert pronounce.entries(book) == {}\n"
            "b.voice_names(Settings()); assert 'abridgeit.speech.engines' not in sys.modules")
    subprocess.run([sys.executable, "-c", code], check=True)


def test_numbers_keep_their_ends_and_footnote_marks_go():
    sents = chapter_sentences("It cost $100,000 in all. The index rose 2.5 points, to 1,709 today.3 “Yes.”4 He left.12")
    text = " ".join(s.text for s in sents)
    assert "$100,000 in" in text and "2.5 points" in text and "1,709 today." in text
    assert "3" not in text and "”4" not in text and "12" not in text


def test_book_pass_leaves_out_no_audio_chapters(tmp_path, monkeypatch):
    import json
    import abridgeit.bookpass as bp
    from abridgeit.library import Book, import_paths
    from test_library import make_epub
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    ch1, ch2, ch3 = book.chapters()
    book.store.set_no_audio([ch3], True)
    prompts = []

    def fake(prompt, *a, **k):
        prompts.append(prompt)
        return json.dumps({"overall": 40, "chapters": [{"id": "C1", "keep": 30}, {"id": "C2", "keep": 50}]})
    monkeypatch.setattr(bp, "ask_claude", fake)
    bm = bp.propose_targets(book, 30, 50)
    assert ch3.title not in prompts[0] and ch1.title in prompts[0]
    assert set(bm["chapters"]) == {ch1.path.stem, ch2.path.stem}
    assert set(book.store.targets()) == {ch1.path.stem, ch2.path.stem}


def _passage(seed: int, n: int) -> str:
    import random
    vocab = ("cat dog tree river stone light house window garden kitten whisker tail paw meadow mouse bird "
             "night morning sun rain wind field fence road hill wall door bowl milk purr hunt sleep").split()
    r = random.Random(seed)
    return " ".join(r.choice(vocab) for _ in range(n)) + "."


def _heard(texts: list[str], t0: float = 0.0):
    from abridgeit.audiotools import Word
    out, t = [], t0
    for text in texts:
        for w in text.split():
            out.append(Word(" " + w, 0, t, t + 0.3))
            t += 0.4
    return out


def test_moved_passage_is_placed_where_it_is_read():
    from abridgeit.align import moved_passages
    from abridgeit.textprep import Sent
    a, box, c = _passage(1, 120), _passage(2, 100), _passage(3, 120)
    sents = [Sent(0, 0, "text", a), Sent(1, 1, "text", box), Sent(2, 2, "text", c)]
    # read in print order: nothing moves
    assert moved_passages(sents, _heard([a, box, c])) == ({}, 0)
    # the box read after the chapter: it's placed there, the rest isn't touched
    heard = _heard([a, c, box])
    moved, missed = moved_passages(sents, heard)
    assert set(moved) == {1} and missed == 0
    assert moved[1][1] >= heard[240].start - 0.5
    # a box that isn't read at all stays unplaced
    moved, missed = moved_passages(sents, _heard([a, c]))
    assert moved == {} and missed == 1


def test_kept_runs_split_around_moved_passages():
    from abridgeit.pipeline import _split_moved
    assert _split_moved(0, 9, set()) == [(0, 9)]
    assert _split_moved(0, 9, {4, 5, 6}) == [(0, 3), (4, 6), (7, 9)]
    assert _split_moved(4, 6, {4, 5, 6}) == [(4, 6)]


def test_a_chapter_matched_to_part_of_its_audio_is_offered_again(tmp_path):
    from types import SimpleNamespace as NS
    from abridgeit.pipeline import found_better
    from abridgeit.store import Alignment, Segment
    f = tmp_path / "book.m4b"
    parts = [AudioPart(f, "4. The Sea of Jewels Part One", 100, 200), AudioPart(f, "4. The Sea of Jewels Part Two", 200, 260),
             AudioPart(f, "5. The Fifth Concubine", 260, 400)]
    md = tmp_path / "ch.md"
    md.write_text("# 4 The Sea of Jewels\n\nText.\n", encoding="utf-8")
    saved = {}
    store = NS(alignment=lambda ch: saved.get("al"), versions=lambda ch: saved.get("versions", []))
    book = NS(store=store, audio_files=[f], file_ref=str)
    ch = NS(title="4 The Sea of Jewels", path=md)
    al = lambda a, b, how="title": Alignment([str(f)], [Segment(0, a, b)], [], "whisper-tiny.en", 0, how)
    saved["al"] = al(100, 200)                                # Part One alone
    assert found_better(book, ch, parts)
    saved["al"] = al(100, 262)                                # all of it (a little past: a box read at the end)
    assert not found_better(book, ch, parts)
    saved["al"] = al(40, 260, "neighbours")                   # found in the wrong place
    assert found_better(book, ch, parts)
    saved["versions"] = [40]                                  # abridged since: left alone
    assert not found_better(book, ch, parts)
    saved["versions"], saved["al"] = [], al(100, 200, "words")   # found some other way: the title wasn't used
    assert not found_better(book, ch, parts)


def test_bridges_introduce_names_and_a_nonfiction_glossary_says_which(monkeypatch, tmp_path):
    from abridgeit import glossary, store, summary as sm
    from test_summary import _book
    plain = _captured_prompt(monkeypatch)
    assert "Introduce names the reader hasn't met" in plain and "Watch for names too" in plain
    assert "NAMES TO INTRODUCE" not in plain

    book = _book(tmp_path)
    book.genre = "nonfiction"
    alpha, beta = book.chapters()[:2]
    e = lambda name, kind, where, s: {"name": name, "kind": kind, "def": "d", "at": [where, s]}
    store._write(sm.folder(book) / "terms.json", {"key": "glossary", "glossary": 1, "terms": [
        e("Zorvath", "person", alpha.path.stem, 9), e("Quellmark", "place", alpha.path.stem, 2),
        e("Brindle Pact", "work", beta.path.stem, 1)]})
    who = glossary.for_chapter(book, alpha)
    assert "Quellmark (place); Zorvath (person)" in who and "Brindle Pact" not in who    # this chapter's, in order
    told = _captured_prompt(monkeypatch, who=who)
    assert "NAMES TO INTRODUCE" in told and "{" not in told.split("Reply with JSON only:")[0]
    book.genre = "fiction"
    assert glossary.for_chapter(book, alpha) == ""                     # a novel's glossary knows the ending


def test_a_title_matched_chapter_takes_only_its_own_part_of_the_audio(tmp_path):
    import random
    from types import SimpleNamespace as NS
    from abridgeit.audiotools import Word
    from abridgeit.pipeline import _file_chunks, _own_part, swallows_others
    from abridgeit.store import Alignment, Segment
    rng = random.Random(5)
    vocab = ["".join(rng.choice("bcdfglmnprst") + rng.choice("aeiou") for _ in range(4)) for _ in range(600)]
    text = lambda n: [rng.choice(vocab) for _ in range(n)]
    opening, tale, extra = text(400), text(900), text(900)
    chapters = []
    for name, words in (("10 Rodents", opening), ("The Tale", tale)):
        p = tmp_path / f"{name}.md"
        p.write_text(" ".join(words) + ".", encoding="utf-8")
        chapters.append(NS(title=name, path=p))
    saved = {}
    book = NS(chapters=lambda: chapters, store=NS(alignment=lambda c: saved.get(c.title), versions=lambda c: []))
    body = chapter_sentences(" ".join(opening) + ".")
    listen = lambda ws: [Word(w, 0, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(ws)]
    own = lambda ws: _own_part(book, chapters[0], body, [Segment(0, 0.0, len(ws) * .4)], listen(ws), [len(ws) * .4], 1.0)

    ((part,), heard) = own(opening + tale)                  # the file also holds the next chapter
    assert part.start == 0 and abs(part.end - 160) < 3 and len(heard) < 410
    ((part,), _) = own(tale + opening)                      # ... or the one before
    assert abs(part.start - 360) < 3 and part.end == 520
    assert own(opening + extra) is None                     # text the EPUB doesn't print: still the chapter's
    assert own(opening) is None

    al = lambda a, b, how: Alignment(["x.mp3"], [Segment(0, a, b)], [], "whisper-tiny.en", 0, how)
    saved.update({"10 Rodents": al(0, 520, "title"), "The Tale": al(160, 520, "words")})
    assert swallows_others(book, chapters[0]) and not swallows_others(book, chapters[1])
    saved["10 Rodents"] = al(0, 160, "within")
    assert not swallows_others(book, chapters[0])

    assert [(s.start, s.end) for s in _file_chunks([Segment(0, 0.0, 4000.0)], [4000.0])] \
        == [(0.0, 1800.0), (1800.0, 3600.0), (3600.0, 4000.0)]
    assert len(_file_chunks([Segment(0, 10.0, 4000.0)], [4000.0])) == 1
