"""Audiobook export: the book's audio copied (not re-encoded), bridges encoded to match, one file per chapter."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from abridgeit import audiobook_export as ax
from abridgeit import bridge_audio
from abridgeit.library import Book
from abridgeit.store import Alignment, Bridge, Segment, Sentence, Version

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _tone(path, seconds, args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-ac", "2", "-ar", "44100", *args, str(path)], check=True)


def _book(tmp_path, ext, args):
    b = Book(tmp_path / "Book")
    (b.folder / "chapters").mkdir(parents=True)
    for name in ("01 One", "02 Two", "03 Three"):
        (b.folder / "chapters" / f"{name}.md").write_text(f"# {name[3:]}\n\nText.", encoding="utf-8")
    audio = b.folder / f"book{ext}"
    _tone(audio, 30, args)
    b.audio_files = [audio]
    one, two, three = b.chapters()
    sents = [Sentence(i, 0, t, file=0, start=a, end=a + 5.0) for i, (t, a) in enumerate((("A.", 0.0), ("B.", 5.0),
                                                                                         ("C.", 10.0)))]
    b.store.save_alignment(one, Alignment([audio.name], [Segment(0, 0.0, 15.0)], sents))
    b.store.save_alignment(two, Alignment([audio.name], [Segment(0, 15.0, 30.0)], []))
    # chapter one abridged: A and C kept, a bridge after A
    b.store.save_version(one, Version(40, [[0, 0], [2, 2]], [Bridge(0, "Something happens.")],
                                      [Segment(0, 0.0, 5.0), Segment(0, 10.0, 15.0)]), "")
    clip = b.store.chapter_dir(one) / "bridges" / bridge_audio._clip_name(40, 0, "k", "Something happens.")
    clip.parent.mkdir(parents=True)
    _tone(clip, 2, ["-ar", "24000", "-ac", "1"])
    bridge_audio.manifest_path(b, one, 40).write_text(json.dumps(
        {"key": "k", "clips": [{"index": 0, "after": 0, "file": clip.name, "seconds": 2.0}]}))
    return b


def _probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_name",
                        "-of", "json", str(path)], capture_output=True, text=True)
    d = json.loads(r.stdout)
    return float(d["format"]["duration"]), [s["codec_name"] for s in d["streams"]]


@pytest.mark.parametrize("ext,args,codec,out_ext", [
    (".mp3", ["-c:a", "libmp3lame", "-b:a", "64k"], "mp3", ".mp3"),
    (".m4b", ["-c:a", "aac", "-b:a", "96k"], "aac", ".m4a"),
])
def test_export_copies_the_audio_and_encodes_bridges(tmp_path, ext, args, codec, out_ext):
    b = _book(tmp_path, ext, args)
    rows = ax.chapter_rows(b)
    assert [r.choice for r in rows] == ["abridged", "full", "omit"]      # chapter three has no audio
    out = tmp_path / "out"
    rep = ax.export(b, rows, out, bridges=True)
    assert [f.name for f in rep.files] == [f"01 One{out_ext}", f"02 Two{out_ext}"]
    assert (rep.abridged, rep.full, rep.copied, rep.encoded) == (1, 1, 3, 1)
    seconds, codecs = _probe(rep.files[0])
    assert codecs[0] == codec and seconds == pytest.approx(12.0, abs=0.3)     # 5 + bridge 2 + 5
    assert _probe(rep.files[1])[0] == pytest.approx(15.0, abs=0.3)
    # without bridges: the kept parts play straight on, nothing encoded
    rep = ax.export(b, rows, tmp_path / "plain", bridges=False)
    assert rep.encoded == 0
    assert _probe(rep.files[0])[0] == pytest.approx(10.0, abs=0.3)


def test_chapter_two_full_and_omitted_choices_are_remembered(tmp_path):
    b = _book(tmp_path, ".mp3", ["-c:a", "libmp3lame", "-b:a", "64k"])
    rows = ax.chapter_rows(b)
    rows[0].choice = "full"
    rows[1].choice = "omit"
    ax.save_choices(b, rows)
    assert [r.choice for r in ax.chapter_rows(b)] == ["full", "omit", "omit"]
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "out")
    assert [f.name for f in rep.files] == ["01 One.mp3"] and rep.encoded == 0
    assert _probe(rep.files[0])[0] == pytest.approx(15.0, abs=0.3)


def test_he_aac_chapters_with_bridges_are_reencoded_whole(tmp_path, monkeypatch):
    """Standard AAC joined into an HE-AAC stream doesn't decode, and HE-AAC can't be encoded here."""
    b = _book(tmp_path, ".m4b", ["-c:a", "aac", "-b:a", "96k"])
    monkeypatch.setattr(ax, "fdkaac", lambda: None)                   # the fallback without fdkaac
    real = ax.probe
    monkeypatch.setattr(ax, "probe", lambda p: (lambda f: ax.Format(f.codec, f.sample_rate, f.channels, f.bitrate,
                                                                     "HE-AAC") if p.suffix == ".m4b" else f)(real(p)))
    fmt, note = ax.target_format(b, {})
    assert not fmt.encodable and "re-encoded" in note
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "out", bridges=True)
    assert (rep.reencoded, rep.copied, rep.encoded) == (1, 1, 3)       # chapter one whole; chapter two copied
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "plain", bridges=False)
    assert (rep.reencoded, rep.encoded) == (0, 0)


def test_stream_configs():
    assert ax._hex("\n00000000: 1390 56e5 a0  ..V..\n") == "139056e5a0"
    assert ax.asc_matches("139056e5a0", "139056e5a0")
    assert ax.asc_matches("1388", "138856e5a54880")         # implicit HE-AAC v2: the core settings agree
    assert not ax.asc_matches("150856e5b8", "151056e5b8")   # mono book, stereo bridge
    assert not ax.asc_matches("1210", "139056e5a0")


@pytest.mark.skipif(ax.fdkaac() is None, reason="needs fdkaac (vendor/fdkaac)")
def test_he_aac_bridges_are_encoded_with_fdkaac_and_joined(tmp_path):
    b = _book(tmp_path, ".m4b", ["-c:a", "aac"])
    wav = tmp_path / "book.wav"
    _tone(wav, 30, ["-c:a", "pcm_s16le"])
    he = tmp_path / "he.m4a"
    subprocess.run([str(ax.fdkaac()), "-S", "-p", "5", "-b", "64000", "-o", str(he), str(wav)], check=True)
    shutil.copy(he, b.audio_files[0])
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "out", bridges=True)
    assert (rep.reencoded, rep.encoded) == (0, 1)                 # only the bridge, as HE-AAC
    for f in rep.files:
        assert ax.probe(f).profile == "HE-AAC"
        errors = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "null", "-"],
                                capture_output=True, text=True).stderr
        assert not errors.strip()


def _chapters(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_entries", "format_tags=title,album",
                        "-of", "json", str(path)], capture_output=True, text=True)
    d = json.loads(r.stdout)
    return [(c["tags"]["title"], round(float(c["end_time"]) - float(c["start_time"]))) for c in d["chapters"]], \
        d["format"].get("tags", {})


@pytest.mark.parametrize("ext,args,codec", [
    (".mp3", ["-c:a", "libmp3lame", "-b:a", "64k"], "mp3"),
    (".m4b", ["-c:a", "aac", "-b:a", "96k"], "aac"),
])
def test_one_file_and_m4b_with_chapter_marks(tmp_path, ext, args, codec):
    b = _book(tmp_path, ext, args)
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "Book (Abridged)", kind="single")
    assert [f.name for f in rep.files] == [f"Book (Abridged){'.mp3' if codec == 'mp3' else '.m4a'}"]
    seconds, codecs = _probe(rep.files[0])
    assert codecs[0] == codec and seconds == pytest.approx(27.0, abs=0.5)        # 12 + 15
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "Book (Abridged)", kind="m4b")
    assert [f.name for f in rep.files] == ["Book (Abridged).m4b"]
    seconds, codecs = _probe(rep.files[0])
    assert codecs[0] == "aac" and seconds == pytest.approx(27.0, abs=0.5)        # an MP3 book encoded as AAC
    marks, tags = _chapters(rep.files[0])
    assert marks == [("One", 12), ("Two", 15)] and tags["album"] == "Book (Abridged)"
    assert not list(tmp_path.glob("*.part*"))


def test_a_narrated_book_is_aac_at_the_chosen_bitrate(tmp_path):
    b = _book(tmp_path, ".mp3", ["-c:a", "libmp3lame", "-b:a", "64k"])
    flac = b.folder / "narration.flac"
    _tone(flac, 30, ["-ar", "24000", "-ac", "1"])
    b.audio_files = []                               # no audiobook: AbridgeIt narrated it
    for ch in b.chapters()[:2]:
        al = b.store.alignment(ch)
        al.files = [flac.name]
        b.store.save_alignment(ch, al)
    assert ax.has_audio(b)
    fmt, note = ax.target_format(b, {}, 48)
    assert (fmt.codec, fmt.bitrate, fmt.channels, note) == ("aac", 48000, 1, "")
    rep = ax.export(b, ax.chapter_rows(b), tmp_path / "Narrated", kind="m4b", bitrate=48)
    marks, _ = _chapters(rep.files[0])
    assert [m[0] for m in marks] == ["One", "Two"]
