"""Book -> M4B / per-chapter M4A / single M4A, and short samples, with any engine."""

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from .engines import Speaker, engine_info, make_speaker
from .model import SAMPLE_RATE, WORK_ROOT, Book, Chapter, Stopped, safe_filename, unique_path
from .settings import TtsSettings, sample_stem
from .text import clean_text

OUTPUT_MODES = {
    "m4b": "M4B audiobook (with chapters)",
    "chapters": "One .m4a per chapter",
    "single": "Single .m4a",
}

# Hide ffmpeg's console window when running under pythonw
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(max(seconds, 0) * SAMPLE_RATE), dtype=np.float32)


class ParagraphCache:
    """A paid engine's speaker that keeps each paragraph's audio on disk, so a stopped, failed or
    repeated run never pays for a paragraph twice."""

    def __init__(self, speaker: Speaker, folder: Path):
        self.speaker, self.s, self.folder = speaker, speaker.s, Path(folder)
        self.batch_size = getattr(speaker, "batch_size", 1)
        self._key = speaker.s.audio_key()

    def _path(self, text: str) -> Path:
        return self.folder / (hashlib.sha1(f"{self._key}\n{text}".encode("utf-8")).hexdigest()[:20] + ".flac")

    def speak(self, text: str) -> np.ndarray:
        return self.speak_many([text])[0]

    def speak_many(self, texts: list[str]) -> list[np.ndarray]:
        out: list = [None] * len(texts)
        todo = []
        for i, t in enumerate(texts):
            path = self._path(t)
            if path.exists():
                out[i] = sf.read(str(path), dtype="float32")[0]
            else:
                todo.append(i)
        if todo:
            self.folder.mkdir(parents=True, exist_ok=True)
            for i, audio in zip(todo, self.speaker.speak_many([texts[i] for i in todo])):
                if len(audio):
                    tmp = self._path(texts[i]).with_suffix(".part.flac")
                    sf.write(str(tmp), audio, SAMPLE_RATE, subtype="PCM_16")
                    tmp.replace(self._path(texts[i]))
                out[i] = audio
        return out

    def phonemes(self, text: str) -> str:
        return self.speaker.phonemes(text)


def cached_speaker(settings: TtsSettings, folder: Path) -> Speaker:
    """make_speaker, with a ParagraphCache in folder for engines that charge."""
    speaker = make_speaker(settings)
    return ParagraphCache(speaker, folder) if engine_info(settings.engine).paid else speaker


def characters_sent(speaker) -> int:
    return getattr(getattr(speaker, "speaker", speaker), "characters", 0)


def render_chapter(speaker: Speaker, chapter: Chapter, stop_event=None, progress=None) -> np.ndarray:
    """progress(paragraphs_done) is called as the chapter goes."""
    s = speaker.s
    parts = []
    # "# Title" is the heading the CLI's single-file EPUB export puts above "<book>, by <author>"
    if s.read_titles and chapter.title and chapter.title != "Title":
        parts += [speaker.speak(chapter.title.rstrip(".") + "."), _silence(s.paragraph_pause)]
    n = len(chapter.paragraphs)
    step = max(1, getattr(speaker, "batch_size", 1))
    reported = 0
    for start in range(0, n, step):
        if stop_event is not None and stop_event.is_set():
            raise Stopped()
        for audio in speaker.speak_many(chapter.paragraphs[start:start + step]):
            parts += [audio, _silence(s.paragraph_pause)]
        done = min(start + step, n)
        if progress is not None:
            progress(done)
        if done // 10 > reported // 10 and done < n:
            print(f"  {done}/{n} paragraphs")
            reported = done
    parts.append(_silence(s.chapter_pause - s.paragraph_pause))
    return np.concatenate(parts)


def sample_paragraphs(text: str) -> list[str]:
    paragraphs = (clean_text(p) for p in re.split(r"\n\s*\n", text))
    return [p for p in paragraphs if any(c.isalnum() for c in p)]


