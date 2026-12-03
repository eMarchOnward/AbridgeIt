"""Command line: abridge or align chapters without the GUI.

    uv run python -m abridgeit.cli abridge "<book folder>" 5 60     # chapter 05 to 60% kept
    uv run python -m abridgeit.cli align   "<book folder>" 5        # just match text to audio
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .library import Book
from .settings import Settings
from .pipeline import abridge_chapter, prepare_chapter


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="abridgeit")
    ap.add_argument("action", choices=["abridge", "align", "propose", "speak"])
    ap.add_argument("book", type=Path)
    ap.add_argument("chapter", nargs="?", default="", help="chapter number (the NN in 'NN Title.md')")
    ap.add_argument("keep", type=int, nargs="?", default=0,
                    help="percent of words to keep (default: the chapter's target, else 60)")
    ap.add_argument("--model", default="", help="model (default: from settings, for the AI chosen there)")
    ap.add_argument("--style", default="", help="Faithful, Balanced or Condensed (default: from settings)")
    ap.add_argument("--genre", choices=["nonfiction", "fiction"], help="override the book's genre for this run")
    ap.add_argument("--instructions", help="override the book's own instructions to Claude for this run")
    ap.add_argument("--range", default="30-50", help="propose: overall range for the whole book, e.g. 30-50")
    args = ap.parse_args(argv)

    settings = Settings.load()
    book = Book.load(args.book)
    if args.genre:
        book.genre = args.genre
    if args.instructions is not None:
        book.instructions = args.instructions
    if args.action == "propose":
        from .bookpass import propose_targets
        lo, hi = (int(x) for x in args.range.split("-"))
        bm = propose_targets(book, lo, hi, args.model or settings.pass_model())
        print(f"overall {bm['overall']}%: {bm['reasoning']}")
        for info in bm["chapters"].values():
            print(f"  {info['keep']:3d}%  (Claude: {info['proposed']:3d}%)  {info['title']}: {info['reason']}")
        print(book.store.usage_summary())
        return 0
    ch = next((c for c in book.chapters() if c.number.lstrip("0") == args.chapter.lstrip("0")), None)
    if ch is None:
        print(f"No chapter {args.chapter} in {book.folder}")
        return 1
    t0 = time.time()
    last = [""]

    def progress(msg: str, frac: float):
        if msg != last[0]:
            print(f"[{time.time() - t0:6.1f}s] {frac:4.0%} {msg}", flush=True)
            last[0] = msg

    if args.action == "speak":
        from . import bridge_audio
        keep = args.keep or book.store.active(ch)
        if keep is None:
            print(f"{ch.path.stem} isn't abridged yet")
            return 1
        clips = bridge_audio.generate(book, ch, keep, settings, progress)
        print(f"{ch.path.stem}: {len(clips)} spoken bridges, {sum(c.seconds for c in clips):.0f} s")
        return 0
    if args.action == "align":
        al = prepare_chapter(book, ch, progress)
        timed = sum(s.start is not None for s in al.sentences)
        print(f"{ch.path.stem}: {timed}/{len(al.sentences)} sentences timed")
    else:
        from .pipeline import chapter_keep
        keep = args.keep or chapter_keep(book, ch, settings.keep_percent)
        v = abridge_chapter(book, ch, keep, progress, claude_model=args.model or settings.chapter_model(),
                            style=args.style or settings.style, voice=settings.bridge_voice)
        print(f"{ch.path.stem}: {len(v.segments)} segments, {v.seconds / 60:.1f} min, "
              f"{len(v.bridges)} bridges")
    print(f"total {time.time() - t0:.0f}s")
    print(book.store.usage_summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
