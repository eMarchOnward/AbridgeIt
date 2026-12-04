"""Spoken bridges: each bridge summary of an abridged version, spoken with Kokoro TTS.

Speech comes from abridgeit.speech (its libraries are the optional "tts" extra), so the engine,
voice blending, the Misaki phonemizer and pronunciation dictionaries behave exactly as there.

Clips live beside the version they belong to:

    audio/abridgeit/chapters/<chapter>/bridges/keep38_b03_<hash>.wav
    audio/abridgeit/chapters/<chapter>/keep38_bridges.json      which clip follows which sentence

A clip's file name carries a hash of its text and of every voice setting, so changing either
makes a new clip while unchanged ones are reused. Each clip is matched to the audiobook's
loudness and gets a little silence before and after, so it sits in the book like the narrator.
"""
from __future__ import annotations

import functools
import hashlib
import importlib.util
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .library import Book, Chapter

SR = 24000                               # Kokoro's sample rate
CLIP_VERSION = 2          # bump when clip processing changes, so clips are remade
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VOICE_LANGS = {"a": "American", "b": "British", "e": "Spanish", "f": "French", "h": "Hindi",
               "i": "Italian", "j": "Japanese", "p": "Portuguese", "z": "Chinese"}

Progress = Callable[[str, float], None]


PROGRAM_DIR = Path(__file__).resolve().parents[1]


def dictionary_tools():
    """The pronunciation dictionary tools (speech/dictionary.py)."""
    from .speech import dictionary
    return dictionary


@functools.cache
def unavailable() -> str:
    """Why speech can't be made ("" if it can). Checked without importing the engine, which takes seconds."""
    missing = [m for m in ("soundfile", "nltk", "kokoro_onnx") if importlib.util.find_spec(m) is None]
    if missing:
        return "Text-to-speech isn't installed. Run: uv sync --extra align --extra tts"
    return ""


def models_dir() -> Path | None:
    """AbridgeIt's models folder (the Kokoro model and voices files), if it's there."""
    d = PROGRAM_DIR / "models"
    return d if d.is_dir() else None


def model_files(settings) -> tuple[str, str]:
    """The Kokoro model and voices files: Settings' own, else those in the models folder."""
    d = models_dir()
    return (settings.tts_model_path or (str(d / "kokoro-v1.0.onnx") if d else ""),
            settings.tts_voices_path or (str(d / "voices-v1.0.bin") if d else ""))


def voice_label(name: str) -> str:
    """'am_michael' -> 'Michael (American male)'."""
    prefix, _, who = name.partition("_")
    lang = VOICE_LANGS.get(prefix[:1], prefix[:1])
    sex = {"f": "female", "m": "male"}.get(prefix[1:2], "")
    return f"{who.capitalize()} ({lang} {sex})".replace(" )", ")")


def voice_names(settings) -> list[str]:
    """The Kokoro voices in the voices file (read directly: importing the engine takes seconds)."""
    d = models_dir()
    with np.load(model_files(settings)[1]) as saved:
        return sorted(saved.files)


def settings_key(settings, profile: dict | None = None) -> str:
    """Everything that changes how a bridge clip sounds."""
    from . import voices
    p = profile or voices.app_profile(settings, "bridge")
    return voices.key(p, settings, CLIP_VERSION, settings.tts_gap_before, settings.tts_gap_after,
                      settings.tts_match_loudness)


def speak(settings, text: str, profile: dict | None = None, forms: dict | None = None) -> np.ndarray:
    """Mono float32 speech at SR (the bridge voice unless another profile is given). forms: the book's spoken
    forms (spoken_forms.py)."""
    from .speech.engines import make_speaker
    from . import voices
    p = profile or voices.app_profile(settings, "bridge")
    audio = make_speaker(voices.tts_settings(p, settings)).speak(speakable(_plain(text), forms))
    return np.asarray(audio, dtype=np.float32)


def speakable(text: str, forms: dict | None = None) -> str:
    """Text as the voice says it (symbols, abbreviations, Roman numerals, units in words), with a book's spoken
    forms (spoken_forms.py) if given. The written text stays as it is; only the voice gets this."""
    from .speech import speakable as prepare
    return prepare(text, forms)


def _plain(text: str) -> str:
    text = re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", text)      # *emphasis*
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- loudness

def lufs(samples: np.ndarray, sr: int = SR) -> float | None:
    """Integrated loudness (EBU R128) of mono float32 samples, via ffmpeg."""
    if len(samples) < sr // 2:
        return None
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(sr), "-ac", "1",
                        "-i", "-", "-af", "ebur128", "-f", "null", "-"],
                       input=samples.astype(np.float32).tobytes(), capture_output=True,
                       creationflags=_NO_WINDOW)
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr.decode("utf-8", "replace"))
    try:
        value = float(found[-1])
    except (IndexError, ValueError):
        return None
    return value if value > -70 else None


