"""Finding audiobook files, reading their tags, durations and M4B chapters."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import mutagen

# Everything FFmpeg (used by both mpv playback and transcription) decodes that audiobooks come in.
AUDIO_EXTS = {".m4b", ".m4a", ".mp4", ".mp3", ".mp2", ".aac", ".ac3", ".ogg", ".oga", ".opus", ".spx",
              ".flac", ".wav", ".wma", ".mka", ".aif", ".aiff", ".ape", ".wv", ".tta"}
# Folders inside a book folder that never hold the source audiobook.
NON_SOURCE_DIRS = {"chapters", "abridged", "work", "abridgeit"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_audio(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in AUDIO_EXTS


def natural_key(path: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(path))]


def find_audio(folder: Path, skip_dirs: set[str] = NON_SOURCE_DIRS) -> list[Path]:
    """All audio files under folder, in natural order, skipping AbridgeIt's own output folders."""
    found = []
    for p in folder.rglob("*"):
        rel = p.relative_to(folder)
        if any(part.lower() in skip_dirs for part in rel.parts[:-1]):
            continue
        if is_audio(p):
            found.append(p)
    return sorted(found, key=natural_key)


def _first(tags, *keys) -> str:
    if not tags:
        return ""
    for key in keys:
        value = tags.get(key)
        if value:
            return str(value[0] if isinstance(value, list) else value).strip()
    return ""


_EDITION_RE = re.compile(r"\s*[\(\[][^)\]]*(unabridged|abridged|audiobook|audible)[^)\]]*[\)\]]", re.I)


def audio_tags(path: Path) -> tuple[str, str]:
    """(title, author) from an audio file's album/artist tags."""
    try:
        f = mutagen.File(path, easy=True)
    except Exception:
        return "", ""
    tags = f.tags if f is not None else None
    title = _first(tags, "album", "title")
    author = _first(tags, "albumartist", "artist", "composer")
    title = _EDITION_RE.sub("", title).strip()
    author = re.split(r"\s*[;/]\s*", author)[0].strip() if author else ""
    return title, author


def duration(path: Path) -> float:
    """The file's length in seconds (kept until the file changes: reading the tags is slow)."""
    from .filecache import get
    return get(path, "seconds", lambda: _duration(path))


def _duration(path: Path) -> float:
    try:
        f = mutagen.File(path)
        return float(f.info.length) if f is not None else 0.0
    except Exception:
        return 0.0


@dataclass
class AudioPart:
    """One playable unit: a whole file, or one chapter of an M4B."""
    path: Path
    title: str
    start: float
    end: float

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)


def embedded_chapters(path: Path) -> list[AudioPart]:
    """Chapters stored inside an M4B/M4A (or any container ffprobe knows)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            creationflags=_NO_WINDOW,
        ).stdout
        chapters = json.loads(out or "{}").get("chapters", [])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    parts = []
    for i, ch in enumerate(chapters, start=1):
        title = (ch.get("tags") or {}).get("title") or f"Chapter {i}"
        parts.append(AudioPart(path, title, float(ch["start_time"]), float(ch["end_time"])))
    return parts


def audio_parts(files: list[Path]) -> list[AudioPart]:
    """A single file with embedded chapters lists its chapters; otherwise one part per file."""
    if len(files) == 1:
        chapters = embedded_chapters(files[0])
        if chapters:
            return chapters
    return [AudioPart(f, f.stem, 0.0, duration(f)) for f in files]


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s"
