"""A book's notes: passages picked out while reading (the book's own text, a bridge, or the summary), each
remembering where it was taken from. (Not the book's footnotes: those are notes.py.)

Each note keeps the words picked out, a little text either side of them, and the paragraph round them, so it can be
found again by its words if what it pointed into is made again (a new abridgement, a new summary), and still makes
sense on its own if it can't be: it's never deleted, just shown as unlinked. Where it was taken:

    {"in": "book",    "chapter": stem, "first": sid, "last": sid}     the book's own words (anchored to its sentences,
                                                                       which no abridgement changes); a quote in the
                                                                       summary is the author's words, so it's here too
                                                                       ("from": "summary")
    {"in": "bridge",  "chapter": stem, "keep": 60, "after": sid}       a bridge of one abridged version
    {"in": "summary", "doc": "Summary" | "Brief" | "Recap" | …}        the summary's own writing

    load(book) / save(book, notes)       notes.json in the book's AbridgeIt folder
    add(book, note) / update(book, id, **changes) / delete(book, id)
    find(text, note)                     (start, end) of the note's words in text, preferring the place whose
                                         surroundings match; None if they aren't there
    resolve(book, notes)                 each note's place now: {"id": (group, order, linked)}, re-anchoring the ones
                                         whose words moved
    markdown(book, notes)                the notes, grouped as in the Notes window
    explain_prompt(book, notes)          what's sent to the AI to explain notes; apply_explanations(...)
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

FILE = "notes.json"
EDGE = 40            # characters kept either side of the words picked out


def _path(book) -> Path:
    return book.store.root / FILE


def load(book) -> list[dict]:
    try:
        d = json.loads(_path(book).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [n for n in d.get("notes", []) if isinstance(n, dict) and n.get("text")]


def save(book, notes: list[dict]) -> None:
    p = _path(book)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"notes": notes}, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def count(book) -> int:
    return len(load(book))


def new(text: str, before: str, after: str, context: str, where: dict) -> dict:
    return {"id": uuid.uuid4().hex[:10], "made": round(time.time()), "text": _clean(text),
            "before": _clean(before)[-EDGE:], "after": _clean(after)[:EDGE], "context": _clean(context),
            "where": where, "comment": "", "ai": ""}


def add(book, note: dict) -> dict:
    notes = load(book)
    notes.append(note)
    save(book, notes)
    return note


def update(book, note_id: str, **changes) -> None:
    notes = load(book)
    for n in notes:
        if n["id"] == note_id:
            n.update(changes)
    save(book, notes)


def delete(book, note_id: str) -> None:
    save(book, [n for n in load(book) if n["id"] != note_id])


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ").replace(" ", " ")).strip()


def on_summary(book, what: str = "both") -> int:
    """How many notes are on the summary's own writing that making it again ("both", "full" or "brief") rewrites."""
    docs = [(n.get("where") or {}).get("doc") for n in load(book) if (n.get("where") or {}).get("in") == "summary"]
    return sum(1 for d in docs if what == "both" or (d == "Brief") == (what == "brief"))


def on_bridges(book, keeps: dict[str, int]) -> int:
    """How many notes are on the bridges of these chapters' versions (chapter stem: keep %) made again."""
    return sum(1 for n in load(book) if (w := n.get("where") or {}).get("in") == "bridge"
               and keeps.get(w.get("chapter")) == w.get("keep"))


# ---------------------------------------------------------------- finding a note's words
_QUOTES = {"'": "['’‘]", "’": "['’‘]", "‘": "['’‘]", '"': "[\"“”]", "“": "[\"“”]", "”": "[\"“”]",
           "-": "[-–—]", "–": "[-–—]", "—": "[-–—]"}


def pattern(words: str) -> str:
    """A regular expression for the words, easy on spaces, quote marks and dashes."""
    out = []
    for ch in _clean(words):
        out.append(r"\s+" if ch == " " else _QUOTES.get(ch) or re.escape(ch))
    return "".join(out)


def plain(text: str) -> str:
    """Text as the reader shows it: no *emphasis* markers."""
    return re.sub(r"(?<!\w)[*_]{1,2}|[*_]{1,2}(?!\w)", "", text)


def find(text: str, note: dict, near: int = 0) -> tuple[int, int] | None:
    """Where the note's words are in text: of several places, the one whose surroundings match best (then the one
    nearest `near`)."""
    best = None
    for m in re.finditer(pattern(note["text"]), text, re.I):
        score = _agree(text[max(0, m.start() - EDGE):m.start()], note.get("before", ""), reverse=True) \
            + _agree(text[m.end():m.end() + EDGE], note.get("after", ""))
        key = (score, -abs(m.start() - near))
        if best is None or key > best[0]:
            best = (key, (m.start(), m.end()))
    return best[1] if best else None


