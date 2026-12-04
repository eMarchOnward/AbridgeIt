"""Shared bits: the sample rate, the work folder, Stopped, and file names."""

import re
import tempfile
from pathlib import Path

SAMPLE_RATE = 24000
WORK_ROOT = Path(tempfile.gettempdir()) / "abridgeit-speech-work"


class Stopped(Exception):
    """Raised when the user stops a conversion."""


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
