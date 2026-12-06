"""Export a narrated summary (or a novel's recap) as one audiobook file: an M4B with a chapter for each
section, as the summary window plays it: the narration, with excerpts from the audiobook itself or
spoken by the voice, as chosen there.

Everything is decoded to one stream and encoded once (AAC, mono): the narration and the audiobook's
excerpts come in different formats, and a single encode keeps the chapter times exact. Skip silences
and the playback speed aren't applied: an audiobook player has its own.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .audiotools import Stopped
from .library import Book
from .store import Segment

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RATE, BITRATE = 44100, 64             # mono speech: 64 kbit/s AAC is plenty
Progress = Callable[[str, float], None]


@dataclass
class Chapter:
    title: str
    start: float                      # seconds
    end: float


def chapters(owner: list[int], sections: list[int], titles: list[str], lengths: list[float]) -> list[Chapter]:
    """A chapter for each section that's heard: owner says which item each segment belongs to, sections
    which section each item is in, lengths how long each segment came out."""
    out: list[Chapter] = []
    t, current = 0.0, None
    for o, length in zip(owner, lengths):
        sec = sections[o]
        if sec != current:
            title = titles[sec] if sec < len(titles) else ""
            out.append(Chapter(title or f"Part {len(out) + 1}", t, t))
            current = sec
        t += length
        out[-1].end = t
    return [c for c in out if c.end > c.start]


def _escape(text: str) -> str:
    """For ffmpeg's metadata file: = ; # \\ and line breaks are escaped."""
    for ch in "\\=;#":
        text = text.replace(ch, "\\" + ch)
    return text.replace("\n", " ")


def metadata(title: str, author: str, chaps: list[Chapter]) -> str:
    lines = [";FFMETADATA1", f"title={_escape(title)}", f"album={_escape(title)}", "genre=Audiobook"]
    if author:
        lines += [f"artist={_escape(author)}", f"album_artist={_escape(author)}"]
    for c in chaps:
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(c.start * 1000)}", f"END={round(c.end * 1000)}",
                  f"title={_escape(c.title)}"]
    return "\n".join(lines) + "\n"


def _run(args: list[str], should_stop, what: str) -> None:
    """Run an encoder, stopping it if asked."""
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    while p.poll() is None:
        if should_stop():
            p.kill()
            p.wait()
            raise Stopped()
        time.sleep(0.2)
    err = p.stderr.read().decode(errors="replace") if p.stderr else ""
    if p.returncode != 0:
        raise RuntimeError(f"{what}: {err.strip()[-400:]}")


def _decode(path: Path, seg: Segment) -> bytes:
    """One segment as 16-bit mono PCM at RATE."""
    cut = ["-ss", f"{seg.start:.3f}", "-to", f"{seg.end:.3f}"] if seg.end > seg.start else []
    r = subprocess.run(["ffmpeg", "-v", "error", *cut, "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
                        "-f", "s16le", "-"], capture_output=True, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(f"Couldn't read {path.name}: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout


def export(book: Book, files: list[Path], segments: list[Segment], owner: list[int], sections: list[int],
           titles: list[str], dest: Path, title: str, progress: Progress = lambda *_: None,
           should_stop: Callable[[], bool] = lambda: False, author: str | None = None) -> tuple[float, int]:
    """Write the summary's audio to dest (.m4b). Returns (seconds, chapters). The cover is the book's; author
    overrides its author (several books' summaries)."""
    import wave
    from .audiobook_export import _cover, fdkaac
    if not segments:
        raise ValueError("There's nothing to export.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="abridgeit-summary-") as tmp_name:
        tmp = Path(tmp_name)
        pcm = tmp / "all.wav"
        lengths: list[float] = []
        with wave.open(str(pcm), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            with ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:
                jobs = [pool.submit(_decode, files[seg.file], seg) for seg in segments]
                try:
                    for i, job in enumerate(jobs):      # in order, while the later ones decode
                        if should_stop():
                            raise Stopped()
                        if i % 5 == 0:
                            progress(f"Putting it together: {i + 1} of {len(segments)} parts…",
                                     0.8 * i / len(segments))
                        data = job.result()
                        w.writeframes(data)
                        lengths.append(len(data) / 2 / RATE)
                except BaseException:
                    for job in jobs:
                        job.cancel()
                    raise
        chaps = chapters(owner, sections, titles, lengths)
        meta = tmp / "meta.txt"
        meta.write_text(metadata(title, book.author if author is None else author, chaps), encoding="utf-8")
        cover = _cover(book, tmp)
        total = sum(lengths)
        progress(f"Encoding {round(total / 60)} minutes of audio…", 0.8)
        exe = fdkaac()
        if exe:                           # much faster than ffmpeg's own AAC encoder
            audio = tmp / "audio.m4a"
            _run([str(exe), "-S", "-p", "2", "-b", str(BITRATE * 1000), "-o", str(audio), str(pcm)],
                 should_stop, "Couldn't encode the audiobook")
            codec = ["-c:a", "copy"]
        else:
            audio = pcm
            codec = ["-c:a", "aac", "-aac_coder", "fast", "-b:a", f"{BITRATE}k", "-ac", "1"]
        args = ["ffmpeg", "-v", "error", "-y", "-i", str(audio), "-i", str(meta)]
        if cover:
            args += ["-i", str(cover), "-map", "0:a", "-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        else:
            args += ["-map", "0:a"]
        partial = dest.with_name(dest.stem + ".part.m4b")
        args += ["-map_metadata", "1", "-map_chapters", "1", *codec, "-movflags", "+faststart", "-f", "mp4",
                 str(partial)]
        try:
            _run(args, should_stop, "Couldn't write the audiobook")
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        partial.replace(dest)
    progress("Done.", 1.0)
    return total, len(chaps)
