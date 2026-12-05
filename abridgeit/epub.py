"""EPUB metadata and chapter extraction.

Chapters are split at table-of-contents entries (top two levels). Each
chapter is written as Markdown to `chapters/NN Title.md`. Tiny chunks, such as
"Part One" title pages, are merged into the chapter that follows. A book whose chapters come out far
too long can be divided further (divided=True; see divide.py).
"""
from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup, Comment

from . import _epub2md as e2m
from . import divide, notes

TOC_MAX_DEPTH = 2
MIN_CHAPTER_WORDS = 60
_BREAK = "@@ABRIDGEIT_BREAK_{}@@"
_SYMBOL_LINK = re.compile(rb"<a\s[^>]*href=[\"'][^\"'#]+#[^>]*>\s*(?:<(?:sup|span|em|i|b)\b[^>]*>\s*)*"
                          rb"(?:[*]|\xe2\x80[\xa0\xa1]|&#8224;|&dagger;)")       # a link reading * or †, to another page
_BREAK_RE = re.compile(r"@@ABRIDGEIT_BREAK_(\d+)@@")
PAGES = (".html", ".htm", ".xhtml", ".xml")   # what a spine page can end with (some publishers use .xml)
FIGURE = "⟦⟧"      # where a picture or rule was, in figures mode: no word characters, so word counts
                            # (and so how chapters are split and merged) are the same as without it


def epub_metadata(epub_path: Path) -> tuple[str, str]:
    """(title, author) from the EPUB's OPF; empty strings when missing."""
    return e2m.get_epub_metadata(str(epub_path))


def word_count(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text))


def sanitize_filename(name: str, max_len: int = 100) -> str:
    return e2m.sanitize_filename(name)[:max_len].strip()


@dataclass
class _Chunk:
    title: str
    text: str


def _mark_toc_targets(soup: BeautifulSoup, entries: list[tuple[int, str]], sentinel: str = _BREAK) -> None:
    """Insert a break sentinel before each TOC target (heading if the anchor sits in one)."""
    for index, fragment in entries:
        target = soup.find(id=fragment) or soup.find(attrs={"name": fragment})
        if not target:
            continue
        marker = soup.new_tag("p")
        marker.string = sentinel.format(index)
        if target.name in ("body", "html"):       # the page itself (Calibre puts ids on <body>): at its start
            body = soup.body or target
            body.insert(0, marker)
            continue
        heading = target.find_parent(list(e2m.HEADING_TAGS))
        target = heading or target
        target.insert_before(marker)


def _first_heading(text: str) -> str:
    m = re.search(r"^#{1,6} (.+)$", text, re.MULTILINE)
    if m:
        return m.group(1).strip()
    words = text.split()
    return " ".join(words[:6]) if words else "Untitled"


def _contents_page(zf: zipfile.ZipFile, spine: list[str]) -> list[dict]:
    """Entries of the book's own printed contents page, for when the EPUB's table of contents is incomplete."""
    best: list[dict] = []
    for file_path in spine[: max(6, len(spine) // 5)]:
        try:
            soup = BeautifulSoup(zf.read(file_path), "html.parser")
        except KeyError:
            continue
        links, linked = {}, 0
        for a in soup.find_all("a", href=True):
            path, _, fragment = a["href"].partition("#")
            text = re.sub(r"\s+", " ", a.get_text(" ")).strip()
            if not path or ":" in path or not re.search(r"[A-Za-z]{2}", text):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(file_path), path))
            if target in spine and target != posixpath.normpath(file_path):
                links.setdefault((target, fragment), {"path": target, "fragment": fragment, "title": text})
                linked += word_count(text)
        if len(links) >= 5 and linked > word_count(soup.get_text(" ")) / 2 and len(links) > len(best):
            best = list(links.values())
    return best


def _mark_scenes(soup: BeautifulSoup) -> None:
    """Leave a mark at each empty paragraph or rule: a scene break, unless the book spaces every paragraph."""
    for el in soup.find_all(["p", "hr"]):
        if el.name == "p" and (re.search(r"\w", el.get_text()) or el.find(["img", "svg", "image", "math"])
                               or el.find_parent(["table", "li"])):
            continue
        marker = soup.new_tag("p")
        marker.string = divide.SCENE
        el.insert_after(marker)


def book_chunks(book) -> list[_Chunk]:
    """The book's chapters as they were extracted."""
    return read_chunks(book.epub, bool(getattr(book, "divided", False)))


def _mark_figures(soup: BeautifulSoup, page: str, found: list[tuple[str, str]]) -> None:
    """Put FIGURE where each picture and rule is, and note (zip path or "" for a rule, alt text) in order."""
    for el in soup.find_all(["img", "image", "hr"]):
        if el.name == "hr":
            found.append(("", ""))
            marker = soup.new_tag("p")
            marker.string = FIGURE
            el.replace_with(marker)
            continue
        src = el.get("src") or el.get("xlink:href") or el.get("href") or ""
        if not src or src.startswith("data:"):
            continue
        path = posixpath.normpath(posixpath.join(posixpath.dirname(page), src.split("#")[0]))
        found.append((path, (el.get("alt") or "").strip()))
        target = el.find_parent("svg") if el.name == "image" else el
        (target or el).replace_with(FIGURE)


