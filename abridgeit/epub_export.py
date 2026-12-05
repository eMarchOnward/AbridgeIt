"""Export an abridged EPUB: a copy of the original with chosen chapters abridged or left out.

Everything the publisher made (cover, styles, fonts, images, front matter, metadata, table of
contents) is copied as is. Only these change:

  * an abridged chapter keeps its kept sentences in their original markup (italics, links,
    footnote markers…); cut paragraphs are removed, partly kept ones lose only their cut
    sentences, and each bridge is added as an italic, indented paragraph;
  * a left-out chapter is removed (and its file dropped from the reading order if nothing
    else is in it), along with its table-of-contents entries;
  * the title gets " (Abridged)" and the book a new identifier, so readers keep it apart from
    the original; page-number lists are dropped, since the pages no longer exist.

Finding a chapter's sentences in the original pages: every word of the extracted chapters
(tagged with chapter and sentence) is lined up with every word in the EPUB's pages, in reading
order. Both come from the same text, so a walk that re-synchronises over small differences
(footnote numbers, image text) matches them; each original paragraph then belongs to the
chapter most of its words came from.
"""
from __future__ import annotations

import bisect
import io
import posixpath
import re
import uuid
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from lxml import etree

from .library import Book, Chapter
from .textprep import chapter_sentences, paragraphs, sentences

XHTML = "http://www.w3.org/1999/xhtml"
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
EPUB_NS = "http://www.idpf.org/2007/ops"

CHOICES = {"abridged": "Abridged", "full": "Full", "omit": "Leave out"}
BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "blockquote", "pre", "figcaption",
          "td", "th", "caption", "div", "section", "aside", "figure", "table", "header", "footer",
          "article", "main", "nav", "ul", "ol", "dl", "body"}
SKIP = {"script", "style", "head", "title", "meta", "noscript"}
MEDIA = {"img", "svg", "image", "video", "audio", "object", "math"}
NOT_INSIDE = {"li", "ul", "ol", "dl", "dt", "dd", "table", "tbody", "thead", "tfoot", "tr", "td", "th",
              "caption", "figcaption"}
BRIDGE_STYLES = {
    "italic": "font-style: italic; margin: 0.8em 2em; text-indent: 0;",
    # editorial: sans-serif, softer ink and a thin line down the left; no fixed colours, so it suits the
    # reading app's light, sepia and dark modes (the line takes the text's colour, softened with it)
    "accented": "font-family: sans-serif; font-style: normal; margin: 0.8em 0 0.8em 0.2em; "
                "padding-left: 1.2em; border-left: 2px solid currentColor; opacity: 0.8; text-indent: 0;",
}
BRIDGE_STYLE = BRIDGE_STYLES["italic"]
WORD = re.compile(r"\w+")

Progress = Callable[[str, float], None]


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _all(root, name: str) -> list:
    """Elements with this tag name, whatever their namespace (some EPUBs omit the XHTML one)."""
    return [e for e in root.iter() if isinstance(e.tag, str) and _local(e) == name]


def _child(el, name: str):
    return next((c for c in el if isinstance(c.tag, str) and _local(c) == name), None)


def _epub_type(el) -> str:
    return el.get(f"{{{EPUB_NS}}}type", "") or el.get("epub:type", "")


# ---------------------------------------------------------------- what can be exported

@dataclass
class ChapterRow:
    number: int                 # 1-based, as in the chapter files' "NN Title.md"
    title: str
    chapter: Chapter | None     # None: deleted in AbridgeIt (still in the EPUB)
    keep: int | None            # the active abridged version's %, if any
    words: int
    choice: str = "full"


def chapter_rows(book: Book) -> list[ChapterRow]:
    """Every chapter of the EPUB, with the default (or remembered) choice for each."""
    from .epub import book_chunks, word_count
    chunks = book_chunks(book)
    by_number = {int(c.number): c for c in book.chapters() if c.number.isdigit()}
    saved = book.store._state().get("export_choices", {})
    rows = []
    for i, chunk in enumerate(chunks, start=1):
        ch = by_number.get(i)
        keep = book.store.active(ch) if ch else None
        default = "abridged" if keep is not None else "full" if ch else "omit"
        choice = saved.get(str(i), default)
        if choice == "abridged" and keep is None:
            choice = "full"
        rows.append(ChapterRow(i, ch.title if ch else chunk.title, ch, keep, word_count(chunk.text), choice))
    return rows


