"""Finding chapters in a book whose table of contents doesn't give usable ones.

Only pieces that are far too long are divided (needs_dividing), by the first of these that gives sensible
chapters, and again inside any piece that's still too long:

    1. deeper entries of the table of contents, and the book's own printed contents page
    2. headings
    3. chapter-like lines that aren't headings: "Chapter 7", "XII", "7"
    4. the EPUB's files
    5. scene breaks near every TARGET words, else paragraph ends, else sentence ends

epub.read_chunks(divided=True) leaves marks in the text for 1, 4 and 5; they're gone from what comes out.
"""
from __future__ import annotations

import re
from statistics import median

from .notes import NOTE_LINE, REF_PATTERN

NOT_READ = re.compile(r"^(\d+\W+)?(contents|index|notes(\s*[:–—-].*|\s+\d+|\s+to\s.*)?|endnotes|footnotes|(selected |select )?bibliography|references|"
                      r"glossary|sources.*|further reading)$", re.I)      # left whole, however long
HUGE = 40_000              # a chapter this long is divided
LONG = 25_000              # if most of the book is in chapters longer than this, it has no usable ones…
WORTH = 15_000             # …and those longer than this are divided
TARGET, MOST = 5_000, 7_500
DEEP, FILE, SCENE = "@@ABRIDGEIT_DEEP_{}@@", "@@ABRIDGEIT_FILE@@", "@@ABRIDGEIT_SCENE@@"
MARK = re.compile(r"@@ABRIDGEIT_(?:DEEP_(\d+)|(FILE)|(SCENE))@@")
NUMBERS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
           "seventeen eighteen nineteen twenty").split()
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
LINE = re.compile(r"[*_]{0,3}(?:(chapter|part|book|section)\s+)?(\d{1,3}|[ivxlc]{1,7}|[a-z]+(?:[- ][a-z]+)?)"
                  r"[*_]{0,3}(?:[.:—–-]+\s*.{0,60})?[*_]{0,3}", re.I)


def count(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text))


# ------------------------------------------------------------------ even cuts

def even_cuts(words: list[int], allowed: list[int], liked: set[int], target: int = TARGET, most: int = MOST) -> list[int]:
    """Where to cut a run of units (with these word counts) into pieces of about `target` words and at most
    `most`: indices of the units that start a piece. Cuts fall at allowed units, at liked ones if any is near;
    only if a piece would still be too long does a cut fall elsewhere."""
    total = sum(words)
    if total <= most:
        return []
    before, at = [], 0
    for w in words:
        before.append(at)
        at += w
    n = max(2, round(total / target))
    cuts, first = [], 0
    for k in range(1, n):
        goal = total * k / n
        room = [i for i in allowed if i > first and abs(before[i] - goal) < total / n * 0.35]
        if room:
            first = min(room, key=lambda i: abs(before[i] - goal) + (0 if i in liked else total / n))
            cuts.append(first)
    before.append(total)
    while True:
        edges = [0, *cuts, len(words)]
        long = next(((a, b) for a, b in zip(edges, edges[1:]) if before[b] - before[a] > most and b - a > 1), None)
        if long is None:
            return cuts
        a, b = long
        middle = (before[a] + before[b]) / 2
        size = before[b] - before[a]
        inside = [i for i in allowed if a < i < b and abs(before[i] - middle) < size * 0.35] or range(a + 1, b)
        cuts = sorted([*cuts, min(inside, key=lambda i: abs(before[i] - middle))])


# ------------------------------------------------------------------ finding chapters

