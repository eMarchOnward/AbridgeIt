"""Export an abridged audiobook: one audio file per chapter, abridged, full or left out.

The book's own audio isn't re-encoded. Each kept stretch is cut out by copying the compressed
audio (ffmpeg's stream copy) and the stretches are joined the same way, so an MP3 book gives MP3
chapters and an M4B (AAC) gives M4A chapters with the very same audio data. A cut can only fall
on the codec's own frames (about 1/40 s), and AbridgeIt cuts in the pauses between sentences, so
the joins aren't heard.

Only what isn't already in the book's format is encoded to match it: spoken bridges (Kokoro's
speech), and chapters AbridgeIt narrated. A book whose audio is something else (FLAC, Opus,
mixed formats…) is exported as AAC in M4A files.

What's written (KINDS): one file per chapter, as above; or the chapters joined into one file, again without
re-encoding; or an M4B with chapter marks, which an MP3 book is encoded to (AAC). A book AbridgeIt narrated
(no audiobook of its own) is written as AAC at the chosen bitrate.

HE-AAC (common in Audible books) needs the FDK encoder, which ffmpeg builds leave out: with
fdkaac.exe in vendor/fdkaac (or on the PATH), bridges are encoded as HE-AAC and joined only if
their stream settings (the AudioSpecificConfig) match the book's. Otherwise, or without fdkaac, a
chapter that gets anything encoded is re-encoded whole as standard AAC: standard AAC joined into
an HE-AAC stream doesn't decode.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .audiotools import Stopped
from .epub import sanitize_filename
from .library import Book, Chapter
from .store import Alignment, Segment, Version

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
JOIN_GAP = 0.05          # stretches of one file closer than this play on as one cut
CHOICES = {"abridged": "Abridged", "full": "Full", "omit": "Leave out"}
KINDS = {"chapters": "One file per chapter", "single": "One file", "m4b": "M4B with chapter marks"}
BITRATES = [0, 48, 64, 96, 128, 160, 192]     # kbit/s for what's encoded; 0: automatic
NARRATED_BITRATE = 64                         # automatic, for a narrated book (a mono voice)
FDKAAC = Path(__file__).resolve().parents[1] / "vendor" / "fdkaac" / "fdkaac.exe"
HE_PROFILES = {"HE-AAC": 5, "HE-AACv2": 29}        # fdkaac's -p (audio object type)

Progress = Callable[[str, float], None]


# ---------------------------------------------------------------- formats

@dataclass(frozen=True)
class Format:
    codec: str              # "mp3" or "aac" (what the output files hold)
    sample_rate: int
    channels: int
    bitrate: int            # bits per second, for what has to be encoded
    profile: str = ""       # AAC profile ("LC", "HE-AAC"…)
    asc: str = ""           # AAC's AudioSpecificConfig, in hex: what a joined stream is decoded with

    @property
    def ext(self) -> str:
        return ".mp3" if self.codec == "mp3" else ".m4a"

    @property
    def encodable(self) -> bool:
        """Whether ffmpeg can make audio that joins this format's stream (not HE-AAC: that needs the FDK
        encoder, and standard AAC mixed into an HE-AAC stream doesn't decode)."""
        return self.codec == "mp3" or (self.codec == "aac" and self.profile == "LC")

    def standard(self) -> "Format":
        """Standard AAC a chapter of this format is re-encoded to when something must be added to it."""
        rate = self.sample_rate if self.sample_rate >= 32000 else 44100      # HE-AAC may report its core rate
        return Format("aac", rate, self.channels, max(96000, self.bitrate), "LC")

    def encode_args(self) -> list[str]:
        """ffmpeg arguments that encode audio to match this format."""
        rate = f"{max(32, min(320, round(self.bitrate / 1000)))}k"
        codec = ["-c:a", "libmp3lame"] if self.codec == "mp3" else ["-c:a", "aac"]
        return [*codec, "-b:a", rate, "-ar", str(self.sample_rate), "-ac", str(self.channels)]


