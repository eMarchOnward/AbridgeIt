"""Short samples (Named voices → Try it, Save sample…) with any engine; a paid engine's paragraphs are kept
on disk so they're never paid for twice. (Narrating books is narration.py's.)"""

import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from .engines import Speaker, engine_info, make_speaker
from .model import SAMPLE_RATE, WORK_ROOT, Stopped, unique_path
from .settings import TtsSettings, sample_stem
from .text import clean_text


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


# ── Whole book ───────────────────────────────────────────────────────────────

