"""A narrated summary exported as one M4B with a chapter for each section."""
import json
import shutil
import subprocess
from types import SimpleNamespace as NS

import numpy as np
import pytest
import soundfile as sf

from abridgeit import summary_export as se
from abridgeit.store import Segment


def test_chapters_and_metadata():
    # items 0-1 in section 0, 2 in section 2 (section 1 isn't heard); item 1 is an excerpt in two segments
    owner, sections, titles = [0, 1, 1, 2], [0, 0, 2], ["The argument", "Silent", "Key = idea; #1"]
    ch = se.chapters(owner, sections, titles, [2.0, 1.0, 1.5, 3.0])
    assert [(c.title, c.start, c.end) for c in ch] == [("The argument", 0.0, 4.5), ("Key = idea; #1", 4.5, 7.5)]
    meta = se.metadata("Book (Summary)", "A. Writer", ch)
    assert meta.startswith(";FFMETADATA1\n") and "title=Key \\= idea\\; \\#1" in meta
    assert "START=4500\nEND=7500" in meta and "artist=A. Writer" in meta


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("fdk", [True, False])
def test_export_m4b(tmp_path, monkeypatch, fdk):
    from abridgeit import audiobook_export as ax
    if not fdk:
        monkeypatch.setattr(ax, "fdkaac", lambda: None)          # ffmpeg's own encoder
    elif ax.fdkaac() is None:
        pytest.skip("no fdkaac")
    def tone(name, seconds, rate):
        t = np.arange(int(seconds * rate)) / rate
        path = tmp_path / name
        sf.write(path, (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), rate)
        return path
    clip, book_audio = tone("clip.flac", 1.0, 24000), tone("book.wav", 10.0, 44100)
    files = [clip, book_audio]
    segments = [Segment(0, 0.0, 1.0), Segment(1, 2.0, 4.5), Segment(0, 0.0, 1.0)]
    owner, sections, titles = [0, 1, 2], [0, 0, 1], ["Thesis", "Concept one"]
    book = NS(audio_files=[], epub=None, author="A. Writer")
    dest = tmp_path / "out" / "Book - Summary.m4b"
    seconds, n = se.export(book, files, segments, owner, sections, titles, dest, "Book (Summary)")
    assert dest.exists() and n == 2 and abs(seconds - 4.5) < 0.05
    r = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_format", "-of", "json", str(dest)],
                       capture_output=True, text=True)
    info = json.loads(r.stdout)
    assert [c["tags"]["title"] for c in info["chapters"]] == ["Thesis", "Concept one"]
    assert abs(float(info["chapters"][1]["start_time"]) - 3.5) < 0.05
    assert info["format"]["tags"]["title"] == "Book (Summary)"
    assert not list(dest.parent.glob("*.part*"))
