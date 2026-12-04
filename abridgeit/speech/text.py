""".txt/.md files (or a folder of them) -> Book, splitting chapters at '#' headings."""

import json
import re
from pathlib import Path

from .model import Book, Chapter
from .textnorm import normalize, normalize_title

TEXT_SUFFIXES = (".txt", ".md")
COVER_NAMES = ("cover.png", "cover.jpg", "cover.jpeg")
BOOK_INFO = "book.json"

_HEADING = re.compile(r"^(#{1,6})\s*(.*?)\s*#*\s*$")
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_RULE = re.compile(r"^([-*_])(\s*\1){2,}$")
_HEADER_LINE = re.compile(r"^(Title|Author):\s*(.*)$")
_NUMBER_PREFIX = re.compile(r"^\d+[\s._-]+")
_SHOUTING = re.compile(r"\b[A-Z][A-Z'’-]*\s+[A-Z][A-Z'’-]*\s+[A-Z][A-Z'’-]*\b")


def sentence_case(sentence: str) -> str:
    """A sentence written in capitals (three capitalised words in a row) in sentence case, which the
    voices read naturally rather than as letters or with shouting emphasis. Other sentences as they are."""
    sentence = " ".join(sentence.split())
    if not _SHOUTING.search(sentence):
        return sentence
    return sentence[:1].upper() + sentence[1:].lower()


def ensure_punkt() -> None:
    """NLTK's sentence splitter data, downloaded the first time it's needed."""
    import nltk
    for name in ("punkt", "punkt_tab"):
        try:
            nltk.data.find(f"tokenizers/{name}")
        except LookupError:
            nltk.download(name, quiet=True)


def clean_text(text: str) -> str:
    """Strip markdown/HTML syntax, then rewrite symbols, abbreviations, etc. for reading aloud."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[\^[^\]]*\]", "", text)                   # footnote refs
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # links
    text = re.sub(r"<[^>]+>", "", text)                        # html tags
    text = re.sub(r"`([^`]*)`", r"\1", text)                   # inline code
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)            # bold
    text = re.sub(r"(?<!\w)([*_])(.+?)\1(?!\w)", r"\2", text)  # italics
    text = text.replace("*", "").replace("|", ", ")
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"[‘’]", "'", text)
    text = text.replace("--", ", ")
    return normalize(re.sub(r"\s+", " ", text).strip())


def parse_text(text: str, default_title: str) -> tuple[str | None, str | None, list[Chapter]]:
    """Split .txt/.md content into chapters at '#' headings.

    Returns (title, author, chapters); title/author come from optional
    'Title:' / 'Author:' lines at the top of the file.
    """
    lines = text.splitlines()
    meta = {}
    while lines and len(meta) < 2 and (m := _HEADER_LINE.match(lines[0].strip())):
        meta[m.group(1)] = m.group(2).strip()
        lines.pop(0)

    chapters: list[Chapter] = []
    buf: list[str] = []
    in_code = False

    def flush():
        if not buf:
            return
        para = clean_text(" ".join(buf))
        buf.clear()
        if any(c.isalnum() for c in para):
            if not chapters:
                chapters.append(Chapter(default_title))
            chapters[-1].paragraphs.append(para)

    for raw in lines:
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            flush()
            in_code = not in_code
            continue
        if in_code:
            continue
        if m := _HEADING.match(line):
            flush()
            title = normalize_title(clean_text(m.group(2))) or default_title
            if chapters and not chapters[-1].paragraphs:
                # e.g. "# Part One" directly followed by "## Chapter 1"
                chapters[-1].title += f". {title}"
            else:
                chapters.append(Chapter(title))
            continue
        if not line or _RULE.match(line):
            flush()
            continue
        line = re.sub(r"^(>\s*)+", "", line)
        if _LIST_ITEM.match(line):
            flush()
            buf.append(_LIST_ITEM.sub("", line))
            flush()
            continue
        buf.append(line)
    flush()

    chapters = [c for c in chapters if c.paragraphs]
    return meta.get("Title"), meta.get("Author"), chapters


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def text_files(folder: Path) -> list[Path]:
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES),
                  key=_natural_key)


def load_book(path: Path) -> Book:
    """Load a .txt/.md file, or a folder of them (one or more chapters per file)."""
    path = Path(path)
    if path.is_dir():
        files = text_files(path)
        if not files:
            raise ValueError(f"No .txt or .md files in {path}")
        title, author = path.name, ""
        info_file = path / BOOK_INFO
        info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
        skip = set(info.get("not_narrated") or [])   # chapter files marked "don't narrate" (NarrateIt)
        files = [f for f in files if f.name not in skip]
        if not files:
            raise ValueError(f"Every chapter of {path.name} is marked \"don't narrate\"")
        chapters = []
        for i, f in enumerate(files):
            t, a, chs = parse_text(f.read_text(encoding="utf-8"), _NUMBER_PREFIX.sub("", f.stem))
            if i == 0:
                title, author = t or title, a or author
            chapters += chs
        cover = next((path / n for n in COVER_NAMES if (path / n).exists()), None)
        return Book(path.name, info.get("title") or title, info.get("author") or author, chapters, cover)

    t, a, chapters = parse_text(path.read_text(encoding="utf-8"), path.stem)
    cover = next((c for c in (path.with_suffix(".png"), path.with_suffix(".jpg")) if c.exists()), None)
    # A chapter file inside a book folder takes the folder's title, author and cover
    folder = path.parent
    info_file = folder / BOOK_INFO
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
    cover = cover or next((folder / n for n in COVER_NAMES if (folder / n).exists()), None)
    siblings = text_files(folder)
    track = (siblings.index(path) + 1, len(siblings)) if path in siblings else None
    return Book(path.stem, info.get("title") or t or path.stem, info.get("author") or a or "",
                chapters, cover, track)
