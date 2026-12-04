"""What each engine is and can do, so the rest of the program doesn't need to know engines by name.

Adding an engine: write a Speaker (see base.py), then add an Engine to ENGINES in __init__.py.
Engines other than Kokoro and Edge keep their own settings in TtsSettings.engine_options[engine id],
described by their `options`, and the Conversion Settings window builds their rows from them.
"""

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Voice:
    id: str             # what the engine is given, e.g. "en-US-Chirp3-HD-Charon"
    name: str           # what people see, e.g. "Charon"
    locale: str         # e.g. "en-US"
    gender: str = ""    # "Female", "Male" or ""


@dataclass(frozen=True)
class Option:
    """A setting of its own an engine keeps in TtsSettings.engine_options[engine id]."""
    key: str
    label: str
    kind: str                       # "voice" (picked from the engine's voices) or "text" (a line of text)
    default: object = ""
    tip: str = ""
    placeholder: str = ""


@dataclass(frozen=True)
class Engine:
    id: str
    label: str
    make: Callable                  # TtsSettings -> Speaker
    short: str = ""                 # e.g. "Chirp 3 HD", for voice descriptions ("" = label)
    online: bool = False
    # What its settings window shows and its text gets
    kokoro_voices: bool = False     # Kokoro voices: voice file, blend, language
    phonemizer: bool = False        # choice of Misaki or espeak
    sentence_pauses: bool = False   # extra pauses after . ! ? and , ; :, and trimming silence
    pitch: bool = False
    speed: tuple | None = (0.5, 2.0)  # range it accepts, None if it can't change speed
    phonemes: bool = False          # can show phonemes (Show Phonemes, Get Phonemes)
    # How it takes phoneme dictionary entries (see dictionary.Pronouncer): "phonemes" (Kokoro),
    # "ipa" (sent as standard IPA, e.g. Google's custom pronunciations), or "respell" (it can't, so
    # an entry's respelling is used instead)
    pronunciations: str = "respell"
    needs_model_files: bool = False
    word_timings: bool = False      # says when each word is spoken (speak_timed): exact sentence times
    # Online engines
    account: str = ""               # credentials.ACCOUNTS key it needs ("" = none)
    voices: Callable | None = None  # (refresh: bool) -> list[Voice], for the voice picker
    price_per_million: float = 0.0  # US dollars per million characters, roughly (0 = free)
    free_per_month: int = 0         # characters free each month
    price_note: str = ""
    options: tuple = field(default_factory=tuple)

    @property
    def paid(self) -> bool:
        return self.price_per_million > 0

    def option_defaults(self) -> dict:
        return {o.key: o.default for o in self.options}