class _Piece:
    def __init__(self, title: str, paras: list[str], toc: list[dict]):
        self.title, self.toc = title, toc
        self.paras: list[str] = []
        self.deep: dict[int, str] = {}              # paragraph index -> title
        self.files: set[int] = set()
        self.scenes: set[int] = set()
        for p in paras:
            here = len(self.paras)
            for m in MARK.finditer(p):
                if m[1]:
                    self.deep[here] = toc[int(m[1])].get("title", "")
                elif m[2]:
                    self.files.add(here)
                else:
                    self.scenes.add(here)
            p = MARK.sub("", p).strip()
            if not p:
                continue
            if not re.search(r"\w", p):              # "* * *"
                self.scenes.add(len(self.paras) + 1)
            self.paras.append(p)
        if len(self.scenes) > len(self.paras) / 4:   # the book spaces its paragraphs
            self.scenes = set()
        self.words = [count(p) for p in self.paras]

    def part(self, a: int, b: int, title: str) -> "_Piece":
        new = _Piece(title, [], self.toc)
        new.paras, new.words = self.paras[a:b], self.words[a:b]
        new.deep = {i - a: t for i, t in self.deep.items() if a < i < b}
        new.files = {i - a for i in self.files if a < i < b}
        new.scenes = {i - a for i in self.scenes if a < i < b}
        return new

    @property
    def total(self) -> int:
        return sum(self.words)

    def text(self) -> str:
        return "\n\n".join(self.paras)


def _by_toc(p: _Piece) -> dict[int, str]:
    return dict(p.deep)


def _by_headings(p: _Piece) -> dict[int, str]:
    found: dict[int, dict[int, str]] = {}
    for i, x in enumerate(p.paras):
        m = re.match(r"(#{1,6})\s+(.+)", x)
        if m and i:
            found.setdefault(len(m[1]), {})[i] = m[2].split("\n")[0].strip()
    for level in sorted(found):                      # the highest level that makes sense
        if _sensible(p, found[level]):
            return found[level]
    return {}


def _value(word: str) -> int | None:
    w = word.lower()
    if w.isdigit():
        return int(w)
    if w in NUMBERS:
        return NUMBERS.index(w) + 1
    tens, _, ones = w.replace("-", " ").partition(" ")
    if tens in TENS:
        return TENS[tens] + (NUMBERS.index(ones) + 1 if ones in NUMBERS[:9] else 0)
    if re.fullmatch(r"(?=.)c{0,3}(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", w):
        v = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
        return sum(-v[a] if v[a] < v[b] else v[a] for a, b in zip(w, w[1:] + "i"))
    return None


def _by_lines(p: _Piece) -> dict[int, str]:
    rows = []
    for i, x in enumerate(p.paras):
        if len(x) > 90 or "\n" in x:
            continue
        m = LINE.fullmatch(x.lstrip("# ").strip())
        n = _value(m[2]) if m else None
        if n is not None and (m[1] or len(x) < 14):
            plain = re.sub(r"[*_#]", "", x).strip()
            rows.append((i, n, plain if m[1] else f"Chapter {plain.rstrip('.')}" if len(plain) < 8 else plain))
    if len(rows) < 2:
        return {}
    steps = [b[1] - a[1] for a, b in zip(rows, rows[1:])]
    if sum(s == 1 for s in steps) < 0.7 * len(steps):      # they must count up
        return {}
    return {i: t for i, _, t in rows}


def _by_files(p: _Piece) -> dict[int, str]:
    out = {}
    for i in sorted(p.files):
        if i == 0 or i >= len(p.paras):
            continue
        first = re.sub(r"^#+\s*|[*_]", "", p.paras[i].split("\n")[0]).strip()
        short = first and count(first) <= 10 and not first.endswith((",", ";"))
        if not short and not re.search(r"[.!?:…][”\"’')*_]*$", p.paras[i - 1]):
            continue                                        # cut in mid-sentence by a tool
        out[i] = first if short and not first.endswith((".", "!", "?", "”")) else ""
    return out


def _sensible(p: _Piece, cuts: dict[int, str]) -> bool:
    edges = [0, *sorted(i for i in cuts if i > 0), len(p.paras)]
    sizes = [sum(p.words[a:b]) for a, b in zip(edges, edges[1:])]
    return len(sizes) >= 3 and median(sizes) >= 400 and max(sizes) <= 0.75 * p.total


