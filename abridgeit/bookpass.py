"""The whole-book pass: Claude reads the book and proposes a keep % for every chapter.

The reader gives a range for the whole book (e.g. 30–50%). Claude picks the overall share
within it (lower for a padded book, higher for a dense one), a share for each chapter, and a
short summary of each. Code then rescales the chapter shares so their word-weighted total hits
Claude's overall figure, leaving targets the reader set by hand untouched. Chapters marked No audio
(notes, an index…) are left out altogether, so the range is of what's listened to.

The summaries are saved as the book map and given to every chapter plan as context.
"""
from __future__ import annotations

import time
from typing import Callable

from .library import Book, Chapter
from . import styles
from .planner import ask_claude, parse_json, reader_instructions
from .settings import Settings
from .textprep import paragraphs, plain, word_count

MIN_KEEP, MAX_KEEP = 10, 100
FULL_TEXT_LIMIT = 140_000        # words; longer books get excerpts of each chapter instead

PROMPT = """You are planning an abridgment of the whole {genre} book "{book}" by {author}.
The reader wants the book cut to between {lo}% and {hi}% of its original length overall (by words kept).

Decide:
1. OVERALL: one percentage within {lo}–{hi}. Choose lower if the book has a lot of padding, repetition,
   anecdotes that restate the point, or filler; higher if it is dense and every chapter carries weight.
2. For each chapter, a keep percentage from {min_keep} to {max_keep}. {genre_guidance}
   Front and back matter (acknowledgments, notes, index, copyright) can go to {min_keep}.
   Chapters marked FIXED already have a share the reader chose: don't change them, but take them into account.
3. For each chapter, a one-line reason for its share and a 2–3 sentence summary of what it contains.

The word-weighted average of your chapter shares should come out near your OVERALL figure.
{instructions}
Reply with JSON only:
{{"overall": 40, "reasoning": "one or two sentences on the book as a whole",
  "chapters": [{{"id": "C1", "keep": 80, "reason": "...", "summary": "..."}}, ...]}}

{mode_note}
{chapters}
"""


def _instructions(text: str, general: str = "") -> str:
    text = reader_instructions(text, general)
    if not text:
        return ""
    return ("\nTHE READER'S OWN INSTRUCTIONS (let them shape the overall figure and the chapter\n"
            "shares, within the range):\n" + text + "\n")


def _chapter_text(ch: Chapter) -> str:
    md = ch.path.read_text(encoding="utf-8")
    return "\n\n".join(plain(p.text) for p in paragraphs(md) if p.kind != "note")


def _excerpt(text: str, head: int = 350, tail: int = 200) -> str:
    words = text.split()
    if len(words) <= head + tail + 50:
        return text
    return " ".join(words[:head]) + "\n[… middle of chapter omitted …]\n" + " ".join(words[-tail:])


def rescale(words: list[int], proposed: list[float], fixed: list[bool], overall: float) -> list[int]:
    """Scale the non-fixed shares so the word-weighted total equals `overall` (both in %)."""
    total = sum(words)
    fixed_words = sum(w * p for w, p, f in zip(words, proposed, fixed) if f)
    free = [(w, p) for w, p, f in zip(words, proposed, fixed) if not f]

    def result(s):
        return sum(w * min(MAX_KEEP, max(MIN_KEEP, p * s)) for w, p in free)

    goal = overall * total - fixed_words
    lo, hi = 0.0, 20.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if result(mid) < goal else (lo, mid)
    s = (lo + hi) / 2
    out, it = [], iter(free)
    for p, f in zip(proposed, fixed):
        if f:
            out.append(round(p))
        else:
            out.append(round(min(MAX_KEEP, max(MIN_KEEP, next(it)[1] * s))))
    return out