def save_choices(book: Book, rows: list[ChapterRow]) -> None:
    state = book.store._state()
    state["export_choices"] = {str(r.number): r.choice for r in rows}
    book.store._save_state(state)


# ---------------------------------------------------------------- the words on both sides

@dataclass
class _Slot:                     # one run of text in an XHTML file: an element's .text or .tail
    el: object
    kind: str                    # "text" or "tail"
    unit: object                 # the paragraph-like element the text belongs to


@dataclass
class _Tok:
    word: str
    slot: int                    # index into _Page.slots
    start: int
    end: int
    owner: tuple | None = None   # (chunk index, sentence id or None) once matched


@dataclass
class _Page:
    name: str                    # path inside the zip
    tree: object
    body: object
    slots: list[_Slot] = field(default_factory=list)
    toks: list[_Tok] = field(default_factory=list)
    units: list = field(default_factory=list)       # paragraph-like elements, in reading order
    dirty: bool = False


def _unit_of(el, body):
    while el is not None and el is not body:
        if _local(el) in BLOCKS:
            return el
        el = el.getparent()
    return body


def _walk_slots(el, body, out: list[_Slot]):
    if el.text:
        out.append(_Slot(el, "text", _unit_of(el, body)))
    for child in el:
        if isinstance(child.tag, str) and _local(child) not in SKIP:
            _walk_slots(child, body, out)
        if child.tail:
            out.append(_Slot(child, "tail", _unit_of(el, body)))


def _load_page(name: str, data: bytes) -> _Page | None:
    try:
        tree = etree.parse(io.BytesIO(data), etree.XMLParser(resolve_entities=False, recover=False))
    except etree.XMLSyntaxError:
        return None
    body = next(iter(_all(tree.getroot(), "body")), None)
    if body is None:
        return None
    page = _Page(name, tree, body)
    _tokenize(page)
    seen, units = set(), []
    for el in body.iter():
        if not isinstance(el.tag, str):
            continue
        name_ = _local(el)
        leaf = name_ in BLOCKS and not any(_local(d) in BLOCKS for d in el.iterdescendants() if isinstance(d.tag, str))
        if leaf and el is not body and id(el) not in seen:
            seen.add(id(el))
            units.append(el)
    for s in page.slots:                               # text sitting directly in a non-leaf block
        if id(s.unit) not in seen:
            seen.add(id(s.unit))
            units.append(s.unit)
    order = {id(e): n for n, e in enumerate(body.iter())}
    page.units = sorted(units, key=lambda e: order.get(id(e), 0))
    return page


def _tokenize(page: _Page, skip_class: str | None = None) -> None:
    """(Re)read the page's text runs and words. Words in units with skip_class are left out."""
    page.slots, page.toks = [], []
    _walk_slots(page.body, page.body, page.slots)
    for i, s in enumerate(page.slots):
        if skip_class and s.unit.get("class") == skip_class:
            continue
        text = s.el.text if s.kind == "text" else s.el.tail
        for m in WORD.finditer(text):
            page.toks.append(_Tok(m.group(0).lower(), i, m.start(), m.end()))