def probe(path: Path) -> Format | None:
    """The format of a file's first audio stream."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                        "stream=codec_name,sample_rate,channels,bit_rate,profile,extradata:format=bit_rate",
                        "-show_data", "-of", "json", str(path)], capture_output=True, text=True,
                       creationflags=_NO_WINDOW)
    try:
        d = json.loads(r.stdout)
        s = d["streams"][0]
    except (ValueError, KeyError, IndexError):
        return None
    bitrate = s.get("bit_rate") or d.get("format", {}).get("bit_rate") or 128000
    aac = s.get("codec_name") == "aac"
    return Format(s.get("codec_name", ""), int(s.get("sample_rate", 44100)), int(s.get("channels", 2)),
                  int(bitrate), s.get("profile", "") if aac else "", _hex(s.get("extradata", "")) if aac else "")


def _hex(dump: str) -> str:
    """ffprobe's hex dump ("00000000: 1390 56e5 a0  ..V..") as plain hex ("139056e5a0")."""
    out = []
    for line in dump.splitlines():
        if ":" in line:
            out.append(line.split(":", 1)[1].split("  ")[0].replace(" ", ""))
    return "".join(out).lower()


def asc_matches(book_asc: str, other: str) -> bool:
    """Whether AAC with config `other` decodes right inside a stream whose config is `book_asc`: the same,
    or the same core settings where the book signals HE-AAC implicitly (its config is the 2-byte core only)."""
    return book_asc == other or (len(book_asc) == 4 and other.startswith(book_asc))


def _same(a: Format | None, b: Format) -> bool:
    """Whether a file's audio can be copied into the output as it is."""
    return (a is not None and a.codec == b.codec and a.sample_rate == b.sample_rate
            and a.channels == b.channels and a.profile == b.profile
            and (not a.asc or not b.asc or asc_matches(b.asc, a.asc)))


def fdkaac() -> Path | None:
    """The FDK AAC encoder, if it's been put in vendor/fdkaac or on the PATH (see README)."""
    if FDKAAC.exists():
        return FDKAAC
    found = shutil.which("fdkaac")
    return Path(found) if found else None


def has_audio(book: Book) -> bool:
    """An audiobook, or chapters AbridgeIt narrated: something to export."""
    if book.audio_files:
        return True
    store = book.store
    return any(store.alignment(ch) is not None for ch in book.chapters())


def target_format(book: Book, cache: dict[Path, Format | None], bitrate: int = 0) -> tuple[Format, str]:
    """The format the chapters are written in, and a note if the book's audio can't be kept as it is.
    bitrate (kbit/s, 0 = automatic): for a book AbridgeIt narrated, which is all encoded."""
    if not book.audio_files:            # narrated: Kokoro's 24 kHz mono, as AAC
        return Format("aac", 24000, 1, (bitrate or NARRATED_BITRATE) * 1000, "LC"), ""
    fmts = [_probe(p, cache) for p in book.audio_files]
    known = [f for f in fmts if f is not None]
    if not known:
        return Format("aac", 44100, 2, 128000, "LC"), "The audiobook's files couldn't be read."
    first = known[0]
    if first.codec not in ("mp3", "aac"):
        return (Format("aac", first.sample_rate, first.channels, 128000, "LC"),
                f"The audiobook is {first.codec.upper()}, so it's converted to AAC (M4A).")
    if any(not _same(f, first) for f in known[1:]):
        return (Format("aac", 44100, 2, 128000, "LC"),
                "The audiobook's files aren't all in one format, so they're converted to AAC (M4A).")
    note = ""
    if not first.encodable:
        if first.profile in HE_PROFILES and fdkaac():
            note = (f"The audiobook is {first.profile}: spoken bridges are encoded to match it with fdkaac. A "
                    f"chapter whose bridges can't be matched is re-encoded as standard AAC "
                    f"({first.standard().bitrate // 1000}k).")
        else:
            note = (f"The audiobook is {first.profile or 'AAC'}, which can't be encoded without fdkaac, so "
                    f"chapters with spoken bridges are re-encoded as standard AAC "
                    f"({first.standard().bitrate // 1000}k). Chapters without bridges keep their audio as it "
                    "is. Putting fdkaac.exe in vendor/fdkaac avoids this (see README).")
    return first, note


