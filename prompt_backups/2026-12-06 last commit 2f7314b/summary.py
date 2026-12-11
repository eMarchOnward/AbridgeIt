"""Deep summary: a guide to a whole book's ideas, with excerpts in the author's own words.

    1. notes     for each chapter, Claude lists its ideas, how they're argued, and the best passages (by
                 sentence number)                                   -> summary/chapters/<chapter>.json
    2. outline   from all the notes: the thesis and the key concepts, each with its sources -> summary/outline.json
    3. concepts  each concept explained, from its chapters' notes and passages   -> summary/concepts/NN.json
    4. excerpts  precise audio for each excerpt, where the chapter is matched    -> summary/summary.json

Claude never types a quotation: it names sentences, and the app puts in the author's exact text. Every
stage is saved under a key made from what went into it, so an interrupted summary carries on where it
stopped, and changing the length or instructions keeps the chapter notes.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .audiotools import Stopped
from .library import Book, Chapter
from .planner import _listing, ask_claude, parse_json
from .store import Segment, _read, _write
from . import summary_style as styles
from .textprep import Sent, chapter_sentences, plain, word_count

Progress = Callable[[str, float], None]
VERSION = 1                          # raise when the prompts change enough to make saved stages stale
LENGTHS = {"short": ("Short", 0.025), "standard": ("Standard", 0.05), "long": ("Long", 0.10)}
MIN_WORDS, MAX_WORDS = 1500, 20_000
MIN_CHAPTER = 250                    # shorter chapters (part titles, epigraphs) aren't read
EXCERPT_WORDS = 220                  # longest excerpt
NOT_READ = re.compile(r"^(\d+\W+)?(cover|contents|table of contents|index|notes|endnotes|footnotes|bibliography|"
                      r"selected bibliography|references|further reading|copyright|title( page)?|dedication|"
                      r"acknowledge?ments?|about the authors?|about the publisher|also by.*|praise.*|"
                      r"by the same author|photos? section|sources of illustrations|illustration credits)$", re.I)
# API prices, dollars a word of input and output (from the app's logged calls), for the estimate
IN_WORD, OUT_WORD = 1.45 * 8e-6, 1.4 * 20e-6
MEASURED = 2.1                       # The Coming Wave (94,000 words) took $5.40 where the count of words said $2.50

NOTES_PROMPT = """You are preparing a summary of the book "{book}" by {author}, organised by its ideas. Below is
one chapter, "{chapter}", as paragraphs [P#] of numbered sentences (S#).

List the ideas this chapter contributes: usually 2 to 6. For each:
- "name": a short name for the idea.
- "explanation": what the author claims and means, in 60–150 words.
- "support": how the author argues for it: the evidence, examples, stories, figures, with the sentence numbers
  they come from, as a list of short items like "S34-S41: the 1918 flu comparison: …". Be specific: keep names,
  numbers and dates.
- "limits": doubts, objections or conditions the author states (empty if none).
- "passages": 1 to 4 passages worth quoting whole, best first: where the author puts the idea best, or a vivid
  example of it. Give each as [first, last] sentence numbers, about 40–{excerpt} words, making sense on its own
  (it must not open with a word pointing back at something left out).

Report only what the chapter says: add nothing from your own knowledge, and don't judge it. If the chapter is
front or back matter without ideas of its own, reply {{"skip": true}}.
{instructions}
Reply with JSON only:
{{"gist": "the chapter in 1-2 sentences", "ideas": [{{"name": "...", "explanation": "...", "support": ["S3-S9: ..."],
"limits": "...", "passages": [[12, 15]]}}]}}

{text}
"""

OUTLINE_PROMPT = """Below are notes on the ideas in each chapter of the book "{book}" by {author}. Plan a summary of
the whole book, organised by its key concepts, not by chapter.

- "thesis": the book's central argument, in 60–120 words of plain, direct prose.
- "takeaways": 4 to 7 main takeaways, one sentence each, most important first.
- "concepts": {low} to {high} key concepts. Merge ideas that belong together across chapters; leave out minor ones.
  Order them so each builds on the ones before. For each: "title" (short), "line" (one sentence saying what
  it claims), "sources" (the ids of the notes it draws on, like "C3.2"; a note may serve two concepts, and
  every important note should be used), and "share" "share" (its share of the length in %, adding up to 100:
  by how much of the book it takes up and how much there is to explain, so practical chapters near the end
  aren't squeezed).
- "connections": how the concepts fit together, in 60–120 words.

Use only what the notes say.
{instructions}
Reply with JSON only:
{{"thesis": "...", "takeaways": ["..."], "concepts": [{{"title": "...", "line": "...", "sources": ["C1.1"],
"share": 12}}], "connections": "..."}}

{notes}
"""

CONCEPT_PROMPT = """Write one section of a summary of the book "{book}" by {author}. The summary's sections are:
{outline}

Write section {n}: "{title}" ({line})

It should explain the concept thoroughly to someone who hasn't read the book: what it means, how the author argues
for it and on what evidence, the examples that make it concrete, and the limits or objections the author raises.

- Your own prose: about {prose} words (not more than {most}). Excerpts come on top of that.
- Paragraphs are your own clear, plain prose. Write about the ideas directly; refer to the author by surname or as
  "the author" when the reader needs to know who claims something. No bullet lists, no headings. Don't open by
  announcing the topic, and don't evaluate or praise. Leave to the other sections what belongs there.
- NEVER quote the book inside a paragraph, not even a phrase in quotation marks (single coined terms are fine).
  To use the author's words, insert an excerpt: choose from the PASSAGES below by id, or a part of one by giving
  its first and last sentence numbers. {excerpts} excerpts, about {quoted} words of them in all, each {excerpt} words at most, each placed where it
  supports what was just said. Lead into each one, and don't repeat in your prose what it already says.
- Use only the notes and passages: no outside facts, and don't strengthen claims the author hedges.
{instructions}
Reply with JSON only: {{"body": [{{"p": "a paragraph"}}, {{"x": "C3:S12-S15"}}, {{"p": "..."}}]}}

NOTES
{notes}

PASSAGES
{passages}
"""

BRIEF_PROMPT = """Write the short version of a summary of the book "{book}" by {author}. Its argument and main takeaways are
already written (below), so don't repeat them: write one paragraph on each key concept, for a reader with four minutes.

- For each concept, 50 to 80 words: what the author claims, the strongest reason or example (keep its name or figure),
  and the main caveat if there is one. Clear, plain prose about the ideas themselves; don't evaluate or announce.
- "do": if the book gives readers practical advice, up to 7 things to do, each one short sentence beginning with a verb;
  otherwise an empty list. Policy proposals for governments or companies aren't advice to the reader.
- "excerpt": the id of the one passage below that best carries the book's message, or null.
- Never quote the book in your own text. Use only the material below: no outside facts, and keep the author's hedges.
{instructions}
Reply with JSON only: {{"concepts": [{{"n": 1, "p": "..."}}], "do": ["..."], "excerpt": "C3:S12-S15"}}

ARGUMENT
{thesis}
TAKEAWAYS
{takeaways}

CONCEPTS
{concepts}

PASSAGES
{passages}
"""

TERMS_PROMPT = """Below is a summary of the book "{book}" by {author}. List the key terms a reader of it needs explained:
- terms the author coined, or uses in a particular sense (the most important kind: give the author's sense);
- technical terms the argument depends on.
Not ordinary words, people, organizations, events or places. At most 20, usually 8 to 20; if the book has no such
vocabulary, an empty list.

For each: "name" (as the book writes it), "def" (what it means in this book, 15-35 words, plain and complete, not
beginning with the term), "concept" (the number of the concept below that explains it, or null) and "core" (true for
the 5 to 8 without which the main argument can't be followed).
Use only the material below: no outside facts, and no quoting.
{instructions}
Reply with JSON only: {{"terms": [{{"name": "...", "def": "...", "concept": 2, "core": true}}]}}

ARGUMENT
{thesis}

CONCEPTS
{concepts}
{glossary}"""


@dataclass
class Options:
    length: str = "standard"
    instructions: str = ""
    model: str = ""
    style: str = "plain"             # or "match", "simpler" (summary_style.py)
    listening: bool = False          # written to be heard (summaries made before this weren't)
    chapters: list = field(default_factory=list)   # the chapters' file stems to summarize; none: the whole book


@dataclass
class Excerpt:
    chapter: str                    # the chapter file's stem
    title: str
    first: int                      # sentence ids
    last: int
    text: str
    segments: list[Segment] = field(default_factory=list)      # precise audio, when it was matched
    timed: float = 0.0              # the alignment it was cut from


# ------------------------------------------------------------------ saved summary

def folder(book: Book) -> Path:
    return book.store.root / "summary"


def load(book: Book) -> dict | None:
    """The finished summary, or None."""
    return _read(folder(book) / "summary.json")


def author(book: Book) -> str:
    """The authors as a reader would write them (a library may store "A B;C D;")."""
    names = [x.strip() for x in (book.author or "").split(";") if x.strip()]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def load_brief(book: Book) -> dict | None:
    """The brief version of a nonfiction summary, or None."""
    return _read(folder(book) / "brief.json")


def load_terms(book: Book) -> list[dict] | None:
    """The key terms ([] if the book has none), or None if they haven't been looked for."""
    d = _read(folder(book) / "terms.json")
    return d["terms"] if d else None


def term_at(terms: list[dict] | None, text: str, a: int, b: int) -> dict | None:
    """The key term written at text[a:b] (a double-clicked word), or round it: "Mandate" in "the Mandate of
    Heaven" is that term. Case aside; a plural or possessive ending is allowed. The longest such term wins."""
    best = None
    for t in terms or []:
        words = re.findall(r"[^\W_]+(?:[-'’][^\W_]+)*", re.sub(r"\s*\(.*?\)", "", t.get("name", "")))
        if not words:
            continue
        pattern = r"(?<![\w-])" + r"[\s-]+".join(map(re.escape, words)) + r"(?:e?s)?(?:['’]s?)?(?![\w-])"
        for m in re.finditer(pattern, text, re.I):
            if m.start() <= a and b <= m.end() and (best is None or len(m.group()) > best[0]):
                best = (len(m.group()), t)
    return best[1] if best else None


def has_full(book: Book) -> bool:
    return (folder(book) / "summary.json").exists()


def exists(book: Book) -> bool:
    """There's a summary to read: full, brief or both."""
    return has_full(book) or (folder(book) / "brief.json").exists()


def started(book: Book) -> int:
    """Chapters whose notes are saved, when there's no finished summary to show for them."""
    d = folder(book) / "chapters"
    return len(list(d.glob("*.json"))) if d.is_dir() else 0


def delete(book: Book) -> None:
    from .library import trash
    trash([folder(book)])


def excerpt_segments(book: Book, x: dict) -> tuple[list[Path], list[Segment]]:
    """What to play for an excerpt: its precise cut, or rough times if the chapter was matched since."""
    ch = next((c for c in book.chapters() if c.path.stem == x["chapter"]), None)
    al = book.store.alignment(ch) if ch else None
    if al is None or not al.span:
        return [], []
    files = book.store.audio_paths(al)
    if x.get("segments") and x.get("timed") == al.created:
        return files, [Segment(**s) for s in x["segments"]]
    by_id = {s.id: s for s in al.sentences}
    got = [by_id[i] for i in range(x["first"], x["last"] + 1) if i in by_id and by_id[i].start is not None]
    if not got or got[0].file != got[-1].file:
        return [], []
    return files, [Segment(got[0].file, max(0.0, got[0].start - 0.15), got[-1].end + 0.3)]


# ------------------------------------------------------------------ what to read

def reads(book: Book) -> list[Chapter]:
    """The chapters a summary is made from: no contents pages, notes, index…"""
    return [c for c in book.chapters() if not NOT_READ.match(c.title.strip()) and c.words() >= MIN_CHAPTER]


def chosen(book: Book, stems: list | None = None) -> list[Chapter]:
    """The chapters a summary of these (file stems) reads: the whole book if none are given (or none are left)."""
    every = reads(book)
    picked = [c for c in every if c.path.stem in set(stems or [])]
    return picked or every


def coverage(book: Book, s: dict | None) -> str:
    """What part of the book a summary covers, e.g. "Chapters 1–14 of 30"; "" for the whole book."""
    every = reads(book)
    stems = set(((s or {}).get("options") or {}).get("chapters") or [])
    at = [n for n, c in enumerate(every, 1) if c.path.stem in stems]
    if not at or len(at) == len(every):
        return ""
    if at == list(range(1, len(at) + 1)):
        return f"Chapters 1–{at[-1]} of {len(every)}" if len(at) > 1 else f"Chapter 1 of {len(every)}"
    return f"{len(at)} of {len(every)} chapters"


def next_chapter(book: Book, s: dict | None) -> Chapter | None:
    """The chapter after the last one a partial summary covers: where the reader carries on."""
    every = reads(book)
    stems = set(((s or {}).get("options") or {}).get("chapters") or [])
    at = [n for n, c in enumerate(every) if c.path.stem in stems]
    if not at or len(at) == len(every) or at[-1] + 1 >= len(every):
        return None
    return every[at[-1] + 1]


def _part_note(book: Book, chapters: list[Chapter]) -> str:
    """For the writing steps of a summary of part of the book (the notes on each chapter don't change)."""
    every = reads(book)
    if len(chapters) == len(every):
        return ""
    last = chapters[-1].title
    return (f"\nTHIS SUMMARY COVERS PART OF THE BOOK: {len(chapters)} of its {len(every)} chapters, through "
            f"“{last}”, the part the reader has read. Summarize these chapters as they stand; don't describe the "
            "book as a whole or what its later chapters do.\n")


def target_words(book_words: int, length: str) -> int:
    return int(min(MAX_WORDS, max(MIN_WORDS, book_words * LENGTHS.get(length, LENGTHS["standard"])[1])))


def estimate(book: Book, length: str, stems: list | None = None) -> dict:
    """Roughly what a summary will take: words read, words written, dollars at API prices. stems: the chapters
    chosen (none: the whole book)."""
    chapters = chosen(book, stems)
    words = sum(c.words() for c in chapters)
    n = len(chapters)
    out = target_words(words, length)
    written = n * 1100 + 1200 + out * 0.8
    read_again = n * 1000 + out * 3
    return {"chapters": n, "words": words, "summary": out,
            "dollars": MEASURED * ((words + n * 400 + read_again) * IN_WORD + written * OUT_WORD)}


def brief_dollars(book: Book) -> float:
    """Roughly what a brief alone takes, when the book hasn't been read for a summary yet."""
    e = estimate(book, "standard")
    n, words = e["chapters"], e["words"]
    return MEASURED * ((words + n * 1400) * IN_WORD + (n * 1100 + 2400) * OUT_WORD)


def _instructions(book: Book, opt: Options) -> str:
    parts = [x.strip() for x in (book.instructions, opt.instructions) if x and x.strip()]
    return "\nTHE READER'S OWN INSTRUCTIONS (follow them where they apply):\n" + "\n".join(parts) + "\n" if parts else ""


def listening_text(opt: Options) -> str:
    """For a summary that will be listened to. Not in the chapter notes' requests, so changing it keeps them."""
    from .planner import listening_rule
    return "\n" + listening_rule("Your explanations (not the excerpts, which are quoted as written)") \
        if opt.listening else ""


# ------------------------------------------------------------------ stages

LISTENING_RULE = re.compile(r"\n- [^\n]* will also be read aloud by a text-to-speech voice[^\n]*\n  [^\n]*\n")


def _key(*parts) -> str:
    """What a saved stage was made from. The write-to-be-heard rule is left out, so turning it on or off never
    throws saved work away by itself: it applies to what's written from then on, or to all of it after
    Make it again."""
    parts = [LISTENING_RULE.sub("", p) if isinstance(p, str) else p for p in parts]
    return hashlib.sha1(json.dumps([VERSION, *parts], ensure_ascii=False).encode()).hexdigest()[:16]


def _saved(path: Path, key: str):
    d = _read(path)
    return d["data"] if d and d.get("key") == key else None


def _ask(prompt: str, opt: Options, purpose: str, chapter: str, log, check) -> dict:
    """Claude's JSON reply, asked for again once if it can't be used. check(data) raises ValueError."""
    problem = ""
    for attempt in range(2):
        reply = ask_claude(prompt + problem, opt.model, purpose + (" (retry)" if attempt else ""), chapter, log)
        try:
            data = parse_json(reply)
            check(data)
            return data
        except (ValueError, KeyError, TypeError) as exc:
            if attempt:
                raise RuntimeError(f"Claude's reply couldn't be used ({exc}).") from exc
            problem = f"\n\nYour previous reply couldn't be used: {exc}. Reply with valid JSON in the format above only."
    raise AssertionError


def style_text(book: Book, opt: Options, samples) -> str:
    """What the style adds to the requests that write; the book's style guide is kept in style.json."""
    path = folder(book) / "style.json"
    return styles.instructions(
        opt.style, samples, lambda prompt: _saved(path, _key("style", prompt, opt.model)),
        lambda prompt, guide: _write(path, {"key": _key("style", prompt, opt.model), "data": guide}),
        lambda prompt: ask_claude(prompt, opt.model, "summary style", "", book.store.log_usage,
                                  json_reply=False))       # a style guide in prose


def _range(v) -> tuple[int, int]:
    a, b = (v[0], v[-1]) if isinstance(v, (list, tuple)) else (v, v)
    num = lambda x: int(re.sub(r"\D", "", str(x)))
    return num(a), num(b)


def _clip(sents: list[Sent], a: int, b: int) -> tuple[int, int] | None:
    """A passage cut to body text in one piece, and to EXCERPT_WORDS; None if there's nothing left."""
    n = len(sents)
    a, b = max(0, min(a, b)), min(n - 1, max(a, b))
    while a <= b and sents[a].kind != "text":
        a += 1
    end, words = a, 0
    while end <= b and sents[end].kind == "text":
        words += word_count(plain(sents[end].text))
        if words > EXCERPT_WORDS * 1.25 and end > a:
            break
        end += 1
    return (a, end - 1) if end > a else None


def _text(sents: list[Sent], a: int, b: int) -> str:
    """The author's text, a blank line between paragraphs."""
    paras: dict[int, list[str]] = {}
    for s in sents[a:b + 1]:
        paras.setdefault(s.para, []).append(s.text.strip())
    return "\n\n".join(" ".join(x) for x in paras.values())


def make(book: Book, opt: Options, progress: Progress = lambda *_: None,
         should_stop: Callable[[], bool] = lambda: False, fresh: str = "", what: str = "full") -> dict:
    """fresh: "writing" makes the outline and text anew from the saved notes, "all" reads the chapters again.
    what: "full", "brief" or "both". Returns the full summary (the brief one, if it's only that)."""
    store = book.store
    root = folder(book)
    if what == "brief" and has_full(book):
        if fresh:
            (root / "brief.json").unlink(missing_ok=True)
        return brief_from_full(book, opt, progress)
    if fresh:
        for d in ("concepts", *(["chapters"] if fresh == "all" else [])):
            for f in (root / d).glob("*.json"):
                f.unlink()
        (root / "outline.json").unlink(missing_ok=True)
    chapters = chosen(book, opt.chapters)
    if not chapters:
        raise ValueError("This book has no chapters to summarize.")
    name = dict(book=book.title or book.folder.name, author=author(book) or "unknown author")
    extra = _instructions(book, opt)

    def stop():
        if should_stop():
            raise Stopped()

    # 1. notes
    sents: dict[str, list[Sent]] = {}
    notes: dict[str, dict] = {}
    for i, c in enumerate(chapters):
        stop()
        stem = c.path.stem
        body = [s for s in chapter_sentences(c.path.read_text(encoding="utf-8")) if s.kind != "note"]
        sents[stem] = body
        key = _key("notes", [s.text for s in body], extra, opt.model)
        path = root / "chapters" / f"{stem}.json"
        data = _saved(path, key)
        if data is None:
            progress(f"Reading chapter {i + 1} of {len(chapters)}: {c.title}…", 0.02 + 0.58 * i / len(chapters))

            def usable(d):
                if not d.get("skip") and not [x["name"] + x["explanation"] for x in d["ideas"]]:
                    raise ValueError("no ideas")

            data = _ask(NOTES_PROMPT.format(chapter=c.title, instructions=extra, text=_listing(body),
                                            excerpt=EXCERPT_WORDS, **name),
                        opt, "summary notes", stem, store.log_usage, usable)
            _write(path, {"key": key, "data": data})
        if not data.get("skip"):
            notes[stem] = data
    if not notes:
        raise ValueError("Claude found no ideas to summarize in this book.")
    stop()

    if opt.style == "match":
        progress("Studying how the book is written…", 0.61)
    style = listening_text(opt) + style_text(book, opt, lambda: styles.passages([(st, sents[st]) for st in notes],
                                                          {c.path.stem: c.title for c in chapters}))
    style += _part_note(book, chapters)

    # 2. outline
    number = {stem: n + 1 for n, stem in enumerate(notes)}
    stem_of = {n: stem for stem, n in number.items()}
    title = {c.path.stem: c.title for c in chapters}
    total = target_words(sum(len(plain(s.text).split()) for b in sents.values() for s in b), opt.length)
    brief = []
    for stem, d in notes.items():
        brief.append(f"=== C{number[stem]}: {title[stem]} "
                     f"({sum(word_count(plain(x.text)) for x in sents[stem]):,} words) ===\n{d.get('gist', '')}")
        for k, idea in enumerate(d["ideas"], 1):
            brief.append(f"C{number[stem]}.{k} {idea['name']}: {idea['explanation']}"
                         + (f" Limits: {idea['limits']}" if idea.get("limits") else ""))
    brief = "\n".join(brief)
    ids = {f"C{number[st]}.{k}" for st, d in notes.items() for k in range(1, len(d["ideas"]) + 1)}
    low, high = (4, 6) if total < 4000 else (5, 9) if total < 9000 else (7, 12)
    key = _key("outline", brief, total, extra + style, opt.model)
    outline = _saved(root / "outline.json", key)
    if outline is None:
        progress("Working out the book's key concepts…", 0.62)

        def usable(d):
            d["thesis"], d["takeaways"], d["connections"]
            if not d["concepts"]:
                raise ValueError("no concepts")
            for c in d["concepts"]:
                c["sources"] = [x for x in c["sources"] if x in ids]
                if not c["sources"]:
                    raise ValueError(f"concept “{c['title']}” has no valid sources")
                c["line"], float(c.get("share", 1))

        outline = _ask(OUTLINE_PROMPT.format(notes=brief, low=low, high=high, instructions=extra + style, **name),
                       opt, "summary outline", "", store.log_usage, usable)
        _write(root / "outline.json", {"key": key, "data": outline})
    stop()

    concepts = outline["concepts"]
    if what == "brief":
        listing, passages, seen = [], [], set()
        for n, c in enumerate(concepts, 1):
            rows = []
            for src in c["sources"]:
                cn, k = (int(x) for x in src[1:].split("."))
                stem, idea = stem_of[cn], notes[stem_of[cn]]["ideas"][k - 1]
                rows.append(f"- {idea['name']}: {idea['explanation']} " + " ".join(idea.get("support", [])[:3])
                            + (f" Limits: {idea['limits']}" if idea.get("limits") else ""))
                for v in idea.get("passages", [])[:1]:
                    try:
                        cut = _clip(sents[stem], *_range(v))
                    except (ValueError, IndexError):
                        continue
                    if cut and (stem, cut) not in seen:
                        seen.add((stem, cut))
                        passages.append(f"C{cn}:S{cut[0]}-S{cut[1]}  "
                                        + " ".join(plain(s.text) for s in sents[stem][cut[0]:cut[1] + 1]))
            listing.append(f"{n}. {c['title']}: {c['line']}\n" + "\n".join(rows))
        progress("Writing the brief…", 0.9)

        def find(ref):
            x = _excerpt(ref, stem_of, title, sents)
            if not x:
                return None
            body = [{"x": asdict(x)}]
            _time_excerpts(book, chapters, [body], lambda *_: None, should_stop)
            return body[0]["x"]

        _try_terms(book, opt, outline, listing, extra + style)
        return _brief(book, opt, outline, listing, passages, extra + style, find, progress)

    # 3. concepts
    shares = sum(float(c.get("share", 1)) for c in concepts) or 1
    listing = "\n".join(f"{n}. {c['title']}: {c['line']}" for n, c in enumerate(concepts, 1))
    bodies = []
    used: set[tuple[str, int]] = set()             # sentences already quoted, so no passage appears twice
    for n, c in enumerate(concepts, 1):
        stop()
        words = max(250, round(total * 0.94 * float(c.get("share", 1)) / shares))
        its_notes, passages = [], []
        for src in c["sources"]:
            cn, k = (int(x) for x in src[1:].split("."))
            stem, idea = stem_of[cn], notes[stem_of[cn]]["ideas"][int(k) - 1]
            its_notes.append(f"{src} {idea['name']} (from “{title[stem]}”): {idea['explanation']}\n"
                             + "\n".join(f"  - {x}" for x in idea.get("support", []))
                             + (f"\n  Limits: {idea['limits']}" if idea.get("limits") else ""))
            for v in idea.get("passages", []):
                try:
                    cut = _clip(sents[stem], *_range(v))
                except (ValueError, IndexError):
                    continue
                if cut and not any((stem, s) in used for s in range(cut[0], cut[1] + 1)):
                    lines = " ".join(f"(S{s.id}) {plain(s.text)}" for s in sents[stem][cut[0]:cut[1] + 1])
                    passages.append(f"C{cn}:S{cut[0]}-S{cut[1]}  {lines}")
        passages = list(dict.fromkeys(passages))
        prompt = CONCEPT_PROMPT.format(outline=listing, n=n, title=c["title"], line=c["line"],
                                       prose=round(words * 0.67), most=round(words * 0.75), quoted=round(words * 0.33),
                                       excerpts=f"{max(1, round(words / 450))} to {max(2, round(words / 250))}",
                                       excerpt=EXCERPT_WORDS, instructions=extra + style, notes="\n".join(its_notes),
                                       passages="\n".join(passages) or "(none)", **name)
        key = _key("concept", prompt, opt.model)
        path = root / "concepts" / f"{n:02d}.json"
        data = _saved(path, key)
        if data is None:
            progress(f"Writing concept {n} of {len(concepts)}: {c['title']}…", 0.65 + 0.28 * (n - 1) / len(concepts))

            def usable(d):
                if not any(b.get("p") for b in d["body"]):
                    raise ValueError("no text")

            data = _ask(prompt, opt, "summary concept", c["title"], store.log_usage, usable)
            _write(path, {"key": key, "data": data})
        body = []
        for part in data["body"]:
            if str(part.get("p") or "").strip():
                body.append({"p": str(part["p"]).strip()})
            elif part.get("x"):
                x = _excerpt(str(part["x"]), stem_of, title, sents)
                if x and not any((x.chapter, s) in used for s in range(x.first, x.last + 1)):
                    used.update((x.chapter, s) for s in range(x.first, x.last + 1))
                    body.append({"x": asdict(x)})
        bodies.append(body)

    # 4. excerpts' audio
    _time_excerpts(book, chapters, bodies, lambda m, f: progress(m, 0.93 + 0.06 * f), should_stop)
    summary = {
        "version": VERSION, "created": time.time(), "model": opt.model or "default", "options": asdict(opt),
        "thesis": outline["thesis"], "takeaways": outline["takeaways"], "connections": outline["connections"],
        "concepts": [{"title": c["title"], "line": c["line"], "body": body,
                      "chapters": list(dict.fromkeys(title[stem_of[int(s[1:].split(".")[0])]] for s in c["sources"]))}
                     for c, body in zip(concepts, bodies)],
        "chapters": [{"stem": st, "title": title[st], "gist": d.get("gist", "")} for st, d in notes.items()],
    }
    summary["words"] = sum(word_count(p.get("p") or p["x"]["text"]) for c in summary["concepts"] for p in c["body"]) \
        + word_count(summary["thesis"] + " " + " ".join(summary["takeaways"]) + " " + summary["connections"])
    summary["excerpt_words"] = sum(word_count(p["x"]["text"]) for c in summary["concepts"] for p in c["body"] if "x" in p)
    summary["book_words"] = sum(word_count(plain(s.text)) for b in sents.values() for s in b)
    summary["warnings"] = check(summary, sents)
    if opt.style == "match":                       # Claude has samples in front of it: look for borrowed wording
        whole = styles.runs(" ".join(s.text for b in sents.values() for s in b), 10)
        for c in summary["concepts"]:
            for part in c["body"]:
                summary["warnings"] += [f"“{c['title']}” repeats the book's words: “{x}…”"
                                        for x in styles.copied(part.get("p", ""), whole, 10)]
    _write(root / "summary.json", summary)
    (root / "brief.json").unlink(missing_ok=True)          # it was of the summary before
    progress("Listing the key terms…", 0.96)
    _try_terms(book, opt, *_of_full(book, opt)[:3])
    if what == "both":
        brief_from_full(book, opt, progress)
    progress("Done.", 1.0)
    return summary


def _of_full(book: Book, opt: Options) -> tuple[dict, list[str], str, dict]:
    """A finished summary as material for another request: (summary, its concepts' text, instructions, excerpts)."""
    s = load(book)
    xs = {f"X{i}": x for i, x in enumerate((p["x"] for c in s["concepts"] for p in c["body"] if "x" in p), 1)}
    listing = [f"{n}. {c['title']}: {c['line']}\n" + "\n".join(p.get("p") or "(the author:) " + p["x"]["text"]
                                                              for p in c["body"]) for n, c in enumerate(s["concepts"], 1)]
    by_stem = {c.path.stem: c for c in book.chapters()}

    def samples():
        stems = [c["stem"] for c in s["chapters"] if c["stem"] in by_stem]
        return styles.passages([(st, [x for x in chapter_sentences(by_stem[st].path.read_text(encoding="utf-8"))
                                      if x.kind != "note"]) for st in stems], {st: by_stem[st].title for st in stems})

    return s, listing, _instructions(book, opt) + listening_text(opt) + style_text(book, opt, samples), xs


def brief_from_full(book: Book, opt: Options, progress: Progress = lambda *_: None) -> dict:
    """The brief version of a finished summary, from its text: the same concepts, numbers and facts."""
    progress("Writing the brief…", 0.97)
    s, listing, extra, xs = _of_full(book, opt)
    return _brief(book, opt, s, listing, [f"{i}  {x['text']}" for i, x in xs.items()], extra,
                  lambda ref: xs.get(ref.strip()), progress)


GLOSSARY = re.compile(r"^(\d+\W+)?(glossary.*|key terms|terminology|.*glossary)$", re.I)


def _terms(book: Book, opt: Options, outline: dict, listing: list[str], extra: str) -> list[dict]:
    """The key terms, saved in terms.json, each with where the book defines (or first uses) it."""
    chapters = {c.path.stem: [s for s in chapter_sentences(c.path.read_text(encoding="utf-8")) if s.kind != "note"]
                for c in book.chapters()}
    glossary = [st for c in book.chapters() if GLOSSARY.match(c.title.strip()) for st in [c.path.stem]]
    own = "\n".join(plain(s.text) for st in glossary for s in chapters[st])[:20_000]
    prompt = TERMS_PROMPT.format(book=book.title or book.folder.name, author=author(book) or "unknown author",
                                 instructions=extra, thesis=outline["thesis"], concepts="\n\n".join(listing),
                                 glossary=f"\nTHE BOOK'S OWN GLOSSARY\n{own}\n" if own else "")
    key, path = _key("terms", prompt, opt.model), folder(book) / "terms.json"
    old = _read(path)
    if old and old.get("key") == key:
        return old["terms"]

    def usable(d):
        [(t["name"] + t["def"]) for t in d["terms"]]

    d = _ask(prompt, opt, "summary terms", "", book.store.log_usage, usable)
    read = {c.path.stem for c in reads(book)}
    out, n = [], len(outline["concepts"])
    for t in d["terms"][:25]:
        at = _defined(str(t["name"]), {st: b for st, b in chapters.items() if st in read and st not in glossary})
        if at is None and not _defined(str(t["name"]), {st: chapters[st] for st in glossary}):
            continue                                        # not the book's word
        c = t.get("concept")
        out.append({"name": str(t["name"]).strip(), "def": str(t["def"]).strip(), "core": bool(t.get("core")), "at": at,
                    "concept": c if isinstance(c, int) and 1 <= c <= n else None})
    out.sort(key=lambda t: t["name"].lower())
    _write(path, {"key": key, "created": time.time(), "terms": out})
    return out


def _try_terms(book: Book, opt: Options, outline: dict, listing: list[str], extra: str) -> None:
    """The terms are an extra: without them the summary is still whole, and the window offers them again."""
    try:
        _terms(book, opt, outline, listing, extra)
    except Stopped:
        raise
    except Exception:
        (folder(book) / "terms.json").unlink(missing_ok=True)


def _defined(name: str, chapters: dict[str, list[Sent]]) -> list | None:
    """[chapter, sentence id] where the book defines a term, or else first uses it."""
    bare = re.sub(r"\s*\([^)]*\)", "", name).strip()
    names = [re.sub(r"(?<=\w{3}[^sui])s$", "", re.sub(r"^(?:the|a|an) ", "", x, flags=re.I))
             for x in (bare, *re.findall(r"\(([^)]+)\)", name)) if len(x) > 1]
    if not names:
        return None
    word = "(?:" + "|".join(re.escape(x).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]+") for x in names) + ")(?:e?s)?"
    use = re.compile(rf"(?<!\w){word}(?!\w)", re.I)
    says = re.compile(rf"^(?:\W*(?:the|a|an|this|by|here,?)\s+)?[“\"‘']?{word}[”\"’']?(?:\s*\([^)]*\))?,?\s+(?:is|are|means?|refers? to|"
                      rf"describes?|I mean|we mean)\s(?:a|an|the|that|when|where|shorthand|defined|any|what|simply)?\b|"
                      rf"(?:call(?:ed|s)?|known as|term(?:ed)?|defin(?:e|ed)|definition of)\s+(?:this |it |these |the |a |an )*[“\"‘']?{word}(?!\w)", re.I)
    first = None
    for stem, body in chapters.items():
        for s in body:
            if s.kind != "text":
                continue
            t = plain(s.text)
            if use.search(t):
                if says.search(t):
                    return [stem, s.id]
                first = first or [stem, s.id]
    return first


def _brief(book: Book, opt: Options, outline: dict, listing: list[str], passages: list[str], extra: str, find,
           progress: Progress) -> dict:
    concepts = outline["concepts"]
    prompt = BRIEF_PROMPT.format(book=book.title or book.folder.name, author=author(book) or "unknown author",
                                 instructions=extra, thesis=outline["thesis"],
                                 takeaways="\n".join(f"- {t}" for t in outline["takeaways"]),
                                 concepts="\n\n".join(listing), passages="\n".join(passages) or "(none)")
    key = _key("brief", prompt, opt.model)
    path = folder(book) / "brief.json"
    old = _read(path)
    if old and old.get("key") == key:
        return old

    def usable(d):
        if {int(c["n"]) for c in d["concepts"] if str(c["p"]).strip()} != set(range(1, len(concepts) + 1)):
            raise ValueError(f"every concept from 1 to {len(concepts)} needs one paragraph")

    d = _ask(prompt, opt, "summary brief", "", book.store.log_usage, usable)
    text = {int(c["n"]): str(c["p"]).strip() for c in d["concepts"]}
    out = {"version": VERSION, "key": key, "created": time.time(), "model": opt.model or "default",
           "options": asdict(opt), "thesis": outline["thesis"], "takeaways": outline["takeaways"],
           "concepts": [{"title": c["title"], "p": text[n]} for n, c in enumerate(concepts, 1)],
           "do": [str(x).strip() for x in d.get("do") or [] if str(x).strip()],
           "x": find(str(d["excerpt"])) if d.get("excerpt") else None}
    out["words"] = word_count(" ".join([out["thesis"], *out["takeaways"], *(c["p"] for c in out["concepts"]), *out["do"]])
                              + (" " + out["x"]["text"] if out["x"] else ""))
    sents = {c.path.stem: chapter_sentences(c.path.read_text(encoding="utf-8")) for c in reads(book)}
    out["warnings"] = check({"concepts": [{"title": c["title"], "body": [{"p": c["p"]}]} for c in out["concepts"]]}, sents)
    _write(path, out)
    progress("Done.", 1.0)
    return out


def _excerpt(ref: str, stem_of: dict, title: dict, sents: dict) -> Excerpt | None:
    m = re.match(r"\s*C(\d+)\s*[:.]\s*S?(\d+)(?:\s*[-–—]\s*S?(\d+))?", ref)
    stem = stem_of.get(int(m[1])) if m else None
    cut = _clip(sents[stem], int(m[2]), int(m[3] or m[2])) if stem else None
    return Excerpt(stem, title[stem], *cut, _text(sents[stem], *cut)) if cut else None


def _time_excerpts(book: Book, chapters: list[Chapter], bodies: list, progress: Progress, should_stop) -> None:
    from . import pipeline
    xs = [p["x"] for b in bodies for p in b if "x" in p]
    by_stem = {c.path.stem: c for c in chapters}
    for i, x in enumerate(xs):
        if should_stop():
            raise Stopped()
        al = book.store.alignment(by_stem[x["chapter"]])
        if al is None or not al.method.startswith("whisper"):
            continue                        # no audio, or AbridgeIt's own narration (its times are exact)
        progress(f"Finding excerpt {i + 1} of {len(xs)} in the audio…", i / len(xs))
        try:
            x["segments"] = [asdict(s) for s in pipeline.refine_cuts(book, al, [[x["first"], x["last"]]],
                                                                     should_stop=should_stop)]
            x["timed"] = al.created
        except Stopped:
            raise
        except Exception:                   # rough times are used instead
            x["segments"] = []


QUOTE = re.compile(r"[“\"]([^”\"]{12,})[”\"]")


def check(summary: dict, sents: dict[str, list[Sent]]) -> list[str]:
    """Things a careful reader should know: quotations Claude typed into its own paragraphs."""
    norm = lambda t: re.sub(r"\W+", " ", plain(t).lower()).strip()
    book_text = " ".join(norm(s.text) for b in sents.values() for s in b)
    out = []
    for c in summary["concepts"]:
        for part in c["body"]:
            for q in QUOTE.findall(part.get("p", "")):
                if len(q.split()) >= 4 and norm(q) not in book_text:
                    out.append(f"“{c['title']}” quotes “{q[:80]}”, which isn't in the book word for word.")
    return out


def markdown(book: Book, s: dict) -> str:
    out = [f"# {book.display_title}: a summary of its ideas", f"*{author(book)}*" if author(book) else "",
           "## Overview", s["thesis"], "\n".join(f"- {t}" for t in s["takeaways"]), "### Key concepts",
           "\n".join(f"{n}. **{c['title']}.** {c['line']}" for n, c in enumerate(s["concepts"], 1))]
    for n, c in enumerate(s["concepts"], 1):
        out.append(f"## {n}. {c['title']}")
        for p in c["body"]:
            if "p" in p:
                out.append(p["p"])
            else:
                quote = "\n>\n".join("> " + x for x in p["x"]["text"].split("\n\n"))
                out.append(f"{quote}\n>\n> — *{p['x']['title']}*")
    out += ["## How the ideas fit together", s["connections"], "## Chapter by chapter",
            "\n".join(f"- **{c['title']}**: {c['gist']}" for c in s["chapters"])]
    return "\n\n".join(x for x in out if x) + "\n"
