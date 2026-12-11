"""AbridgeIt's own narration for EPUB-only books, with a fake voice (0.1 s per word)."""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("soundfile")

from abridgeit import narration
from abridgeit.library import Book, import_paths
from abridgeit.settings import Settings
from abridgeit.store import Bridge, Version

from test_library import make_epub


class FakeSpeaker:
    calls = 0

    def __init__(self, *_):
        pass

    def speak(self, text):
        FakeSpeaker.calls += 1
        return np.full(int(len(text.split()) * 0.1 * narration.SR), 0.05, dtype=np.float32)


@pytest.fixture
def book(tmp_path, monkeypatch):
    import abridgeit.speech.engines as engines
    monkeypatch.setattr(engines, "make_speaker", FakeSpeaker)
    FakeSpeaker.calls = 0
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    return Book.load(next(root.iterdir()))


def test_narrate_full_then_abridged(book):
    s = Settings(narrator_voice={"paragraphs": False})          # a sentence at a time: exact times
    ch = book.chapters()[1]
    assert not book.audio_files and narration.narrated(book, ch) == ""

    al = narration.narrate_chapter(book, ch, "full", s)
    timed = [x for x in al.sentences if x.start is not None]
    assert len(timed) == len(al.sentences) == 13                 # heading + 12 sentences
    assert all(a.end <= b.start for a, b in zip(timed, timed[1:]))  # in order, with pauses between
    assert narration.narrated(book, ch) == "full"
    assert book.store.audio_paths(al)[0].exists()
    assert al.span[0].end == pytest.approx(timed[-1].end + 0.5, abs=0.05)
    calls = FakeSpeaker.calls

    narration.narrate_chapter(book, ch, "full", s)                 # nothing changed: all reused
    assert FakeSpeaker.calls == calls

    # an abridged version gets exact stretches of the narration to play
    book.store.save_version(ch, Version(40, [[0, 3], [7, 8]], [Bridge(3, "Things happen.")], []), "")
    narration.narrate_chapter(book, ch, "full", s)
    v = book.store.version(ch, 40)
    by_id = {x.id: x for x in book.store.alignment(ch).sentences}
    assert len(v.segments) == 2
    assert v.segments[0].start <= by_id[0].start and v.segments[0].end >= by_id[3].end
    assert v.segments[1].start <= by_id[7].start and v.segments[1].end < by_id[9].start

    al = narration.narrate_chapter(book, ch, "abridged", s)        # kept sentences only
    assert narration.narrated(book, ch) == "abridged"
    assert {x.id for x in al.sentences if x.start is not None} == {0, 1, 2, 3, 7, 8}
    assert FakeSpeaker.calls == calls                              # all were already spoken


def test_segments_from_times_skip_unnarrated():
    from abridgeit.store import Alignment, Segment, Sentence
    al = Alignment(["n.flac"], [Segment(0, 0, 10)],
                   [Sentence(0, 0, "a", "text", 0, 0.0, 1.0), Sentence(1, 0, "b", "text", None, None, None),
                    Sentence(2, 0, "c", "text", 0, 2.0, 3.0)])
    segs = narration.segments_from_times(al, [[0, 2]])
    assert len(segs) == 1 and segs[0].start == 0.0 and segs[0].end == pytest.approx(3.25)


class PausingSpeaker(FakeSpeaker):
    """Speaks each sentence of a piece (0.1 s a word) with a 0.4 s pause between them, as voices do."""
    pieces: list[str] = []

    def speak(self, text):
        import re
        PausingSpeaker.pieces.append(text)
        out = []
        for i, sentence in enumerate(x for x in re.split(r"(?<=[.!?])\s+", text) if x):
            if i:
                out.append(np.zeros(int(0.4 * narration.SR), np.float32))
            out.append(np.full(int(len(sentence.split()) * 0.1 * narration.SR), 0.05, dtype=np.float32))
        return np.concatenate(out)


