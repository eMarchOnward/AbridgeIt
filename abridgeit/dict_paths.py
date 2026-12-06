"""Where pronunciation dictionaries live, and how they're written down.

They're .txt files in the library's own "_dictionaries" folder (the underscore keeps it at the top of the library
and out of any book's way; the library scan skips it). A dictionary there is saved by its file name alone, so
moving the library moves them with it; one anywhere else keeps its full path. In memory they're always full paths.

    folder(root)                 <library>/_dictionaries
    stored(paths, root)          full paths → as saved (names for those in the folder)
    full(entries, root)          as saved → full paths
"""
from __future__ import annotations

import os
from pathlib import Path

FOLDER = "_dictionaries"


def folder(root) -> Path | None:
    return Path(root) / FOLDER if root else None


def stored(paths, root) -> list[str]:
    f = folder(root)
    home = os.path.normcase(os.path.abspath(f)) if f else None
    return [Path(p).name if home and os.path.normcase(os.path.abspath(Path(p).parent)) == home else p
            for p in paths or [] if p]


def full(entries, root) -> list[str]:
    f = folder(root)
    return [str(f / e) if f and not os.path.isabs(e) else e for e in entries or [] if e]


def profile(p: dict | None, convert, root) -> dict | None:
    """A voice profile with its dictionaries converted (stored or full); others as they are."""
    if not isinstance(p, dict) or "dictionaries" not in p:
        return p
    return {**p, "dictionaries": convert(p["dictionaries"], root)}
