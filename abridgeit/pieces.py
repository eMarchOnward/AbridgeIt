"""Narrating a paragraph at a time: which sentences are spoken together, and where each sentence is in
the audio of its piece.

    pieces(sents, sizes, cap)        consecutive sentences grouped into pieces of about cap characters
    set_off(sents)                   where a poem, quotation or the like ends, and lines lacking punctuation
    split_points(audio, sizes, sr)   where to cut a piece's audio between its sentences

A piece is a paragraph's consecutive sentences. Short paragraphs (lines of dialogue) are joined to the
next, up to the cap, so the voice hears them together; a longer paragraph is split between sentences into
even pieces. Headings are pieces of their own, and nothing crosses a cut (sentences left out of an
abridged version) or a paragraph with nothing to say (a scene break).

The sentences of a piece are found in its audio by their length: each boundary is expected where the
characters so far put it, and is placed in the nearest real pause (a run of quiet), the best set of pauses
being chosen together. The audio is cut in the middle of each pause, so every sentence keeps its own
breath before and after.
"""
from __future__ import annotations

import math
import re

import numpy as np

MIN_PARAGRAPH = 200        # characters: shorter paragraphs are joined to the next
FRAME = 0.01               # seconds per loudness frame
MIN_PAUSE = 0.05           # seconds: shorter quiet isn't a pause
FALLBACK_COST = 9.0        # cost of cutting at the quietest moment near the guess, with no real pause there
SHORT_LINE = 100           # characters: a paragraph this short may be a line of verse or an attribution
CLOSERS = "\"'”’)]*_ "     # what may follow a sentence's last punctuation mark


def set_off(sents: list) -> tuple[dict[int, str], set[int]]:
    """Set-off passages (poems, quotations, attributions), which the book shows by its layout and the voice
    would read straight on from. The layout isn't in the text, so they're told by their punctuation:
        marks   sentence id -> the mark to say after it ("," or "."): the end of a paragraph that lacks one
        breaks  the paragraphs that end a set-off passage: a pause belongs after them
    A passage is a run of short paragraphs, some without a full stop (verse, an attribution, a list); a
    longer paragraph that ends without punctuation; or one brought in by a paragraph ending in a colon or
    comma."""
    paras: list[list] = []
    for s in sents:
        if s.kind == "note":
            continue
        if paras and paras[-1][0].para == s.para:
            paras[-1].append(s)
        else:
            paras.append([s])
    texts = [" ".join(s.text for s in p) for p in paras]
    heading = [p[0].kind == "heading" for p in paras]

    def ending(text: str) -> str:
        last = text.rstrip(CLOSERS)[-1:]
        return last if last and last in ",;:" else "." if last and last in ".!?…—–-" else ""

    ends = [ending(t) for t in texts]             # ("" = no punctuation)
    short = [not h and len(t) <= SHORT_LINE and e != ":" for t, h, e in zip(texts, heading, ends)]
    marks: dict[int, str] = {}
    breaks: set[int] = set()

    def broken_off(i: int) -> bool:
        """Does the next paragraph carry this one's sentence on (it starts with a small letter)?"""
        first = re.search(r"[^\W_]", texts[i + 1])
        return bool(first) and first.group().islower()

    def citation(text: str) -> bool:
        return text.isupper() or text[:1] in "—–-"

    i = 0
    while i < len(paras):
        j = i                                     # paragraphs i to j: a run of short ones, or just one
        while short[i] and j + 1 < len(paras) and short[j + 1]:
            j += 1
        verse = j > i and any(e in ("", ",", ";") for e in ends[i:j + 1])
        if verse:
            for k in range(i, j):
                if not ends[k]:
                    marks[paras[k][-1].id] = "." if citation(texts[k]) else ","
                elif ends[k] != ".":
                    marks[paras[k][-1].id] = ","      # (its own may be lost on the way to the voice)
        if j + 1 < len(paras) and not heading[j] and not heading[j + 1]:
            brought_in = i > 0 and not heading[i - 1] and ends[i - 1] in (",", ":")
            if not ends[j] and (verse or not broken_off(j)):
                marks[paras[j][-1].id] = "."
                breaks.add(paras[j][0].para)
            elif ends[j] == "." and (verse or brought_in):
                breaks.add(paras[j][0].para)
        i = j + 1
    return marks, breaks


def pieces(sents: list, sizes: dict[int, int], cap: int, breaks: set[int] = frozenset()) -> list[list]:
    """sents (in order, each with .id, .para, .kind) grouped into pieces; sizes: characters each one says;
    breaks: paragraphs not to be joined to the next."""
    def joins(prev, s) -> bool:
        return (s.id == prev.id + 1 and "heading" not in (s.kind, prev.kind)
                and not (prev.para in breaks and s.para != prev.para))

    def size(group) -> int:
        return sum(sizes[s.id] for s in group)

    # paragraphs: runs of consecutive sentences of one paragraph
    paras: list[list] = []
    for s in sents:
        if paras and joins(paras[-1][-1], s) and s.para == paras[-1][-1].para:
            paras[-1].append(s)
        else:
            paras.append([s])

    # short paragraphs are joined to the next, up to the cap
    merged: list[list] = []
    for p in paras:
        last = merged[-1] if merged else None
        if (last is not None and joins(last[-1], p[0]) and size(last) < MIN_PARAGRAPH
                and size(p) > 0 and size(last) > 0 and size(last) + size(p) <= cap):
            last.extend(p)
        else:
            merged.append(list(p))

    out: list[list] = []
    for g in merged:
        out += _balanced(g, [sizes[s.id] for s in g], cap)
    return out


