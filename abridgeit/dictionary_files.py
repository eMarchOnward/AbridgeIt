"""The pronunciation dictionaries folder, and which voices use which dictionaries.

Dictionaries are .txt files ("word = /IPA/ | respelling", see speech/dictionary.py) in the library's
"_dictionaries" folder (dict_paths.py: saved by file name, so they move with the library). The app's narrator and bridge
voices each have their own ordered list (voices.py), and so can a book's own voices. A book also has its own
dictionaries (Book.dictionaries, pronounce.py), in the same folder, which come first in both its voices.

    folder(settings)                  the dictionaries folder, made if need be ("" without a library)
    files(settings)                   the .txt files in it, by name
    app_lists(settings)               {role: [dictionary, …]} for the app's narrator and bridge voices
    set_app_list(settings, role, ds)  change one (Settings.save is up to the caller)
    book_lists(book)                  {role: [dictionary, …]} for a book's own voices, and "book": its own
    same(a, b)                        the same file?
"""
from __future__ import annotations

import os
from pathlib import Path

from . import voices


def folder(settings) -> str:
    from .dict_paths import folder as in_library
    f = in_library(settings.root_folder) if settings.root_folder and os.path.isdir(settings.root_folder) else None
    if f is None:
        return ""
    f.mkdir(exist_ok=True)
    return str(f)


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
    own = {"book": list(book.dictionaries)} if getattr(book, "dictionaries", None) else {}
    return {**own, **{role: list(p.get("dictionaries") or []) for role, p in (book.voices or {}).items()
                      if isinstance(p, dict) and "dictionaries" in p}}
