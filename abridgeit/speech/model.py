"""What every source produces and every engine and renderer works on."""

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

SAMPLE_RATE = 24000
WORK_ROOT = Path(tempfile.gettempdir()) / "abridgeit-speech-work"


class Stopped(Exception):
    """Raised when the user stops a conversion."""


@dataclass
class Chapter:
    title: str
    paragraphs: list[str] = field(default_factory=list)


@dataclass
class Book:
    name: str           # used for output file names
    title: str
    author: str
    chapters: list[Chapter]
    cover: Path | None = None
    track: tuple[int, int] | None = None  # (n, total) of a single file within its folder


def safe_filename(name: str, max_len: int = 120) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].rstrip(" .") or "untitled"


def unique_path(path: Path) -> Path:
    """path, or path with _2, _3, … appended if it already exists."""
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    return candidate
