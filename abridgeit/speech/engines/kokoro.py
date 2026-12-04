"""Kokoro, either through kokoro-onnx (ONNX Runtime) or kokoro (PyTorch)."""

import os
import re
import threading
import warnings
from pathlib import Path

import numpy as np

# Misaki and kokoro load PyTorch code that still uses torch.jit.script; the warning is PyTorch's
# own housekeeping, nothing to act on, and only clutters the output
warnings.filterwarnings("ignore", message=r".*torch\.jit\.script.*deprecated", category=FutureWarning)

from ..dictionary import pronouncer_for, to_misaki
from ..settings import ONNX_LANGS
from ..settings import TtsSettings
from ..textnorm import spoken_numbers
from .base import SpeakerBase, prepare_text


def voice_names(voices_path: str) -> list[str]:
    with np.load(voices_path) as voices:
        return sorted(voices.files)


_kokoro_cache: dict = {}


def _load_kokoro(model_path: str, voices_path: str, provider: str):
    key = (os.path.abspath(model_path), os.path.abspath(voices_path), provider)
    if key not in _kokoro_cache:
        from kokoro_onnx import Kokoro
        for p in (model_path, voices_path):
            if not os.path.isfile(p):
                raise FileNotFoundError(
                    f"{p} not found. Download the model and voices files from "
                    "https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0")
        # kokoro-onnx reads ONNX_PROVIDER when it creates the session
        if provider:
            os.environ["ONNX_PROVIDER"] = provider
        else:
            os.environ.pop("ONNX_PROVIDER", None)
        print(f"Loading {Path(model_path).name}…")
        _kokoro_cache.clear()
        _kokoro_cache[key] = Kokoro(model_path, voices_path)
    return _kokoro_cache[key]


_misaki_cache: dict = {}
_misaki_lock = threading.Lock()


def _misaki_g2p(british: bool):
    """Misaki's English G2P (spaCy + its own lexicon, espeak for unknown words), loaded once."""
    if british not in _misaki_cache:
        from misaki import en, espeak
        print("Loading Misaki phonemizer…")
        _misaki_cache[british] = en.G2P(trf=False, british=british,
                                        fallback=espeak.EspeakFallback(british=british))
    return _misaki_cache[british]


def misaki_text(text: str, pronouncer, british: bool) -> str:
    """Text for Misaki, with dictionary phonemes inline as [word](/phonemes/)."""
    if not pronouncer:
        return text
    # Keep spaces around the inline [word](/phonemes/) so misaki sees it as its own token
    return " ".join(f"[{word.replace('[', '').replace(']', '')}](/{to_misaki(seg, british)}/)"
                    if word else seg.strip()
                    for seg, word in pronouncer.split(text) if word or seg.strip())


# A made-up word espeak pronounces consistently, used to hold a dictionary word's place
_STAND_IN = "Zorbex"


