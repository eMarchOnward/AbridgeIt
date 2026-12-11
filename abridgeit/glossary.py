"""The glossary of a nonfiction summary: every person, place, group, work, event and term a reader who hasn't read
the book would need explained, with no limit on how many.

    1. chapters  each chapter is read for the names and words it uses, described as it describes them
                                                                  -> summary/glossary/<chapter>.json
    2. merge     the same entry from several chapters is joined: names that differ only in form ("the Sangha",
                 "Sangha's"; "Suleyman" for "Mustafa Suleyman") are one, and an entry several chapters describe
                 gets one description that brings theirs together (asked of Claude a batch at a time)
                                                                  -> summary/terms.json

Each entry keeps where the book first mentions it ("at"), and later the concept of the summary that explains it.
The summary's writing is given the entries its concept mentions, so it can introduce each in a few words.
"""
from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path
from typing import Callable

from .library import Book, Chapter
from .planner import _listing
from .store import _read, _write
from .textprep import Sent, plain

KINDS = ("person", "place", "group", "work", "event", "term")
NAMES_TITLE = "People and places"
BATCH = 50                           # entries joined in one request

PROMPT = """You are making the glossary for a summary of the book "{book}" by {author}: every name and special word that
a reader who hasn't read the book would need explained. Below is one chapter, "{chapter}", as paragraphs [P#] of
numbered sentences (S#).

List each of these that the chapter mentions, once:
- people (real or imagined), peoples, families and dynasties;
- places: regions, kingdoms, cities, towns, sites, buildings, monuments, imagined worlds;
- groups: companies, institutions, religious orders, movements, schools of thought;
- works: books, scriptures, texts, laws, treaties, artworks, products;
- events and periods: wars, councils, discoveries, eras;
- terms: words the author coined or uses in a sense of their own, technical terms, jargon, abbreviations, foreign
  words, and words of an invented world.
Leave out only what every reader knows (everyday words, and countries, great cities and people everyone has heard
of), unless the chapter gives one a sense of its own.

For each:
- "name": as the chapter writes it, in its fullest form ("Mount Meru", "Mustafa Suleyman").
- "kind": "person", "place", "group", "work", "event" or "term".
- "what": who or what it is and its part in the book, 8-30 words, plain and complete, not beginning with the name.
  Say what the chapter says. Only if the chapter names it without saying what it is, give in a few words what is
  widely known about it, and set "outside": true.
- "s": the number of the sentence where the chapter first mentions it.
If the chapter is front or back matter (contents, notes, index), reply {{"entries": []}}.
{instructions}
Reply with JSON only: {{"entries": [{{"name": "...", "kind": "person", "what": "...", "s": 12}}]}}

{text}
"""

MERGE_PROMPT = """Below are entries for the glossary of a summary of the book "{book}" by {author}. Each was described
separately by the chapters where it comes up, in the book's order. For each entry, write one description that
brings theirs together: who or what it is and its part in the book, 12-45 words, plain and complete, not beginning
with the name. Keep to what the chapters say; don't add facts of your own.

Reply with JSON only: {{"entries": [{{"id": 1, "what": "..."}}]}}

{entries}
"""


def _norm(name: str) -> str:
    """The form names are matched by: case, a leading "the", a possessive or plural ending and anything in
    brackets aside."""
    n = re.sub(r"\s*\([^)]*\)", "", name).strip().lower()
    n = re.sub(r"^(the|a|an)\s+", "", n)
    n = re.sub(r"['’]s?$", "", n)
    return re.sub(r"[\s-]+", " ", n).strip()


def _plural(n: str) -> str:
    return re.sub(r"(?<=\w{3}[^su])s$", "", n)


def chapter(book: Book, opt, c: Chapter, body: list[Sent], extra: str, log) -> list[dict]:
    """One chapter's entries (kept in summary/glossary/<chapter>.json until the chapter or request changes)."""
    from . import summary as sm
    key = sm._key("glossary", [s.text for s in body], extra, opt.model)
    path = sm.folder(book) / "glossary" / f"{c.path.stem}.json"
    data = sm._saved(path, key)
    if data is None:
        name = dict(book=book.title or book.folder.name, author=sm.author(book) or "unknown author")

        def usable(d):
            [(e["name"] + e["what"]) for e in d["entries"]]

        data = sm._ask(PROMPT.format(chapter=c.title, instructions=extra, text=_listing(body), **name),
                       opt, "summary glossary", c.path.stem, log, usable)
        _write(path, {"key": key, "data": data})
    ids = {s.id for s in body}
    out = []
    for e in data.get("entries", []):
        name, what = str(e.get("name") or "").strip(), str(e.get("what") or "").strip()
        if not name or not what or not _norm(name):
            continue
        kind = str(e.get("kind") or "term").lower()
        s = e.get("s")
        out.append({"name": name, "kind": kind if kind in KINDS else "term", "what": what,
                    "outside": bool(e.get("outside")),
                    "at": [c.path.stem, s if isinstance(s, int) and s in ids else _first(name, body)]})
    return out


