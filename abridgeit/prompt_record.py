"""The prompts a book's abridgments, book pass and summary were made with, kept with the book so they can be read
later (the ⋯ menus' "Prompts used…"), and an older prompt compared with what the app asks now.

While recording(path) is in force, every request to Claude (planner.ask_claude) is noted in path, a JSON file:
the first prompt of each kind ("chapter plan", "summary notes" for each chapter, ...), with the book's own text
in it collapsed to one line, so the file holds the instructions, not a second copy of the book. A later run
replaces what it asks again and keeps the rest: a summary made again from its saved notes keeps the notes
prompts they were made with.
"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .store import _read, _write

_ACTIVE: ContextVar["_Recorder | None"] = ContextVar("prompt_record", default=None)
_TEXT_LINE = re.compile(r"^\s*(\(S\d+\)|\[P\d+\])")
_CHAPTER = re.compile(r"^=== C\d+: .* ===$")


def collapse(prompt: str) -> str:
    """The prompt with each run of the book's numbered text ("[P3]", "(S41) …" lines) as one line saying so,
    and the text under each of the book pass's chapter headings ("=== C3: … ===") likewise."""
    out, run, block = [], 0, False

    def flush():
        nonlocal run
        if run:
            out.append(f"[… the book's text: {run} numbered sentences …]")
            run = 0
    for line in prompt.splitlines():
        if _CHAPTER.match(line):
            flush()
            out.append(line)
            out.append("[… the chapter's text …]")
            block = True
            continue
        if block:
            continue                                   # the chapters come last in the book pass
        if _TEXT_LINE.match(line):
            run += line.lstrip().startswith("(S")
            continue
        if not line.strip() and run:
            continue                                   # blank lines between paragraphs of the text
        flush()
        out.append(line)
    flush()
    return "\n".join(out)


class _Recorder:
    def __init__(self, path: Path):
        self.path, self.seen = path, set()
        d = _read(path)
        self.entries: list[dict] = list(d.get("prompts", [])) if d else []

    def note(self, purpose: str, chapter: str, prompt: str) -> None:
        if "(retry)" in purpose:
            return
        key = (purpose, chapter if purpose.endswith(("notes", "glossary", "part")) else "")
        if key in self.seen:
            return                                     # the first of each kind in a run
        self.seen.add(key)
        entry = {"purpose": purpose, "chapter": chapter, "time": time.strftime("%Y-%m-%d %H:%M"),
                 "prompt": collapse(prompt)}
        self.entries = [e for e in self.entries if (e["purpose"], e["chapter"] if key[1] else "") != key]
        self.entries.append(entry)
        _write(self.path, {"prompts": self.entries})


@contextmanager
def recording(path: Path):
    """Note the prompts asked while it's in force in path (nested: the innermost wins)."""
    token = _ACTIVE.set(_Recorder(path))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def note(purpose: str, chapter: str, prompt: str) -> None:
    """Called for every request to Claude."""
    r = _ACTIVE.get()
    if r is not None:
        try:
            r.note(purpose, chapter, prompt)
        except OSError:
            pass                                       # never let the record stop the work


def load(path: Path) -> list[dict]:
    d = _read(path)
    return list(d.get("prompts", [])) if d else []


def text(paths: list[tuple[str, Path]]) -> str:
    """The prompts in these files as one plain text, under a heading for each (title, path); "" if none."""
    parts = []
    for title, path in paths:
        entries = load(path)
        if not entries:
            continue
        parts.append(f"{'=' * 78}\n{title}\n{'=' * 78}")
        for e in entries:
            where = f" · {e['chapter']}" if e.get("chapter") else ""
            parts.append(f"--- {e['purpose']}{where} · {e.get('time', '')} ---\n\n{e['prompt'].strip()}\n")
    return "\n\n".join(parts)