def test_narrate_a_paragraph_at_a_time(book, monkeypatch):
    import abridgeit.speech.engines as engines
    monkeypatch.setattr(engines, "make_speaker", PausingSpeaker)
    PausingSpeaker.pieces = []
    s = Settings(narrator_voice={"paragraphs": True, "piece_chars": 1000})
    ch = book.chapters()[1]
    al = narration.narrate_chapter(book, ch, "full", s)
    timed = [x for x in al.sentences if x.start is not None]
    assert len(timed) == 13
    assert len(PausingSpeaker.pieces) < 13                          # sentences spoken together
    assert all(a.end <= b.start for a, b in zip(timed, timed[1:]))
    for x in timed:                                                 # each sentence found where it was said
        words = len(x.text.split()) if x.kind != "heading" else None
        if words:
            assert x.end - x.start == pytest.approx(words * 0.1, abs=0.05)
    # an abridged stretch stops before the next sentence, even with them close together
    book.store.save_version(ch, Version(40, [[0, 3], [7, 8]], [Bridge(3, "Things happen.")], []), "")
    narration.narrate_chapter(book, ch, "full", s)
    v = book.store.version(ch, 40)
    by_id = {x.id: x for x in book.store.alignment(ch).sentences}
    assert v.segments[1].start <= by_id[7].start and by_id[8].end <= v.segments[1].end < by_id[9].start


