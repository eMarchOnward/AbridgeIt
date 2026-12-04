"""The pronunciation dictionaries folder, and which voices use which dictionaries.

Dictionaries are .txt files ("word = /IPA/ | respelling", see speech/dictionary.py) in the dictionaries
folder (Settings.dictionaries_folder; until one is chosen, NarrateIt's). The app's narrator and bridge
voices each have their own ordered list (voices.py), and so can a book's own voices; a book's own
pronunciation.txt (pronounce.py) always comes first and isn't listed here.

    folder(settings)                  the dictionaries folder ("" if there's none)
    files(settings)                   the .txt files in it, by name
    app_lists(settings)               {role: [dictionary, …]} for the app's narrator and bridge voices
    set_app_list(settings, role, ds)  change one (Settings.save is up to the caller)
    book_lists(book)                  {role: [dictionary, …]} for a book's own voices
    same(a, b)                        the same file?
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import voices


def _narrateit_folder() -> str:
    """NarrateIt's dictionaries folder, read from its settings without changing them."""
    p = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "NarrateIt" / "settings.json"
    try:
        return str(json.loads(p.read_text(encoding="utf-8")).get("dictionaries_folder") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def folder(settings) -> str:
    f = settings.dictionaries_folder or _narrateit_folder()
    return f if f and os.path.isdir(f) else ""


def files(settings) -> list[str]:
    f = folder(settings)
    if not f:
        return []
    return [str(p) for p in sorted((p for p in Path(f).iterdir() if p.is_file() and p.suffix.lower() == ".txt"),
                                   key=lambda p: p.name.lower())]


def same(a, b) -> bool:
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def app_lists(settings) -> dict[str, list[str]]:
    return {role: [d for d in voices.app_profile(settings, role).get("dictionaries") or [] if d]
            for role in voices.ROLES}


def set_app_list(settings, role: str, dictionaries: list[str]) -> None:
    p = {**voices.app_profile(settings, role), "dictionaries": list(dictionaries)}
    if role == "narrator":
        own = dict(settings.narrator_voice or {})
        own["dictionaries"] = list(dictionaries)
        settings.narrator_voice = own
    else:
        voices.set_app_profile(settings, role, p)


def book_lists(book) -> dict[str, list[str]]:
    return {role: list(p.get("dictionaries") or []) for role, p in (book.voices or {}).items()
            if isinstance(p, dict) and "dictionaries" in p}