def propose_targets(book: Book, lo: int, hi: int, model: str = "", keep_manual: bool = True,
                    progress: Callable[[str, float], None] = lambda *_: None) -> dict:
    store = book.store
    chapters = [c for c in book.chapters() if not store.no_audio(c)]     # their targets stay as they are
    if not chapters:
        raise ValueError("This book has no chapters to propose targets for (all are marked No audio)."
                         if book.chapters() else "This book has no chapters.")
    current = store.targets()
    texts = [_chapter_text(c) for c in chapters]
    words = [word_count(t) for t in texts]
    fixed = [keep_manual and (current.get(c.path.stem) or {}).get("source") == "manual" for c in chapters]
    full = sum(words) <= FULL_TEXT_LIMIT

    blocks = []
    for i, (c, t, w, f) in enumerate(zip(chapters, texts, words, fixed)):
        head = f"=== C{i + 1}: {c.title} ({w:,} words)"
        if f:
            head += f" FIXED at {current[c.path.stem]['keep']}%"
        blocks.append(head + " ===\n" + (t if full else _excerpt(t)))
    mode_note = ("The full text of every chapter follows." if full else
                 "The book is long, so each chapter below is an excerpt (its opening and ending); judge from "
                 "those and the word counts.")
    prompt = PROMPT.format(genre=book.genre if book.genre in styles.GENRES else styles.DEFAULT_GENRE,
                           genre_guidance=styles.genre(book.genre, book.kind).book_pass,
                           instructions=_instructions(book.instructions, Settings.load().abridge_instructions),
                           book=book.title or book.folder.name, author=book.author or "unknown author",
                           lo=lo, hi=hi, min_keep=MIN_KEEP, max_keep=MAX_KEEP, mode_note=mode_note,
                           chapters="\n\n".join(blocks))
    progress(f"Claude is reading the whole book ({sum(words):,} words)…", 0.1)
    from .prompt_record import recording
    with recording(store.root / "bookpass.prompts.json"):
        data = parse_json(ask_claude(prompt, model, "book pass", "", store.log_usage))

    overall = min(hi, max(lo, float(data.get("overall", (lo + hi) / 2))))
    by_id = {str(c.get("id", "")).upper(): c for c in data.get("chapters", [])}
    proposed, notes = [], []
    for i, (c, f) in enumerate(zip(chapters, fixed)):
        info = by_id.get(f"C{i + 1}", {})
        p = current[c.path.stem]["keep"] if f else float(info.get("keep", overall))
        proposed.append(p)
        notes.append(info)
    final = rescale(words, proposed, fixed, overall)

    book_map = {"created": time.strftime("%Y-%m-%d %H:%M"), "model": model or "default", "range": [lo, hi],
                "overall": round(overall), "reasoning": data.get("reasoning", ""), "full_text": full,
                "chapters": {}}
    new_targets = {}
    for c, w, p, keep, info, f in zip(chapters, words, proposed, final, notes, fixed):
        book_map["chapters"][c.path.stem] = {"title": c.title, "words": w, "proposed": round(p), "keep": keep,
                                             "reason": info.get("reason", ""), "summary": info.get("summary", "")}
        if not f:
            new_targets[c.path.stem] = {"keep": keep, "source": "ai", "reason": info.get("reason", "")}
    store.save_book_map(book_map)
    store.set_targets(new_targets)
    return book_map


def chapter_context(book: Book, ch: Chapter, max_chars: int = 7000) -> str:
    """Book-map context for one chapter's plan; empty if there's no book map."""
    bm = book.store.book_map()
    if not bm or not bm.get("chapters"):
        return ""
    lines = [f"BOOK CONTEXT (from a first pass over the whole book, abridged to {bm.get('overall')}% overall):"]
    me = bm["chapters"].get(ch.path.stem, {})
    if me.get("reason"):
        lines.append(f"Why this chapter keeps its share: {me['reason']}")
    lines.append("Chapters of the book (keep in mind what later chapters build on):")
    for stem, info in bm["chapters"].items():
        mark = "  ← THIS CHAPTER" if stem == ch.path.stem else ""
        lines.append(f"- {info.get('title', stem)}: {info.get('summary', '')}{mark}")
    text = "\n".join(lines)
    return (text[:max_chars] + " …") if len(text) > max_chars else text + "\n\n"
