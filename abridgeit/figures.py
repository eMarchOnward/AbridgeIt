"""Pictures and section breaks in the chapters, for the reader.

Chapter text is extracted without them, and sentence numbers (which timing, versions and reading places use)
come from that text, so they're kept apart: each is placed before a paragraph (by its index, as
textprep.paragraphs numbers them). They're found by reading the EPUB again in figures mode, which marks
where each picture and rule was; a chapter gets them only if its text comes out exactly as its chapter file
has it, so a chapter extracted differently, or edited, is left without rather than given them in the wrong
places. Text ornaments ("* * *") come from the chapter file itself.

A picture is a divider if the book uses it again and again, or it's a thin strip: Jungle of Stone's
43×13 ornament appears 43 times; photos, maps and figures appear once.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .library import Book, Chapter

VERSION = 1
REUSED = 3              # used this often: a divider (if it isn't large)
THIN = 60               # pixels tall, at most, for a divider used only once or twice…
STRIP = 5               # …or this many times wider than tall


@dataclass
class Figure:
    para: int           # the paragraph it comes before (the number of text paragraphs: after the last)
    kind: str           # "divider" or "picture"
    src: str = ""       # path inside the EPUB ("" for a rule or a text ornament)
    text: str = ""      # a text ornament ("* * *"), or a picture's alt text
    width: int = 0
    height: int = 0


def image_size(data: bytes) -> tuple[int, int]:
    """(width, height) of a PNG, GIF or JPEG, read from its header; (0, 0) if unknown."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                length = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + length
    except struct.error:
        pass
    return 0, 0


def is_divider(uses: int, width: int, height: int) -> bool:
    if not width or not height:
        return uses >= REUSED
    thin = height <= THIN or width >= STRIP * height
    return thin or (uses >= REUSED and height <= 200)


def _signature(book: Book) -> str:
    epub = Path(book.epub)
    st = epub.stat()
    files = [(c.path.name, c.path.stat().st_size) for c in book.chapters()]
    return json.dumps([VERSION, str(epub), st.st_size, int(st.st_mtime), bool(book.divided), files])


def chapter_figures(book: Book) -> dict[str, list[Figure]]:
    """{chapter file stem: its figures}, worked out once and kept with the book's AbridgeIt data."""
    if not book.epub:
        return {}
    cache = book.store.root / "figures.json"
    try:
        sig = _signature(book)
    except OSError:
        return {}
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("sig") == sig:
            return {k: [Figure(**f) for f in v] for k, v in saved["chapters"].items()}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    found = _find(book)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"sig": sig, "chapters": {k: [asdict(f) for f in v] for k, v in found.items()}}),
                     encoding="utf-8")
    return found


def _find(book: Book) -> dict[str, list[Figure]]:
    from .epub import FIGURE, read_chunks
    from .textprep import paragraphs_and_marks
    listed: list[tuple[str, str]] = []
    chunks = read_chunks(book.epub, bool(book.divided), figures=listed)
    if sum(c.text.count(FIGURE) for c in chunks) != len(listed):
        listed = []                          # markers lost somewhere: don't guess which picture is which
    uses: dict[str, int] = {}
    for src, _ in listed:
        uses[src] = uses.get(src, 0) + 1
    sizes: dict[str, tuple[int, int]] = {}
    with zipfile.ZipFile(book.epub) as zf:
        names = set(zf.namelist())
        for src in uses:
            if src and src in names:
                sizes[src] = image_size(zf.read(src)[:65536])
    by_number = {int(c.number): c for c in book.chapters() if c.number.isdigit()}
    out: dict[str, list[Figure]] = {}
    at = 0                                   # index into `listed` of the next chunk's first marker
    for i, chunk in enumerate(chunks, start=1):
        n_marks = chunk.text.count(FIGURE)
        mine, at = listed[at:at + n_marks], at + n_marks
        ch = by_number.get(i)
        if ch is None:
            continue
        try:
            md = ch.path.read_text(encoding="utf-8")
        except OSError:
            continue
        theirs, marks = paragraphs_and_marks(chunk.text)
        ours, own_marks = paragraphs_and_marks(md)
        figs: list[Figure] = []
        where = _line_up([_plain(p.text) for p in theirs], [_plain(p.text) for p in ours])
        if where is not None and len(mine) == n_marks:
            pics = iter(mine)
            for para, mark in marks:
                if not mark.startswith(FIGURE):
                    continue
                src, alt = next(pics)
                if mark != FIGURE:
                    continue                                   # inside a line of text
                if not src:
                    figs.append(Figure(where[para], "divider"))
                    continue
                w, h = sizes.get(src, (0, 0))
                kind = "divider" if is_divider(uses[src], w, h) else "picture"
                figs.append(Figure(where[para], kind, src, alt, w, h))
        # text ornaments are in the chapter file itself (and so in the extraction: take them once)
        figs += [Figure(para, "divider", text=mark) for para, mark in own_marks if not mark.startswith(FIGURE)]
        figs.sort(key=lambda f: f.para)
        if figs:
            out[ch.path.stem] = figs
    return out


