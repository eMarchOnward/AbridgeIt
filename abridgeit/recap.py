"""Story recap: a guide to a novel that gives nothing away beyond the place you've read to.

    1. parts     the book is read in order, a chapter (or a part of a long one) at a time. Claude sees only that
                 part and the record of the parts before it, so what it writes can't come from later on
                                                                  -> summary/parts/NNN.json
    2. recap     the whole book, with hindsight, from all the parts' notes: for when you've finished
                                                                  -> summary/recap.json
    3. excerpts  precise audio where the chapter is matched       -> summary/summary.json

Each part stores only what it changed (people, terms, threads); state() replays them up to any part. The
book's title and author are never given to Claude, which may know a published novel, and every name in
what it writes must already have occurred in the text (check_names).
"""
from __future__ import annotations

import re
import time
import zipfile
from dataclasses import asdict, dataclass, field, replace
from typing import Callable

from . import summary as sm
from .audiotools import Stopped
from .divide import even_cuts
from .library import Book
from .planner import _listing
from .store import _read, _write
from .textprep import Sent, chapter_sentences, plain, word_count

VERSION = 1
PART_WORDS = 5000                    # a chapter longer than LONG is read in parts of about this
LONG = 7500
TOGETHER = 3000                      # neighbouring chapters that come to no more than this are read together
MIN_WORDS = 60                       # shorter chapters (part titles) aren't read
LENGTHS = {"short": ("Short", 0.025), "standard": ("Standard", 0.05), "long": ("Long", 0.10)}
SCENE_WORDS = 140
FULL_CARDS = 3                       # people touched in this many last parts are given to Claude in full
NOT_STORY = re.compile(r"(excerpts?|extract|preview|sneak peek|teaser|bonus|meet the author|reading group|"
                       r"discussion questions|also by|books by|about the (author|publisher|type)|praise for|"
                       r"newsletter|coming soon|an interview with)\b|(extras|interview|discussion|q ?& ?a|epigraph|"
                       r"dedication|acknowledge?ments?|maps?)$", re.I)

PART_PROMPT = """A reader is part-way through a novel and needs a recap that gives nothing away. You are reading the
novel in order, one part at a time. Below are the RECORD of everything before this part, and the text of THIS PART.

Rules, which matter more than anything else:
- Use only the record and this part's text. If you recognise the novel, ignore everything you know about it from
  elsewhere: the reader must learn nothing that isn't on the pages so far.
- Never look ahead: no hints that something will matter, no "for now", "at this point he doesn't yet know",
  "ominously", and no judging which details are clues.
- Keep apart what is shown, what a character claims, and what is only suspected ("X says…", "X believes…").
- People are the same only once the text says so. Keep someone who is unnamed, disguised or called two things as
  separate people until then, even if you guess. When the text reveals it, report it under "same".
- Don't say whether anyone will live, die, succeed or turn out to be something.

Reply with JSON only:
{{
"story": true,      // false if this isn't part of the novel (front or back matter, a preview of another book); then nothing else
"line": "this part in one sentence",
"recap": ["..."],   // what happens, in order, as paragraphs of plain past-tense prose, about {words} words in all:
                    // events, causes and motives, what people learn, where it leaves off. No quotations.
"so_far": ["..."],  // where things stand at the end of this part, for someone who read the book so far months ago:
                    // 150 to 250 words in 1-3 paragraphs, covering the whole story up to here, most on what's live now
"characters": [     // people (or animals, machines…) new in this part, or about whom something was learned or changed
  {{"id": "C4",        // the record's id; leave out for someone new
    "name": "the name they're best known by so far",
    "aliases": ["other names used for them"],
    "who": "who they are, as known by the end of this part: role, relationships, what they want. Whole, 15-60 words:
            it replaces the record's entry, so keep what still matters",
    "knows": "what they know, hide or plan that others don't (empty if nothing)",
    "last": "where they are and what they're doing when last seen, under 15 words"}}],
"same": [{{"a": "C2", "b": "C9", "how": "how it's revealed"}}],      // two entries revealed to be one person
"terms": [{{"id": "T3", "name": "...", "what": "what it is, as known so far, 8-35 words"}}],
                    // places, groups, objects, invented words worth remembering, new or changed
"threads": [{{"id": "Q2", "text": "an open question, secret, promise, plan or danger the story has raised, 8-30 words",
             "status": "open", "note": ""}}],
                    // new or changed; when the text settles one: "settled", with how in "note"
"scene": [12, 18]   // one passage of this part worth rereading, as [first, last] sentence numbers: 40-{scene} words,
                    // making sense on its own; null if none stands out
}}
Include minor people if they're named and act: the reader may meet them again. Leave out the unchanged.
{instructions}
=== RECORD ===
{record}

=== THIS PART ({place}) ===
{text}
"""

