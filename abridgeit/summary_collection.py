"""Summaries of several books, in the reader's order, as one EPUB and/or one audiobook.

Each book gives one version: a nonfiction book its summary or its brief; a novel its whole-book recap
(or the short one), only once the reader has finished it, since it tells the ending.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import recap, summary as sm, summary_audio as sa, summary_doc as sd
from .library import Book
from .store import Segment

KINDS = {"summary": "Summary", "brief": "Brief", "recap": "Recap", "recap_brief": "Recap, short"}


@dataclass
class Entry:
    book: Book
    kind: str                      # a key of KINDS

    @property
    def label(self) -> str:
        return KINDS[self.kind]


def choices(book: Book) -> tuple[list[str], str]:
    """The versions this book can give (KINDS keys, the fullest first), and why there are none."""
    full, short = sm.load(book), sm.load_brief(book)
    s = full or short
    if s is None:
        return [], "no summary yet"
    if s.get("kind") == "fiction":
        if not s.get("whole"):
            return [], "no whole-book recap yet"
        if not recap.finished(book, s):
            return [], "the recap tells the ending: finish the book (set your place to the end) to include it"
        return ["recap", "recap_brief"], ""
    return [k for k, there in (("summary", full), ("brief", short)) if there], ""


def doc(e: Entry) -> list[sd.Section]:
    """What the summary window shows for this version."""
    book = e.book
    if e.kind in ("recap", "recap_brief"):
        s = sm.load(book)
        return sd.whole(s) if e.kind == "recap" else sd.whole_brief(s)
    full, terms = sm.load(book), sm.load_terms(book)
    if e.kind == "brief":
        return sd.brief(sm.load_brief(book), bool(full), terms)
    return sd.ideas(full, terms)


def items(e: Entry) -> list[sa.Item]:
    return sa.flatten(doc(e))


def track(e: Entry) -> tuple[list[Path], list[Segment], list[int]] | None:
    """Its narration, as summary_audio.track gives it; None if it isn't narrated in full."""
    its = items(e)
    sources = [sm.excerpt_segments(e.book, it.x) for it in its if it.x]
    from .settings import Settings
    return sa.track(e.book, its, sources, Settings.load().summary_quotes_from_book)


def to_speak(e: Entry) -> int:
    """Words still to be spoken before it can be exported as audio (0: it's narrated)."""
    return 0 if track(e) else sa.words(e.book, items(e))


def authors(books: list[Book]) -> str:
    names = list(dict.fromkeys(sm.author(b) for b in books if sm.author(b)))
    return names[0] if len(names) == 1 else ", ".join(names) if len(names) <= 3 else "Various authors"


def export_audio(entries: list[Entry], dest: Path, title: str, progress: Callable[[str, float], None] = lambda *_: None,
                 should_stop: Callable[[], bool] = lambda: False) -> tuple[float, int]:
    """One M4B of all of them, in order; a chapter is "Book: section". Each must be narrated."""
    from . import summary_export
    files: list[Path] = []
    segments: list[Segment] = []
    owner: list[int] = []
    sections: list[int] = []
    titles: list[str] = []
    several = len(entries) > 1
    for e in entries:
        got = track(e)
        if got is None:
            raise ValueError(f"“{e.book.display_title}” isn't narrated yet.")
        its_files, its_segments, its_owner = got
        d, its = doc(e), items(e)
        number = {}
        for k, p in enumerate(its_files):
            number[k] = len(files)
            files.append(p)
        item0, sec0 = len(sections), len(titles)
        segments += [Segment(number[s.file], s.start, s.end) for s in its_segments]
        owner += [item0 + o for o in its_owner]
        sections += [sec0 + it.section for it in its]
        name = e.book.display_title
        titles += [f"{name}: {sec.title}" if several else sec.title for sec in d]
    return summary_export.export(entries[0].book, files, segments, owner, sections, titles, dest, title, progress,
                                 should_stop, author=authors([e.book for e in entries]))
