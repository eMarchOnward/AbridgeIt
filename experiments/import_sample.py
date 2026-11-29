"""Load the experiment's alignments and the 50% Introduction plan into the book's audio/abridgeit/ store,
so the player has something to play before the real pipeline exists.

    uv run python import_sample.py
"""
from __future__ import annotations

import re

from abridgeit.library import Book
from abridgeit.store import Alignment, Bridge, Segment, Sentence, Version, version_markdown

from abridge_sample import cut_points, kept_ids, make_plan, runs, words
from common import BOOK, M4B, TESTS, audio_range, chapter_text
from compare import energy_db, load, silences

METHOD = "ea-wav2vec2-base-960h"


def heading_paras(name: str, sents) -> set[int]:
    md = (BOOK / "chapters" / TESTS[name][0]).read_text(encoding="utf-8")
    heads = {re.sub(r"^#+\s+", "", l).strip() for l in md.splitlines() if l.startswith("#")}
    return {s.para for s in sents if s.text.strip() in heads}


def build_alignment(name: str):
    _, sents = chapter_text(name)
    rows = load(name, METHOD)["sentences"]
    start, end = audio_range(TESTS[name][1])
    heads = heading_paras(name, sents)
    out = []
    for s, r in zip(sents, rows):
        timed = r["start"] is not None
        out.append(Sentence(s.id, s.para, s.text.strip(), "heading" if s.para in heads else "text",
                            0 if timed else None, r["start"] + start if timed else None,
                            r["end"] + start if timed else None))
    al = Alignment(files=[str(M4B.relative_to(BOOK))], span=[Segment(0, start, end)], sentences=out,
                   method=f"experiment:{METHOD}")
    return al, sents, rows, start


def build_version(name: str, pct: int, al: Alignment, sents, rows, offset: float) -> Version:
    plan = make_plan(name, pct, sents)
    ids = kept_ids(plan, len(sents))
    pauses = silences(energy_db(name))
    segs = []
    for a, b in runs(ids):
        s, e = cut_points(rows, pauses, a, b)
        segs.append(Segment(0, s + offset, e + offset))
    keep = [[a, b] for a, b in runs(ids)]
    return Version(pct, keep, [Bridge(**b) for b in plan.get("bridges", [])], segs,
                   words_kept=sum(words(sents[i].text) for i in ids),
                   words_total=sum(words(s.text) for s in sents), model="claude (experiment)")


if __name__ == "__main__":
    book = Book.load(BOOK)
    store = book.store
    chapters = {c.path.name: c for c in book.chapters()}
    for name in ("intro", "ch1"):
        ch = chapters[TESTS[name][0]]
        al, sents, rows, offset = build_alignment(name)
        store.save_alignment(ch, al)
        print(f"{ch.path.stem}: alignment with {len(al.sentences)} sentences")
        if name == "intro":
            v = build_version(name, 50, al, sents, rows, offset)
            store.save_version(ch, v, version_markdown(al, v))
            print(f"  version keep50: {len(v.segments)} segments, {v.seconds / 60:.1f} min")
    print(store.root)