RECAP_PROMPT = """Below are notes on a whole novel, made while reading it in order. Write a recap for someone who read
it long ago and is about to start its sequel. Use only these notes, nothing you may know from elsewhere, and
nothing about any sequel. Plain past-tense prose, no quotations, and keep what's shown apart from what's only
claimed or suspected.

Reply with JSON only:
{{
"stands": ["..."],      // how things stand as the book ends, 200-300 words in 2-4 paragraphs: enough on its own
"arcs": [{{"title": "...", "body": [{{"p": "a paragraph"}}, {{"x": "P3"}}]}}],
                        // the story by its main movements, 3 to 7 of them, about {words} words in all, with causes
                        // and motives, and with hindsight: what turned out to matter. Insert 5 to 12 scenes from
                        // SCENES by id, each once, where it belongs
"characters": [{{"name": "...", "who": "who they are and what they did, 20-70 words", "end": "where they end up"}}],
                        // everyone who matters, most important first; under their real names, with other names given
"world": [{{"name": "...", "what": "..."}}],        // what to remember about places, groups, objects, rules
"open": ["..."],        // what the book leaves open: unanswered questions, promises, dangers, debts
"settled": ["..."]      // the main questions it answered, and how
}}
{instructions}
{notes}
"""


@dataclass
class Part:
    n: int                          # 1, 2, 3…
    stem: str                       # the chapter
    chapter: int                    # 1, 2, 3… among the chapters read
    k: int                          # which part of it
    of: int
    first: int                      # sentence ids
    last: int
    words: int
    start: float                    # share of the book before and at its end
    end: float
    pieces: list = field(default_factory=list)      # [stem, first, last] of each chapter, if it's several


# ------------------------------------------------------------------ dividing the book

def reads(book: Book) -> list:
    out = []
    for c in book.chapters():
        t = re.sub(r"^\d+\W+", "", c.title.strip())
        w = c.words()
        if w < MIN_WORDS or sm.NOT_READ.match(c.title.strip()) or (NOT_STORY.match(t) and w < 12000):
            continue
        if w < 500 and t.lower() == (book.title or "").strip().lower():
            continue                                        # the title page
        out.append(c)
    return out


def _norm(text: str) -> str:
    return re.sub(r"\W+", "", plain(text)).lower()


def scene_starts(book: Book) -> set[str]:
    """The first letters of each paragraph that follows a scene break (an empty paragraph, a rule or a line
    of symbols) in the EPUB. Chapter files don't keep these. Empty if the book spaces every paragraph."""
    out, total = set(), 0
    if not book.epub:
        return out
    try:
        from lxml import html
        with zipfile.ZipFile(book.epub) as z:
            for name in z.namelist():
                if not name.lower().endswith(("html", "htm")):
                    continue
                broken = False
                tree = html.fromstring(z.read(name))
                for el in tree.iter("p", "hr", "div"):
                    if el.tag == "div" and el.find(".//p") is not None:
                        continue
                    key = _norm(el.text_content() or "") if el.tag != "hr" else ""
                    if not key:
                        broken = True
                        continue
                    total += 1
                    if broken:
                        out.add(key[:40])
                    broken = False
    except Exception:                                       # an odd EPUB: parts end between paragraphs instead
        return set()
    return out if len(out) < total / 4 else set()


def _divide(body: list[Sent], starts: set[str]) -> list[tuple[int, int]]:
    """Index ranges of a chapter's parts."""
    words = [word_count(plain(s.text)) for s in body]
    total = sum(words)
    if total <= LONG:
        return [(0, len(body) - 1)]
    paras: dict[int, str] = {}
    for s in body:
        paras[s.para] = paras.get(s.para, "") + s.text
    allowed = [i for i, s in enumerate(body) if i and s.para != body[i - 1].para]
    liked = {i for i in allowed if _norm(paras[body[i].para])[:40] in starts}
    edges = [0, *even_cuts(words, allowed, liked, PART_WORDS, LONG), len(body)]
    return [(a, b - 1) for a, b in zip(edges, edges[1:])]


