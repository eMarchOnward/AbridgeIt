"""Decoding audio, Whisper transcription (cached), and finding the narrator's pauses."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np

SR = 16000
WHISPER_MODEL = "tiny.en"      # tiny times words better than base in our tests, and is ~3x faster
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Stopped(Exception):
    pass


def decode(path: Path, start: float, end: float, sr: int = SR) -> np.ndarray:
    """Mono float32 samples of path[start:end]."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(path),
         "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True, check=True, creationflags=_NO_WINDOW).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


@dataclass
class Word:
    w: str
    file: int
    start: float
    end: float


_whisper = None


def _model():
    global _whisper
    if _whisper is None:
        import os
        from faster_whisper import WhisperModel
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
                                cpu_threads=max(1, (os.cpu_count() or 4)))
    return _whisper


def transcribe(cache_dir: Path, path: Path, file: int, start: float, end: float,
               progress: Callable[[float], None] | None = None,
               should_stop: Callable[[], bool] = lambda: False) -> list[Word]:
    """Word timestamps (file times) for path[start:end], cached in cache_dir."""
    # Keyed by the file's name, so linking, moving or dropping other files doesn't mix transcripts up.
    # (An older naming by file position, "10_…", was dropped: with audio files named "1.mp3", "2.mp3"…
    # it made one file's transcript stand in for another's.)
    stem = re.sub(r"[^\w.-]+", "_", path.stem)[:60]
    cache = cache_dir / f"{stem}_{start:.2f}_{end:.2f}_{WHISPER_MODEL}.json"
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        # the words are this file's, whatever position it had when they were saved
        return [Word(w["w"], file, w["start"], w["end"]) for w in saved]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    audio = decode(path, start, end)
    segments, _ = _model().transcribe(audio, language="en", word_timestamps=True, beam_size=1,
                                      condition_on_previous_text=False, vad_filter=False)
    words: list[Word] = []
    total = max(end - start, 1e-6)
    for seg in segments:
        if should_stop():
            raise Stopped()
        words += [Word(w.word, file, start + w.start, start + w.end) for w in seg.words]
        if progress:
            progress(min(1.0, seg.end / total))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([asdict(w) for w in words]), encoding="utf-8")
    return words


def pauses(audio: np.ndarray, offset: float = 0.0, min_len: float = 0.12,
           frame: float = 0.01) -> list[tuple[float, float]]:
    """Silent stretches (start, end) in seconds + offset: frames 30 dB below the speech level."""
    n = int(SR * frame)
    if len(audio) < n:
        return []
    frames = audio[: len(audio) // n * n].reshape(-1, n)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)
    quiet = db < np.percentile(db, 90) - 30
    out, start = [], None
    for i, q in enumerate(np.append(quiet, False)):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * frame >= min_len:
                out.append((offset + start * frame, offset + i * frame))
            start = None
    return out
