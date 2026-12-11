"""How many characters AbridgeIt has sent to each paid online voice, by month (Google bills by the month).

Kept in %APPDATA%/AbridgeIt/voice_usage.json as {"google-chirp": {"2026-12": 65372, ...}, ...}. It counts
every request that succeeded, whatever made it (narration, summaries, bridges, voice tests, word playback),
but not what was sent with the same key from anywhere else, so it can be set by hand to Google's figure.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path

_lock = threading.Lock()


def path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "AbridgeIt" / "voice_usage.json"


def this_month() -> str:
    return dt.date.today().strftime("%Y-%m")


def month_name(month: str | None = None) -> str:
    y, m = map(int, (month or this_month()).split("-"))
    return dt.date(y, m, 1).strftime("%B")


def _load() -> dict:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def used(engine: str, month: str | None = None) -> int:
    """Characters sent to this engine in the month (this month by default)."""
    return int(_load().get(engine, {}).get(month or this_month(), 0))


def record(engine: str, chars: int) -> None:
    """Add characters sent to an engine this month. Never raises: counting mustn't stop the speaking."""
    if chars <= 0:
        return
    try:
        with _lock:
            data = _load()
            months = data.setdefault(engine, {})
            m = this_month()
            months[m] = int(months.get(m, 0)) + int(chars)
            _save(data)
    except Exception:  # noqa: BLE001
        pass


def set_used(engine: str, chars: int, month: str | None = None) -> None:
    """Set the month's count by hand (to match Google's billing page)."""
    with _lock:
        data = _load()
        data.setdefault(engine, {})[month or this_month()] = max(0, int(chars))
        _save(data)