def speak_sample(settings: TtsSettings, text: str, stop_event=None) -> np.ndarray:
    """Speak a short text's paragraphs, with paragraph pauses between them.

    Raises Stopped if stop_event is set (checked between paragraphs).
    """
    paragraphs = sample_paragraphs(text)
    if not paragraphs:
        raise ValueError("Nothing to say")
    speaker = cached_speaker(settings, WORK_ROOT / "sample-paragraphs")
    parts = []
    for i in range(0, len(paragraphs), speaker.batch_size):
        if stop_event is not None and stop_event.is_set():
            raise Stopped()
        for audio in speaker.speak_many(paragraphs[i:i + speaker.batch_size]):
            parts += [audio, _silence(settings.paragraph_pause)]
    return np.concatenate(parts[:-1])


def render_sample(settings: TtsSettings, text: str, out_dir: Path, fmt: str = "wav",
                  bitrate: str = "128k", stop_event=None) -> Path:
    """Speak a short text to out_dir/<settings-based name>.<fmt> (wav, mp3 or m4a)."""
    paragraphs = sample_paragraphs(text)
    if not paragraphs:
        raise ValueError("Nothing to say")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = unique_path(out_dir / f"{sample_stem(settings, len(paragraphs))}.{fmt}")
    audio = speak_sample(settings, text, stop_event)

    if fmt == "wav":
        sf.write(str(out), audio, SAMPLE_RATE, subtype="PCM_16")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sample.wav"
            sf.write(str(wav), audio, SAMPLE_RATE, subtype="PCM_16")
            codec = ["-c:a", "libmp3lame", "-q:a", "2"] if fmt == "mp3" else ["-c:a", "aac", "-b:a", bitrate]
            _ffmpeg(["-i", str(wav), *codec, str(out)])
    print(f"Wrote {out} ({len(audio) / SAMPLE_RATE:.1f}s of audio)")
    return out


# ── Encoding ─────────────────────────────────────────────────────────────────

def _ffmpeg(args: list[str]):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
                            capture_output=True, text=True, creationflags=_NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed:\n{result.stderr.strip()}")


def _ffmeta_escape(value: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def _add_cover(m4a_path: Path, cover: Path | None):
    if not cover:
        return
    from mutagen import mp4
    fmt = mp4.MP4Cover.FORMAT_PNG if cover.suffix.lower() == ".png" else mp4.MP4Cover.FORMAT_JPEG
    audio = mp4.MP4(str(m4a_path))
    audio["covr"] = [mp4.MP4Cover(cover.read_bytes(), imageformat=fmt)]
    audio.save()


def _encode_combined(wavs: list[Path], titles: list[str], book: Book, out_path: Path,
                     bitrate: str, work: Path):
    filelist = work / "filelist.txt"
    quoted = (w.as_posix().replace("'", "'\\''") for w in wavs)
    filelist.write_text("".join(f"file '{q}'\n" for q in quoted), encoding="utf-8")
    meta = [";FFMETADATA1", f"title={_ffmeta_escape(book.title)}",
            f"album={_ffmeta_escape(book.title)}", f"artist={_ffmeta_escape(book.author)}",
            "genre=Audiobook"]
    start = 0
    for wav, title in zip(wavs, titles):
        end = start + round(sf.info(str(wav)).frames * 1000 / SAMPLE_RATE)
        meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}",
                 f"title={_ffmeta_escape(title)}"]
        start = end
    metafile = work / "metadata.txt"
    metafile.write_text("\n".join(meta) + "\n", encoding="utf-8")
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(filelist), "-i", str(metafile),
             "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
             "-c:a", "aac", "-b:a", bitrate, "-f", "mp4", str(out_path)])
    _add_cover(out_path, book.cover)


def _encode_chapter(wav: Path, out_path: Path, book: Book, title: str, track: int, total: int,
                    bitrate: str):
    tags = {"title": title, "album": book.title, "artist": book.author, "track": f"{track}/{total}",
            "genre": "Audiobook"}
    args = ["-i", str(wav), "-c:a", "aac", "-b:a", bitrate]
    for k, v in tags.items():
        args += ["-metadata", f"{k}={v}"]
    _ffmpeg(args + ["-f", "mp4", str(out_path)])
    _add_cover(out_path, book.cover)


# ── Whole book ───────────────────────────────────────────────────────────────

