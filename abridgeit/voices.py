"""Voice profiles for text-to-speech: who reads what.

    narrator  reads the book's own text when AbridgeIt makes the audiobook (EPUB-only books)
    bridge    reads the bridge summaries, so they sound apart from the book

A profile is a plain dict of PROFILE_FIELDS. The app has one of each (Settings: the bridge profile
is the older tts_* fields, the narrator one is Settings.narrator_voice); a book can override either
in its book.json ("voices": {"narrator": {...}, "bridge": {...}}) — only the fields it sets.

A profile with a "conversion" uses one of the named voices (voice_sets.py, once NarrateIt's conversion
settings): its values are used (every option, every engine), with the profile's own dictionaries. Its
other fields are filled in from it (with_named_voice), so what reads them (describe, bridge_words) still works.
"""
from __future__ import annotations

import hashlib
import json

ROLES = {"bridge": "Bridges", "narrator": "Narrator"}     # the roles' names (their tabs: Abridge, Narrate / Summary)
TABS = {"bridge": "Abridge", "narrator": "Narrate / Summary"}
PROFILE_FIELDS = ("conversion", "engine", "voice", "blend_voice", "blend_amount", "edge_voice", "speed",
                  "sentence_pause", "clause_pause", "paragraph_pause", "phonemizer", "dictionaries",
                  "paragraphs", "piece_chars")
FROM_CONVERSION = ("engine", "voice", "blend_voice", "blend_amount", "edge_voice", "speed",
                   "sentence_pause", "clause_pause", "paragraph_pause", "phonemizer", "paragraphs", "piece_chars")
DEFAULT_NARRATOR = {"engine": "onnx", "voice": "am_michael", "blend_voice": "", "blend_amount": 0,
                    "edge_voice": "en-US-AndrewMultilingualNeural", "speed": 1.0, "sentence_pause": 0.25,
                    "clause_pause": 0.1, "paragraph_pause": 0.6, "phonemizer": "misaki", "dictionaries": [],
                    # narrating: a paragraph at a time, in pieces of at most piece_chars (narration.py)
                    "paragraphs": True, "piece_chars": 1000}


def named_voices():
    """The named voices module (voice_sets.py)."""
    from . import voice_sets
    return voice_sets


def with_named_voice(p: dict) -> dict:
    """The profile with its named voice's values filled in (unchanged if it has none, or it can't be read)."""
    if not p.get("conversion"):
        return p
    try:
        c = named_voices().get(p["conversion"])
    except Exception:
        return p
    return {**p, **{f: c[f] for f in FROM_CONVERSION if f in c}}


def app_profile(settings, role: str) -> dict:
    if role == "bridge":
        p = {f: getattr(settings, f"tts_{f}") for f in PROFILE_FIELDS if hasattr(settings, f"tts_{f}")}
        p.setdefault("paragraph_pause", 0.6)
        return with_named_voice(p)
    return with_named_voice({**DEFAULT_NARRATOR, **(settings.narrator_voice or {})})


def set_app_profile(settings, role: str, profile: dict) -> None:
    if role == "bridge":
        for f in PROFILE_FIELDS:
            if hasattr(settings, f"tts_{f}") and f in profile:
                setattr(settings, f"tts_{f}", profile[f])
    else:
        settings.narrator_voice = {f: profile[f] for f in PROFILE_FIELDS if f in profile}


def profile(book, settings, role: str, own_voice: bool = True, book_dictionaries: bool = True) -> dict:
    """The voice used for this book: the app's, with whatever the book overrides (unless own_voice is False),
    and the book's own dictionaries first (unless book_dictionaries is False: the voice as it's set)."""
    base = app_profile(settings, role)
    if hasattr(book, "sync"):
        book.sync()                      # settings saved by another window's copy of the book
    own = (getattr(book, "voices", None) or {}).get(role) if book is not None and own_voice else None
    # a book's own voice saved before conversions existed is its own settings, not the app's conversion
    p = with_named_voice({**base, "conversion": "", **own}) if own else dict(base)
    return with_book_dictionaries(book, p) if book_dictionaries else p


def with_book_dictionaries(book, p: dict) -> dict:
    """The profile with the book's own dictionaries first (pronounce.dictionaries), so their entries win."""
    if book is None:
        return p
    from .dictionary_files import same
    from .pronounce import dictionaries
    own = dictionaries(book)
    if not own:
        return p
    return {**p, "dictionaries": own + [d for d in p.get("dictionaries") or [] if not any(same(d, o) for o in own)]}


def overridden(book, role: str) -> bool:
    return bool((getattr(book, "voices", None) or {}).get(role))


def tts_settings(p: dict, settings):
    """A profile as speech's TtsSettings (model files from Settings, or AbridgeIt's models folder)."""
    from .speech.settings import TtsSettings
    from .bridge_audio import model_files
    if p.get("conversion"):
        s = named_voices().tts_settings(p["conversion"], list(p.get("dictionaries") or []), settings)
        s.read_titles = False
        return s
    model, voices = model_files(settings)
    return TtsSettings(
        model_path=model, voices_path=voices, provider=getattr(settings, "tts_provider", ""), engine=p["engine"], voice=p["voice"],
        edge_voice=p.get("edge_voice") or DEFAULT_NARRATOR["edge_voice"], blend_voice=p.get("blend_voice") or "",
        blend_amount=(p.get("blend_amount") or 0) / 100, speed=p.get("speed", 1.0),
        sentence_pause=p.get("sentence_pause", 0.25), clause_pause=p.get("clause_pause", 0.1),
        paragraph_pause=p.get("paragraph_pause", 0.6), phonemizer=p.get("phonemizer", "misaki"),
        dictionaries=list(p.get("dictionaries") or []), read_titles=False)


def key(p: dict, settings, *extra) -> str:
    """Fingerprint of everything that changes how speech sounds."""
    return hashlib.sha1((tts_settings(p, settings).audio_key() + json.dumps(extra)).encode()).hexdigest()[:10]


def describe(p: dict) -> str:
    from .bridge_audio import voice_label
    if p.get("conversion"):
        try:
            return f"“{p['conversion']}” ({named_voices().describe(p['conversion'])})"
        except Exception:
            return f"“{p['conversion']}”"
    if p.get("engine") == "edge":
        return p.get("edge_voice", "")
    s = voice_label(p["voice"])
    if p.get("blend_voice") and p.get("blend_amount"):
        s += f" + {p['blend_amount']}% {voice_label(p['blend_voice']).split(' (')[0]}"
    return s + (f", {p['speed']:g}×" if p.get("speed", 1) != 1 else "")