def _agree(a: str, b: str, reverse: bool = False) -> int:
    """How many characters agree, from the words outward."""
    a, b = _clean(a).lower(), _clean(b).lower()
    if reverse:
        a, b = a[::-1], b[::-1]
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


# ---------------------------------------------------------------- where each note is now
def _sentences(book, ch) -> list:
    al = book.store.alignment(ch)
    if al is None:
        from .narration import text_alignment
        al = text_alignment(ch)
    return [s for s in al.sentences]


def _chapter_text(book, ch, cache: dict | None = None) -> tuple[str, list[tuple[int, int]]]:
    """The chapter as the reader shows it, and where each sentence starts in that: (text, [(position, sid)])."""
    key = ch.path.stem
    if cache is not None and key in cache:
        return cache[key]
    text, starts = "", []
    for s in _sentences(book, ch):
        starts.append((len(text), s.id))
        text += plain(s.text) + " "
    if cache is not None:
        cache[key] = (text, starts)
    return text, starts


def _in_chapter(book, ch, note: dict, cache: dict | None = None) -> tuple[int, int] | None:
    """(first, last) sentence ids holding the note's words in a chapter, or None."""
    text, starts = _chapter_text(book, ch, cache)
    near = next((pos for pos, sid in starts if sid == note["where"].get("first")), 0)
    hit = find(text, note, near)
    if hit is None:
        return None
    ids = [sid for pos, sid in starts if pos < hit[1]]
    first = max((sid for pos, sid in starts if pos <= hit[0]), default=ids[0] if ids else 0)
    return first, ids[-1] if ids else first