def _probe(path: Path, cache: dict[Path, Format | None]) -> Format | None:
    if path not in cache:
        cache[path] = probe(path)
    return cache[path]


# ---------------------------------------------------------------- what each chapter plays

@dataclass
class Piece:
    path: Path
    start: float | None       # None: the whole file (a spoken bridge)
    end: float | None
    bridge: bool = False

    @property
    def seconds(self) -> float:
        return 0.0 if self.start is None else max(0.0, self.end - self.start)


def bridge_places(al: Alignment, v: Version, segments: list[Segment]) -> dict[int, int]:
    """For each bridge (by index), the segment it follows: -1 = before the first one. Bridges whose
    place can't be found in the audio are left out."""
    out = {}
    by_id = {x.id: x for x in al.sentences}
    for i, b in enumerate(v.bridges):
        if b.after < 0:
            out[i] = -1
            continue
        sent = by_id.get(b.after)
        if sent is None or sent.end is None:
            continue
        near = [(abs(seg.end - sent.end), j) for j, seg in enumerate(segments)
                if seg.file == sent.file and abs(seg.end - sent.end) < 3.0]
        if near:
            out[i] = min(near)[1]
    return out


def pieces(book: Book, ch: Chapter, choice: str, bridges: bool) -> tuple[list[Piece], str]:
    """What a chapter plays, in order, and a note on what's missing ("" if nothing)."""
    from . import bridge_audio
    store = book.store
    al = store.alignment(ch)
    if al is None:
        return [], "not matched to the audio"
    paths = store.audio_paths(al)
    v = None
    if choice == "abridged":
        keep = store.active(ch)
        v = store.version(ch, keep) if keep is not None else None
    segments = list(v.segments if v and v.segments else al.span)
    after: dict[int, list[Piece]] = {}
    note = ""
    if v and v.bridges and bridges:
        clips = bridge_audio.clips(book, ch, v.keep_percent)
        if clips is None:
            note = "bridges not spoken yet"
        else:
            where = bridge_places(al, v, segments)
            for c in clips:
                if c.index in where:
                    after.setdefault(where[c.index], []).append(Piece(c.path, None, None, bridge=True))
    out = list(after.get(-1, []))
    for j, seg in enumerate(segments):
        if seg.file >= len(paths):
            continue
        prev = out[-1] if out else None
        if (prev is not None and not prev.bridge and prev.path == paths[seg.file]
                and abs(seg.start - prev.end) < JOIN_GAP):
            prev.end = max(prev.end, seg.end)          # one cut, not two
        else:
            out.append(Piece(paths[seg.file], seg.start, seg.end))
        out += after.get(j, [])
    return out, note


# ---------------------------------------------------------------- rows

@dataclass
class Row:
    chapter: Chapter
    choice: str                    # "abridged", "full" or "omit"
    keep: int | None               # the active version's %, if any
    seconds: float                 # the chapter's full length
    has_audio: bool


def chapter_rows(book: Book) -> list[Row]:
    """Every chapter, with the remembered choice (or the default: abridged if it can be)."""
    store = book.store
    saved = store._state().get("audiobook_choices", {})
    rows = []
    for ch in book.chapters():
        al = store.alignment(ch)
        keep = store.active(ch)
        seconds = sum(s.length for s in al.span) if al else 0.0
        default = "omit" if al is None else "abridged" if keep is not None else "full"
        choice = saved.get(ch.path.stem, default) if al is not None else "omit"
        if choice == "abridged" and keep is None:
            choice = "full"
        rows.append(Row(ch, choice, keep, seconds, al is not None))
    return rows