class OnnxSpeaker(SpeakerBase):
    def __init__(self, settings: TtsSettings):
        self.s = settings
        self._stand_in_cache: dict[str, re.Pattern] = {}
        self.kokoro = _load_kokoro(settings.model_path, settings.voices_path, settings.provider)
        for v in filter(None, (settings.voice, settings.blend_voice)):
            if v not in self.kokoro.voices:
                raise ValueError(f"Voice '{v}' is not in {settings.voices_path}")
        style = self.kokoro.get_voice_style(settings.voice)
        if settings.blend_voice and settings.blend_amount > 0:
            other = self.kokoro.get_voice_style(settings.blend_voice)
            style = style * (1 - settings.blend_amount) + other * settings.blend_amount
        self.style = style
        self.pronouncer = pronouncer_for(settings)
        if self.pronouncer:
            self.pronouncer.check_symbols(self.kokoro.tokenizer.vocab)
        # Misaki only does English; other languages stay on espeak
        self.misaki = None
        if settings.phonemizer == "misaki" and settings.language in ("en-us", "en-gb"):
            self.british = settings.language == "en-gb"
            self.misaki = _misaki_g2p(self.british)

    def _espeak(self, text: str) -> str:
        return self.kokoro.tokenizer.phonemize(text, self.s.language)

    def _misaki_phonemes(self, text: str) -> str:
        with _misaki_lock:
            ps = self.misaki(misaki_text(text, self.pronouncer, self.british))[0]
        vocab = self.kokoro.tokenizer.vocab
        return "".join(c for c in ps if c in vocab).strip()

    def _stand_in_pattern(self) -> re.Pattern:
        """Matches espeak's phonemes for _STAND_IN, whatever stress it gets."""
        if self.s.language not in self._stand_in_cache:
            core = re.sub("[ˈˌ]", "", self._espeak(f"a {_STAND_IN}").split()[-1])
            self._stand_in_cache[self.s.language] = re.compile(
                "[ˈˌ]?" + "".join(re.escape(c) + "[ˈˌ]?" for c in core))
        return self._stand_in_cache[self.s.language]

    def phonemes(self, text: str) -> str:
        text = prepare_text(text)
        if self.s.language.startswith("en"):
            # espeak-ng reads 1859 as "one thousand eight hundred..."; Misaki does that one
            # right, but reads 10:30 as "ten: thirty"
            text = spoken_numbers(text)
        if self.misaki:
            return self._misaki_phonemes(text)
        if not self.pronouncer:
            return self._espeak(text)
        segments = self.pronouncer.split(text)
        entries = [seg for seg, word in segments if word]
        if not entries:
            return self._espeak("".join(seg for seg, _ in segments))
        # Phonemize the whole text with a stand-in for each dictionary word, so the words
        # around it keep their context (a lone trailing "a" would be read as the letter A)
        ps = self._espeak("".join(_STAND_IN if word else seg for seg, word in segments))
        hits = list(self._stand_in_pattern().finditer(ps))
        if len(hits) == len(entries):
            out, pos = [], 0
            for m, entry in zip(hits, entries):
                out += [ps[pos:m.start()], entry]
                pos = m.end()
            return "".join(out + [ps[pos:]])
        # Couldn't find the stand-ins: phonemize the pieces separately instead
        return " ".join(seg if word else self._espeak(seg) for seg, word in segments)

    def speak(self, text: str) -> np.ndarray:
        phonemes = self.phonemes(text)
        try:
            audio, _ = self.kokoro.create(
                phonemes, voice=self.style, speed=self.s.speed, lang=self.s.language,
                is_phonemes=True, trim=self.s.trim, sentence_pause=self.s.sentence_pause,
                clause_pause=self.s.clause_pause)
        except ValueError as e:
            # kokoro-onnx raises this for text with nothing pronounceable
            print(f"  skipped (nothing to say): {text[:60]!r} ({e})")
            return np.zeros(0, dtype=np.float32)
        return audio.astype(np.float32)


def _torch_device() -> str:
    import torch
    if torch.cuda.is_available():  # ROCm builds of torch report AMD GPUs here too
        print("Nvidia/AMD GPU available.")
        return "cuda"
    if torch.xpu.is_available():
        print("Intel XPU (GPU) available.")
        return "xpu"
    if torch.backends.mps.is_available():
        print("Apple MPS GPU available.")
        return "mps"
    if torch.is_vulkan_available():
        print("Vulkan GPU available.")
        return "vulkan"
    print("No GPU available. Using CPU.")
    return "cpu"


class TorchSpeaker(SpeakerBase):
    def __init__(self, settings: TtsSettings):
        from kokoro import KPipeline
        self.s = settings
        lang_code = next((k for k, v in ONNX_LANGS.items() if v == settings.lang), settings.voice[:1])
        self.pipeline = KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M",
                                  device=_torch_device())
        voice = self.pipeline.load_voice(settings.voice)
        if settings.blend_voice and settings.blend_amount > 0:
            other = self.pipeline.load_voice(settings.blend_voice)
            voice = voice * (1 - settings.blend_amount) + other * settings.blend_amount
        self.voice = voice
        self.pronouncer = pronouncer_for(settings)
        # Misaki (English only) takes inline phonemes as [word](/phonemes/)
        self.inline_phonemes = lang_code in ("a", "b")
        if self.pronouncer:
            self.pronouncer.check_symbols(self.pipeline.model.vocab)
            if self.pronouncer.phonemes and not self.inline_phonemes:
                print("  dictionary: phoneme entries only work for English with the torch engine; "
                      "respellings still apply")

    def _misaki_text(self, text: str) -> str:
        text = prepare_text(text)
        if not self.pronouncer:
            return text
        if not self.inline_phonemes:
            return self.pronouncer.respell(text)
        return misaki_text(text, self.pronouncer, self.pipeline.lang_code == "b")

    def phonemes(self, text: str) -> str:
        return self.pipeline.g2p(self._misaki_text(text))[0]

    def speak(self, text: str) -> np.ndarray:
        chunks = [r.audio for r in self.pipeline(self._misaki_text(text), voice=self.voice,
                                                  speed=self.s.speed, split_pattern=r"\n\n\n")
                  if r.audio is not None]
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([c.detach().cpu().numpy() for c in chunks]).astype(np.float32)