def _sents(chapter) -> list[Sent]:
    return [s for s in chapter_sentences(chapter.path.read_text(encoding="utf-8")) if s.kind != "note"]


def divide(book: Book) -> tuple[list[Part], dict[str, list[Sent]]]:
    starts = scene_starts(book)
    sents = {c.path.stem: _sents(c) for c in reads(book)}
    total = sum(word_count(plain(s.text)) for b in sents.values() for s in b) or 1
    size = lambda body: sum(word_count(plain(x.text)) for x in body)
    # chapters, with neighbouring short ones read together
    groups: list[list] = []                                 # [[(chapter number, stem)…], words]
    for ch, (stem, body) in enumerate(sents.items(), 1):
        w = size(body)
        if groups and groups[-1][1] + w <= TOGETHER:
            groups[-1][0].append((ch, stem))
            groups[-1][1] += w
        else:
            groups.append([[(ch, stem)], w])
    parts, done = [], 0
    for members, w in groups:
        ch, stem = members[0]
        body = sents[stem]
        if len(members) > 1:
            parts.append(Part(len(parts) + 1, stem, ch, 1, 1, 0, len(body) - 1, w, done / total, (done + w) / total,
                              [[s, 0, len(sents[s]) - 1] for _, s in members]))
            done += w
            continue
        cuts = _divide(body, starts)
        for k, (a, b) in enumerate(cuts, 1):
            w = size(body[a:b + 1])
            parts.append(Part(len(parts) + 1, stem, ch, k, len(cuts), a, b, w, done / total, (done + w) / total))
            done += w
    return parts, sents


def _pieces(at: dict) -> list[list]:
    """A part's chapters, as [stem, first, last]."""
    return at.get("pieces") or [[at["stem"], at["first"], at["last"]]]


def _renumbered(p: Part, sents: dict) -> tuple[list[Sent], list[tuple[str, int]]]:
    """The part's sentences, and where each comes from. Several chapters are numbered straight through."""
    if not p.pieces:
        body = sents[p.stem][p.first:p.last + 1]
        return body, []
    out, origin, paras = [], [], 0
    for stem, a, b in p.pieces:
        body = sents[stem][a:b + 1]
        for x in body:
            out.append(replace(x, id=len(out), para=paras + x.para))
            origin.append((stem, x.id))
        paras += max((x.para for x in body), default=0) + 1
    return out, origin


def estimate(book: Book, length: str) -> dict:
    words = sum(c.words() for c in reads(book))
    n, run = 0, TOGETHER
    for w in (c.words() for c in reads(book)):
        if run + w <= TOGETHER:
            run += w
        else:
            n, run = n + (max(1, round(w / PART_WORDS)) if w > LONG else 1), w
    out = int(words * LENGTHS[length][1])
    read = words + n * 4500 + out * 1.5 + n * 400
    written = out * 1.6 + n * 900 + 3500
    return {"parts": n, "words": words, "summary": out, "minutes": max(3, round(n * 0.9 + 4)),
            "dollars": sm.MEASURED * (read * sm.IN_WORD + written * sm.OUT_WORD)}


# ------------------------------------------------------------------ the record

def state(parts: list[dict], through: int) -> dict:
    """What's known at the end of part `through`: the parts' changes replayed. Entries carry their ids, the
    part they first appeared in (since) and were last changed in (at), and how often they changed (times)."""
    out = {"characters": {}, "terms": {}, "threads": {}, "same": []}
    for p in parts[:through]:
        for kind in ("characters", "terms", "threads"):
            for e in p.get(kind, []):
                old = out[kind].get(e["id"])
                new = {**(old or {}), **{k: v for k, v in e.items() if v or k in ("knows", "note")}}
                if old and kind == "characters":
                    new["aliases"] = list(dict.fromkeys(old.get("aliases", []) + e.get("aliases", [])))
                    if old["name"] != new["name"] and old["name"] not in new["aliases"]:
                        new["aliases"].append(old["name"])
                    new["aliases"] = [a for a in new["aliases"] if a != new["name"]]
                new.update(since=(old or {}).get("since", p["n"]), at=p["n"], times=(old or {}).get("times", 0) + 1)
                out[kind][e["id"]] = new
        out["same"] += [{**s, "at": p["n"]} for s in p.get("same", [])]
    return out


