"""Values worked out from a file (an audio file's length, a chapter's word count), kept until the file changes.

Reading every MP3's tags and counting every chapter's words each time the library is shown took ~90 ms a book.
Here each value is kept with the file's size and modification time, and worked out again only when either
changes. Kept in %APPDATA%/AbridgeIt/file_cache.json, so the library opens quickly from the start too.

A file's time can stay the same for a few milliseconds after it's written, so a file rewritten at the same size
at once could look unchanged. As Git does, a file changed in the last RECENT seconds isn't trusted: its value
is worked out afresh (and not kept) until it has settled.
"""
from __future__ import annotations

import atexit
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")
VERSION = 1
RECENT = 2.0            # seconds: a file changed this recently is read afresh
_lock = threading.RLock()
_data: dict | None = None
_where: Path | None = None
_dirty = False


def path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "AbridgeIt" / "file_cache.json"


def _entries() -> dict:
    """The cache for the current settings folder (loaded once; again if APPDATA changes, as in tests)."""
    global _data, _where, _dirty
    p = path()
    if _data is None or _where != p:
        if _data is not None and _dirty:
            save()
        _where, _dirty = p, False
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            _data = raw.get("files", {}) if isinstance(raw, dict) and raw.get("version") == VERSION else {}
        except (OSError, ValueError):
            _data = {}
    return _data


def _stat(file) -> list | None:
    try:
        st = os.stat(file)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def _settled(sigs: list) -> bool:
    """Every file's time is far enough in the past that a change now would show (see the docstring)."""
    limit = (time.time() - RECENT) * 1e9
    return all(sig is None or sig[1] <= limit for sig in sigs)


def _key(file) -> str:
    return os.path.normcase(os.path.abspath(file))


def get(files: Path | list[Path], kind: str, compute: Callable[[], T]) -> T:
    """compute()'s value, from the cache while the file (or every one of several files it's worked out from)
    is unchanged. With several, the first must exist; the others may be missing (that's part of the key)."""
    global _dirty
    many = isinstance(files, (list, tuple))
    first = files[0] if many else files
    sig = [_stat(f) for f in files] if many else _stat(files)
    if (sig[0] if many else sig) is None:
        return compute()                    # gone: nothing to key it on
    key = "|".join(_key(f) for f in files) if many else _key(first)
    if not _settled(sig if many else [sig]):
        return compute()
    with _lock:
        entry = _entries().get(key)
        if entry and entry.get("sig") == sig and kind in entry.get("v", {}):
            return entry["v"][kind]
    value = compute()
    with _lock:
        entries = _entries()
        entry = entries.get(key)
        if not entry or entry.get("sig") != sig:
            entry = entries[key] = {"sig": sig, "v": {}}
        entry["v"][kind] = value
        _dirty = True
    return value


_memo: dict[str, tuple] = {}


def memo(file: Path, compute: Callable[[], T]) -> T:
    """compute()'s value kept in memory (not saved) while the file is unchanged: for files read over and over,
    such as a book's state. The value is shared, so callers mustn't change it."""
    sig = _stat(file)
    if sig is None or not _settled([sig]):
        return compute()
    key = _key(file)
    with _lock:
        hit = _memo.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    value = compute()
    with _lock:
        _memo[key] = (sig, value)
    return value


def save() -> None:
    """Write the cache if anything was added (never raises: it's only a cache)."""
    global _dirty
    with _lock:
        if _data is None or not _dirty or _where is None:
            return
        try:
            _where.parent.mkdir(parents=True, exist_ok=True)
            tmp = _where.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": VERSION, "files": _data}, separators=(",", ":")),
                           encoding="utf-8")
            os.replace(tmp, _where)
            _dirty = False
        except OSError:
            pass


def forget(folder: Path) -> None:
    """Drop what was kept for files in a folder (a deleted book's)."""
    global _dirty
    prefix = _key(folder).rstrip("\\/") + os.sep
    with _lock:
        entries = _entries()
        gone = [k for k in entries if k.startswith(prefix)]
        for k in gone:
            del entries[k]
        for k in [k for k in _memo if k.startswith(prefix)]:
            del _memo[k]
        _dirty = _dirty or bool(gone)
    save()


atexit.register(save)