def render_book(book: Book, settings: TtsSettings, out_dir: Path, mode: str = "m4b",
                bitrate: str = "128k", stop_event=None, into_folder: bool = False,
                progress=None, flat: bool = False) -> list[Path]:
    """Render a book to audio. Chapters are cached so a stopped run resumes.

    into_folder: out_dir is the book's own folder (a single chapter file converted on its
    own), so per-chapter .m4a files go straight into it, named after the source file.
    flat: out_dir is this audiobook's own folder, so files go straight into it: 'NN Title.m4a'
    per chapter, or '<name>.m4b' (no voice in the name).
    progress(fraction) is called as paragraphs are rendered, from 0 to 1.
    """
    report = progress or (lambda fraction: None)
    if not book.chapters:
        raise ValueError(f"'{book.name}' has no text to read")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = WORK_ROOT / safe_filename(book.name)
    work.mkdir(parents=True, exist_ok=True)

    info = engine_info(settings.engine)
    speaker = cached_speaker(settings, work / "paragraphs")
    n = len(book.chapters)
    print(f"'{book.title}' – {n} chapter(s), {info.label}, voice {settings.voice_label}"
          + (f" + {settings.blend_voice} {settings.blend_amount:.0%}"
             if settings.blend_voice and settings.kokoro else "")
          + f", language {settings.language}, speed {settings.speed}")

    wavs = []
    # Progress counts paragraphs (plus each title), which tracks audio length well enough
    total = sum(len(c.paragraphs) + 1 for c in book.chapters)
    before = 0
    for i, ch in enumerate(book.chapters, start=1):
        if stop_event is not None and stop_event.is_set():
            raise Stopped()
        report(before / total)
        key = hashlib.sha1("\n".join([settings.audio_key(), ch.title, *ch.paragraphs])
                           .encode("utf-8")).hexdigest()[:12]
        wav = work / f"{i:03d}_{key}.wav"
        if wav.exists():
            print(f"[{i}/{n}] {ch.title} – already rendered")
        else:
            print(f"[{i}/{n}] {ch.title} ({len(ch.paragraphs)} paragraphs)")
            t = time.time()
            audio = render_chapter(speaker, ch, stop_event,
                                   lambda done, before=before: report((before + 1 + done) / total))
            tmp = wav.with_suffix(".part.wav")
            sf.write(str(tmp), audio, SAMPLE_RATE, subtype="PCM_16")
            tmp.replace(wav)
            if isinstance(speaker, ParagraphCache):     # the chapter's audio is safe now
                shutil.rmtree(speaker.folder, ignore_errors=True)
            secs = len(audio) / SAMPLE_RATE
            print(f"  {secs / 60:.1f} min of audio in {time.time() - t:.0f}s "
                  f"({secs / max(time.time() - t, 1e-6):.1f}× realtime)")
        wavs.append(wav)
        before += len(ch.paragraphs) + 1
    report(1.0)
    if info.paid:
        print(f"Sent {characters_sent(speaker):,} characters to {info.label.split(' (')[0]} this run")

    titles = [c.title for c in book.chapters]
    base = safe_filename(book.name if flat else f"{book.name} ({settings.voice_label})")
    print("Encoding…")
    if mode == "chapters" and into_folder and not flat:
        outputs = []
        for i, (wav, title) in enumerate(zip(wavs, titles), start=1):
            name = book.name if n == 1 else f"{book.name} {i:02d} {title}"
            out = out_dir / f"{safe_filename(name, 120)}.m4a"
            track, total = book.track if n == 1 and book.track else (i, n)
            _encode_chapter(wav, out, book, title, track, total, bitrate)
            outputs.append(out)
    elif mode == "chapters":
        folder = out_dir if flat else out_dir / base
        folder.mkdir(exist_ok=True)
        width = max(2, len(str(n)))
        outputs = []
        for i, (wav, title) in enumerate(zip(wavs, titles), start=1):
            out = folder / f"{i:0{width}d} {safe_filename(title, 80)}.m4a"
            _encode_chapter(wav, out, book, title, i, n, bitrate)
            outputs.append(out)
    else:
        out = out_dir / f"{base}.{'m4b' if mode == 'm4b' else 'm4a'}"
        _encode_combined(wavs, titles, book, out, bitrate, work)
        outputs = [out]

    shutil.rmtree(work, ignore_errors=True)
    for o in outputs:
        print(f"Wrote {o}")
    return outputs
