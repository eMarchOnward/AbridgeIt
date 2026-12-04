"""Spoken-bridge bookkeeping: clips are reused, never played for changed text, and go with their version.
Speech itself is faked, so these run without Kokoro."""
from __future__ import annotations

import numpy as np
import pytest

from abridgeit import bridge_audio
from abridgeit.library import Book, Chapter
from abridgeit.settings import Settings
from abridgeit.store import Bridge, Segment, Version

pytest.importorskip("soundfile")


@pytest.fixture
def book(tmp_path, monkeypatch):
    b = Book(tmp_path / "Book")
    (b.folder / "chapters").mkdir(parents=True)
    (b.folder / "chapters" / "01 One.md").write_text("# One\n\nText.", encoding="utf-8")
    calls = []

    def fake_speak(settings, text):
        calls.append(text)
        return np.full(bridge_audio.SR, 0.1, dtype=np.float32)       # one second of "speech"

    monkeypatch.setattr(bridge_audio, "speak", lambda settings, text, profile=None, forms=None: fake_speak(settings, text))
    monkeypatch.setattr(bridge_audio, "settings_key", lambda s, p=None: f"key-{(p or {}).get('voice', s.tts_voice)}")
    b.calls = calls
    return b


def _version(book: Book, ch: Chapter, texts: list[str]) -> None:
    v = Version(40, [[0, 1]], [Bridge(i * 5 - 1, t) for i, t in enumerate(texts)], [Segment(0, 0.0, 5.0)])
    book.store.save_version(ch, v, "")


def test_clips_reused_remade_and_deleted(book):
    ch = book.chapters()[0]
    s = Settings(tts_match_loudness=False, tts_gap_before=0.5, tts_gap_after=0.25)
    _version(book, ch, ["The author *explains* one thing.", "Then another."])
    assert bridge_audio.clips(book, ch, 40) is None                      # not spoken yet

    clips = bridge_audio.generate(book, ch, 40, s)
    assert book.calls == ["The author explains one thing.", "Then another."]   # emphasis marks dropped
    assert [c.after for c in clips] == [-1, 4]
    assert clips[0].seconds == pytest.approx(1.75)                       # speech plus both silences
    assert bridge_audio.clips(book, ch, 40) is not None

    bridge_audio.generate(book, ch, 40, s)                               # nothing changed: all reused
    assert len(book.calls) == 2

    _version(book, ch, ["The author explains one thing.", "Then something new."])
    assert bridge_audio.clips(book, ch, 40) is None                      # stale text never plays
    bridge_audio.generate(book, ch, 40, s)
    assert book.calls[2:] == ["Then something new."]                     # only the changed bridge
    folder = book.store.chapter_dir(ch) / "bridges"
    assert len(list(folder.glob("*.wav"))) == 2                          # the old clip was removed

    s.tts_voice = "am_michael"                                           # another voice: all remade
    assert bridge_audio.clips(book, ch, 40) is not None                  # old clips still play meanwhile
    bridge_audio.generate(book, ch, 40, s)
    assert len(book.calls) == 5

    book.store.delete_version(ch, 40)
    assert not list(folder.glob("*.wav")) and bridge_audio.clips(book, ch, 40) is None


def test_voice_label():
    assert bridge_audio.voice_label("am_michael") == "Michael (American male)"
    assert bridge_audio.voice_label("bf_emma") == "Emma (British female)"