def _words_of(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", plain(text).lower()))


def _record(parts: list[dict], text: str) -> str:
    """The record as Claude reads it: whoever is named in the text or was seen lately in full, others in brief."""
    if not parts:
        return "(nothing: this is the beginning)"
    n = len(parts)
    st, here = state(parts, n), _words_of(text)

    def live(e, *names):
        return e["at"] > n - FULL_CARDS or any(w in here for x in names for w in _words_of(x) if len(w) > 2)

    brief = lambda t: " ".join(t.split()[:12]) + ("…" if len(t.split()) > 12 else "")
    out = ["The story, part by part:"] + [f"{p['n']}. {p['line']}" for p in parts]
    out += ["\nThe last part in full:", *parts[-1]["recap"], "\nPeople:"]
    for i, e in st["characters"].items():
        also = f" (also: {', '.join(e['aliases'])})" if e.get("aliases") else ""
        if live(e, e["name"], *e.get("aliases", [])):
            out.append(f"{i} {e['name']}{also}: {e['who']}" + (f" Knows/plans: {e['knows']}" if e.get("knows") else "")
                       + f" Last seen: {e.get('last', '')}")
        else:
            out.append(f"{i} {e['name']}{also}: {brief(e['who'])}")
    out += [f"{s['a']} and {s['b']} are the same: {s['how']}" for s in st["same"]]
    out.append("\nTerms:")
    out += [f"{i} {e['name']}: {e['what'] if live(e, e['name']) else brief(e['what'])}" for i, e in st["terms"].items()]
    out.append("\nThreads:")
    out += [f"{i} [{e['status']}] {e['text']}" for i, e in st["threads"].items()
            if e["status"] != "settled" or e["at"] > n - FULL_CARDS]
    return "\n".join(out)


def _tidy(d: dict, before: list[dict], prefixes={"characters": "C", "terms": "T", "threads": "Q"}) -> dict:
    """Claude's entries with their ids settled: an unknown id, or none, is a new entry unless its name is known."""
    st = state(before, len(before))
    out = {"line": str(d["line"]).strip(), "recap": _paras(d["recap"]), "so_far": _paras(d["so_far"])}
    for kind, pre in prefixes.items():
        known = st[kind]
        names = {e["name"].lower(): i for i, e in known.items()} if kind != "threads" else {}
        new, rows = max([int(i[1:]) for i in known] or [0]), []
        for e in d.get(kind) or []:
            e = {k: ([str(x).strip() for x in v] if isinstance(v, list) else str(v or "").strip()) for k, v in e.items()}
            main = e.get("text") if kind == "threads" else e.get("name")
            i = e.get("id") if e.get("id") in known else names.get((main or "").lower())
            if i is None:
                if not main or (kind == "characters" and not e.get("who")) or (kind == "terms" and not e.get("what")):
                    continue
                new += 1
                i = f"{pre}{new}"
            e["id"] = i
            if kind == "threads":
                e["status"] = "settled" if e.get("status", "").lower().startswith(("settl", "resol", "clos")) else "open"
            if kind == "characters":
                e["aliases"] = [a for a in (e.get("aliases") or []) if a] if isinstance(e.get("aliases"), list) else []
            rows.append(e)
        out[kind] = rows
    ids = set(st["characters"]) | {e["id"] for e in out["characters"]}
    out["same"] = [{"a": s["a"], "b": s["b"], "how": str(s.get("how", "")).strip()} for s in d.get("same") or []
                   if s.get("a") in ids and s.get("b") in ids and s["a"] != s["b"]]
    return out


def _paras(v) -> list[str]:
    v = v if isinstance(v, list) else re.split(r"\n\s*\n", str(v))
    return [str(x).strip() for x in v if str(x).strip()]


# ------------------------------------------------------------------ nothing from outside the pages

NAME = re.compile(r"(?<![.!?:;“”\"‘(\[—–\-] )(?<![.!?:;“”\"‘(\[—–\-])(?<=\s)[A-Z][^\W\d_]+(?:['’][A-Z]?[^\W\d_]+)?")
COMMON = {"i", "english", "god", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}


def _seen(word: str, seen: set[str]) -> bool:
    w = re.sub(r"['’]s?$", "", word.lower())
    bits = [b for b in re.split(r"['’\-]", w) if b]
    ok = lambda x: x in seen or x in COMMON or x.rstrip("s") in seen or x + "s" in seen \
        or (len(x) > 5 and any(y.startswith(x[:max(4, len(x) - 3)]) for y in seen if len(y) > 3))
    return all(ok(b) for b in bits if len(b) > 1)


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            if k != "id":
                yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def check_names(data: dict, seen: set[str]) -> list[str]:
    """Names in what Claude wrote that haven't occurred in the text so far."""
    out = []
    for t in _strings({k: v for k, v in data.items() if k != "scene"}):
        out += [m.group() for m in NAME.finditer(t) if not _seen(m.group(), seen)]
    for e in data.get("characters") or []:
        for t in [e.get("name") or "", *(e.get("aliases") or [])]:
            out += [w for w in re.findall(r"[A-Z][^\W\d_]+", t) if not _seen(w, seen)]
    return list(dict.fromkeys(out))


def _without(data: dict, bad: list[str]) -> dict:
    """The data less every sentence with one of these words (a whole entry, when it's in its name)."""
    pat = re.compile(r"\b(" + "|".join(map(re.escape, bad)) + r")\b")

    def clean(v):
        if isinstance(v, str):
            return " ".join(s for s in re.split(r"(?<=[.!?])\s+", v) if not pat.search(s))
        if isinstance(v, list):
            return [x for x in map(clean, v) if x]
        if isinstance(v, dict):
            if any(pat.search(str(v.get(k) or "")) for k in ("name", "text")):
                return None
            return {k: clean(x) for k, x in v.items()}
        return v
    out = {k: clean(v) for k, v in data.items()}
    out["line"] = out["line"] or "(This part's line was left out.)"
    return out


# ------------------------------------------------------------------ making it

def make(book: Book, opt: sm.Options, progress: sm.Progress = lambda *_: None,
         should_stop: Callable[[], bool] = lambda: False, fresh: str = "") -> dict:
    """fresh: "writing" writes the whole-book recap anew, "all" reads everything again. The prompts it asks
    are kept in summary/prompts.json (prompt_record)."""
    from .prompt_record import recording
    with recording(sm.folder(book) / "prompts.json"):
        return _make(book, opt, progress, should_stop, fresh)


def _make(book: Book, opt: sm.Options, progress: sm.Progress = lambda *_: None,
          should_stop: Callable[[], bool] = lambda: False, fresh: str = "") -> dict:
    """fresh: "writing" writes the whole-book recap anew, "all" reads everything again."""
    store, root = book.store, sm.folder(book)
    if fresh == "all":
        for f in (root / "parts").glob("*.json"):
            f.unlink()
    if fresh:
        (root / "recap.json").unlink(missing_ok=True)
    parts, sents = divide(book)
    if not parts:
        raise ValueError("This book has no chapters to recap.")
    extra = f"\nTHE READER'S OWN INSTRUCTIONS (follow them where the rules above allow):\n{opt.instructions}\n" \
        if opt.instructions else ""
    if opt.listening:
        from .planner import listening_rule
        extra += "\n" + listening_rule("The recap and its notes (not the quoted excerpts)")
    share = LENGTHS.get(opt.length, LENGTHS["standard"])[1]
    title = {c.path.stem: c.title for c in reads(book)}
    done: list[dict] = []                                   # each part's notes, in order
    seen: set[str] = set()
    removed = 0
    n = 0
    for p in parts:
        if should_stop():
            raise Stopped()
        body, origin = _renumbered(p, sents)
        listing = _listing(body)
        names = [title[s] for s, _, _ in p.pieces] or [title[p.stem]]
        seen |= _words_of(" ".join(s.text for s in body)) | _words_of(" ".join(names))
        where = ", ".join(f"“{t}”" for t in names) + (f", part {p.k} of {p.of}" if p.of > 1 else "")
        prompt = PART_PROMPT.format(words=max(120, round(p.words * share)), scene=SCENE_WORDS, instructions=extra,
                                    record=_record(done, listing), place=where, text=listing)
        key = sm._key("part", VERSION, prompt, opt.model)
        path = root / "parts" / f"{p.n:03d}.json"
        raw = sm._saved(path, key)
        if raw is None:
            progress(f"Reading part {p.n} of {len(parts)}…", 0.01 + 0.89 * p.start)

            def usable(d):
                if d.get("story") is False:
                    return
                if not d["line"] or not _paras(d["recap"]) or not _paras(d["so_far"]):
                    raise ValueError("no recap")

            raw = sm._ask(prompt, opt, "recap part", p.stem, store.log_usage, usable)
            bad = [] if raw.get("story") is False else check_names(raw, seen)
            if bad:
                again = sm._ask(prompt + "\n\nYour previous reply used names that haven't occurred in the record or this "
                                f"part: {', '.join(bad)}. Use only what the text so far says. Reply again in full.",
                                opt, "recap part (names)", p.stem, store.log_usage, usable)
                if again.get("story") is not False and len(check_names(again, seen)) < len(bad):
                    raw = again
            _write(path, {"key": key, "data": raw})
        if raw.get("story") is False:
            continue
        bad = check_names(raw, seen)
        removed += len(bad)
        n += 1
        notes = _tidy(_without(raw, bad) if bad else raw, done)
        notes.update(n=n, place=asdict(p), title=names[0] if len(names) == 1 else f"{names[0]} – {names[-1]}", x=None)
        if raw.get("scene"):
            try:
                a, b = sm._range(raw["scene"])
                stem, lo, hi = p.stem, p.first, p.last
                if origin:                                  # back to the chapter it starts in
                    stem, first = origin[min(max(a, 0), len(origin) - 1)]
                    a, b = first, first + b - a
                    lo, hi = 0, len(sents[stem]) - 1
                cut = sm._clip(sents[stem], max(a, lo), min(b, hi))
            except (ValueError, IndexError, TypeError):
                cut = None
            if cut:
                notes["x"] = asdict(sm.Excerpt(stem, title[stem], *cut, sm._text(sents[stem], *cut)))
        done.append(notes)
    if not done:
        raise ValueError("Claude found no story in this book.")
    if should_stop():
        raise Stopped()

    # the whole book, with hindsight
    total = sum(p["place"]["words"] for p in done)
    st = state(done, len(done))
    lines = ["=== THE STORY, PART BY PART ==="]
    for p in done:
        lines += [f"Part {p['n']} ({p['title']})", *p["recap"]]
    lines.append("=== PEOPLE, AS LAST KNOWN ===")
    lines += [f"{e['name']}" + (f" (also {', '.join(e['aliases'])})" if e.get("aliases") else "") + f": {e['who']} "
              f"{e.get('knows', '')} Last seen (part {e['at']}): {e.get('last', '')}" for e in st["characters"].values()]
    lines += [f"{st['characters'][s['a']]['name']} and {st['characters'][s['b']]['name']} are the same: {s['how']}"
              for s in st["same"] if s["a"] in st["characters"] and s["b"] in st["characters"]]
    lines += ["=== TERMS ===", *(f"{e['name']}: {e['what']}" for e in st["terms"].values()), "=== THREADS ==="]
    lines += [f"[{e['status']}] {e['text']} {e.get('note', '')} (raised in part {e['since']}, last in part {e['at']})"
              for e in st["threads"].values()]
    lines.append("=== SCENES ===")
    lines += [f"P{p['n']}: {p['x']['text']}" for p in done if p["x"]]
    prompt = RECAP_PROMPT.format(words=round(min(6000, max(900, total * share * 0.4)), -2), instructions=extra,
                                 notes="\n".join(lines))
    key = sm._key("recap", VERSION, prompt, opt.model)
    recap = sm._saved(root / "recap.json", key)
    if recap is None:
        progress("Writing the whole-book recap…", 0.91)

        def usable(d):
            if not _paras(d["stands"]) or not d["arcs"] or not d["characters"]:
                raise ValueError("something's missing")
            [(a["title"], a["body"]) for a in d["arcs"]], [(c["name"], c["who"]) for c in d["characters"]]

        recap = sm._ask(prompt, opt, "recap whole", "", store.log_usage, usable)
        _write(root / "recap.json", {"key": key, "data": recap})
    scenes, arcs = {f"P{p['n']}": p["x"] for p in done if p["x"]}, []
    for a in recap["arcs"]:
        body = []
        for b in a["body"]:
            if str(b.get("p") or "").strip():
                body.append({"p": str(b["p"]).strip()})
            elif str(b.get("x")).strip() in scenes:
                body.append({"x": dict(scenes.pop(str(b["x"]).strip()))})
        arcs.append({"title": str(a["title"]), "body": body})
    whole = {"stands": _paras(recap["stands"]), "arcs": arcs,
             "characters": [{k: str(c.get(k) or "") for k in ("name", "who", "end")} for c in recap["characters"]],
             "world": [{k: str(c.get(k) or "") for k in ("name", "what")} for c in recap.get("world") or []],
             "open": _paras(recap.get("open") or []), "settled": _paras(recap.get("settled") or [])}

    sm._time_excerpts(book, reads(book), [[{"x": p["x"]}] for p in done if p["x"]],
                      lambda m, f: progress(m, 0.95 + 0.04 * f), should_stop)
    timed = {(p["x"]["chapter"], p["x"]["first"]): p["x"] for p in done if p["x"]}
    for a in arcs:
        for b in a["body"]:
            if "x" in b:
                b["x"] = timed[(b["x"]["chapter"], b["x"]["first"])]
    out = {"version": VERSION, "kind": "fiction", "created": time.time(), "model": opt.model or "default",
           "options": asdict(opt), "parts": done, "whole": whole, "removed": removed, "book_words": total}
    out["words"] = sum(word_count(" ".join(p["recap"])) for p in done)
    _write(root / "summary.json", out)
    progress("Done.", 1.0)
    return out


# ------------------------------------------------------------------ where the reader is

def through(book: Book, s: dict) -> int | None:
    """How many parts the reader says they've read: 0 to all of them; None if they haven't said."""
    v = book.store._state().get("recap_through")
    return None if v is None else max(0, min(int(v), len(s["parts"])))


def set_through(book: Book, n: int, finished: bool) -> None:
    st = book.store._state()
    st["recap_through"], st["recap_finished"] = n, finished
    book.store._save_state(st)


def finished(book: Book, s: dict) -> bool:
    return bool(book.store._state().get("recap_finished")) and through(book, s) == len(s["parts"])


def find_words(book: Book, s: dict, phrase: str) -> int | None:
    """Parts finished by someone reading the page with these words (its first place in the book), or None."""
    want = _norm(phrase)
    if len(want) < 8:
        return None
    sents: dict[str, list[Sent]] = {}
    by_stem = {c.path.stem: c for c in book.chapters()}
    for i, p in enumerate(s["parts"]):
        text = ""
        for stem, a, b in _pieces(p["place"]):
            if stem in by_stem:
                if stem not in sents:
                    sents[stem] = _sents(by_stem[stem])
                text += "".join(_norm(x.text) for x in sents[stem][a:b + 1])
        if want in text:
            return i
    return None


def from_player(book: Book, s: dict) -> int | None:
    """Parts finished by where the book was left in the player."""
    st = book.store._state()
    last = st.get("last_chapter")
    if not last:
        return None
    if st.get("finished"):
        return len(s["parts"])
    stems = [c.path.stem for c in book.chapters()]
    if last not in stems:
        return None
    mine = [p["place"] for p in s["parts"] if [last] == [x[0] for x in _pieces(p["place"])]]
    size, reached, n = sum(p["words"] for p in mine), float(st.get("last_fraction") or 0.0), 0
    done = 0
    for i, p in enumerate(s["parts"]):
        stem = _pieces(p["place"])[-1][0]
        if stem not in stems or stems.index(stem) < stems.index(last):
            n = i + 1
        elif stem == last and p["place"] in mine:
            done += p["place"]["words"]
            if done <= reached * size + 1:
                n = i + 1
    return n


def entries(book: Book, s: dict) -> list[dict]:
    """The people, places and terms as known where the reader has said they've read to (by the player's place if
    they haven't said), for a double-clicked word: nothing from later in the book."""
    n = through(book, s)
    if n is None:
        n = from_player(book, s) or 0
    st = state(s["parts"], n)
    out = [{"name": c["name"], "aliases": [a for a in c.get("aliases", []) if a], "kind": "character",
            "def": c.get("who", "")} for c in st["characters"].values() if c.get("name") and c.get("who")]
    out += [{"name": t["name"], "kind": "term", "def": t.get("what", "")}
            for t in st["terms"].values() if t.get("name") and t.get("what")]
    return out
