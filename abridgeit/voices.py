"""Voice profiles for text-to-speech: who reads what.

    narrator  reads the book's own text when AbridgeIt makes the audiobook (EPUB-only books)
    bridge    reads the bridge summaries, so they sound apart from the book

A profile is a plain dict of PROFILE_FIELDS. The app has one of each (Settings: the bridge profile
is the older tts_* fields, the narrator one is Settings.narrator_voice); a book can override either
in its book.json ("voices": {"narrator": {...}, "bridge": {...}}) — only the fields it sets.

A profile with a "conversion" is one of NarrateIt's named conversion settings: NarrateIt's values are
used (every option it has, its engines too), with the profile's own dictionaries. Its other fields are
filled in from NarrateIt (from_narrateit), so what reads them (describe, bridge_words) still works.
"""
from __future__ import annotations

import hashlib
import json

ROLES = {"bridge": "Bridges", "narrator": "Narrator"}     # in the order the Voices tabs show them
PROFILE_FIELDS = ("conversion", "engine", "voice", "blend_voice", "blend_amount", "edge_voice", "speed",
                  "sentence_pause", "clause_pause", "paragraph_pause", "phonemizer", "dictionaries")
FROM_CONVERSION = ("engine", "voice", "blend_voice", "blend_amount", "edge_voice", "speed",
                   "sentence_pause", "clause_pause", "paragraph_pause", "phonemizer")
DEFAULT_NARRATOR = {"engine": "onnx", "voice": "am_michael", "blend_voice": "", "blend_amount": 0,
                    "edge_voice": "en-US-AndrewMultilingualNeural", "speed": 1.0, "sentence_pause": 0.25,
                    "clause_pause": 0.1, "paragraph_pause": 0.6, "phonemizer": "misaki", "dictionaries": []}


def narrateit():
    """NarrateIt's api module, or None if the NarrateIt installed is older than it."""
    try:
        from narrateit import api
    except ImportError:
        return None
    return api


def from_narrateit(p: dict) -> dict:
    """The profile with its conversion's values filled in (unchanged if it has none, or NarrateIt can't be read)."""
    api = narrateit() if p.get("conversion") else None
    if api is None:
        return p
    try:
        c = api.conversion(p["conversion"])
    except Exception:
        return p
    return {**p, **{f: c[f] for f in FROM_CONVERSION if f in c}}


def app_profile(settings, role: str) -> dict:
    if role == "bridge":
        p = {f: getattr(settings, f"tts_{f}") for f in PROFILE_FIELDS if hasattr(settings, f"tts_{f}")}
        p.setdefault("paragraph_pause", 0.6)
        return from_narrateit(p)
    return from_narrateit({**DEFAULT_NARRATOR, **(settings.narrator_voice or {})})


def set_app_profile(settings, role: str, profile: dict) -> None:
    if role == "bridge":
        for f in PROFILE_FIELDS:
            if hasattr(settings, f"tts_{f}") and f in profile:
                setattr(settings, f"tts_{f}", profile[f])
    else:
        settings.narrator_voice = {f: profile[f] for f in PROFILE_FIELDS if f in profile}


def profile(book, settings, role: str, own_voice: bool = True) -> dict:
    """The voice used for this book: the app's, with whatever the book overrides (unless own_voice is False)."""
    base = app_profile(settings, role)
    own = (getattr(book, "voices", None) or {}).get(role) if book is not None and own_voice else None
    # a book's own voice saved before conversions existed is its own settings, not the app's conversion
    p = from_narrateit({**base, "conversion": "", **own}) if own else dict(base)
    # the book's own pronunciation dictionary comes first, so its entries win
    if book is not None and (book.folder / "pronunciation.txt").exists():
        own_dict = str(book.folder / "pronunciation.txt")
        p["dictionaries"] = [own_dict] + [d for d in p.get("dictionaries") or [] if d != own_dict]
    return p


def overridden(book, role: str) -> bool:
    return bool((getattr(book, "voices", None) or {}).get(role))


def tts_settings(p: dict, settings):
    """A profile as epub2tts-kokoro's TtsSettings (model files from Settings, or its own models folder)."""
    from epub2tts_kokoro.settings import TtsSettings
    from .bridge_audio import models_dir
    api = narrateit() if p.get("conversion") else None
    if api is not None:
        s = api.tts_settings(p["conversion"], list(p.get("dictionaries") or []))
        s.read_titles = False
        return s
    d = models_dir()
    model = settings.tts_model_path or (str(d / "kokoro-v1.0.onnx") if d else "")
    voices = settings.tts_voices_path or (str(d / "voices-v1.0.bin") if d else "")
    return TtsSettings(
        model_path=model, voices_path=voices, engine=p["engine"], voice=p["voice"],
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
    api = narrateit() if p.get("conversion") else None
    if api is not None:
        try:
            return f"NarrateIt's “{p['conversion']}” ({api.describe(p['conversion'])})"
        except Exception:
            return f"NarrateIt's “{p['conversion']}”"
    if p.get("engine") == "edge":
        return p.get("edge_voice", "")
    s = voice_label(p["voice"])
    if p.get("blend_voice") and p.get("blend_amount"):
        s += f" + {p['blend_amount']}% {voice_label(p['blend_voice']).split(' (')[0]}"
    return s + (f", {p['speed']:g}×" if p.get("speed", 1) != 1 else "")
