"""Where is an EPUB chapter in the audiobook?

1. By title: the audiobook's own parts (M4B chapters, or one file per chapter) are matched to
   EPUB chapter titles. A short part just before the match whose title is a heading inside the
   chapter ("Part 1: Why Is AI Alluring?") is included too, and so are the rest of a chapter the audiobook
   splits in parts ("4. The Sea of Jewels Part One", "… Part Two").
2. By words (fallback): the whole book is transcribed once, and the chapter's opening and
   closing words are found in that transcript.
3. By votes (if that fails): every 10-letter sequence the chapter shares with the transcript votes
   on where the chapter is, so no single passage (a changed opening, notes at the end) decides.
"""
from __future__ import annotations

import bisect
import difflib
import random
import re
from collections import defaultdict

from .audio import AudioPart
from .audiotools import Word
from .store import Segment
from .textprep import norm_words


def _key(title: str) -> str:
    t = re.sub(r"^\d+\s+", "", title.lower())          # "04 Chapter 1 ..." file-name prefix
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_SPLIT = re.compile(r"[\s,:;\-–—(\[]+(?:part|pt\.?)\s*(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
                    r"[ivx]{1,4})[)\]]?\s*$", re.I)


def _whole(title: str) -> str:
    """An audio part's title without "Part One", "(Part 2)"… at the end: the chapter it's a piece of."""
    return _SPLIT.sub("", title).strip() or title


def _similar(a: str, b: str) -> float:
    a, b = _key(a), _key(b)
    if not a or not b:
        return 0.0
    if len(a) >= 6 and len(b) >= 6 and (a in b or b in a):
        return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()


def by_title(title: str, headings: list[str], parts: list[AudioPart], files: list) -> list[Segment] | None:
    """Segments for the audio part(s) matching a chapter title, or None."""
    if len(parts) < 2:
        return None
    scores = [_similar(title, _whole(p.title)) for p in parts]
    best = max(range(len(parts)), key=scores.__getitem__)
    if scores[best] < 0.85:
        return None
    # a chapter the audiobook splits in parts: all of them, from the first
    base = _key(_whole(parts[best].title))
    piece = lambda p: _whole(p.title) != p.title and _key(_whole(p.title)) == base
    last = best
    if piece(parts[best]):
        while best > 0 and piece(parts[best - 1]):
            best -= 1
        while last + 1 < len(parts) and piece(parts[last + 1]):
            last += 1
    first = best
    while first > 0 and parts[first - 1].length < 60 and \
            any(_similar(parts[first - 1].title, h) >= 0.85 for h in headings):
        first -= 1
    segs: list[Segment] = []
    for p in parts[first:last + 1]:
        f = files.index(p.path)
        if segs and segs[-1].file == f and abs(segs[-1].end - p.start) < 0.5:
            segs[-1].end = p.end
        else:
            segs.append(Segment(f, p.start, p.end))
    return segs


# ------------------------------------------------------------------ by words

N = 3                  # n-gram length for anchoring
SCAN = 150             # how many words from each end of the chapter to try as anchors
TAIL_SCAN = 4000       # how far back from the end to look for the narrated ending (past end notes)


def _index(heard: list[str]) -> dict[tuple, list[int]]:
    idx = defaultdict(list)
    for i in range(len(heard) - N + 1):
        idx[tuple(heard[i:i + N])].append(i)
    return idx


def _confirm(book: list[str], bi: int, heard: list[str], hi: int, n: int = 12) -> float:
    a, b = book[bi:bi + n], heard[hi:hi + n + 4]
    return difflib.SequenceMatcher(None, a, b).ratio() if a else 0.0


_NORMALIZED: dict[int, tuple] = {}      # id(transcript) -> (transcript, tokens, token -> word, index)


