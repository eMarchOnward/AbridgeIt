"""TtsSettings: everything that shapes the spoken audio, shared by all engines."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Kokoro voice names start with a language letter; kokoro-onnx wants espeak language codes
ONNX_LANGS = {"a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi", "i": "it",
              "j": "ja", "p": "pt-br", "z": "cmn"}

# Bump when textnorm changes what gets spoken, so cached chapter audio is re-rendered
TEXT_VERSION = 1


@dataclass
class TtsSettings:
    model_path: str = ""          # onnx engine only
    voices_path: str = ""         # onnx engine only
    engine: str = "onnx"          # an id in engines.REGISTRY: "onnx", "torch", "edge", "google-chirp", …
    voice: str = "af_heart"       # kokoro voice
    edge_voice: str = "en-US-EmmaMultilingualNeural"
    edge_pitch: int = 0           # Hz, edge only
    blend_voice: str = ""         # second voice to mix in ("" = none)
    blend_amount: float = 0.5     # share of blend_voice, 0..1
    lang: str = ""                # "" = derived from the voice name
    speed: float = 1.0            # kokoro-onnx accepts 0.5..2.0
    sentence_pause: float = 0.25  # seconds, added by kokoro-onnx after . ! ? (onnx only)
    clause_pause: float = 0.1     # seconds, added by kokoro-onnx after , ; : (onnx only)
    trim: bool = True             # trim the model's silence between batches (onnx only)
    paragraph_pause: float = 0.6  # seconds
    chapter_pause: float = 2.0    # seconds
    read_titles: bool = True
    provider: str = ""            # ONNX Runtime execution provider ("" = default)
    phonemizer: str = "misaki"    # onnx only: "misaki" (English; others use espeak) or "espeak"
    # pronunciation dictionary files, highest priority first: a word's entry in an earlier
    # dictionary wins over its entries in later ones
    dictionaries: list[str] = field(default_factory=list)
    # settings of engines other than Kokoro and Edge: {engine id: {option: value}}
    engine_options: dict = field(default_factory=dict)

    def __post_init__(self):
        self.dictionaries = [d for d in self.dictionaries if d]

    @property
    def kokoro(self) -> bool:
        return self.engine in ("onnx", "torch") or self.engine not in _known_engines()

    def options(self) -> dict:
        """This engine's own settings (engine_options), with its defaults for what's missing."""
        from .engines import engine_info
        return {**engine_info(self.engine).option_defaults(), **(self.engine_options.get(self.engine) or {})}

    @property
    def language(self) -> str:
        if self.engine == "edge":
            return "-".join(self.edge_voice.split("-")[:2]).lower()
        if not self.kokoro:
            return "-".join(str(self.options().get("voice", "")).split("-")[:2]).lower()
        return self.lang or ONNX_LANGS.get(self.voice[:1], "en-us")

    @property
    def voice_label(self) -> str:
        """The voice as it appears in output file names."""
        if self.engine == "edge":
            return self.edge_voice
        return str(self.options().get("voice", "")) if not self.kokoro else self.voice

    def audio_key(self) -> str:
        """Everything that changes the rendered audio, for cache invalidation."""
        d = asdict(self)
        d["model_path"] = Path(self.model_path).name
        del d["voices_path"], d["provider"], d["engine_options"]
        if self.kokoro or self.engine == "edge":
            for k in _EDGE_ONLY if self.engine != "edge" else _KOKORO_ONLY:
                del d[k]
        else:   # keys of Kokoro and Edge stay as they were, so their cached chapters stay valid
            for k in _EDGE_ONLY + _KOKORO_ONLY:
                del d[k]
            d["options"] = self.options()
        if self.engine != "onnx":
            del d["phonemizer"]
        d["text_version"] = TEXT_VERSION
        # Editing a dictionary should re-render, so key on their contents, in order. One or none
        # keeps the key it had when there could only be one, so cached chapters stay valid.
        hashes = [hashlib.sha1(Path(p).read_bytes()).hexdigest() for p in d.pop("dictionaries")]
        d["dictionary"] = hashes[0] if len(hashes) == 1 else hashes or ""
        return json.dumps(d, sort_keys=True)


# Settings the other engines ignore, left out of audio_key so changing them doesn't re-render
_EDGE_ONLY = ("edge_voice", "edge_pitch")
_KOKORO_ONLY = ("model_path", "voice", "blend_voice", "blend_amount", "lang", "sentence_pause",
                "clause_pause", "trim")


def _known_engines():
    from .engines import REGISTRY
    return REGISTRY


# Short language tags for sample file names (us_adam rather than am_adam)
_LANG_ABBR = {"a": "us", "b": "uk", "e": "es", "f": "fr", "h": "hi", "i": "it",
              "j": "ja", "p": "pt", "z": "zh"}


def _voice_abbr(voice: str) -> str:
    prefix, _, name = voice.partition("_")
    return f"{_LANG_ABBR.get(prefix[:1], prefix)}_{name}" if name else voice


def _hundredths(seconds: float) -> str:
    return str(round(seconds * 100))


def sample_stem(s: TtsSettings, paragraphs: int = 1) -> str:
    """File name describing the settings, e.g. us_adam_spd95_sp25s_cp10s."""
    if s.engine == "edge":
        parts = [f"edge_{s.edge_voice.removesuffix('Neural')}", f"spd{round(s.speed * 100)}"]
        if s.edge_pitch:
            parts.append(f"pitch{s.edge_pitch:+d}")
        if paragraphs > 1:
            parts.append(f"pp{_hundredths(s.paragraph_pause)}s")
        if s.dictionaries:
            parts.append("dict")
        return "_".join(parts)
    if not s.kokoro:
        options = s.options()
        voice = str(options.get("voice", "")).replace("-Chirp3-HD-", "_")
        parts = [s.engine.split("-")[-1], voice.replace("-", "")]
        if s.speed != 1.0:
            parts.append(f"spd{round(s.speed * 100)}")
        if options.get("prompt"):
            parts.append("styled")
        if paragraphs > 1:
            parts.append(f"pp{_hundredths(s.paragraph_pause)}s")
        if s.dictionaries:
            parts.append("dict")
        return "_".join(parts)
    voice = _voice_abbr(s.voice)
    if s.blend_voice and s.blend_amount > 0:
        voice += f"+{_voice_abbr(s.blend_voice)}{round(s.blend_amount * 100)}"
    parts = [voice]
    if s.lang and s.lang != ONNX_LANGS.get(s.voice[:1]):
        parts.append(s.lang.replace("-", ""))
    parts.append(f"spd{round(s.speed * 100)}")
    if s.engine == "onnx":
        parts += [f"sp{_hundredths(s.sentence_pause)}s", f"cp{_hundredths(s.clause_pause)}s"]
        if not s.trim:
            parts.append("notrim")
        if s.phonemizer == "espeak":
            parts.append("espeak")
    if paragraphs > 1:
        parts.append(f"pp{_hundredths(s.paragraph_pause)}s")
    if s.dictionaries:
        parts.append("dict")
    if s.engine == "torch":
        parts.append("torch")
    return "_".join(parts)