def _first(name: str, body: list[Sent]) -> int | None:
    words = re.findall(r"\w+", re.sub(r"\s*\([^)]*\)", "", name))
    if not words:
        return None
    use = re.compile(r"(?<!\w)" + r"[\s-]+".join(map(re.escape, words)), re.I)
    return next((s.id for s in body if use.search(plain(s.text))), None)


def merge(found: list[dict]) -> list[dict]:
    """Entries from all the chapters (in the book's order), one per thing: [{name, kind, whats, outside, at}]."""
    groups: dict[str, dict] = {}
    for order, e in enumerate(found):
        k = _norm(e["name"])
        k = k if k in groups else next((x for x in groups if _plural(x) == _plural(k)), k)
        g = groups.setdefault(k, {"name": e["name"], "kind": e["kind"], "whats": [], "outside": True, "at": e["at"],
                                  "order": order})
        if len(e["name"]) > len(g["name"]) and _norm(e["name"]) == k:
            g["name"] = e["name"]                     # the fullest form ("Mount Meru" over "Meru" is a merge below)
        if e["what"] not in g["whats"]:
            g["whats"].append(e["what"])
        g["outside"] = g["outside"] and e["outside"]
    # a person named in full once and by surname elsewhere ("Suleyman" for "Mustafa Suleyman"); a place given its
    # full name once ("Meru" for "Mount Meru"): joined when only one full name ends that way
    for k in [k for k in groups if " " not in k]:
        fuller = [x for x in groups if x != k and x.endswith(" " + k) and groups[x]["kind"] == groups[k]["kind"]]
        if len(fuller) == 1:
            g, short = groups[fuller[0]], groups.pop(k)
            first, then = (short, g) if short["order"] < g["order"] else (g, short)    # in the book's order
            g["whats"] = first["whats"] + [w for w in then["whats"] if w not in first["whats"]]
            g.setdefault("aliases", []).append(short["name"])
            g["outside"] = g["outside"] and short["outside"]
            if short["order"] < g["order"]:           # the surname came first: that's where it's first met
                g["at"], g["order"] = short["at"], short["order"]
    return list(groups.values())


def build(book: Book, opt, chapters: list[Chapter], sents: dict[str, list[Sent]], extra: str,
          progress: Callable[[str, float], None], stop: Callable[[], None], log, at: tuple[float, float]) -> list[dict]:
    """The glossary of these chapters, saved in terms.json (sorted by name), and returned."""
    from . import summary as sm
    found = []
    for i, c in enumerate(chapters):
        stop()
        body = sents.get(c.path.stem)
        if body is None:
            continue
        if sm._saved(sm.folder(book) / "glossary" / f"{c.path.stem}.json",
                     sm._key("glossary", [s.text for s in body], extra, opt.model)) is None:
            progress(f"Listing the people, places and terms in chapter {i + 1} of {len(chapters)}: {c.title}…",
                     at[0] + (at[1] - at[0]) * 0.8 * i / len(chapters))
        found += chapter(book, opt, c, body, extra, log)
    entries = merge(found)
    several = [e for e in entries if len(e["whats"]) > 1]
    joined = _join(book, opt, several, extra, progress, stop, log, at)
    out = []
    for e in entries:
        what = joined.get(id(e)) or e["whats"][0]
        out.append({"name": e["name"], "aliases": e.get("aliases", []), "kind": e["kind"], "def": what,
                    "outside": e["outside"],
                    "at": e["at"] if e["at"][1] is not None else None, "concept": None, "core": False})
    out.sort(key=lambda t: _norm(t["name"]))
    path = sm.folder(book) / "terms.json"
    _write(path, {"key": "glossary", "created": time.time(), "glossary": 1, "terms": out})
    return out