def _summary_texts(book) -> str:
    """Everything the summary, its brief version and a recap say, to look for a note's words in."""
    from . import summary as sm
    found: list[str] = []

    def walk(x):
        if isinstance(x, str):
            found.append(plain(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for name in ("summary.json", "brief.json", "recap.json"):
        try:
            walk(json.loads((sm.folder(book) / name).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return "\n".join(found)


def in_summary(book, note: dict, texts: str | None = None) -> bool:
    return find(_summary_texts(book) if texts is None else texts, note) is not None


def resolve(book, notes: list[dict]) -> dict[str, dict]:
    """Where each note is now: {id: {"group": chapter title | "From the summary" | "", "order": (…),
    "linked": bool, "summary": bool}}. A note whose words have moved is re-anchored (and saved)."""
    chapters = book.chapters()
    by_stem = {c.path.stem: (i, c) for i, c in enumerate(chapters)}
    summary_text = None
    out, moved, cache = {}, False, {}
    for note in notes:
        w = note.get("where") or {}
        place = {"group": "", "order": (9_999, 0), "linked": False, "summary": False, "chapter": None}
        if w.get("in") in ("book", "bridge") and w.get("chapter") in by_stem:
            i, ch = by_stem[w["chapter"]]
            place.update(group=ch.title, order=(i, w.get("first") if w.get("in") == "book" else w.get("after", 0)),
                         chapter=ch)
        if w.get("in") == "book":
            hit = _in_chapter(book, by_stem[w["chapter"]][1], note, cache) if w.get("chapter") in by_stem else None
            if hit is None:                              # moved to another chapter (one split, the book re-added)?
                for i, ch in enumerate(chapters):
                    if ch.path.stem != w.get("chapter") and (hit := _in_chapter(book, ch, note, cache)):
                        w.update(chapter=ch.path.stem)
                        moved = True
                        place.update(group=ch.title, order=(i, hit[0]), chapter=ch)
                        break
            if hit is not None:
                if (w.get("first"), w.get("last")) != hit:
                    w.update(first=hit[0], last=hit[1])
                    moved = True
                place["linked"] = True
                place["order"] = (place["order"][0], hit[0])
        elif w.get("in") == "bridge" and place["chapter"] is not None:
            store, ch = book.store, place["chapter"]
            keeps = [w.get("keep")] + [k for k in store.versions(ch) if k != w.get("keep")]
            for k in keeps:
                v = store.version(ch, k) if k is not None else None
                b = next((b for b in (v.bridges if v else []) if find(plain(b.text), note)), None)
                if b is not None:
                    if (w.get("keep"), w.get("after")) != (k, b.after):
                        w.update(keep=k, after=b.after)
                        moved = True
                    place["linked"] = True
                    break
        if w.get("in") == "summary" or w.get("from") == "summary":
            summary_text = _summary_texts(book) if summary_text is None else summary_text
            place["summary"] = in_summary(book, note, summary_text)
            if w.get("in") == "summary" or (place["summary"] and not place["linked"]):
                place.update(group="From the summary", order=(10_000, 0), linked=place["summary"])
        if not place["linked"]:
            place.update(group="Unlinked", order=(20_000, note.get("made", 0)))
        out[note["id"]] = place
    if moved:
        save(book, notes)
    return out


def ordered(book, notes: list[dict] | None = None) -> tuple[list[dict], dict[str, dict]]:
    """The notes in reading order (book, then the summary, then unlinked ones), and where each is."""
    notes = load(book) if notes is None else notes
    places = resolve(book, notes)
    return sorted(notes, key=lambda n: (places[n["id"]]["order"], n.get("made", 0))), places


# ---------------------------------------------------------------- Markdown
def _quoted(note: dict) -> str:
    """The note's paragraph with its words in bold (or just its words, if the paragraph lost them)."""
    ctx = note.get("context") or ""
    hit = find(ctx, note) if ctx else None
    if hit is None:
        return f"**{note['text']}**"
    ctx, a, b = around(ctx, *hit)
    return f"{ctx[:a]}**{ctx[a:b]}**{ctx[b:]}"


def around(ctx: str, a: int, b: int, reach: int = 240) -> tuple[str, int, int]:
    """The part of a paragraph round its words (a:b) worth showing: whole sentences within about `reach`
    characters either side, or else whole words with an ellipsis. (text, a, b) with a:b moved to match."""
    lo = max(0, a - reach)
    if lo:
        s = max((m.end() for m in re.finditer(r"[.!?…][”’\"')]?\s+", ctx[lo:a])), default=None)
        if s is not None:
            lo += s
        else:
            lo = ctx.find(" ", lo) + 1 or lo
    hi = min(len(ctx), b + reach)
    if hi < len(ctx):
        m = None
        for m in re.finditer(r"[.!?…][”’\"')]?(?=\s)", ctx[b:hi]):
            pass
        hi = b + m.end() if m else (ctx.rfind(" ", b, hi) if ctx.rfind(" ", b, hi) > b else hi)
    text = ("…" if lo and not re.match(r"[A-Z“\"‘']", ctx[lo:lo + 1]) else "") + ctx[lo:hi].strip()
    if hi < len(ctx) and not re.search(r"[.!?…][”’\"')]?$", text):
        text += "…"
    shift = len(text) - len(text.lstrip("…")) - lo + (len(ctx[lo:hi]) - len(ctx[lo:hi].lstrip()))
    return text, a + shift, b + shift


def markdown(book, notes: list[dict] | None = None) -> str:
    notes, places = ordered(book, notes)
    out = [f"# Notes on {book.display_title}", f"*{book.author}*" if getattr(book, "author", "") else ""]
    group = None
    for n in notes:
        g = places[n["id"]]["group"]
        if g != group:
            out.append(f"## {g}")
            group = g
        out.append("> " + _quoted(n))
        if n.get("comment"):
            out.append(n["comment"])
        if n.get("ai"):
            out.append(f"*Explained:* {n['ai']}")
    return "\n\n".join(x for x in out if x) + "\n"


# ---------------------------------------------------------------- explaining with the AI
AROUND = 3           # sentences either side of a note's words sent with it


def surroundings(book, note: dict, places: dict | None = None) -> str:
    """A few sentences either side of the note's words in the book (or its saved paragraph)."""
    w = note.get("where") or {}
    ch = (places or {}).get(note["id"], {}).get("chapter")
    if w.get("in") == "book" and ch is not None and w.get("first") is not None:
        sents = [s for s in _sentences(book, ch) if s.kind != "note"]
        ids = [s.id for s in sents]
        if w["first"] in ids:
            i = ids.index(w["first"])
            j = ids.index(w["last"]) if w.get("last") in ids else i
            return " ".join(plain(s.text) for s in sents[max(0, i - AROUND):j + AROUND + 1])
    return note.get("context") or note["text"]


EXPLAIN = """You are helping someone reading "{title}" by {author}. They picked out the passages below as they read.
For each, explain it for them in the book's terms: define a key term or name as the book uses it, or elaborate on
an idea or claim, saying what it means and why it matters to the book's argument or story. If they wrote a question
or comment, answer it. Two to five plain sentences each; no headings or lists. Don't reveal anything beyond the
passage's context that could spoil a novel.

Reply with JSON only: {{"notes": [{{"id": "...", "explanation": "..."}}]}}

NOTES
{notes}"""


def explain_prompt(book, notes: list[dict], places: dict | None = None) -> str:
    parts = []
    for n in notes:
        part = f"id: {n['id']}\npicked out: “{n['text']}”\ncontext: {surroundings(book, n, places)}"
        if n.get("comment"):
            part += f"\ntheir comment: {n['comment']}"
        parts.append(part)
    return EXPLAIN.format(title=book.display_title, author=getattr(book, "author", "") or "its author",
                          notes="\n\n".join(parts))


def apply_explanations(book, reply: dict) -> int:
    """Save the AI's explanations; how many."""
    got = {str(x.get("id")): str(x.get("explanation") or "").strip() for x in reply.get("notes") or []
           if isinstance(x, dict)}
    notes = load(book)
    n = 0
    for note in notes:
        if got.get(note["id"]):
            note["ai"] = got[note["id"]]
            n += 1
    save(book, notes)
    return n