def _book_tokens(book: Book, chunks) -> list[tuple[str, int, int | None]]:
    """(word, chunk index, sentence id) for every word of every chapter, in the EPUB's order. Chapters
    still in AbridgeIt use their file's sentences (the ids abridged versions refer to)."""
    by_number = {int(c.number): c for c in book.chapters() if c.number.isdigit()}
    texts: list[list] = []                    # per chunk: each paragraph's text and tokens
    for i, chunk in enumerate(chunks):
        ch = by_number.get(i + 1)
        paras = paragraphs(ch.path.read_text(encoding="utf-8") if ch is not None else chunk.text)
        toks: list[list] = [[] for _ in paras]
        if ch is not None:
            for s in sentences(paras):
                toks[s.para] += [(w.lower(), i, s.id) for w in WORD.findall(s.text)]
        else:
            for n, p in enumerate(paras):
                toks[n] = [(w.lower(), i, None) for w in WORD.findall(p.text)]
        texts.append([(p.text, t) for p, t in zip(paras, toks)])

    # A passage moved to another chapter (where the narrator reads it) goes back to its place in the EPUB.
    original: list[dict[str, list[int]]] = []
    where: dict[str, list] = {}
    for i, c in enumerate(chunks):
        original.append({})
        for n, p in enumerate(paragraphs(c.text)):
            original[i].setdefault(p.text, []).append(n)
            where.setdefault(p.text, []).append((i, n))
    still_there = [{text for text, _ in paras} for paras in texts]
    placed, moved = [], False
    for i, chunk_paras in enumerate(texts):
        at = (i, -1)
        for text, t in chunk_paras:
            home = where.get(text, ())
            if text in original[i]:
                # a paragraph occurring more than once: its next occurrence
                key = at = (i, next((n for n in original[i][text] if n > at[1]), at[1]))
            elif len(t) >= 8 and len(home) == 1 and text not in still_there[home[0][0]]:
                key = home[0]
                moved = True
            else:
                key = at
            placed.append((key, t))
    if moved:
        placed.sort(key=lambda x: x[0])
    return [tok for _, t in placed for tok in t]


ANCHOR = 6              # words per anchor phrase


def _anchors(b: list[str], d: list[str]) -> list[tuple[int, int]]:
    """Places (in book, in pages) sharing a phrase that occurs once in each: the longest run of them
    that is in order in both, so a passage placed differently can't pull the rest out of step."""
    def once(words):
        at: dict[tuple, int] = {}
        for i in range(len(words) - ANCHOR + 1):
            g = tuple(words[i:i + ANCHOR])
            at[g] = -1 if g in at else i
        return at

    in_pages = once(d)
    points = [(i, j) for g, i in once(b).items() if i >= 0 and (j := in_pages.get(g, -1)) >= 0]
    points.sort()
    tails: list[int] = []                                    # longest increasing run of j
    tail_at: list[int] = []
    before = [-1] * len(points)
    for k, (_, j) in enumerate(points):
        n = bisect.bisect_left(tails, j)
        if n:
            before[k] = tail_at[n - 1]
        if n == len(tails):
            tails.append(j)
            tail_at.append(k)
        else:
            tails[n], tail_at[n] = j, k
    out = []
    k = tail_at[-1] if tail_at else -1
    while k >= 0:
        out.append(points[k])
        k = before[k]
    return out[::-1]


def _align(book_toks, dom_toks: list[_Tok]) -> None:
    """Give each word of the pages its chapter and sentence: in order, between the anchor phrases."""
    i0 = j0 = 0
    for i, j in _anchors([t[0] for t in book_toks], [t.word for t in dom_toks]) + [(len(book_toks), len(dom_toks))]:
        if i > i0 and j > j0:
            _align_between(book_toks[i0:i], dom_toks[j0:j])
        i0, j0 = i, j


def _align_between(book_toks, dom_toks: list[_Tok], window: int = 400) -> None:
    """Match two stretches in order, re-synchronising on the next shared three words."""
    b = [t[0] for t in book_toks]
    d = [t.word for t in dom_toks]
    index: dict[tuple, list[int]] = {}
    for j in range(len(d) - 2):
        index.setdefault((d[j], d[j + 1], d[j + 2]), []).append(j)
    i = j = 0
    while i < len(b) and j < len(d):
        if b[i] == d[j]:
            dom_toks[j].owner = book_toks[i][1:]
            i += 1
            j += 1
            continue
        # Re-synchronise: the nearest place (in both streams) where the next three book words occur
        # in the pages. No distance limit in the pages: a page can hold long passages the extracted
        # text doesn't have (a converter skipping a table, say).
        found = None
        for di in range(min(window, len(b) - i - 2)):
            positions = index.get((b[i + di], b[i + di + 1], b[i + di + 2]))
            if not positions:
                continue
            k = bisect.bisect_left(positions, j)
            if k < len(positions):
                cost = di + (positions[k] - j)
                if found is None or cost < found[2]:
                    found = (di, positions[k], cost)
            if found and di > found[2]:
                break                            # nothing further on can be nearer
        if not found:
            i += 1                               # a book word not in the pages (e.g. an added heading)
            continue
        i += found[0]
        j = found[1]