def _split(p: _Piece, limit: int, finders=(_by_toc, _by_headings, _by_lines, _by_files)) -> list[_Piece]:
    for k, find in enumerate(finders):
        cuts = {i: t for i, t in find(p).items() if 0 < i < len(p.paras)}
        if not _sensible(p, cuts):
            continue
        out, edges = [], [0, *sorted(cuts), len(p.paras)]
        for n, (a, b) in enumerate(zip(edges, edges[1:]), 1):
            piece = p.part(a, b, (cuts.get(a) or f"{p.title}, part {n}") if a else p.title)
            if find is _by_lines and a and not piece.paras[0].startswith("#"):
                piece.paras[0] = "# " + re.sub(r"[*_]", "", piece.paras[0])
            out += _split(piece, limit, finders[k + 1:]) if piece.total > limit else [piece]
        return out
    # no structure: even pieces
    paras, scenes = [], set()
    for i, x in enumerate(p.paras):
        if i in p.scenes:
            scenes.add(len(paras))
        paras += _sentences(x) if p.words[i] > TARGET else [x]
    p.paras, p.words = paras, [count(x) for x in paras]
    p.deep, p.files, p.scenes = {}, set(), scenes
    cuts = even_cuts(p.words, list(range(1, len(paras))), scenes)
    edges = [0, *cuts, len(paras)]
    return [p.part(a, b, f"{p.title}, part {n}") for n, (a, b) in enumerate(zip(edges, edges[1:]), 1)]


def _sentences(text: str) -> list[str]:
    """One enormous paragraph as several, of some 400 words."""
    out, buf = [], ""
    for s in re.split(r"(?<=[.!?…])\s+", text):
        buf = f"{buf} {s}".strip()
        if count(buf) > 400:
            out.append(buf)
            buf = ""
    return out + [buf] if buf else out


def runaway(chapters: list[tuple[str, int]]) -> list[int]:
    """Which chapters (title, words) look like several run together, as when an EPUB's table of contents
    stops early: far too long, and far longer than the book's usual chapter (a novel in a few long parts
    isn't). For offering to divide a book's chapters made before."""
    read = [(i, w) for i, (t, w) in enumerate(chapters) if not NOT_READ.match(t.strip())]
    if not read:
        return []
    usual = median(w for _, w in read)
    return [i for i, w in read if w > HUGE and (len(read) < 4 or w > 3 * usual)]


def needs_dividing(chunks) -> list[bool]:
    words = [0 if NOT_READ.match(c.title.strip()) else count(MARK.sub("", c.text)) for c in chunks]
    shapeless = sum(w for w in words if w > LONG) > sum(words) / 2
    return [w > HUGE or (shapeless and w > WORTH) for w in words]


def divide(chunks: list, toc: list[dict], make) -> list:
    """The chunks, with those far too long divided. make(title, text) builds a chunk."""
    out = []
    for c, long in zip(chunks, needs_dividing(chunks)):
        if not long:
            out.append(make(c.title, MARK.sub("", c.text)))
            continue
        paras = re.split(r"\n{2,}", MARK.sub(lambda m: f"\n\n{m.group()}\n\n", c.text))
        # marks go with the paragraph after them
        joined, carry = [], ""
        for x in paras:
            if MARK.fullmatch(x.strip()):
                carry += x.strip()
            elif x.strip():
                joined.append(carry + x)
                carry = ""
        notes = [x for x in joined if NOTE_LINE.match(MARK.sub("", x).strip())]
        pieces = _split(_Piece(c.title, [x for x in joined if x not in notes], toc), WORTH)
        texts = [p.text() for p in pieces]
        for x in notes:                                     # each note goes with the piece citing it
            x = MARK.sub("", x).strip()
            key = NOTE_LINE.match(x).group(1)
            k = next((i for i, t in enumerate(texts) if key in REF_PATTERN.findall(t)), len(texts) - 1)
            texts[k] += "\n\n" + x
        out += [make(p.title, t) for p, t in zip(pieces, texts)]
    return out