def read_chunks(epub_path: Path, divided: bool = False, figures: list | None = None) -> list[_Chunk]:
    """The EPUB's chapters as Markdown. With `figures` (a list), pictures and rules are marked with FIGURE in
    the text and listed in it, in the same order: (path in the EPUB, or "" for a rule; alt text)."""
    with zipfile.ZipFile(epub_path) as zf:
        opf_path = e2m.get_epub_rootfile(zf)
        spine, toc_path = e2m.parse_opf(zf, opf_path)
        entries = [t for t in e2m.parse_toc_entries(zf, toc_path) if t.get("path")]
        toc = [t for t in entries if t.get("depth", 1) <= TOC_MAX_DEPTH]
        deep = [t for t in entries if t.get("depth", 1) > TOC_MAX_DEPTH] if divided else []
        if divided:
            deep += _contents_page(zf, [posixpath.normpath(x) for x in spine])

        by_file: dict[str, list[tuple[int, str]]] = {}
        file_starts: dict[str, int] = {}
        for i, entry in enumerate(toc):
            path = posixpath.normpath(entry["path"])
            if entry.get("fragment"):
                by_file.setdefault(path, []).append((i, entry["fragment"]))
            else:
                file_starts.setdefault(path, i)

        deep_in: dict[str, list[tuple[int, str]]] = {}
        for i, entry in enumerate(deep):
            deep_in.setdefault(posixpath.normpath(entry["path"]), []).append((i, entry.get("fragment") or ""))

        # footnotes in a file of their own: rare, so every page is read at once only if a link looks like one
        raw = {}
        for x in spine:
            if x.lower().endswith(PAGES):
                try:
                    raw[posixpath.normpath(x)] = zf.read(x)
                except KeyError:
                    pass
        pages: dict[str, BeautifulSoup] = {}
        if any(_SYMBOL_LINK.search(r) for r in raw.values()):
            pages = {k: BeautifulSoup(r, "html.parser") for k, r in raw.items()}
            notes.elsewhere(pages)

        stream: list[str] = []
        for n, file_path in enumerate(spine):
            if not file_path.lower().endswith(PAGES):
                continue
            norm = posixpath.normpath(file_path)
            if norm not in raw:
                continue
            soup = pages.get(norm) or BeautifulSoup(raw[norm], "html.parser")
            for tag in soup(["script", "style", "title", "meta", "noscript"]):
                tag.decompose()
            for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
                comment.extract()                          # <!-- ... -->, sometimes old markup left in
            if divided:
                # files that a conversion tool cut for size aren't chapters
                cut = "_split_" in norm and soup.find(list(e2m.HEADING_TAGS)) is None
                _mark_scenes(soup)
                _mark_toc_targets(soup, [x for x in deep_in.get(norm, []) if x[1]], divide.DEEP)
                stream += [divide.DEEP.format(i) for i, fragment in deep_in.get(norm, []) if not fragment]
            _mark_toc_targets(soup, by_file.get(norm, []))
            notes.extract(soup, file_path)                 # footnotes -> [^id] references and notes
            if norm in file_starts:
                stream.append(_BREAK.format(file_starts[norm]))
            elif divided and stream and not cut:
                stream.append(divide.FILE)
            if norm not in file_starts and not toc:
                # No usable TOC: every spine file is its own chapter.
                stream.append(_BREAK.format(f"9{n:05d}"))
            if figures is not None:
                _mark_figures(soup, file_path, figures)
            text = e2m.get_clean_text(soup)
            if text.strip():
                stream.append(text)

    full = "\n\n".join(stream)
    pieces = _BREAK_RE.split(full)
    chunks: list[_Chunk] = []
    if pieces[0].strip():
        chunks.append(_Chunk(_first_heading(pieces[0]), pieces[0]))
    for idx, body in zip(pieces[1::2], pieces[2::2]):
        i = int(idx)
        title = toc[i]["title"] if i < len(toc) and toc[i].get("title") else _first_heading(body)
        chunks.append(_Chunk(title, body))
    return _merge_tiny(divide.divide(chunks, deep, _Chunk) if divided else chunks)


def _merge_tiny(chunks: list[_Chunk]) -> list[_Chunk]:
    out: list[_Chunk] = []
    carry = ""
    for i, ch in enumerate(chunks):
        text = (carry + "\n\n" + ch.text) if carry else ch.text
        if word_count(text) < MIN_CHAPTER_WORDS and i < len(chunks) - 1:
            carry = text
            continue
        out.append(_Chunk(ch.title, text))
        carry = ""
    return [c for c in out if c.text.strip()]


def _tidy(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    return text + "\n"


def extract_chapters(epub_path: Path, out_dir: Path, divided: bool = False) -> list[Path]:
    """Write one Markdown file per chapter into out_dir (which must be empty or absent)."""
    chunks = read_chunks(epub_path, divided)
    out_dir.mkdir(parents=True, exist_ok=True)
    pad = max(2, len(str(len(chunks))))
    written = []
    for n, ch in enumerate(chunks, start=1):
        body = _tidy(ch.text)
        if not body.lstrip().startswith("#"):
            body = f"# {ch.title}\n\n{body}"
        name = f"{n:0{pad}d} {sanitize_filename(ch.title) or 'Chapter'}.md"
        path = out_dir / name
        path.write_text(body, encoding="utf-8")
        written.append(path)
    return written