# ---------------------------------------------------------------- editing a page

def _unit_owner(page: _Page) -> dict[int, int]:
    """Chapter (chunk index) of each unit: where most of its matched words came from; units
    without words (images, rules) go with the one before."""
    votes: dict[int, Counter] = {}
    for t in page.toks:
        if t.owner is not None:
            votes.setdefault(id(page.slots[t.slot].unit), Counter())[t.owner[0]] += 1
    return {id(u): votes[id(u)].most_common(1)[0][0] for u in page.units if id(u) in votes}


def _remove(el) -> None:
    """Remove an element, keeping its tail text in place."""
    parent = el.getparent()
    if parent is None:
        return
    if el.tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + el.tail
        else:
            parent.text = (parent.text or "") + el.tail
    parent.remove(el)


def _empty(el) -> bool:
    return not "".join(el.itertext()).strip() and not any(_local(d) in MEDIA for d in el.iter())


def _prune_up(el, body) -> None:
    """Remove ancestors left with no text and no pictures."""
    while el is not None and el is not body and _empty(el):
        parent = el.getparent()
        _remove(el)
        el = parent


def _delete_ranges(page: _Page, unit, cuts: list[tuple[int, int]]) -> None:
    """Delete character ranges (unit-wide offsets) from the unit's own text runs."""
    slots = [n for n, s in enumerate(page.slots) if s.unit is unit]
    pos, spans = 0, []
    for n in slots:
        s = page.slots[n]
        text = s.el.text if s.kind == "text" else s.el.tail
        spans.append((n, pos, text))
        pos += len(text)
    for n, base, text in spans:
        keep, last = [], 0
        for a, b in cuts:
            a, b = max(a - base, 0), min(b - base, len(text))
            if a < b:
                keep.append(text[last:a])
                last = b
        keep.append(text[last:])
        new = "".join(keep)
        if new != text:
            s = page.slots[n]
            if s.kind == "text":
                s.el.text = new
            else:
                s.el.tail = new
    for el in list(unit.iterdescendants()):          # inline elements emptied by the cut
        if isinstance(el.tag, str) and el.getparent() is not None and _empty(el) and not el.get("id"):
            _remove(el)


def _unit_offsets(page: _Page, unit) -> dict[int, int]:
    """slot index -> offset of that slot's text within the unit."""
    out, pos = {}, 0
    for n, s in enumerate(page.slots):
        if s.unit is unit:
            out[n] = pos
            pos += len(s.el.text if s.kind == "text" else s.el.tail)
    return out


def _abridge_unit(page: _Page, unit, toks: list[_Tok], kept: set[int]) -> bool:
    """Cut a unit's unkept sentences; returns False if nothing of it is kept (remove it)."""
    flags, last = [], None
    for t in toks:                                   # unmatched words follow their neighbour
        sid = t.owner[1] if t.owner else None
        flag = (sid in kept) if sid is not None else last
        flags.append(flag)
        if flag is not None:
            last = flag
    first = next((f for f in flags if f is not None), True)
    flags = [first if f is None else f for f in flags]
    if not any(flags):
        return False
    if all(flags):
        return True
    offsets = _unit_offsets(page, unit)
    text = "".join(page.slots[n].el.text if page.slots[n].kind == "text" else page.slots[n].el.tail
                   for n in offsets)
    starts = [offsets[t.slot] + t.start for t in toks]
    cuts, k = [], 0
    while k < len(toks):
        if flags[k]:
            k += 1
            continue
        a = starts[k]
        while a > 0 and not text[a - 1].isspace() and not text[a - 1].isalnum():
            a -= 1                                   # an opening quote or bracket goes too
        m = k
        while m < len(toks) and not flags[m]:
            m += 1
        if m < len(toks):
            b = starts[m]
            while b > a and not text[b - 1].isspace() and not text[b - 1].isalnum():
                b -= 1                               # ...but not the next sentence's
        else:
            b = len(text)
            a_ws = a
            while a_ws > 0 and text[a_ws - 1].isspace():
                a_ws -= 1
            a = a_ws                                 # a cut at the end takes the space before it
        cuts.append((a, b))
        k = m
    _delete_ranges(page, unit, cuts)
    return True