def test_pieces_join_short_paragraphs_and_split_long_ones():
    from types import SimpleNamespace as S
    from abridgeit.pieces import pieces
    sents = [S(id=0, para=0, kind="heading")] + [S(id=i, para=1 + (i - 1) // 2, kind="text") for i in range(1, 7)]
    sents += [S(id=i, para=9, kind="text") for i in range(7, 15)]          # one long paragraph
    sizes = {s.id: 60 for s in sents}
    got = [[s.id for s in g] for g in pieces(sents, sizes, cap=300)]
    assert got[0] == [0]                                            # the heading on its own
    assert got[1] == [1, 2, 3, 4]                                   # short paragraphs joined, up to the cap
    assert got[-2:] == [[7, 8, 9, 10], [11, 12, 13, 14]]            # 480 characters: two even pieces
    # nothing crosses a cut
    cut = [s for s in sents if s.id != 3]
    assert all(not ({2, 4} <= {s.id for s in g}) for g in pieces(cut, sizes, cap=300))


class TimedSpeaker(PausingSpeaker):
    """Like Edge: says when each sentence was spoken. Its pauses mislead (a long one inside each sentence, a
    short one between them), so only the timings place the sentences right."""
    groups: list[list[str]] = []

    def speak_timed_many(self, groups):
        out = []
        for g in groups:
            TimedSpeaker.groups.append(g)
            parts, spans, at = [], [], 0.0
            for i, sentence in enumerate(g):
                if i:
                    parts.append(np.zeros(int(0.15 * narration.SR), np.float32))
                    at += 0.15
                n = len(sentence.split())
                half = np.full(int(n * 0.05 * narration.SR), 0.05, dtype=np.float32)
                parts += [half, np.zeros(int(0.6 * narration.SR), np.float32), half]
                spans.append((at, at + n * 0.1 + 0.6))
                at += n * 0.1 + 0.6
            out.append((np.concatenate(parts), spans))
        return out


def test_a_voice_that_times_its_words_places_the_sentences(book, monkeypatch):
    import abridgeit.speech.engines as engines
    from types import SimpleNamespace as NS
    monkeypatch.setattr(engines, "make_speaker", PausingSpeaker)
    PausingSpeaker.pieces, TimedSpeaker.groups = [], []
    s = Settings(narrator_voice={"paragraphs": True, "piece_chars": 1000})
    ch = book.chapters()[1]
    narration.narrate_chapter(book, ch, "full", s)                  # made before the voice gave timings
    monkeypatch.setattr(engines, "make_speaker", TimedSpeaker)
    monkeypatch.setattr(engines, "engine_info", lambda _e: NS(word_timings=True))
    al = narration.narrate_chapter(book, ch, "full", s)
    assert TimedSpeaker.groups                                      # untimed pieces spoken again, timed
    timed = [x for x in al.sentences if x.start is not None]
    assert len(timed) == 13
    for x in timed:
        if x.kind != "heading":
            assert x.end - x.start == pytest.approx(len(x.text.split()) * 0.1 + 0.6, abs=0.05)
    assert all(a.end <= b.start for a, b in zip(timed, timed[1:]))
    TimedSpeaker.groups = []
    again = narration.narrate_chapter(book, ch, "full", s)
    assert not TimedSpeaker.groups                                  # the cuts are kept with the pieces
    assert [(x.start, x.end) for x in again.sentences] == [(x.start, x.end) for x in al.sentences]


def test_timed_cuts():
    sr = narration.SR
    assert narration._timed_cuts([(0.0, 1.0), (1.4, 2.0)], 3 * sr) == [round(1.2 * sr)]
    assert narration._timed_cuts([(0.0, 1.0), None], sr) is None
    assert narration._timed_cuts([(0.0, 1.0)], sr) is None
    assert narration._timed_cuts([(0.0, 2.0), (1.5, 3.0)], 10 * sr) == [2 * sr]     # overlapping: at the end


def test_a_poem_or_quotation_ends_with_a_pause():
    from abridgeit.pieces import pieces, set_off
    from abridgeit.textprep import chapter_sentences
    prose = "Mitochondrial DNA too can be revealing, particularly for very ancient patterns. " * 3
    md = "\n\n".join(["# One", prose, "*What is a woman that you forsake her*,", "*And the hearth-fire*",
                      "*To go with the old grey Widow-maker?*", "RUDYARD KIPLING", "“Harp Song”", prose, prose,
                      "She said:", "“It was like family.”", prose])
    sents = chapter_sentences(md)
    marks, breaks = set_off(sents)
    text = {s.id: s.text for s in sents}
    assert [(text[i], m) for i, m in marks.items()] == [
        ("*What is a woman that you forsake her*,", ","), ("*And the hearth-fire*", ","),
        ("RUDYARD KIPLING", "."), ("“Harp Song”", ".")]
    last = {s.para: s.text for s in sents}
    assert [last[p] for p in sorted(breaks)] == ["“Harp Song”", "“It was like family.”"]
    for g in pieces(sents, {s.id: len(s.text) for s in sents}, 1000, breaks):
        assert not any(a.para in breaks and b.para != a.para for a, b in zip(g, g[1:]))

    # ordinary paragraphs, dialogue, and a paragraph broken in mid-sentence are left alone
    plain = "\n\n".join([prose, "“Yes.”", "“No—”", "She left.", prose.strip()[:-1] + " and", "then he went. " + prose])
    assert set_off(chapter_sentences(plain)) == ({}, set())


def test_narration_pauses_after_a_set_off_passage(book, monkeypatch):
    import abridgeit.speech.engines as engines
    spoken = []

    class Recorder(PausingSpeaker):
        def speak(self, text):
            spoken.append(text)
            return super().speak(text)

    monkeypatch.setattr(engines, "make_speaker", Recorder)
    ch = book.chapters()[1]
    prose = "It was a long day by the sea. " * 10
    ch.path.write_text(f"# One\n\n{prose}\n\nA line of verse\n\nRUDYARD KIPLING\n\nWarm words here. {prose}", encoding="utf-8")
    al = narration.narrate_chapter(book, ch, "full", Settings(narrator_voice={"paragraphs": True}))
    assert "A line of verse, RUDYARD KIPLING." in spoken
    at = {s.text: s for s in al.sentences}
    assert at["Warm words here."].start - at["RUDYARD KIPLING"].end >= narration.SET_OFF_AFTER - 0.02
