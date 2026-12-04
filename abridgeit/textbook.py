"""Books from .txt and .md files (or a folder of them), for books with no EPUB: their chapters are the
text split at '#' headings, as NarrateIt split them, kept as Markdown like an EPUB's chapters.

    TEXT_EXTS                      the files that count as a book's text
    is_text(path)                  a .txt/.md file
    text_files(folder)             the .txt/.md files in a folder, in natural order
    read_source(path)              (title, author, [(chapter title, Markdown)]) from a file or folder
    write_chapters(chapters, dir)  one Markdown file per chapter, named as an EPUB's are
    apparatus_reason(path)         why a chapter is probably front or back matter ("" if it isn't)

A file may start with 'Title:' and 'Author:' lines. A folder's first file gives the title and author
(else the folder's name, as 'Author - Title'); a file without a heading is one chapter named after the
file. '# Part One' straight after by '## Chapter 1' is one chapter, "Part One. Chapter 1".
"""
from __future__ import annotations

import re
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown"}

_HEADING = re.compile(r"^(#{1,6})\s*(.*?)\s*#*\s*$")
_HEADER_LINE = re.compile(r"^(Title|Author):\s*(.*)$", re.IGNORECASE)
_NUMBER_PREFIX = re.compile(r"^\d+[\s._-]+")
_FENCE = ("```", "~~~")


def is_text(path: Path) -> bool:
    return path.suffix.lower() in TEXT_EXTS


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def text_files(folder: Path) -> list[Path]:
    return sorted((p for p in folder.iterdir() if p.is_file() and is_text(p)), key=_natural_key)


def _read(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def split_text(text: str, default_title: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(title, author, [(chapter title, Markdown)]) from one file's text."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta: dict[str, str] = {}
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and len(meta) < 2 and (m := _HEADER_LINE.match(lines[0].strip())):
        meta[m.group(1).capitalize()] = m.group(2).strip()
        lines.pop(0)

    chapters: list[list] = []          # [title, heading lines, body lines, its last heading's level]
    in_code = False
    for line in lines:
        s = line.strip()
        if s.startswith(_FENCE):
            in_code = not in_code
        m = None if in_code else _HEADING.match(s)
        if m and m.group(2):
            title, level = m.group(2).strip("*_ ").strip(), len(m.group(1))
            if chapters and not any(b.strip() for b in chapters[-1][2]) and level > chapters[-1][3]:
                chapters[-1][0] += f". {title}"          # "# Part One" then "## Chapter 1": one chapter
                chapters[-1][1].append(line)
                chapters[-1][3] = level
            else:
                chapters.append([title, [line], [], level])
            continue
        if not chapters:
            if not s:
                continue
            chapters.append([default_title, [], [], 0])
        chapters[-1][2].append(line)

    out = []
    for title, heads, body, _ in chapters:
        body_text = "\n".join(body).strip()
        if not re.search(r"\w", body_text):
            continue
        heading = "\n\n".join(h.strip() for h in heads) if heads else f"# {title}"
        out.append((title, f"{heading}\n\n{body_text}\n"))
    return meta.get("Title", ""), meta.get("Author", ""), out


def _from_name(name: str) -> tuple[str, str]:
    """'Author - Title' (a folder's name, as books are often kept)."""
    if " - " in name:
        left, right = name.split(" - ", 1)
        return right.strip(), left.strip()
    return name.strip(), ""


def read_source(path: Path) -> tuple[str, str, list[tuple[str, str]]]:
    """A .txt/.md file, or a folder of them, as (title, author, chapters)."""
    path = Path(path)
    if path.is_dir():
        files = text_files(path)
        if not files:
            raise ValueError(f"No .txt or .md files in {path}")
        title, author = _from_name(path.name)
        chapters = []
        for i, f in enumerate(files):
            t, a, chs = split_text(_read(f), _NUMBER_PREFIX.sub("", f.stem).strip() or f.stem)
            if i == 0:
                title, author = t or title, a or author
            chapters += chs
    else:
        t, a, chapters = split_text(_read(path), path.stem)
        title, author = t or path.stem, a
    if not chapters:
        raise ValueError(f"{path.name} has no text.")
    return title, author, chapters


def write_chapters(chapters: list[tuple[str, str]], out_dir: Path) -> list[Path]:
    """Write one Markdown file per chapter into out_dir (which must be empty or absent)."""
    from .epub import sanitize_filename
    out_dir.mkdir(parents=True, exist_ok=True)
    pad = max(2, len(str(len(chapters))))
    written = []
    for n, (title, md) in enumerate(chapters, start=1):
        path = out_dir / f"{n:0{pad}d} {sanitize_filename(title)[:80].strip() or 'Chapter'}.md"
        path.write_text(md, encoding="utf-8")
        written.append(path)
    return written


# ── Front and back matter (from NarrateIt) ───────────────────────────────────

# chapter names that are almost never worth narrating (matched without the number in front)
_APPARATUS = re.compile(
    r"^(?:(?:the\s+)?cover|title(?:\s+page)?|half[\s-]title|copyright(?:\s+page)?|(?:table\s+of\s+)?contents|"
    r"dedication|epigraphs?|also\s+by\b.*|other\s+(?:books|titles)\s+by\b.*|(?:more\s+)?books\s+by\b.*|"
    r"praise\s+for\b.*|about\s+the\s+(?:authors?|translators?|illustrators?|publishers?)|"
    r"acknowledge?ments?|(?:end\s*)?notes(?:\s+(?:to|on)\b.*)?|bibliography|(?:select(?:ed)?\s+)?bibliography|"
    r"references|works\s+cited|sources(?:\s+and\s+notes)?|further\s+reading|suggested\s+reading|index|"
    r"(?:illustration|picture|photo(?:graph)?|image|map)s?\s+credits|credits|permissions|"
    r"sources\s+of\s+(?:illustrations|images|quotations|maps)|"
    r"list\s+of\s+(?:illustrations|figures|maps|tables|plates|abbreviations)|newsletter|sign\s*up\b.*)$",
    re.IGNORECASE)
# a line that reads like a reference: a year in brackets or after a comma, page numbers, a publisher
_REFERENCE_LINE = re.compile(r"\(\d{4}[a-z]?\)|,\s*\d{4}[a-z]?[.,;]|\bpp?\.\s*\d|\b\d+\s*[-–]\s*\d+\.?$|"
                             r"\b(?:University\s+Press|Press|Publishers|Journal|Proc\.|vol\.)\b")


def apparatus_reason(path: Path) -> str:
    """Why this chapter file is probably front or back matter ("" if it isn't)."""
    name = _NUMBER_PREFIX.sub("", Path(path).stem).strip()
    if _APPARATUS.match(name):
        return "front or back matter"
    try:
        lines = [ln for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
                 if ln.strip() and not ln.startswith("#")]
    except OSError:
        return ""
    if len(lines) >= 8 and sum(bool(_REFERENCE_LINE.search(ln)) for ln in lines) / len(lines) > 0.6:
        return "mostly references"
    return ""
