"""Long stretches of narration that no text is matched to: between chapters, and inside them.

They show that something went wrong or differs: a box the narrator reads somewhere else than the book
prints it, a chapter that wasn't found, or text the EPUB doesn't have. Uses only what matching already
made (saved timing and transcripts), so nothing is transcribed here.

A stretch the reader has looked at and found fine (credits, a publisher's intro) can be ignored: it's still
listed, marked, but not counted or warned about. report() describes the book's whole matching as text, to
paste into an AI chat or a bug report.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field

from .audio import duration
from .audiotools import WHISPER_MODEL, Word
from .library import Book, Chapter
from .store import Segment
from .textprep import chapter_sentences, norm_words

MIN_SECONDS = 60            # shorter stretches aren't reported
MIN_EDGE = 180              # the same before the first chapter and after the last (credits)
MIN_WORDS = 100             # words heard (beyond those of the text there) for a stretch inside a chapter
SPARSE = 0.5                # words a second below which a stretch is music or silence, not narration
ANCHOR = 5                  # matching words in a row that fix text to audio
SHARE = 0.4                 # share of a paragraph's four-word phrases heard in the stretch: it's read there


@dataclass
class Gap:
    start: float                        # seconds into the whole audiobook
    end: float
    segments: list[Segment]             # the same, as (file, start, end)
    where: str                          # "between “A” and “B”", "inside “A”"
    words: int | None                   # words heard in it (None: not transcribed)
    opening: str = ""                   # what it starts with, as heard
    printed: list[str] = field(default_factory=list)    # chapters whose text has passages heard here
    ignored: str = ""                   # the reader's reason for ignoring it ("" = not ignored)
    heard: list[str] = field(default_factory=list)      # what's heard in it: its start, middle and end

    @property
    def seconds(self) -> float:
        return self.end - self.start


def clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def describe(g: Gap) -> str:
    s = int(round(g.seconds))
    text = f"{s // 60} min {s % 60:02d} s {g.where} ({clock(g.start)}–{clock(g.end)})"
    if g.printed:
        text += "; its words are printed in " + ", ".join(f"“{t}”" for t in g.printed[:3])
    return text


def other_edition(book: Book, gaps: list[Gap]) -> str:
    """What to say if the audiobook looks like a different edition from the EPUB, else "": passages the EPUB
    prints nowhere, inside several chapters. (A box read elsewhere, or one odd chapter, isn't that.)"""
    chapters = {g.where for g in gaps if g.where.startswith("inside ") and not g.printed and g.words}
    matched = sum((book.store.chapter_dir(c) / "alignment.json").exists() for c in book.chapters())
    if len(chapters) < max(3, matched / 5):
        return ""
    return (f"The EPUB may be a different edition from the audiobook: {len(chapters)} of {matched} matched chapters "
            "have passages read aloud that it doesn't print. If you can find the other edition's EPUB: Book "
            "settings → Files → Replace EPUB…")


class _Heard:
    """The transcripts saved for a book's audio files."""

    def __init__(self, book: Book):
        self.cache = book.store.root / "transcripts"
        self.files = book.audio_files
        self.loaded: dict = {}

    def between(self, seg: Segment) -> list[Word] | None:
        """Words in a stretch of one file, or None if it was never transcribed (in full)."""
        stem = re.sub(r"[^\w.-]+", "_", self.files[seg.file].stem)[:60]
        if stem not in self.loaded:
            self.loaded[stem] = []
            tail = re.compile(re.escape(stem) + r"_([\d.]+)_([\d.]+)_" + re.escape(WHISPER_MODEL) + r"\.json$")
            for p in sorted(self.cache.glob("*.json")) if self.cache.is_dir() else []:
                m = tail.match(p.name)
                if m:
                    self.loaded[stem].append([float(m[1]), float(m[2]), p, None])
        pieces = [x for x in self.loaded[stem] if x[0] < seg.end and x[1] > seg.start]
        pieces.sort(key=lambda x: (x[0], -x[1]))
        words, at = [], seg.start
        for piece in pieces:
            a, b, path, saved = piece
            if a > at + 1 or b <= at:
                continue
            if saved is None:
                try:
                    saved = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                piece[3] = saved
            words += [Word(w["w"], seg.file, w["start"], w["end"]) for w in saved
                      if at <= w["start"] < min(b, seg.end)]
            at = b
        return words if at >= seg.end - 1 else None


def _grams(words: list[str]) -> set[tuple]:
    return {tuple(words[i:i + 4]) for i in range(len(words) - 3)}


def _norm(heard: list[Word]) -> tuple[list[str], list[Word]]:
    toks, owner = [], []
    for w in heard:
        for t, _ in norm_words(w.w):
            toks.append(t)
            owner.append(w)
    return toks, owner


def unmatched_runs(text: list[str], heard: list[str]) -> list[tuple[int, int]]:
    """(first, end) of the stretches of heard words that have clearly more words than the text between
    the same two matching phrases."""
    blocks = [b for b in difflib.SequenceMatcher(None, text, heard, autojunk=False).get_matching_blocks()
              if b.size >= ANCHOR]
    out, i, j = [], 0, 0
    for a, b, size in [*blocks, (len(text), len(heard), 0)]:
        if (b - j) - (a - i) >= MIN_WORDS:
            out.append((j, b))
        i, j = a + size, b + size
    return out


def find_gaps(book: Book) -> list[Gap]:
    files = book.audio_files
    if not files:
        return []
    lengths = [duration(f) for f in files]
    offsets = [sum(lengths[:i]) for i in range(len(files))]
    index = {f.resolve(): i for i, f in enumerate(files)}
    heard = _Heard(book)
    out: list[Gap] = []

    def pieces(a: float, b: float) -> list[Segment]:
        return [Segment(i, max(0.0, a - o), min(n, b - o)) for i, (o, n) in enumerate(zip(offsets, lengths))
                if a < o + n and b > o and min(n, b - o) - max(0.0, a - o) > 0.05]

    def words_in(segs: list[Segment]) -> list[Word] | None:
        got: list[Word] = []
        for s in segs:
            w = heard.between(s)
            if w is None:
                return None
            got += w
        return got

    def add(a: float, b: float, where: str, words: list[Word] | None):
        if words is not None and len(words) < SPARSE * (b - a):
            return
        out.append(Gap(a, b, pieces(a, b), where, None if words is None else len(words),
                       "" if words is None else "".join(w.w for w in words[:16]).strip(),
                       heard=[] if words is None else _snippets(words)))

    # inside chapters
    covered: list[tuple[float, float, Chapter]] = []
    for ch in book.chapters():
        al = book.store.alignment(ch)
        if not al or not al.span or al.method.startswith(("tts", "text")):
            continue
        where = [index.get(p.resolve()) for p in book.resolve_audio(al.files)]
        if any(where[s.file] is None for s in al.span):
            continue                                        # its audio files aren't the book's any more
        span = [Segment(where[s.file], s.start, s.end) for s in al.span]
        covered.append((offsets[span[0].file] + span[0].start, offsets[span[-1].file] + span[-1].end, ch))
        words = words_in(span)
        if not words:
            continue
        # footnotes read aloud, and passages read elsewhere than printed, aren't part of the running text
        apart = lambda s: s.kind == "note" or s.moved
        notes = [(where[s.file], s.start, s.end) for s in al.sentences if apart(s) and s.start is not None]
        words = [w for w in words if not any(f == w.file and a <= w.start < b for f, a, b in notes)]
        toks, owner = _norm(words)
        text = [t for s in al.sentences if not apart(s) for t, _ in norm_words(s.text)]
        for i, j in unmatched_runs(text, toks):
            first, last = owner[i], owner[j - 1]
            a, b = offsets[first.file] + first.start, offsets[last.file] + last.end
            if b - a >= MIN_SECONDS:
                add(a, b, f"inside “{ch.title}”", words_in(pieces(a, b)))

    # between chapters
    covered.sort(key=lambda x: x[0])
    at, before = 0.0, None
    for a, b, ch in [*covered, (sum(lengths), sum(lengths), None)]:
        edge = before is None or ch is None
        if covered and a - at >= (MIN_EDGE if edge else MIN_SECONDS):
            where = (f"before “{ch.title}”" if before is None else f"after “{before.title}”" if ch is None
                     else f"between “{before.title}” and “{ch.title}”")
            add(at, a, where, words_in(pieces(at, a)))
        if b > at:
            at, before = b, ch
    out.sort(key=lambda g: g.start)
    if out:
        _find_printed(book, out, words_in)
    _mark_ignored(book, out)
    return out


SNIPPET = 60                # words of each part of a stretch the report quotes


def _snippets(words: list[Word]) -> list[str]:
    said = lambda ws: "".join(w.w for w in ws).strip()
    if len(words) <= 3 * SNIPPET:
        return [said(words)]
    mid = len(words) // 2 - SNIPPET // 2
    return [said(words[:SNIPPET]), said(words[mid:mid + SNIPPET]), said(words[-SNIPPET:])]


def active(gaps: list[Gap]) -> list[Gap]:
    """The stretches not ignored: the ones to warn about."""
    return [g for g in gaps if not g.ignored]


def _parts(book: Book, g: Gap) -> list[list]:
    return [[book.audio_files[s.file].name, round(s.start, 1), round(s.end, 1)] for s in g.segments]


def _shared(a: list[list], b: list[list]) -> float:
    """Seconds two stretches (as [file name, start, end] parts) have in common."""
    return sum(max(0.0, min(e1, e2) - max(s1, s2)) for f1, s1, e1 in a for f2, s2, e2 in b
               if f1.lower() == f2.lower())


def _mark_ignored(book: Book, gaps: list[Gap]) -> None:
    """A stretch is ignored if it's mostly one the reader ignored (matching again moves the ends a little)."""
    saved = book.store.ignored_gaps()
    for g in gaps:
        mine = _parts(book, g)
        for x in saved:
            if _shared(mine, x["parts"]) >= 0.6 * max(g.seconds, sum(e - s for _, s, e in x["parts"])):
                g.ignored = x.get("reason") or "ignored"
                break


def ignore(book: Book, g: Gap, reason: str) -> None:
    """Ignore a stretch (reason given), or stop ignoring it (reason "")."""
    mine = _parts(book, g)
    saved = [x for x in book.store.ignored_gaps()
             if _shared(mine, x["parts"]) < 0.6 * max(g.seconds, sum(e - s for _, s, e in x["parts"]))]
    if reason:
        saved.append({"parts": mine, "reason": reason})
    book.store.set_ignored_gaps(saved)
    g.ignored = reason


# ---------------------------------------------------------------- the report

_HOW = {"title": "the audio part with its title", "within": "its part of the audio with its title",
        "words": "its opening and closing words in the whole-book transcript",
        "votes": "all its words in the whole-book transcript", "neighbours": "the audio between its neighbours"}


def report(book: Book, gaps: list[Gap]) -> str:
    """How the book's text is matched to its audio, as Markdown: for an AI chat or a bug report."""
    from .audio import audio_parts, format_duration
    from .pipeline import WORDS_PER_SECOND
    files = book.audio_files
    lengths = [duration(f) for f in files]
    out = [f"# Matching report: {book.display_title}", "",
           "AbridgeIt matches each EPUB chapter to a stretch of the audiobook (found by the audio's chapter titles, "
           "else in a Whisper transcript of the whole book), then times its sentences from the transcript. "
           "Times are h:mm:ss. Whisper mishears names and numbers.", "",
           f"Author: {book.author or '?'}  ", f"EPUB: {book.epub.name if book.epub else 'none'}", "",
           "## Audio files", ""]
    out += [f"{n + 1}. {f.name} ({format_duration(x)})" for n, (f, x) in enumerate(zip(files, lengths))]
    parts = audio_parts(files) if files else []
    if len(files) == 1 and len(parts) > 1:
        out += ["", "Its chapters:"] + [f"- {clock(p.start)} {p.title}" for p in parts]
    out += ["", "## Chapters", "",
            "Expected: the chapter's words at a typical narrator's pace (⚠: its audio is far longer or shorter). "
           "Timed: sentences given a time.", "",
            "| # | Chapter | Words | Audio | Length | Expected | Found by | Timed |", "|---|---|---|---|---|---|---|---|"]
    index = {f.resolve(): i for i, f in enumerate(files)}
    for n, ch in enumerate(book.chapters()):
        words = ch.words()
        expect = format_duration(words / WORDS_PER_SECOND)
        al = book.store.alignment(ch)
        if book.store.no_audio(ch):
            where, length, how, timed = "marked as not narrated", "", "", ""
        elif not al or not al.span:
            where, length, how, timed = "not matched", "", "", ""
        elif al.method.startswith(("tts", "text")):
            where, length, how, timed = "AbridgeIt's own narration", "", "", ""
        else:
            paths = book.resolve_audio(al.files)
            where = "; ".join(f"file {index.get(paths[s.file].resolve(), -1) + 1} {clock(s.start)}–{clock(s.end)}"
                              for s in al.span)
            seconds = sum(s.length for s in al.span)
            length = format_duration(seconds)
            if words and not 0.6 < seconds * WORDS_PER_SECOND / words < 1.6:
                length += " ⚠"
            how = al.located or "?"
            body = [s for s in al.sentences if s.kind != "note"]
            timed = f"{sum(s.start is not None for s in body) / max(1, len(body)):.0%}"
        title = ch.title.replace("|", "/")
        out.append(f"| {n + 1} | {title} | {words:,} | {where} | {length} | {expect} | {how} | {timed} |")
    out += ["", "Found by: " + "; ".join(f"{k} = {v}" for k, v in _HOW.items()) + ".", "", "## Unmatched audio", ""]
    if not gaps:
        out.append("None: every long stretch of narration is matched to text.")
    for n, g in enumerate(gaps):
        s = int(round(g.seconds))
        out += [f"### {n + 1}. {s // 60} min {s % 60:02d} s {g.where}",
                f"- At {clock(g.start)}–{clock(g.end)} into the whole audiobook ("
                + "; ".join(f"file {s.file + 1} {clock(s.start)}–{clock(s.end)}" for s in g.segments) + ")",
                f"- Words heard: {g.words if g.words is not None else 'not transcribed'}"]
        if g.printed:
            out.append("- Its words are printed in: " + ", ".join(g.printed))
        if g.ignored:
            out.append(f"- Ignored by the reader: {g.ignored}")
        for label, said in zip(("Starts", "Middle", "Ends") if len(g.heard) == 3 else ("Heard",), g.heard):
            out.append(f"- {label}: “{said}”")
        out.append("")
    hint = other_edition(book, active(gaps))
    if hint:
        out += ["", hint]
    return "\n".join(out).rstrip() + "\n"


def _find_printed(book: Book, gaps: list[Gap], words_in) -> None:
    """Note the chapters whose text has the passages heard in each gap (a box read somewhere else)."""
    said = [_grams(_norm(words_in(g.segments) or [])[0]) for g in gaps]
    for ch in book.chapters():
        paras: dict[int, list[str]] = {}
        for s in chapter_sentences(ch.path.read_text(encoding="utf-8")):
            paras.setdefault(s.para, []).extend(t for t, _ in norm_words(s.text))
        found = [0] * len(gaps)
        for words in paras.values():
            own = _grams(words)
            if len(own) >= 12:
                for k, grams in enumerate(said):
                    if len(own & grams) >= SHARE * len(own):
                        found[k] += len(words)
        for k, n in enumerate(found):
            if n >= 25:
                gaps[k].printed.append(ch.title)