def save_choices(book: Book, rows: list[Row]) -> None:
    state = book.store._state()
    state["audiobook_choices"] = {r.chapter.path.stem: r.choice for r in rows if r.has_audio}
    book.store._save_state(state)


# ---------------------------------------------------------------- writing

@dataclass
class Report:
    folder: Path
    files: list[Path] = field(default_factory=list)
    abridged: int = 0
    full: int = 0
    seconds: float = 0.0
    encoded: int = 0                  # pieces that had to be encoded (bridges, narration)
    copied: int = 0                   # pieces copied as they are
    reencoded: int = 0                # chapters re-encoded whole (an HE-AAC book's chapters with bridges)
    notes: list[str] = field(default_factory=list)        # "Chapter: why" for what's missing
    format_note: str = ""


def _ff(args: list[str], what: str) -> None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True,
                       creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(f"{what}: {r.stderr.strip()[-400:]}")


def _duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, creationflags=_NO_WINDOW)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _cover(book: Book, tmp: Path) -> Path | None:
    """A full-size cover: the audiobook's embedded picture, or else the EPUB's."""
    for src in book.audio_files[:1]:
        out = tmp / "cover.jpg"
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an", "-map", "0:v:0", "-frames:v", "1",
                            "-c:v", "mjpeg", "-q:v", "2", str(out)], capture_output=True, creationflags=_NO_WINDOW)
        if r.returncode == 0 and out.exists() and out.stat().st_size:
            return out
    if book.epub:
        from .covers import epub_cover
        data = epub_cover(Path(book.epub))
        if data:
            out = tmp / "cover_epub.img"
            out.write_bytes(data)
            jpg = tmp / "cover_epub.jpg"
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-frames:v", "1", "-q:v", "2",
                                str(jpg)], capture_output=True, creationflags=_NO_WINDOW)
            if r.returncode == 0 and jpg.exists():
                return jpg
    return None


def _make_parts(parts: list[Piece], work: Path, fmt: Format, enc: Format, cache, report: Report, should_stop,
                whole: bool = False, he: dict | None = None) -> list[Path] | None:
    """Each piece as a file ready to join: copied if it's in the book's format (unless `whole`), else
    encoded to `enc` (with fdkaac when `he` is given). None if fdkaac couldn't match the book."""
    made, copied, encoded = [], 0, 0
    for i, p in enumerate(parts):
        if should_stop():
            raise Stopped()
        out = work / f"p{i:03d}{'h' if he is not None else ''}{fmt.ext}"
        cut = ["-ss", f"{p.start:.3f}", "-to", f"{p.end:.3f}"] if p.start is not None else []
        if not whole and _same(_probe(p.path, cache), fmt) and not p.bridge:
            _ff([*cut, "-i", str(p.path), "-map", "0:a:0", "-c", "copy", "-map_metadata", "-1", str(out)],
                f"Couldn't cut {p.path.name}")
            copied += 1
        elif he is not None:
            if not _encode_he(p.path, cut, fmt, out, he):
                return None
            encoded += 1
        else:
            _ff([*cut, "-i", str(p.path), "-map", "0:a:0", "-map_metadata", "-1", *enc.encode_args(), str(out)],
                f"Couldn't encode {p.path.name}")
            encoded += 1
        made.append(out)
    report.copied += copied
    report.encoded += encoded
    return made