def match_loudness(samples: np.ndarray, gain_db: float, sr: int = SR) -> np.ndarray:
    """Apply gain_db, with a limiter catching the peaks the gain pushes past full scale (as audiobook
    mastering does), so the speech really reaches the narrator's loudness."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1",
                        "-i", "-", "-af", f"volume={gain_db:.2f}dB,alimiter=limit=0.95:attack=2:release=40:level=0",
                        "-f", "f32le", "-"],
                       input=samples.astype(np.float32).tobytes(), capture_output=True,
                       creationflags=_NO_WINDOW)
    out = np.frombuffer(r.stdout, dtype=np.float32).copy()
    return out if r.returncode == 0 and len(out) else samples * 10 ** (gain_db / 20)


def book_loudness(book: Book, chapter: Chapter) -> float | None:
    """The narrator's loudness, measured once on a minute of this chapter's audio and remembered."""
    from .audiotools import decode
    store = book.store
    state = store._state()
    if "narration_lufs" in state:
        return state["narration_lufs"]
    al = store.alignment(chapter)
    if not al or not al.span:
        return None
    files = store.audio_paths(al)
    seg = max(al.span, key=lambda s: s.length)
    mid = seg.start + seg.length / 2
    value = lufs(decode(files[seg.file], max(seg.start, mid - 30), min(seg.end, mid + 30), SR))
    if value is not None:
        state = store._state()
        state["narration_lufs"] = value
        store._save_state(state)
    return value


# ---------------------------------------------------------------- clips

@dataclass
class Clip:
    index: int          # which bridge of the version
    after: int          # the sentence it follows (-1: before the first)
    path: Path
    seconds: float


def manifest_path(book: Book, ch: Chapter, keep: int) -> Path:
    return book.store.chapter_dir(ch) / f"keep{keep}_bridges.json"


def clips(book: Book, ch: Chapter, keep: int) -> list[Clip] | None:
    """The version's spoken bridges, or None if they haven't been made (or some are missing)."""
    try:
        m = json.loads(manifest_path(book, ch, keep).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    folder = book.store.chapter_dir(ch) / "bridges"
    out = [Clip(c["index"], c["after"], folder / c["file"], c["seconds"]) for c in m.get("clips", [])]
    v = book.store.version(ch, keep)
    from .spoken_forms import load as spoken_forms
    forms = spoken_forms(book)
    if v is None or len(out) != len(v.bridges) or not all(c.path.exists() for c in out):
        return None
    # A version re-made at the same % has new bridge text: its old clips must not play.
    key = m.get("key", "")
    for c, b in zip(out, v.bridges):
        # clips spoken before the text was prepared for speaking still play, until the bridges are made again
        if c.path.name not in (_clip_name(keep, c.index, key, b.text, forms=forms),
                               _clip_name(keep, c.index, key, b.text, False))                 or c.after != b.after:
            return None
    return out


def _clip_name(keep: int, index: int, key: str, text: str, prepared: bool = True, forms: dict | None = None) -> str:
    """Named after what the voice says, so a clip is made again only when that changes."""
    said = speakable(_plain(text), forms) if prepared else _plain(text)
    h = hashlib.sha1(f"{key}|{said}".encode()).hexdigest()[:10]
    return f"keep{keep}_b{index:02d}_{h}.wav"


def clip_settings_key(book: Book, ch: Chapter, keep: int) -> str:
    try:
        return json.loads(manifest_path(book, ch, keep).read_text(encoding="utf-8")).get("key", "")
    except (OSError, ValueError):
        return ""


def generate(book: Book, ch: Chapter, keep: int, settings, progress: Progress = lambda *_: None,
             should_stop: Callable[[], bool] = lambda: False) -> list[Clip]:
    """Speak every bridge of a version (reusing clips that haven't changed) and save the list."""
    import soundfile as sf
    from .audiotools import Stopped
    v = book.store.version(ch, keep)
    if v is None:
        raise ValueError(f"{ch.title} has no {keep}% version.")
    folder = book.store.chapter_dir(ch) / "bridges"
    folder.mkdir(parents=True, exist_ok=True)
    from . import voices
    profile = voices.profile(book, settings, "bridge")
    key = settings_key(settings, profile)
    target = book_loudness(book, ch) if settings.tts_match_loudness else None
    from .spoken_forms import load as spoken_forms
    forms = spoken_forms(book)
    made, out = 0, []
    for i, b in enumerate(v.bridges):
        if should_stop():
            raise Stopped()
        text = _plain(b.text)
        path = folder / _clip_name(keep, i, key, b.text, forms=forms)
        if not path.exists():
            progress(f"Speaking bridge {i + 1} of {len(v.bridges)}…", i / max(1, len(v.bridges)))
            audio = speak(settings, text, profile, forms)
            if target is not None:
                level = lufs(audio)
                if level is not None:
                    audio = match_loudness(audio, target - level)
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            if peak > 0.99:
                audio = audio * (0.99 / peak)
            audio = np.concatenate([np.zeros(int(settings.tts_gap_before * SR), np.float32), audio,
                                    np.zeros(int(settings.tts_gap_after * SR), np.float32)])
            sf.write(path, audio, SR, subtype="PCM_16")
            made += 1
        out.append(Clip(i, b.after, path, sf.info(path).duration))
    # drop this version's clips that are no longer used (old voice settings or old bridge text)
    keep_names = {c.path.name for c in out}
    for old in folder.glob(f"keep{keep}_b*.wav"):
        if old.name not in keep_names:
            old.unlink(missing_ok=True)
    manifest_path(book, ch, keep).write_text(json.dumps({
        "key": key, "voice": profile.get("voice", ""), "made": made,
        "clips": [{"index": c.index, "after": c.after, "file": c.path.name, "seconds": round(c.seconds, 3)}
                  for c in out]}, indent=1), encoding="utf-8")
    progress(f"Spoke {made} bridge(s), reused {len(out) - made}.", 1.0)
    return out


def delete(book: Book, ch: Chapter, keep: int) -> None:
    """Remove a version's spoken bridges (when the version itself is deleted)."""
    manifest_path(book, ch, keep).unlink(missing_ok=True)
    folder = book.store.chapter_dir(ch) / "bridges"
    for f in folder.glob(f"keep{keep}_b*.wav"):
        f.unlink(missing_ok=True)
