"""Microsoft Edge's online voices through edge-tts (needs an internet connection)."""

import asyncio
import io
import json
import os
import time
from pathlib import Path

import numpy as np

from ..dictionary import pronouncer_for
from ..model import SAMPLE_RATE
from ..settings import TtsSettings
from .base import SpeakerBase, prepare_text

DEFAULT_VOICE = "en-US-EmmaMultilingualNeural"
ATTEMPTS = 4
VOICES_MAX_AGE = 7 * 24 * 3600  # seconds before the cached voice list is fetched again
_CACHE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "AbridgeIt" / "speech"
_VOICES_FILE = _CACHE_DIR / "edge_voices.json"
_voices: list[dict] | None = None


def edge_voices(refresh: bool = False) -> list[dict]:
    """Edge's voice list (ShortName, Locale, LocaleName, Gender, …), cached on disk for a week.

    Falls back to an out-of-date cache when the list can't be fetched.
    """
    global _voices
    if _voices is not None and not refresh:
        return _voices
    fresh = _VOICES_FILE.exists() and time.time() - _VOICES_FILE.stat().st_mtime < VOICES_MAX_AGE
    if fresh and not refresh:
        _voices = json.loads(_VOICES_FILE.read_text(encoding="utf-8"))
        return _voices
    import edge_tts
    try:
        voices = asyncio.run(edge_tts.list_voices())
    except Exception:
        if _VOICES_FILE.exists():
            _voices = json.loads(_VOICES_FILE.read_text(encoding="utf-8"))
            return _voices
        raise
    voices.sort(key=lambda v: (v["Locale"], v["ShortName"]))
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _VOICES_FILE.write_text(json.dumps(voices, indent=1), encoding="utf-8")
    _voices = voices
    return voices


def edge_locale(voice: str) -> str:
    """'en-US-AriaNeural' -> 'en-US'."""
    return "-".join(voice.split("-")[:2])


def _decode(mp3: bytes) -> np.ndarray:
    import soundfile as sf
    audio, rate = sf.read(io.BytesIO(mp3), dtype="float32")
    if rate != SAMPLE_RATE:
        raise RuntimeError(f"Edge TTS sent {rate} Hz audio, expected {SAMPLE_RATE}")
    return audio if audio.ndim == 1 else audio.mean(axis=1)


class EdgeSpeaker(SpeakerBase):
    # Paragraphs requested at once; more is faster but risks being throttled
    batch_size = 4

    def __init__(self, settings: TtsSettings):
        self.s = settings
        self.rate = f"{round((settings.speed - 1) * 100):+d}%"
        self.pitch = f"{settings.edge_pitch:+d}Hz"
        self.pronouncer = pronouncer_for(settings, "respell")

    def _text(self, text: str) -> str:
        text = prepare_text(text)
        return self.pronouncer.respell(text) if self.pronouncer else text

    def phonemes(self, text: str) -> str:
        raise NotImplementedError("Edge voices don't expose phonemes")

    def speak(self, text: str) -> np.ndarray:
        return self.speak_many([text])[0]

    def speak_many(self, texts: list[str]) -> list[np.ndarray]:
        return asyncio.run(self._speak_all(texts))

    async def _speak_all(self, texts: list[str]) -> list[np.ndarray]:
        limit = asyncio.Semaphore(self.batch_size)

        async def one(text):
            async with limit:
                return await self._speak_one(text)
        return await asyncio.gather(*(one(t) for t in texts))

    async def _speak_one(self, text: str) -> np.ndarray:
        import aiohttp
        import edge_tts
        text = self._text(text)
        if not any(c.isalnum() for c in text):
            return np.zeros(0, dtype=np.float32)
        for attempt in range(1, ATTEMPTS + 1):
            try:
                audio = bytearray()
                communicate = edge_tts.Communicate(text, self.s.edge_voice, rate=self.rate, pitch=self.pitch)
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio += chunk["data"]
                return _decode(bytes(audio))
            except (aiohttp.ClientError, asyncio.TimeoutError, edge_tts.exceptions.EdgeTTSException) as e:
                if attempt == ATTEMPTS:
                    raise RuntimeError(f"Edge TTS failed {ATTEMPTS} times (is the internet connection up?): "
                                       f"{e.__class__.__name__}: {e}") from e
                wait = 2 ** attempt
                print(f"  Edge TTS: {e.__class__.__name__} {e}".rstrip() + f" – retrying in {wait}s")
                await asyncio.sleep(wait)