def _encode_he(src: Path, cut: list[str], fmt: Format, out: Path, he: dict) -> bool:
    """Encode to HE-AAC with fdkaac so it joins the book's stream: its config must match the book's. The
    channels ffprobe reports aren't always the stream's (a mono HE-AAC book can say stereo), so both are tried,
    each at the book's bitrate and half of it; what matched is remembered in `he` for the rest of the book."""
    exe = fdkaac()
    wav = out.with_suffix(".wav")
    tries = [he["choice"]] if "choice" in he else \
        [(ch, br) for ch in dict.fromkeys((fmt.channels, 1, 2)) for br in (fmt.bitrate, fmt.bitrate // 2)]
    if he.get("failed"):
        return False
    decoded = None
    for ch, br in tries:
        if decoded != ch:
            _ff([*cut, "-i", str(src), "-map", "0:a:0", "-ac", str(ch), "-ar", str(fmt.sample_rate),
                 "-c:a", "pcm_s16le", str(wav)], f"Couldn't decode {src.name}")
            decoded = ch
        r = subprocess.run([str(exe), "-S", "-p", str(HE_PROFILES[fmt.profile]), "-b", str(br), "-o", str(out),
                            str(wav)], capture_output=True, text=True, creationflags=_NO_WINDOW)
        got = probe(out) if r.returncode == 0 and out.exists() else None
        if got is not None and got.profile == fmt.profile and asc_matches(fmt.asc, got.asc):
            he["choice"] = (ch, br)
            wav.unlink(missing_ok=True)
            return True
    he["failed"] = True               # nothing matches this book: don't try again for every chapter
    wav.unlink(missing_ok=True)
    return False


def file_name(n: int, total: int, ch: Chapter, ext: str) -> str:
    width = max(2, len(str(total)))
    return sanitize_filename(f"{n:0{width}d} {ch.title}") + ext


def out_ext(kind: str, fmt: Format) -> str:
    """The file extension of a single-file export ("" for one file per chapter)."""
    return ".m4b" if kind == "m4b" else fmt.ext if kind == "single" else ""


def export(book: Book, rows: list[Row], folder: Path, bridges: bool = True, progress: Progress = lambda *_: None,
           should_stop: Callable[[], bool] = lambda: False, kind: str = "chapters", bitrate: int = 0) -> Report:
    """Write the chosen chapters into `folder`, one file each, numbered in book order. kind "single" or "m4b":
    `folder` is the file to write instead (its extension is out_ext's). bitrate: kbit/s for what's encoded
    (0 = automatic)."""
    report = Report(folder if kind == "chapters" else folder.parent)
    cache: dict[Path, Format | None] = {}
    fmt, report.format_note = target_format(book, cache, bitrate)
    chosen = [r for r in rows if r.choice in ("abridged", "full") and r.has_audio]
    if not chosen:
        raise ValueError("No chapters with audio are chosen.")
    report.folder.mkdir(parents=True, exist_ok=True)
    album = f"{book.display_title} (Abridged)" if any(r.choice == "abridged" for r in chosen) else book.display_title
    with tempfile.TemporaryDirectory(prefix="abridgeit-audiobook-") as tmp_name:
        tmp = Path(tmp_name)
        if kind != "chapters":
            single, folder = folder, tmp / "chapters"
            folder.mkdir()
        cover = _cover(book, tmp)
        titles: list[str] = []           # each written file's chapter title
        he_settings: dict = {}           # fdkaac's channels and bitrate that matched the book, once found
        n_out = 0
        for n, row in enumerate(chosen, start=1):
            if should_stop():
                raise Stopped()
            ch = row.chapter
            progress(f"{ch.title} ({n} of {len(chosen)})", (n - 1) / len(chosen))
            parts, note = pieces(book, ch, row.choice, bridges)
            if note:
                report.notes.append(f"{ch.title}: {note}")
            if not parts:
                continue
            work = tmp / f"ch{n:03d}"
            work.mkdir()
            # HE-AAC: what has to be encoded goes through fdkaac; if that can't match the book, or there's no
            # fdkaac, the chapter is re-encoded whole as standard AAC
            needs = not fmt.encodable and any(p.bridge or not _same(_probe(p.path, cache), fmt) for p in parts)
            made = None
            if needs and fdkaac() and fmt.profile in HE_PROFILES:
                made = _make_parts(parts, work, fmt, fmt, cache, report, should_stop, he=he_settings)
            if made is None:
                whole = needs
                report.reencoded += whole
                made = _make_parts(parts, work, fmt, fmt.standard() if whole else fmt, cache, report, should_stop,
                                   whole=whole)
            n_out += 1
            dest = folder / file_name(n_out, len(chosen), ch, fmt.ext)
            listing = work / "list.txt"
            listing.write_text("".join(f"file '{m.as_posix()}'\n" for m in made), encoding="utf-8")
            args = ["-f", "concat", "-safe", "0", "-i", str(listing)]
            if cover:
                args += ["-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "copy",
                         "-disposition:v:0", "attached_pic"]
            else:
                args += ["-map", "0:a"]
            args += ["-c:a", "copy", "-map_metadata", "-1",
                     "-metadata", f"title={ch.title}", "-metadata", f"album={album}",
                     "-metadata", f"track={n_out}/{len(chosen)}", "-metadata", "genre=Audiobook"]
            if book.author:
                args += ["-metadata", f"artist={book.author}", "-metadata", f"album_artist={book.author}"]
            if fmt.codec == "mp3":
                args += ["-id3v2_version", "3"]
            partial = dest.with_name(dest.stem + ".part" + dest.suffix)
            _ff([*args, str(partial)], f"Couldn't join {ch.title}")
            partial.replace(dest)
            report.files.append(dest)
            titles.append(ch.title)
            report.seconds += _duration(dest)
            if row.choice == "abridged" and row.keep is not None:
                report.abridged += 1
            else:
                report.full += 1
        if kind != "chapters" and report.files:
            progress("Joining the chapters into one file…", 0.99)
            dest = single.with_suffix(out_ext(kind, fmt))
            _join(book, report.files, titles, dest, kind, fmt, cover, album, bitrate, tmp)
            report.files = [dest]
    progress("Done.", 1.0)
    return report


def _ffmeta(value: str) -> str:
    import re
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def _join(book: Book, files: list[Path], titles: list[str], dest: Path, kind: str, fmt: Format, cover: Path | None, album: str,
          bitrate: int, tmp: Path) -> None:
    """The chapter files as one file: copied as they are when they're all one format, else encoded as AAC; an
    M4B gets a chapter mark at each chapter, named with its title."""
    fmts = [probe(f) for f in files]
    same = all(f is not None and _same(f, fmts[0]) for f in fmts)
    encode = not same or (kind == "m4b" and fmt.codec != "aac")
    listing = tmp / "join.txt"
    listing.write_text("".join(f"file '{f.as_posix()}'\n" for f in files), encoding="utf-8")
    meta = [";FFMETADATA1", f"title={_ffmeta(album)}", f"album={_ffmeta(album)}", "genre=Audiobook"]
    if book.author:
        meta += [f"artist={_ffmeta(book.author)}", f"album_artist={_ffmeta(book.author)}"]
    if kind == "m4b":
        start = 0
        for f, title in zip(files, titles):
            end = start + round(_duration(f) * 1000)
            meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}", f"title={_ffmeta(title)}"]
            start = end
    metafile = tmp / "join_meta.txt"
    metafile.write_text("\n".join(meta) + "\n", encoding="utf-8")
    args = ["-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(metafile)]
    if cover:
        args += ["-i", str(cover), "-map", "0:a", "-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-map", "0:a"]
    args += ["-map_metadata", "1", "-map_chapters", "1" if kind == "m4b" else "-1"]
    if encode:
        rate = bitrate or max(64, min(128, round(fmt.bitrate / 1000)))
        args += ["-c:a", "aac", "-b:a", f"{rate}k"]
    else:
        args += ["-c:a", "copy"]
    if kind == "m4b" or fmt.codec == "aac":
        args += ["-f", "mp4", "-movflags", "+faststart"]
    elif fmt.codec == "mp3":
        args += ["-id3v2_version", "3"]
    partial = dest.with_name(dest.stem + ".part" + dest.suffix)
    _ff([*args, str(partial)], f"Couldn't make {dest.name}")
    partial.replace(dest)
