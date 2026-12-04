"""Named voices: sets of speech settings (engine, voice and blend, language, speed, pauses…) that the
narrator and bridge voices can use, by name. They were NarrateIt's "conversion settings".

They're kept in %APPDATA%/AbridgeIt/voices.json as {name: values}, with "_default" naming the default
one. Until AbridgeIt has saved its own, NarrateIt's (%APPDATA%/NarrateIt/conversion_settings.json)
are read, without changing them.

    names()                         the named voices, the default first
    default()                       the default's name
    get(name)                       its values, every setting filled in (the default's if there's no such voice)
    tts_settings(name, dicts, app)  TtsSettings to speak with it
    describe(name)                  in a few words: "Michael (American male) + 25% Puck, 1.1×"
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULTS: dict = {
    "engine": "onnx",
    "voice": "af_heart",
    "blend_voice": "",
    "blend_amount": 50,          # percent
    "lang": "",                  # "" = from the voice
    "phonemizer": "misaki",
    "edge_locale": "en-US",
    "edge_voice": "en-US-EmmaMultilingualNeural",
    "edge_pitch": 0,
    "speed": 1.0,
    "sentence_pause": 0.25,
    "clause_pause": 0.1,
    "paragraph_pause": 0.6,
    "chapter_pause": 2.0,
    "trim": True,
    "read_titles": True,
    "output_mode": "m4b",        # "m4b", "chapters" or "single" (NarrateIt's; exporting chooses its own)
    "bitrate": "128k",
    "engine_options": {},        # other engines' own settings: {engine id: {option: value}}
    # narrating a book: speak a paragraph at a time (better flow; sentence times are found in the audio
    # afterwards) or a sentence at a time (exact sentence times)
    "paragraphs": True,
    "piece_chars": 1000,         # longest piece spoken at once; longer paragraphs are split between sentences
}
DEFAULT_KEY = "_default"


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / ".config")


def path() -> Path:
    return _appdata() / "AbridgeIt" / "voices.json"


def narrateit_paths() -> tuple[Path, Path]:
    """NarrateIt's conversion settings and its settings (for the default's name)."""
    d = _appdata() / "NarrateIt"
    return d / "conversion_settings.json", d / "settings.json"


def complete(values: dict | None) -> dict:
    """values with every setting, the defaults filling in what's missing."""
    return {k: copy.deepcopy((values or {}).get(k, v)) for k, v in DEFAULTS.items()}


def _read(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _load() -> tuple[dict[str, dict], str]:
    """({name: values}, default name)."""
    data = _read(path())
    if data:
        default = str(data.pop(DEFAULT_KEY, ""))
    else:
        sets_path, settings_path = narrateit_paths()
        data, default = _read(sets_path), str(_read(settings_path).get("default_conversion", ""))
    sets = {str(n): complete(v) for n, v in data.items() if isinstance(v, dict)} or {"Default": complete(None)}
    if default not in sets:
        default = sorted(sets, key=str.lower)[0]
    return sets, default


def load_all() -> tuple[dict[str, dict], str]:
    """Every named voice {name: values} and the default's name, to edit and then save_all."""
    return _load()


def save_all(sets: dict[str, dict], default_name: str) -> None:
    """Save the named voices as AbridgeIt's own (NarrateIt's are only read until the first save)."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {n: complete(v) for n, v in sets.items()}
    data[DEFAULT_KEY] = default_name if default_name in sets else sorted(sets, key=str.lower)[0]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def default() -> str:
    return _load()[1]


def names() -> list[str]:
    sets, first = _load()
    return [first] + sorted((n for n in sets if n != first), key=str.lower)


def get(name: str) -> dict:
    sets, first = _load()
    return dict(sets.get(name) or sets[first])


def tts_settings(name: str, dictionaries: list[str], app):
    """Settings to speak with the named voice; model files from AbridgeIt's settings (app)."""
    from .speech.settings import TtsSettings
    from .bridge_audio import model_files
    c = get(name)
    model, voices = model_files(app)
    return TtsSettings(
        model_path=model, voices_path=voices, provider=getattr(app, "tts_provider", ""),
        engine=c["engine"], voice=c["voice"], edge_voice=c["edge_voice"], edge_pitch=c["edge_pitch"],
        blend_voice=c["blend_voice"], blend_amount=c["blend_amount"] / 100, lang=c["lang"],
        speed=c["speed"], sentence_pause=c["sentence_pause"], clause_pause=c["clause_pause"],
        trim=c["trim"], paragraph_pause=c["paragraph_pause"], chapter_pause=c["chapter_pause"],
        read_titles=c["read_titles"], phonemizer=c["phonemizer"], dictionaries=list(dictionaries),
        engine_options=c["engine_options"])


def kokoro_voice(v: str) -> str:
    """'am_michael' -> 'Michael (American male)'."""
    langs = {"a": "American", "b": "British", "e": "Spanish", "f": "French", "h": "Hindi", "i": "Italian",
             "j": "Japanese", "p": "Portuguese", "z": "Chinese"}
    prefix, _, who = v.partition("_")
    sex = {"f": "female", "m": "male"}.get(prefix[1:2], "")
    return f"{who.capitalize()} ({langs.get(prefix[:1], prefix[:1])} {sex})".replace(" )", ")")


def describe(name: str) -> str:
    from .speech.engines import engine_info
    c = get(name)
    info = engine_info(c["engine"])
    if c["engine"] == "edge":
        who = c["edge_voice"].split("-", 2)[-1].removesuffix("Neural")
    elif info.kokoro_voices:
        who = kokoro_voice(c["voice"])
        if c["blend_voice"] and c["blend_amount"]:
            who += f" + {c['blend_amount']}% {kokoro_voice(c['blend_voice']).split(' (')[0]}"
    else:
        voice = str((c["engine_options"].get(c["engine"]) or {}).get("voice", ""))
        who = f"{info.short} {voice.split('-')[-1]}".strip()
    return who + (f", {c['speed']:g}×" if c["speed"] != 1 else "")