def _normalized(heard_words: list[Word]):
    """Whisper's words normalized like the book's (" Meow," -> "meow", "1959" -> spoken words), with
    each token's word, and an n-gram index; kept while the same transcript is searched chapter after chapter."""
    hit = _NORMALIZED.get(id(heard_words))
    if hit and hit[0] is heard_words:
        return hit[1:]
    tokens, owner = [], []
    for i, hw in enumerate(heard_words):
        for w, _ in norm_words(hw.w):
            tokens.append(w)
            owner.append(i)
    _NORMALIZED.clear()
    _NORMALIZED[id(heard_words)] = (heard_words, tokens, owner, _index(tokens))
    return tokens, owner, _NORMALIZED[id(heard_words)][3]


def by_words(book: list[str], heard_words: list[Word], file_lengths: list[float]) -> list[Segment] | None:
    """Span from the first to the last confidently matched chapter word in the book transcript.
    `book` is the chapter's normalized words (textprep.norm_words)."""
    heard, owner, idx = _normalized(heard_words)

    def anchor(order, after: int = -1, expect=None):
        """The first chapter word (in `order`) found in the transcript. Where its words occur more than
        once, take the best-confirmed place, or with `expect`, the place nearest to where it should be:
        a long chapter's closing words often occur earlier in the book too."""
        for bi in order:
            found = [(hi, _confirm(book, bi, heard, hi)) for hi in idx.get(tuple(book[bi:bi + N]), [])
                     if hi > after]
            found = [(hi, score) for hi, score in found if score > 0.6]
            if not found:
                continue
            if expect is None:
                return bi, max(found, key=lambda f: (f[1], -f[0]))[0]
            target = expect(bi)
            return bi, min(found, key=lambda f: abs(f[0] - target))[0]
        return None

    head = anchor(range(min(SCAN, len(book) - N)))
    if not head:
        return None
    # The end: the transcript has about as many words as the chapter, so the chapter's closing words
    # should be about that far on. Text after the narrated ending (footnotes collected at the end of a
    # chapter, which the narrator reads where they're referenced) matches mid-chapter instead, so work
    # back from the end until a closing word lands where it fits.
    hb, hh = head
    tolerance = max(300, len(book) // 6)
    tail = None
    for bi in range(len(book) - N, max(hb, len(book) - N - TAIL_SCAN), -1):
        found = [hi for hi in idx.get(tuple(book[bi:bi + N]), []) if hi > hh]
        if not found:
            continue
        target = hh + (bi - hb)
        hi = min(found, key=lambda h: abs(h - target))
        if abs(hi - target) <= tolerance and _confirm(book, bi, heard, hi) > 0.6:
            tail = (bi, hi)
            break
    if tail is None:
        return None
    tb, th = tail
    return _segments(heard_words[owner[hh]], heard_words[owner[min(th + N - 1, len(owner) - 1)]],
                     hb, len(book) - tb - N, file_lengths)


def _segments(start_w: Word, end_w: Word, before: int, after: int, file_lengths: list[float]) -> list[Segment]:
    """From the first matched word to the last, with room for the chapter's unmatched words around them."""
    # a few unmatched words are still read here; many (notes, an unread epigraph) are not
    lead = before * 0.45 + 1.0 if before <= SCAN else 2.0
    trail = after * 0.45 + 1.0 if after <= 60 else 2.0
    start = max(0.0, start_w.start - lead)
    end = min(file_lengths[end_w.file], end_w.end + trail)
    if start_w.file == end_w.file:
        return [Segment(start_w.file, start, end)]
    segs = [Segment(start_w.file, start, file_lengths[start_w.file])]
    segs += [Segment(f, 0.0, file_lengths[f]) for f in range(start_w.file + 1, end_w.file)]
    segs.append(Segment(end_w.file, 0.0, end))
    return segs


# ------------------------------------------------------------------ by votes

GRAM = 10              # letters per voting sequence
COMMON = 4             # sequences occurring more often than this (in either text) don't vote
MIN_SHARE = 0.10       # share of the chapter's voting sequences that must agree
TRIES = 400            # lines tried

_LETTERS: dict[int, tuple] = {}         # id(transcript) -> (transcript, letters, each word's first letter)


def _letters(words: list[str]) -> tuple[str, list[int]]:
    """The words run together (so "chat GPT" equals "ChatGPT"), and where each starts."""
    starts, pos, out = [], 0, []
    for w in words:
        w = w.replace("'", "")
        starts.append(pos)
        out.append(w)
        pos += len(w)
    return "".join(out), starts


def by_votes(book: list[str], heard_words: list[Word], file_lengths: list[float]) -> list[Segment] | None:
    """Span of the chapter in the book transcript, by all its words together: matching letter sequences
    are points (place in chapter, place in transcript); the line most of them lie near is the chapter."""
    text, starts = _letters(book)
    tokens, owner, _ = _normalized(heard_words)
    hit = _LETTERS.get(id(heard_words))
    if not hit or hit[0] is not heard_words:
        _LETTERS.clear()
        hit = _LETTERS[id(heard_words)] = (heard_words, *_letters(tokens))
    _, heard, heard_starts = hit
    if len(text) < 150 or len(heard) < GRAM:
        return None

    where: dict[str, list[int]] = {}
    for i in range(len(text) - GRAM + 1):
        where.setdefault(text[i:i + GRAM], []).append(i)
    where = {g: at for g, at in where.items() if len(at) <= COMMON}
    hits: dict[str, list[int]] = {}
    for j in range(len(heard) - GRAM + 1):
        g = heard[j:j + GRAM]
        if g in where:
            hits.setdefault(g, []).append(j)
    points = sorted((i, j) for g, js in hits.items() if len(js) <= COMMON for i in where[g] for j in js)
    if not points:
        return None

    # The line heard = slope * chapter + offset nearest most points. The slope is about 1 (the same
    # letters); room around the line allows for skipped passages and notes read in the middle.
    room = max(400, len(text) // 20)
    rng = random.Random(0)                                    # the same answer every time
    sample = points if len(points) <= 3000 else rng.sample(points, 3000)
    best, line = 0, (1.0, 0.0)
    for t in range(TRIES):
        (i1, j1), (i2, j2) = rng.choice(sample), rng.choice(sample)
        slope = 1.0
        if t % 2 == 0 and abs(i2 - i1) >= len(text) // 10:
            steep = (j2 - j1) / (i2 - i1)
            slope = steep if 0.8 <= steep <= 1.25 else 1.0
        offset = j1 - slope * i1
        agree = len({i for i, j in sample if abs(slope * i + offset - j) <= room})
        if agree > best:
            best, line = agree, (slope, offset)
    slope, offset = line
    near = [(i, j) for i, j in points if abs(slope * i + offset - j) <= room]
    voters = sum(len(at) for at in where.values())
    if len({i for i, _ in near}) < MIN_SHARE * voters:
        return None

    # The ends: the first and last points with company close by (a lone one is chance).
    at = sorted({i for i, _ in near})
    heard_at = sorted({j for _, j in near})

    def company(i, j):
        return (bisect.bisect_right(at, i + 150) - bisect.bisect_left(at, i - 150) >= 2 * GRAM
                and bisect.bisect_right(heard_at, j + 150) - bisect.bisect_left(heard_at, j - 150) >= 2 * GRAM)

    solid = [(i, j) for i, j in near if company(i, j)]
    if not solid:
        return None
    i1, i2 = min(i for i, _ in solid), max(i for i, _ in solid)
    j1, j2 = min(j for _, j in solid), max(j for _, j in solid)

    def word_at(word_starts, pos):
        return bisect.bisect_right(word_starts, pos) - 1

    first, last = word_at(starts, i1), word_at(starts, i2 + GRAM - 1)
    start_w = heard_words[owner[word_at(heard_starts, j1)]]
    end_w = heard_words[owner[word_at(heard_starts, j2 + GRAM - 1)]]
    return _segments(start_w, end_w, first, len(book) - last - 1, file_lengths)