def _bridge_element(text: str, ns: str | None, style: str = "italic"):
    p = etree.Element(f"{{{ns}}}p" if ns else "p")
    p.set("class", "abridgeit-bridge")
    p.set("style", BRIDGE_STYLES.get(style, BRIDGE_STYLE))
    p.text = re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", text).strip()
    return p


def _bridge_anchor(unit):
    """Where a bridge can go after this unit: not inside a list, table or caption."""
    el = unit
    while el.getparent() is not None and (_local(el) in NOT_INSIDE or _local(el.getparent()) in NOT_INSIDE):
        el = el.getparent()
    return el


# ---------------------------------------------------------------- the export

@dataclass
class ExportReport:
    path: Path
    abridged: int = 0
    full: int = 0
    omitted: int = 0
    words_before: int = 0
    words_after: int = 0
    dropped_files: int = 0
    unmatched: list[str] = field(default_factory=list)   # chapters whose text couldn't be found
    synced: int = 0                                      # chapters with audio (Media Overlays)
    unsynced: list[str] = field(default_factory=list)    # kept chapters without timing
    audio_seconds: float = 0.0
    upgraded: bool = False                               # an EPUB 2 book raised to EPUB 3


def export(book: Book, rows: list[ChapterRow], out: Path, progress: Progress = lambda *_: None,
           overlay: bool = False, bridge_style: str = "italic") -> ExportReport:
    """Write the EPUB. overlay: also embed the audio, synced to the text (EPUB 3 Media Overlays).
    bridge_style: how bridges look, "italic" or "accented" (as in the reader's Aa → Summary text)."""
    from .epub import book_chunks
    from . import _epub2md as e2m
    from . import epub as ep
    progress("Reading the EPUB…", 0.05)
    chunks = book_chunks(book)
    choice = {r.number - 1: r.choice for r in rows}
    versions = {}
    for r in rows:
        if r.choice == "abridged" and r.chapter is not None and r.keep is not None:
            v = book.store.version(r.chapter, r.keep)
            if v is not None:
                versions[r.number - 1] = v
            else:
                choice[r.number - 1] = "full"
    report = ExportReport(out)

    with zipfile.ZipFile(book.epub) as zin:
        opf_path = e2m.get_epub_rootfile(zin)
        spine, _toc = e2m.parse_opf(zin, opf_path)
        pages: list[_Page] = []
        for name in spine:
            if name.lower().endswith(ep.PAGES):
                try:
                    page = _load_page(name, zin.read(name))
                except KeyError:
                    page = None
                if page is not None:
                    pages.append(page)

        progress("Finding each chapter in the EPUB's pages…", 0.2)
        dom = [t for p in pages for t in p.toks]
        _align(_book_tokens(book, chunks), dom)
        matched = Counter(t.owner[0] for t in dom if t.owner)
        report.unmatched = [r.title for r in rows if r.choice != "omit" and not matched.get(r.number - 1)
                            and r.words > 20]

        progress("Abridging chapters…", 0.45)
        dropped: set[str] = set()
        removed_ids: set[tuple[str, str]] = set()
        started: set[int] = set()                            # chapters whose first page is done
        unit_chunk: dict[tuple[str, str], int] = {}          # (file, id) -> chapter, for the TOC
        bridge_els: list[tuple[str, object, tuple]] = []     # (file, element, (chapter, bridge index))
        for page in pages:
            owner = _unit_owner(page)
            current = None
            per_unit: dict[int, list[_Tok]] = {}
            for t in page.toks:
                per_unit.setdefault(id(page.slots[t.slot].unit), []).append(t)
            kept_units = 0
            bridge_after: dict[int, object] = {}             # sentence id -> unit holding its last word
            for unit in page.units:
                current = owner.get(id(unit), current)
                if current is None:                          # before any words: goes with what follows
                    current = next((owner[id(u)] for u in page.units if id(u) in owner), None)
                for el in unit.iter():
                    if isinstance(el.tag, str) and el.get("id"):
                        unit_chunk[(page.name, el.get("id"))] = current
                what = choice.get(current, "full")
                toks = per_unit.get(id(unit), [])
                if what == "omit":
                    _drop_unit(page, unit, removed_ids)
                    continue
                if what == "abridged" and current in versions:
                    v = versions[current]
                    if toks and not _abridge_unit(page, unit, toks, v.kept_ids()):
                        _drop_unit(page, unit, removed_ids)
                        continue
                    for t in toks:
                        if t.owner and t.owner[1] is not None:
                            bridge_after[t.owner[1]] = unit
                    page.dirty = True
                kept_units += 1
            # bridges of abridged chapters on this page
            for c, v in versions.items():
                if not any(owner.get(id(u)) == c for u in page.units):
                    continue
                last_inserted: dict[int, object] = {}
                for bi, b in enumerate(v.bridges):
                    anchor = bridge_after.get(b.after)
                    el = _bridge_element(b.text, etree.QName(page.body).namespace, bridge_style)
                    if anchor is None and b.after < 0:
                        if c in started:
                            continue
                        first = next((u for u in page.units if owner.get(id(u)) == c), None)
                        if first is not None and first.getparent() is not None:
                            _bridge_anchor(first).addprevious(el)
                            bridge_els.append((page.name, el, (c, bi)))
                            page.dirty = True
                        continue
                    if anchor is None or anchor.getparent() is None:
                        continue
                    spot = last_inserted.get(id(anchor), _bridge_anchor(anchor))
                    spot.addnext(el)
                    last_inserted[id(anchor)] = el
                    bridge_els.append((page.name, el, (c, bi)))
                    page.dirty = True
            started.update(owner.get(id(u)) for u in page.units)
            if kept_units == 0 and page.units:
                dropped.add(page.name)

        for r in rows:
            words = r.words
            report.words_before += words
            if r.choice == "omit":
                report.omitted += 1
            elif choice.get(r.number - 1) == "abridged":
                report.abridged += 1
                v = versions[r.number - 1]
                report.words_after += v.words_kept
            else:
                report.full += 1
                report.words_after += words
        report.dropped_files = len(dropped)

        progress("Updating the table of contents and title…", 0.8)
        omitted_chunks = {c for c, w in choice.items() if w == "omit"}

        def target_gone(href: str, base: str) -> bool:
            path, _, frag = href.partition("#")
            full = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)) if path else base
            if full in dropped:
                return True
            if frag:
                c = unit_chunk.get((full, frag))
                return c in omitted_chunks or (full, frag) in removed_ids
            return False

        for page in pages:
            if page.name not in dropped and _fix_links(page, target_gone):
                page.dirty = True

        ov = None
        try:
            if overlay:
                ov = _overlay(book, zin, opf_path, pages, dropped, chunks, rows, choice, versions,
                              bridge_els, report, progress)
            new_id = f"urn:uuid:{uuid.uuid4()}"
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.epub")
            page_by_name = {p.name: p for p in pages}
            outputs: list[tuple[zipfile.ZipInfo, bytes]] = []
            ncx_out = None
            for info in zin.infolist():
                name = info.filename
                if name == "mimetype" or name == opf_path:
                    continue
                data = zin.read(name)
                try:
                    if name in page_by_name and page_by_name[name].dirty:
                        data = etree.tostring(page_by_name[name].tree, xml_declaration=True, encoding="utf-8")
                    elif name.lower().endswith(".ncx"):
                        data = _edit_ncx(data, name, target_gone, new_id)
                        ncx_out = (name, data)
                    elif _is_nav(data, name):
                        data = _edit_nav(data, name, target_gone)
                except etree.XMLSyntaxError:
                    pass                                  # leave a file we can't parse as it was
                outputs.append((info, data))
            if ov is not None and report.upgraded and ncx_out:
                from .media_overlay import nav_from_ncx
                folder = posixpath.dirname(opf_path)
                ov.nav = posixpath.join(folder, "abridgeit-nav.xhtml") if folder else "abridgeit-nav.xhtml"
                ov.files[ov.nav] = nav_from_ncx(ncx_out[1], ncx_out[0], ov.nav, book.display_title)
            opf_data = zin.read(opf_path)
            try:
                opf_data = _edit_opf(opf_data, opf_path, dropped, new_id, ov)
            except etree.XMLSyntaxError:
                pass

            with zipfile.ZipFile(tmp, "w", allowZip64=True) as zout:
                zout.writestr(zipfile.ZipInfo("mimetype"), zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
                zout.writestr(zin.getinfo(opf_path), opf_data, compress_type=zipfile.ZIP_DEFLATED)
                for info, data in outputs:
                    zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
                if ov is not None:
                    for name, data in ov.files.items():
                        zout.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
                    for n, (name, path) in enumerate(ov.audio):
                        progress(f"Adding the audio ({n + 1} of {len(ov.audio)})…", 0.9 + 0.09 * n / len(ov.audio))
                        zout.write(path, name, compress_type=zipfile.ZIP_STORED)   # audio is compressed already
        finally:
            if ov is not None:
                ov.close()
    tmp.replace(out)
    progress("Done.", 1.0)
    return report


def can_sync(book: Book) -> tuple[bool, str]:
    """Whether an export can carry the audio, and why not."""
    timed = sum(1 for c in book.chapters() if book.store.alignment(c) is not None)
    if not timed:
        if not book.audio_files:
            return False, "This book has no audio."
        return False, "No chapter is matched to the audio yet (Match every chapter on the book page)."
    return True, f"{timed} chapter(s) have timing."


def _overlay(book, zin, opf_path, pages, dropped, chunks, rows, choice, versions, bridge_els, report, progress):
    """Wrap the kept, timed sentences of the edited pages in spans and make the SMIL files."""
    from . import media_overlay as mo
    version = etree.fromstring(zin.read(opf_path)).get("version", "2.0")
    report.upgraded = not version.startswith("3")
    ov = mo.Overlay(posixpath.dirname(opf_path))
    files = mo.AudioFiles(ov)
    chunk_chapter = {r.number - 1: r.chapter for r in rows if r.chapter is not None}
    times, bridges = mo.sentence_times(book, chunk_chapter, choice, versions, files,
                                       lambda m, f: progress(m, 0.82 + 0.06 * f))
    progress("Syncing the text with the audio…", 0.88)
    live = [p for p in pages if p.name not in dropped]
    for page in live:
        _tokenize(page, skip_class="abridgeit-bridge")
    alignments = {c: book.store.alignment(ch) for c, ch in chunk_chapter.items()}
    book_toks = []
    for i, chunk in enumerate(chunks):
        what = choice.get(i, "full")
        if what == "omit":
            continue
        v = versions.get(i) if what == "abridged" else None
        kept = v.kept_ids() if v else None
        al = alignments.get(i)
        ch = chunk_chapter.get(i)
        if al is not None:
            for s in al.sentences:
                if kept is None or s.id in kept:
                    book_toks += [(w.lower(), i, s.id) for w in WORD.findall(s.text)]
        elif ch is not None:
            for s in chapter_sentences(ch.path.read_text(encoding="utf-8")):
                if kept is None or s.id in kept:
                    book_toks += [(w.lower(), i, None) for w in WORD.findall(s.text)]
        else:
            for p in paragraphs(chunk.text):
                book_toks += [(w.lower(), i, None) for w in WORD.findall(p.text)]
    dom = [t for p in live for t in p.toks]
    _align(book_toks, dom)
    found: set[int] = set()
    for page in live:
        used_ids = {e.get("id") for e in page.tree.getroot().iter() if isinstance(e.tag, str) and e.get("id")}
        mine = [(el, key) for name, el, key in bridge_els if name == page.name]
        found |= {t.owner[0] for t in page.toks if t.owner and t.owner in times}
        if mo.build_page(page, times, bridges, mine, ov, used_ids):
            page.dirty = True
    report.synced = len(found)
    report.unsynced = [r.title for r in rows if r.choice != "omit" and r.number - 1 not in found and r.words > 20]
    report.audio_seconds = ov.seconds
    return ov


def _drop_unit(page: _Page, unit, removed_ids: set) -> None:
    for el in unit.iter():
        if isinstance(el.tag, str) and el.get("id"):
            removed_ids.add((page.name, el.get("id")))
    parent = unit.getparent()
    if unit is page.body or parent is None:
        for s in page.slots:                         # loose text in the body itself
            if s.unit is unit:
                if s.kind == "text":
                    s.el.text = None
                else:
                    s.el.tail = None
    else:
        _remove(unit)
        _prune_up(parent, page.body)
    page.dirty = True


def _fix_links(page: _Page, gone) -> bool:
    """Links into removed pages: a footnote marker whose notes are gone is removed; any other
    link keeps its text but stops being a link. Returns whether anything changed."""
    changed = False
    for a in _all(page.body, "a"):
        href = a.get("href", "")
        if not href or href.startswith(("http:", "https:", "mailto:")) or not gone(href, page.name):
            continue
        noteref = ("noteref" in _epub_type(a) or a.get("role") == "doc-noteref"
                   or re.fullmatch(r"\s*[\d*†‡§]+\s*", "".join(a.itertext()) or ""))
        if noteref:
            target = a.getparent() if _local(a.getparent()) == "sup" and len(a.getparent()) == 1 else a
            _remove(target)
        else:
            a.attrib.pop("href", None)
        changed = True
    return changed


def _is_nav(data: bytes, name: str) -> bool:
    return name.lower().endswith((".xhtml", ".html", ".htm")) and re.search(rb"epub:type=[\"']toc", data) is not None


def _edit_nav(data: bytes, name: str, gone) -> bytes:
    """Drop TOC entries for removed chapters (keeping a parent whose children stay) and page lists."""
    tree = etree.parse(io.BytesIO(data))
    root = tree.getroot()
    for nav in _all(root, "nav"):
        kind = _epub_type(nav)
        if "page-list" in kind:
            _remove(nav)
            continue
        if "toc" not in kind:
            continue
        for li in reversed(_all(nav, "li")):
            a = _child(li, "a")
            kids = _child(li, "ol")
            has_kids = kids is not None and len(kids)
            if a is not None and gone(a.get("href", ""), name) and not has_kids:
                _remove(li)
        for ol in _all(nav, "ol"):
            if not len(ol) and ol.getparent() is not None and ol.getparent() is not nav:
                _remove(ol)
    return etree.tostring(tree, xml_declaration=True, encoding="utf-8")


def _edit_ncx(data: bytes, name: str, gone, new_id: str) -> bytes:
    tree = etree.parse(io.BytesIO(data))
    root = tree.getroot()
    for pl in _all(root, "pageList"):
        _remove(pl)
    for np in reversed(_all(root, "navPoint")):
        content = _child(np, "content")
        has_kids = _child(np, "navPoint") is not None
        if content is not None and gone(content.get("src", ""), name) and not has_kids:
            _remove(np)
    for n, np in enumerate(_all(root, "navPoint"), start=1):
        if np.get("playOrder"):
            np.set("playOrder", str(n))
    for meta in _all(root, "meta"):
        if meta.get("name") == "dtb:uid":
            meta.set("content", new_id)
    return etree.tostring(tree, xml_declaration=True, encoding="utf-8")


def _edit_opf(data: bytes, opf_path: str, dropped: set[str], new_id: str, ov=None) -> bytes:
    tree = etree.parse(io.BytesIO(data))
    root = tree.getroot()
    title = next(iter(_all(root, "title")), None)
    if title is not None and title.text and "(Abridged)" not in title.text:
        title.text = title.text.strip() + " (Abridged)"
    uid = root.get("unique-identifier")
    for ident in _all(root, "identifier"):
        if ident.get("id") == uid or uid is None:
            ident.text = new_id
            break
    manifest = {i.get("id"): posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), i.get("href", "")))
                for i in _all(root, "item")}
    for ref in _all(root, "itemref"):
        if manifest.get(ref.get("idref")) in dropped:
            _remove(ref)
    if ov is not None and ov.smil:
        from .media_overlay import edit_opf
        edit_opf(root, opf_path, ov, root.get("version", "2.0"))
    return etree.tostring(tree, xml_declaration=True, encoding="utf-8")
