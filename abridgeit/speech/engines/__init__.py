"""Speech engines. Each turns a paragraph into 24 kHz mono float32 audio.

REGISTRY says what each engine is and can do (see registry.py); make_speaker makes one.
"""

from ..settings import TtsSettings
from .base import Speaker
from .edge import EdgeSpeaker, edge_locale, edge_voices
from .kokoro import OnnxSpeaker, TorchSpeaker, voice_names
from .registry import Engine, Option, Voice


def _edge_voice_list(refresh: bool = False) -> list[Voice]:
    return [Voice(v["ShortName"], v["ShortName"].split("-", 2)[-1].removesuffix("Neural"), v["Locale"],
                  v.get("Gender", "")) for v in edge_voices(refresh)]


def _chirp(settings: TtsSettings):
    from .google import ChirpSpeaker
    return ChirpSpeaker(settings, settings.options())


def _gemini(settings: TtsSettings):
    from .google import GeminiSpeaker
    return GeminiSpeaker(settings, settings.options())


def _chirp_voices(refresh: bool = False):
    from .google import chirp_voices
    return chirp_voices(refresh)


_GOOGLE_VOICE = Option("voice", "Voice", "voice", "en-US-Chirp3-HD-Charon")

REGISTRY: dict[str, Engine] = {e.id: e for e in (
    Engine("onnx", "Kokoro (ONNX Runtime)", OnnxSpeaker, short="Kokoro", kokoro_voices=True, phonemizer=True,
           sentence_pauses=True, phonemes=True, pronunciations="phonemes", needs_model_files=True),
    Engine("torch", "Kokoro (PyTorch)", TorchSpeaker, short="Kokoro", kokoro_voices=True, phonemes=True,
           pronunciations="phonemes"),
    Engine("edge", "Microsoft Edge (online)", EdgeSpeaker, short="Edge", online=True, pitch=True, speed=(0.5, 2.0),
           voices=_edge_voice_list, word_timings=True),
    Engine("google-chirp", "Google Chirp 3 HD (online, paid)", _chirp, short="Chirp 3 HD", online=True, speed=(0.25, 2.0),
           account="google", voices=_chirp_voices, price_per_million=30.0, free_per_month=1_000_000,
           pronunciations="ipa",
           price_note="$30 per million characters after the first million each month",
           options=(_GOOGLE_VOICE,)),
    Engine("google-gemini", "Google Gemini 2.5 Flash TTS (online, paid)", _gemini, short="Gemini TTS", online=True, speed=None,
           account="google", voices=_chirp_voices, price_per_million=25.0,
           price_note="billed by audio length: very roughly $20–40 per million characters",
           options=(_GOOGLE_VOICE,
                    Option("prompt", "Style", "text", "",
                           tip="How Gemini should read, in plain words. It changes the delivery from paragraph "
                               "to paragraph less than you might hope, and costs a little per request.",
                           placeholder="e.g. Read like a calm, warm documentary narrator"))),
)}

# id -> label, for menus
ENGINES = {k: e.label for k, e in REGISTRY.items()}


def engine_info(engine: str) -> Engine:
    """The engine's description (Kokoro ONNX for an unknown id, as make_speaker does)."""
    return REGISTRY.get(engine) or REGISTRY["onnx"]


def make_speaker(settings: TtsSettings) -> Speaker:
    return engine_info(settings.engine).make(settings)


def phonemize(settings: TtsSettings, text: str) -> str:
    """The phonemes the engine would speak for text (handy for writing dictionary entries)."""
    from ..text import clean_text
    return make_speaker(settings).phonemes(clean_text(text))


def missing_files(settings: TtsSettings) -> list[str]:
    """Model and dictionary files (and API keys) speaking with these settings needs that aren't there."""
    from pathlib import Path
    from .. import credentials
    info = engine_info(settings.engine)
    need = list(settings.dictionaries)
    if info.needs_model_files:
        need += [settings.model_path, settings.voices_path]
    missing = [p for p in need if not p or not Path(p).is_file()]
    if info.account and not credentials.get(info.account):
        missing.append(f"{credentials.ACCOUNTS[info.account][0]} (add it in Settings)")
    return missing
