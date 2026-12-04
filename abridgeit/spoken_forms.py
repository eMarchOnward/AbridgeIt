"""A book's spoken forms: how the voice says what it would read wrong (Prepare for TTS).

When a book is read aloud, every suggestion of speech/prepare.py is made (Henry VIII -> Henry the Eighth,
11 mm -> 11 millimeters, 3/4 -> three quarters…). Prepare for TTS lists them for a book so the reader can
change one, or have it said as written; those choices are its spoken forms, kept in the book's state.json
by what was found and what was suggested ("kind|text|suggestion": "II" is "Two" after "World War" but
"the Second" after "Henry"). The chapter files are never changed, so the reader shows the text as written,
and narration re-speaks only the sentences whose words change.

    load(book)                       {"kind|text|suggestion": what to say}
    save(book, forms)
    scan(book, chapters, ...)        every suggestion in those chapters' narrated text (prepare.Finding)
    groups(findings)                 the same text and suggestion together: {key: [Finding, …]}
"""
from __future__ import annotations

import threading
from typing import Callable

KEY = "spoken_forms"


def load(book) -> dict[str, str]:
    try:
        return dict(book.store._state().get(KEY) or {})
    except (OSError, ValueError, AttributeError):
        return {}


def save(book, forms: dict[str, str]) -> None:
    store = book.store
    state = store._state()
    if forms:
        state[KEY] = dict(sorted(forms.items()))
    else:
        state.pop(KEY, None)
    store._save_state(state)


def scan(book, chapters, progress: Callable[[float], None] | None = None,
         stop: threading.Event | None = None) -> list:
    """What the voice would say differently from how it's written, in the chapters' narrated lines (headings
    too; not footnotes, which aren't narrated)."""
    from .notes import NOTE_LINE
    from .speech.prepare import Finding, _context, line_changes
    found = []
    for i, ch in enumerate(chapters):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(i / max(1, len(chapters)))
        try:
            lines = ch.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        in_code = False
        for n, line in enumerate(lines):
            s = line.strip()
            if s.startswith(("```", "~~~")):
                in_code = not in_code
                continue
            if in_code or not s or NOTE_LINE.match(s):
                continue
            for start, end, original, suggestion, kind in line_changes(line):
                found.append(Finding(ch.path, n, start, end, original, suggestion, kind,
                                     _context(line, start, end)))
    if progress:
        progress(1.0)
    return found


def groups(findings: list) -> dict[str, list]:
    """Findings of the same text and suggestion, together (in order of first appearance); keyed as forms are."""
    out: dict[str, list] = {}
    for f in findings:
        out.setdefault(f.key, []).append(f)
    return out