def _line_up(theirs: list[str], ours: list[str]) -> list[int] | None:
    """For each paragraph index of the fresh extraction (and one past the end), the chapter file's index of
    the same place; None if the two texts differ by more than a paragraph or two (a title line the chapter
    file was given, say), since then there's no telling where things go."""
    from difflib import SequenceMatcher
    sm = SequenceMatcher(None, theirs, ours, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    matched = sum(b.size for b in blocks)
    if matched < max(len(theirs), len(ours)) - 2:
        return None
    to: dict[int, int] = {}
    for b in blocks:
        for k in range(b.size):
            to[b.a + k] = b.b + k
    out, nxt = [len(ours)] * (len(theirs) + 1), len(ours)
    for i in range(len(theirs) - 1, -1, -1):      # an unmatched paragraph: the place of the next matched one
        nxt = to.get(i, nxt)
        out[i] = nxt
    return out


def _plain(text: str) -> str:
    """Paragraph text to compare: a picture's alt text ("[IMAGE: …]") and spacing don't count."""
    return " ".join(re.sub(r"\[IMAGE:[^\]]*\]", "", text).split())


def insert(blocks: list, paras: list[int | None], figs: list[Figure], kept: set[int] | None) -> list:
    """The reader's blocks with the figures put in. paras: each block's paragraph index (None for bridges and
    notes). kept: the paragraphs an abridged version keeps (None: the full chapter, where everything shows).

    In an abridged chapter a divider always stays, since the text after it is a new section even when the
    text right next to it was cut; but never two in a row, none before the first or after the last of the
    kept text, and none beside a heading (it already marks the section). A picture stays only if the
    paragraph before or after it is kept: with both gone it would illustrate nothing that's there."""
    if not figs:
        return blocks
    end = next((i for i, b in enumerate(blocks) if b[0] in ("notes_heading", "note")), len(blocks))
    at: dict[int, list] = {}
    for f in figs:
        if f.kind == "picture" and kept is not None and f.para - 1 not in kept and f.para not in kept:
            continue
        i = next((k for k in range(end) if paras[k] is not None and paras[k] >= f.para), end)
        block = ("picture", [(None, f.src)]) if f.kind == "picture" else             ("divider", [(None, "image:" + f.src if f.src else f.text)])
        at.setdefault(i, []).append(block)
    out = []
    for i, b in enumerate(blocks):
        out += at.get(i, [])
        out.append(b)
    out += at.get(len(blocks), [])
    if kept is None:
        return out
    text = {"para", "bridge"}
    tidy = []
    for i, b in enumerate(out):
        if b[0] != "divider":
            tidy.append(b)
            continue
        before = any(x[0] in text for x in tidy)
        after = any(x[0] in text for x in out[i + 1:])
        prev = tidy[-1][0] if tidy else None
        nxt = out[i + 1][0] if i + 1 < len(out) else None
        if before and after and prev not in ("divider", "heading") and nxt != "heading":
            tidy.append(b)
    return tidy


def for_chapter(book: Book, ch: Chapter) -> list[Figure]:
    try:
        return chapter_figures(book).get(ch.path.stem, [])
    except Exception:                       # a damaged EPUB mustn't stop the chapter from opening
        return []


def image_data(book: Book, src: str) -> bytes | None:
    try:
        with zipfile.ZipFile(book.epub) as zf:
            return zf.read(src)
    except (OSError, KeyError, zipfile.BadZipFile, TypeError):
        return None
