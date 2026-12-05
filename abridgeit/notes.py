"""Footnotes in EPUB chapters.

Publishers mark notes in different ways; the ones that matter here are notes on the same page as
the text that cites them (footnotes, or a chapter's own notes list). Narrators often read those
where they're cited. They're taken out of the running text when chapters are extracted:

    ... none exists.[^fn0009fn] ...            the reference, in the text
    [^fn0009fn]: Going through the many ...     the note, moved to the end of the chapter

so abridging, word counts and narration skip them, and matching can time each note where it's read.
References to notes on another page (a Notes section at the back, rarely narrated) lose their stray
numbers; that section stays its own chapter. Invisible elements and leftover "Footnote(s)"/"Notes"
headings are dropped.
"""
from __future__ import annotations

import posixpath
import re

from bs4 import BeautifulSoup, Tag

NOTE_TYPES = re.compile(r"\b(footnote|endnote|rearnote|note)\b")
NOTE_ROLES = {"doc-footnote", "doc-endnote"}
REF_ROLES = {"doc-noteref"}
MARKER = re.compile(r"^[\[(]?(\d{1,3}|[ivxlc]{1,6}|[a-z]|[*†‡§¶#]{1,3}\d{0,3})[\])]?\.?$", re.I)
SYMBOL = re.compile(r"^[\[(]?[*†‡§¶#]{1,3}\d{0,3}[\])]?$")       # cites a footnote, not a numbered endnote
LINKS_PER_WORD = 1 / 20      # more number links than this: a contents or index page, left alone
NOTE_HEADINGS = re.compile(r"^(foot|end)?notes?$", re.I)
BLOCKS = ["p", "li", "aside", "div", "dd", "section"]
REF_PATTERN = re.compile(r"\[\^([\w.-]+)\]")
NOTE_LINE = re.compile(r"^\[\^([\w.-]+)\]:\s*(.*)$")


def strip_refs(text: str) -> str:
    """Text without its [^id] note references."""
    return REF_PATTERN.sub("", text)


def _hidden(el: Tag) -> bool:
    style = (el.get("style") or "").replace(" ", "").lower()
    return el.has_attr("hidden") or "visibility:hidden" in style or "display:none" in style


def _key(note_id: str) -> str:
    return re.sub(r"[^\w.-]", "", note_id) or "n"


def _is_marker_link(a: Tag) -> bool:
    text = a.get_text(strip=True)
    role = a.get("role", "")
    etype = a.get("epub:type", "")
    return role in REF_ROLES or "noteref" in etype or bool(text and MARKER.match(text))


HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def _is_citation(a: Tag) -> bool:
    """A link into a bibliography (a year, an author): part of the sentence, not a note."""
    if a.get("role") == "doc-biblioref" or "biblioref" in a.get("epub:type", ""):
        return True
    return False


def _in_bibliography(el: Tag) -> bool:
    return any(p.get("role") == "doc-bibliography" or "bibliography" in p.get("epub:type", "")
               for p in el.parents if isinstance(p, Tag))


def _starts_block(a: Tag) -> bool:
    """The link is the first thing in its paragraph or list item: a note's own number, not a citation."""
    block = a.find_parent(["p", "li", "dd", "div"])
    if block is None:
        return False
    before = ""
    for el in block.descendants:
        if el is a:
            break
        if isinstance(el, str):
            before += el
    return not before.strip()


def _note_block(target: Tag) -> Tag:
    """The whole note a link points to: the target itself if it's a block, else its block."""
    if target.name in BLOCKS and target.name != "section":
        return target
    block = target.find_parent(["p", "li", "aside", "dd", "div"])
    return block or target


def _text_of_note(block: Tag) -> str:
    for a in block.find_all("a"):                       # the back-link (↩, "1", "i", "*") to the text
        if a.get("role") == "doc-backlink" or "backlink" in a.get("epub:type", "") \
                or "backlink" in " ".join(a.get("class", [])) or MARKER.match(a.get_text(strip=True) or "x y"):
            a.decompose()
    for br in block.find_all("br"):
        br.replace_with(" ")
    text = re.sub(r"\s+", " ", block.get_text(" ")).strip()
    return re.sub(r"\s*[⏎↩↑]+\s*$", "", text).strip(" .") + "."


def elsewhere(pages: dict[str, BeautifulSoup]) -> None:
    """Bring footnotes kept in a file of their own (cited by a symbol: *, *12, †) to the end of the page that
    cites them, so they're that page's notes. Numbered notes at the back of a book stay there."""
    moves: list[tuple[str, str, Tag, Tag]] = []         # (page, its note id, the link, the note)
    for page, soup in pages.items():
        for a in soup.find_all("a", href=True):
            if not SYMBOL.match(a.get_text(strip=True)) or _is_citation(a) or _starts_block(a):
                continue
            path, _, frag = a["href"].partition("#")
            if not path or not frag or ":" in path:
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(page), path))
            el = pages[target].find(id=frag) if target != page and target in pages else None
            if el is None or el.name in HEADINGS or el.find(HEADINGS) is not None:
                continue
            block = _note_block(el)
            if block.name in ("p", "li", "aside", "dd") and re.match(r"[\[(]?[*†‡§¶#]", block.get_text(" ", strip=True)):
                moves.append((page, frag, a, block))
    if len({id(m[3]) for m in moves}) < len(moves):     # one note cited from several places: leave them all
        return
    for page, frag, a, block in moves:
        soup = pages[page]
        mark = block.find(string=lambda s: s.strip())
        if SYMBOL.match(mark.strip()):
            mark.replace_with("")
        for back in block.find_all("a", href=True):     # "Return to text."
            if posixpath.basename(back["href"].partition("#")[0]) == posixpath.basename(page):
                back.decompose()
        note = block.extract()
        note.attrs = {"id": f"{frag}-fn"}
        a["href"] = f"#{frag}-fn"
        (soup.body or soup).append(note)