def _join(book: Book, opt, several: list[dict], extra: str, progress, stop, log, at) -> dict[int, str]:
    """One description for each entry that several chapters described, a batch at a time (kept per batch)."""
    from . import summary as sm
    out: dict[int, str] = {}
    name = dict(book=book.title or book.folder.name, author=sm.author(book) or "unknown author")
    for b in range(0, len(several), BATCH):
        stop()
        batch = several[b:b + BATCH]
        listing = "\n\n".join(f"{i}. {e['name']} ({e['kind']})\n" + "\n".join(f"  - {w}" for w in e["whats"])
                              for i, e in enumerate(batch, 1))
        prompt = MERGE_PROMPT.format(entries=listing, **name)
        key = sm._key("glossary merge", prompt, opt.model)
        path = sm.folder(book) / "glossary" / f"_joined{b // BATCH + 1:02d}.json"
        data = sm._saved(path, key)
        if data is None:
            progress("Bringing together what the chapters say about each…",
                     at[0] + (at[1] - at[0]) * (0.8 + 0.2 * b / max(1, len(several))))

            def usable(d):
                {int(x["id"]): str(x["what"]) for x in d["entries"]}

            try:
                data = sm._ask(prompt, opt, "summary glossary merge", "", log, usable)
            except RuntimeError:
                continue                            # the chapters' own first description will do
            _write(path, {"key": key, "data": data})
        for x in data.get("entries", []):
            try:
                i = int(x["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if 1 <= i <= len(batch) and str(x.get("what") or "").strip():
                out[id(batch[i - 1])] = str(x["what"]).strip()
    return out


# ------------------------------------------------------------------ using it

def pattern(entry: dict) -> re.Pattern | None:
    """Where an entry is written in a text: its name (or an alias), case aside, a plural or possessive allowed."""
    names = [entry.get("name", ""), *entry.get("aliases", [])]
    alts = []
    for n in names:
        words = re.findall(r"[^\W_]+(?:[-'’][^\W_]+)*", re.sub(r"\s*\(.*?\)", "", n or ""))
        if words:
            alts.append(r"[\s-]+".join(map(re.escape, words)))
    if not alts:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(alts) + r")(?:e?s)?(?:['’]s?)?(?![\w-])", re.I)


# ------------------------------------------------------------ a double-clicked word's entry
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*['’]?")
_DERIVED = ("ists", "ism", "ist", "ians", "ian", "eans", "ean", "ical", "ic", "ese", "ites", "ite", "ans", "an")


def fold(word: str) -> str:
    """The form a word is matched by: case, accents ("Xuánzàng"), a possessive ("Ashoka's", "Kushans’") and a
    plural ("stupas", "dynasties", "churches") aside."""
    w = "".join(ch for ch in unicodedata.normalize("NFKD", word) if not unicodedata.combining(ch))
    w = re.sub(r"['’](s)?$", "", w.lower().replace("’", "'"))
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if re.search(r"(ch|sh|ss|x|z)es$", w):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _root(w: str) -> set[str]:
    """A folded word made from a name or term ("Buddhist", "Tantric", "Chinese", "Roman"), as the roots it may
    have ("Indian": "Ind" or "Indi"); none if it has no such ending."""
    return {w[: -len(suf)] for suf in _DERIVED
            if w.endswith(suf) and len(w) - len(suf) >= (3 if suf.startswith("an") else 4)}


def _roots(w: str) -> set[str]:
    """The roots a name's own word may be the root of: itself, less a final vowel ("India" for "Indian"), or less
    its own ending ("Buddhism" for "Buddhist")."""
    out = {w}
    if len(w) > 3 and w[-1] in "aeiouy":
        out.add(w[:-1])
    return out | _root(w)


def _names(entries: list[dict]) -> list[tuple[list[str], dict]]:
    """Each entry's name and aliases as folded words, less anything in brackets and a leading "the"."""
    out = []
    for e in entries:
        for n in (e.get("name", ""), *e.get("aliases", [])):
            seq = [fold(w) for w in _WORD.findall(re.sub(r"\s*\(.*?\)", "", n or ""))]
            if len(seq) > 1 and seq[0] in ("the", "a", "an"):
                seq = seq[1:]
            if seq:
                out.append((seq, e))
    return out


def _joined(text: str, words: list, i: int) -> bool:
    """words[i] follows words[i - 1] with only a space or hyphen between."""
    return i > 0 and re.fullmatch(r"[\s-]+", text[words[i - 1][2]:words[i][1]]) is not None


def find(entries: list[dict] | None, text: str, a: int, b: int) -> dict | None:
    """The entry written at text[a:b] (a double-clicked word), or round it: "Mandate" in "the Mandate of Heaven" is
    that entry. Case, accents, a possessive or plural ending, and a space or hyphen between words aside; the longest
    such entry wins. Failing that:
    - part of a longer name, two words or more of it ("Empress Wu" for Empress Wu Zetian);
    - a person's first or last name, if only one person has it;
    - a word made from a one-word entry ("Buddhist" for Buddhism, "Indian" for India, "Tantric" for Tantra)."""
    if not entries:
        return None
    words = [(fold(m.group()), m.start(), m.end(), m.group()[:1].isupper()) for m in _WORD.finditer(text)]
    names = _names(entries)
    best = None
    for i, (_w, s0, _e0, _c) in enumerate(words):
        if s0 > a:
            break
        for seq, e in names:
            j = i + len(seq)
            if j <= len(words) and words[j - 1][2] >= b and all(
                    words[i + k][0] == seq[k] and (k == 0 or _joined(text, words, i + k)) for k in range(len(seq))):
                size = words[j - 1][2] - s0
                if best is None or size > best[0]:
                    best = (size, e)
    if best:
        return best[1]
    inside = [k for k, (_w, s0, e0, _c) in enumerate(words) if s0 < b and e0 > a]
    if len(inside) != 1:
        return None
    c = inside[0]
    if words[c][3]:                                  # a capitalised word: part of a name
        lo = hi = c
        while lo > 0 and words[lo - 1][3] and _joined(text, words, lo):
            lo -= 1
        while hi + 1 < len(words) and words[hi + 1][3] and _joined(text, words, hi + 1):
            hi += 1
        run = [w[0] for w in words[lo:hi + 1]]
        best = None
        for seq, e in names:
            for x in range(lo, c + 1):              # the longest stretch round the word that the name holds
                for y in range(hi, c - 1, -1):
                    part = run[x - lo:y - lo + 1]
                    if len(part) >= 2 and any(seq[k:k + len(part)] == part for k in range(len(seq))):
                        score = (len(part), -len(seq))
                        if best is None or score > best[0]:
                            best = (score, e)
                        break
        if best:
            return best[1]
        people = [(set(seq), e) for seq, e in names if e.get("kind") in ("person", "character") and len(seq) > 1
                  and words[c][0] in (seq[0], seq[-1])]
        kept = [(ws, e) for ws, e in people if not any(ws < other for other, _ in people)]
        if len({id(e) for _ws, e in kept}) == 1:
            return kept[0][1]
    root = _root(words[c][0])
    if root:
        for seq, e in names:
            if len(seq) == 1 and root & _roots(seq[0]):
                return e
    return None


def for_text(entries: list[dict], text: str) -> list[dict]:
    """The entries a text mentions."""
    out = []
    for e in entries:
        p = pattern(e)
        if p and p.search(text):
            out.append(e)
    return out


def link_concepts(book: Book, concepts: list[str]) -> None:
    """Note in terms.json the first concept of the summary that mentions each entry (concepts: their text)."""
    from . import summary as sm
    path = sm.folder(book) / "terms.json"
    d = _read(path)
    if not d or not d.get("glossary"):
        return
    for t in d["terms"]:
        p = pattern(t)
        t["concept"] = next((n for n, text in enumerate(concepts, 1) if p and p.search(text)), None)
    _write(path, d)


def for_chapter(book: Book, chapter: Chapter, most: int = 300) -> str:
    """For abridging a chapter of a nonfiction book: the glossary's names that this chapter is the first to
    mention, in the order it names them, as a prompt section ("" if there are none): which of its names a
    reader would need explained. Just the names: what each is, the chapter itself says. Never for a novel,
    whose glossary (if any) knows the whole story."""
    from . import summary as sm
    if book.genre == "fiction":
        return ""
    s = sm.load(book)
    if s and s.get("parts"):
        return ""
    terms = sm.load_terms(book)
    if not is_glossary(terms):
        return ""
    mine = [e for e in terms if (e.get("at") or [None])[0] == chapter.path.stem]
    mine.sort(key=lambda e: e["at"][1] if isinstance(e["at"][1], int) else 10 ** 6)     # the chapter's order
    if not mine:
        return ""
    names = "; ".join(f"{e['name']} ({e.get('kind', 'term')})" for e in mine[:most])
    return ("\nNAMES TO INTRODUCE\nFrom this book's glossary, the names this chapter is the first to mention, in its "
            "order: the people, places, groups, works, events and terms a reader would need explained. If a cut "
            "removes where the chapter explains one that the kept text or a bridge still uses, the bridge "
            "introduces it, as this chapter describes it:\n" + names + "\n")


def is_glossary(terms: list[dict] | None) -> bool:
    return bool(terms) and "kind" in terms[0]


def split(terms: list[dict] | None) -> tuple[list[tuple[int, dict]], list[tuple[int, dict]]]:
    """(terms, people and places), each with its index in the list."""
    rows = list(enumerate(terms or []))
    return ([(i, t) for i, t in rows if t.get("kind", "term") == "term"],
            [(i, t) for i, t in rows if t.get("kind", "term") != "term"])


LABEL = {"person": "PERSON", "place": "PLACE", "group": "GROUP", "work": "WORK", "event": "EVENT", "term": "KEY TERM",
         "character": "CHARACTER"}
