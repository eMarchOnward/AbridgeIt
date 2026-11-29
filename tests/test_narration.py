"""AbridgeIt's own narration for EPUB-only books, with a fake voice (0.1 s per word)."""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("epub2tts_kokoro")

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
    import epub2tts_kokoro.engines as engines
    monkeypatch.setattr(engines, "make_speaker", FakeSpeaker)
    FakeSpeaker.calls = 0
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    return Book.load(next(root.iterdir()))


def test_narrate_full_then_abridged(book):
    s = Settings()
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