def extract(soup: BeautifulSoup, file_path: str) -> int:
    """Turn the page's notes into [^id] references and [^id]: paragraphs at its end. Returns how many."""
    for el in soup.find_all(True):
        if el.parent is not None and _hidden(el):
            el.decompose()
    base = posixpath.basename(file_path)
    ids = {el.get("id"): el for el in soup.find_all(id=True)}

    order_of = {id(el): n for n, el in enumerate(soup.find_all(True))}
    notes: dict[str, Tag] = {}                          # note id -> its block
    refs: list[tuple[Tag, str]] = []                    # (reference link, note id)
    words = len((soup.body or soup).get_text(" ").split()) or 1
    markers = [a for a in soup.find_all("a", href=True) if _is_marker_link(a)]
    if len(markers) >= 10 and len(markers) > words * LINKS_PER_WORD:
        return 0                                        # a contents or index page: its numbers are the point
    for a in markers:
        if a.decomposed:
            continue                                    # inside a link already taken out (nested links)
        if a.find_parent("nav") is not None or _is_citation(a):
            continue                                    # page lists, and citations of a reference list
        if a.get("role") == "doc-backlink" or re.search(r"backlink|rearnote|endnote", a.get("epub:type", "")):
            continue
        if _starts_block(a):
            continue                                    # a note's own number, linking back to the text
        path, _, frag = a["href"].partition("#")
        if not frag:
            continue
        same_page = not path or posixpath.basename(path) == base
        if same_page and frag in ids:
            block = _note_block(ids[frag])
            if _in_bibliography(block):
                continue
            if (block is a or block.name in HEADINGS or block.find(HEADINGS) is not None
                    or a in block.find_all("a") or order_of.get(id(block), 0) < order_of.get(id(a), 0)):
                continue                                # a heading, the link's own paragraph, or earlier on
            if not block.get_text(strip=True):
                continue
            notes.setdefault(frag, block)
            refs.append((a, frag))
        elif not same_page:
            # a reference to a Notes section elsewhere: drop the number from the running text (not from
            # index entries or tables, whose numbers are the point)
            explicit = a.get("role") in REF_ROLES or "noteref" in a.get("epub:type", "")
            in_sup = a.parent is not None and a.parent.name == "sup"
            if explicit or in_sup or a.find_parent(["li", "td", "th", "dd"]) is None:
                (a.parent if in_sup and len(a.parent.contents) == 1 else a).decompose()

    # notes marked as such but cited from another page (or not at all) on a page with text: footnotes too
    for el in soup.find_all(True):
        if el.get("role") in NOTE_ROLES or ("epub:type" in el.attrs and NOTE_TYPES.search(el["epub:type"])
                                            and el.name in ("p", "li", "aside", "div")):
            nid = el.get("id")
            if nid and nid not in notes and not any(r[1] == nid for r in refs) and el.get("role") in NOTE_ROLES:
                notes[nid] = el

    if not notes:
        return 0
    # a note that's also the back-link target of its reference: make sure reference links are not notes
    blocks = {id(b) for b in notes.values()}
    texts = {}
    order = []
    for nid, block in notes.items():
        if block.parent is None:
            continue
        if any(id(p) in blocks for p in block.parents):
            continue                                    # nested inside another note's block
        texts[nid] = _text_of_note(block)
        order.append(nid)
    # references: [^id] in the text
    for a, nid in refs:
        if nid in texts and a.parent is not None:
            holder = a.parent if a.parent.name == "sup" and len(a.parent.contents) == 1 else a
            holder.replace_with(f"[^{_key(nid)}]")
    # notes: out of the text, to the end of the page; then tidy what held them
    containers = []
    for nid in order:
        block = notes[nid]
        if block.parent is not None:
            containers.append(block.parent)
            block.decompose()
    for c in containers:
        _prune(c)
    root = soup.body or soup
    for nid in order:
        p = soup.new_tag("p")
        p.string = f"[^{_key(nid)}]: {texts[nid]}"
        root.append(p)
    return len(order)


def _prune(el: Tag | None) -> None:
    """Remove containers the notes left empty, and a "Footnote(s)"/"Notes" heading just before them."""
    while el is not None and el.name not in ("body", "html", "[document]") and el.parent is not None:
        if el.get_text(strip=True) and not NOTE_HEADINGS.match(el.get_text(strip=True)):
            break
        parent = el.parent
        heading = el.find_previous_sibling(lambda t: isinstance(t, Tag))
        el.decompose()
        if heading is not None and NOTE_HEADINGS.match(heading.get_text(strip=True) or ""):
            heading.decompose()                     # "Notes" announcing the list that just went
        el = parent
    # headings that now only announce notes that have moved
    for h in (el.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p"]) if el is not None else []):
        text = h.get_text(strip=True)
        if NOTE_HEADINGS.match(text or "") and not h.find_next_sibling(lambda t: isinstance(t, Tag) and t.get_text(strip=True)):
            h.decompose()