def _balanced(group: list, sizes: list[int], cap: int) -> list[list]:
    """group split between sentences into the fewest pieces of at most cap characters (a sentence longer
    than cap is a piece of its own), as even in size as possible."""
    total = sum(sizes)
    if total <= cap or len(group) == 1:
        return [group]
    n = len(group)
    pre = [0]
    for x in sizes:
        pre.append(pre[-1] + x)
    for k in range(math.ceil(total / cap), n + 1):
        target = total / k
        # best[j][i]: least cost putting the first i sentences into j pieces
        inf = float("inf")
        best = [[inf] * (n + 1) for _ in range(k + 1)]
        cut = [[0] * (n + 1) for _ in range(k + 1)]
        best[0][0] = 0.0
        for j in range(1, k + 1):
            for i in range(j, n + 1):
                for h in range(j - 1, i):
                    part = pre[i] - pre[h]
                    if part > cap and i - h > 1:
                        continue
                    c = best[j - 1][h] + (part - target) ** 2
                    if c < best[j][i]:
                        best[j][i], cut[j][i] = c, h
        if best[k][n] < inf:
            bounds, i = [], n
            for j in range(k, 0, -1):
                bounds.append((cut[j][i], i))
                i = cut[j][i]
            return [group[a:b] for a, b in reversed(bounds)]
    return [[s] for s in group]


def _quiet_runs(db: np.ndarray, threshold: float) -> list[tuple[int, int]]:
    """(first, last+1) frames of each run of quiet frames at least MIN_PAUSE long, not at either end."""
    quiet = db < threshold
    runs, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            runs.append((start, i))
            start = None
    min_len = max(1, round(MIN_PAUSE / FRAME))
    return [(a, b) for a, b in runs if b - a >= min_len and a > 0]


def split_points(audio: np.ndarray, sizes: list[int], sr: int) -> list[int]:
    """Sample positions to cut audio at between its sentences (len(sizes) - 1 of them, in order)."""
    n = len(sizes)
    if n <= 1:
        return []
    hop = max(1, int(FRAME * sr))
    frames = len(audio) // hop
    if frames < n * 2:
        total = sum(sizes) or 1
        return [int(len(audio) * sum(sizes[:i + 1]) / total) for i in range(n - 1)]
    rms = np.sqrt(np.mean(audio[: frames * hop].reshape(frames, hop).astype(np.float64) ** 2, axis=1))
    db = 20 * np.log10(rms + 1e-9)
    loud = np.percentile(db, 95)
    threshold = loud - 30
    speaking = np.nonzero(db >= threshold)[0]
    first, last = (int(speaking[0]), int(speaking[-1]) + 1) if len(speaking) else (0, frames)
    span = max(1, last - first)
    total = sum(sizes) or 1
    expected = [first + span * sum(sizes[:i + 1]) / total for i in range(n - 1)]
    runs = [(a, b) for a, b in _quiet_runs(db, threshold) if first < a and b < last]
    scale = max(0.3 / FRAME, 0.15 * span / n)      # how far off a guess may be, in frames

    def cost(i: int, run: tuple[int, int]) -> float:
        a, b = run
        centre = (a + b) / 2
        return ((centre - expected[i]) / scale) ** 2 - 0.5 * math.log((b - a) * FRAME / MIN_PAUSE)

    # choose, in order, a pause (or a fallback) for each boundary: dynamic programming over the pauses
    m = len(runs)
    inf = float("inf")
    # best[i][j]: least cost for boundaries 0..i with boundary i using pause j-1 (j = 0: a fallback)
    best = [[inf] * (m + 1) for _ in range(n - 1)]
    back = [[(-1, -1)] * (m + 1) for _ in range(n - 1)]
    for i in range(n - 1):
        prev_options = [(0.0, -1, 0, -1)] if i == 0 else \
            [(best[i - 1][j], j, (runs[j - 1][1] if j else int(expected[i - 1])), j) for j in range(m + 1)
             if best[i - 1][j] < inf]
        for p_cost, p_j, p_end, _ in prev_options:
            # a fallback cut
            c = p_cost + FALLBACK_COST
            if c < best[i][0]:
                best[i][0], back[i][0] = c, (p_j, 0)
            for j in range(1, m + 1):
                if runs[j - 1][0] < p_end or (p_j > 0 and j <= p_j):
                    continue
                c = p_cost + cost(i, runs[j - 1])
                if c < best[i][j]:
                    best[i][j], back[i][j] = c, (p_j, j)
    j = int(np.argmin(best[n - 2]))
    chosen = [0] * (n - 1)
    for i in range(n - 2, -1, -1):
        chosen[i] = j
        j = back[i][j][0]
    cuts, floor = [], first
    for i, j in enumerate(chosen):
        if j:
            a, b = runs[j - 1]
            frame = (a + b) // 2
        else:     # no pause chosen: the quietest moment near the guess
            lo = max(floor + 1, int(expected[i] - scale))
            hi = min(last - 1, int(expected[i] + scale))
            frame = lo + int(np.argmin(db[lo:hi])) if hi > lo else int(expected[i])
        frame = max(frame, floor + 1)
        cuts.append(frame * hop)
        floor = frame
    return cuts


def speech_extent(clip: np.ndarray, sr: int) -> tuple[int, int]:
    """(first, last) samples of speech in a clip: its leading and trailing quiet left out."""
    hop = max(1, int(FRAME * sr))
    frames = len(clip) // hop
    if frames < 3:
        return 0, len(clip)
    rms = np.sqrt(np.mean(clip[: frames * hop].reshape(frames, hop).astype(np.float64) ** 2, axis=1))
    db = 20 * np.log10(rms + 1e-9)
    on = np.nonzero(db >= np.percentile(db, 95) - 30)[0]
    if not len(on):
        return 0, len(clip)
    return int(on[0]) * hop, min(len(clip), (int(on[-1]) + 1) * hop)
