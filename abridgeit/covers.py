"""Book covers for the library: found once, saved as a small thumbnail, reused after that.

Where a cover comes from, in order:
  1. a picture embedded in the audiobook (M4B/M4A cover art, MP3 APIC, FLAC picture…)
  2. an image file next to the audiobook: cover/folder/front.jpg, else the largest image there
  3. the EPUB's cover image
  4. cover.jpg/png in the book's own folder (as NarrateIt kept it, for a book from text)

The thumbnail is audio/abridgeit/cover.jpg. A note of what was looked at (cover.json) means the
search runs again only when the book's files change.
"""
from __future__ import annotations

import json
import re
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

from .library import Book

THUMB = 240                                  # pixels, longest side
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
_PREFERRED = re.compile(r"cover|folder|front|album|art", re.I)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def cover(book: Book) -> Path | None:
    """The book's cover thumbnail, making it if the book's files changed since the last look."""
    store_dir = book.store.root
    thumb, note = store_dir / "cover.jpg", store_dir / "cover.json"
    sig = _signature(book)
    try:
        seen = json.loads(note.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if seen.get("sig") == sig:
        return thumb if thumb.exists() else None
    store_dir.mkdir(parents=True, exist_ok=True)
    source = _find(book, thumb)
    if source is None:
        thumb.unlink(missing_ok=True)
    note.write_text(json.dumps({"sig": sig, "source": source or ""}), encoding="utf-8")
    return thumb if source else None


def _signature(book: Book) -> str:
    parts = [str(p) for p in book.audio_files[:1]] + [str(book.epub or "")]
    if book.audio_files:
        folder = book.audio_files[0].parent
        try:
            parts += sorted(p.name for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS)
        except OSError:
            pass
    parts += [p.name for p in _own_covers(book)]
    return "|".join(parts)


def _own_covers(book: Book) -> list[Path]:
    try:
        return sorted(p for p in book.folder.iterdir()
                      if p.is_file() and p.suffix.lower() in IMAGE_EXTS and p.stem.lower() in ("cover", "folder"))
    except OSError:
        return []


def _find(book: Book, thumb: Path) -> str | None:
    """Make the thumbnail from the first source that works; returns a description of it."""
    if book.audio_files:
        first = book.audio_files[0]
        if _thumbnail(["-i", str(first), "-map", "0:v:0"], thumb):
            return f"embedded in {first.name}"
        for img in _folder_images(first.parent):
            if _thumbnail(["-i", str(img)], thumb):
                return str(img)
    if book.epub:
        data = epub_cover(book.epub)
        if data and _thumbnail(["-i", "-"], thumb, data):
            return f"cover of {book.epub.name}"
    for img in _own_covers(book):
        if _thumbnail(["-i", str(img)], thumb):
            return str(img)
    return None


def _folder_images(folder: Path) -> list[Path]:
    try:
        images = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    except OSError:
        return []
    return sorted(images, key=lambda p: (not _PREFERRED.search(p.stem), -p.stat().st_size))


def _thumbnail(input_args: list[str], out: Path, data: bytes | None = None) -> bool:
    """One frame of the input, scaled to fit THUMB, as JPEG."""
    tmp = out.with_suffix(".tmp.jpg")
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *input_args, "-frames:v", "1",
                        "-vf", f"scale='min({THUMB},iw)':'min({THUMB},ih)':force_original_aspect_ratio=decrease",
                        "-q:v", "3", str(tmp)],
                       input=data, capture_output=True, creationflags=_NO_WINDOW, timeout=60)
    if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        tmp.replace(out)
        return True
    tmp.unlink(missing_ok=True)
    return False


def epub_cover(epub: Path) -> bytes | None:
    """The EPUB's cover image bytes: the manifest item marked cover-image (EPUB 3) or named by
    <meta name="cover"> (EPUB 2), else an image whose name says cover."""
    try:
        with zipfile.ZipFile(epub) as z:
            container = z.read("META-INF/container.xml").decode("utf-8", "replace")
            opf_path = re.search(r'full-path="([^"]+)"', container).group(1)
            opf = z.read(opf_path).decode("utf-8", "replace")
            base = PurePosixPath(opf_path).parent
            items = {m.group(0): m for m in re.finditer(r"<item\b[^>]*>", opf)}

            def attr(tag: str, name: str) -> str:
                m = re.search(rf'\b{name}="([^"]*)"', tag)
                return m.group(1) if m else ""

            href = ""
            for tag in items:
                if "cover-image" in attr(tag, "properties"):
                    href = attr(tag, "href")
                    break
            if not href:
                meta = re.search(r'<meta\b[^>]*name="cover"[^>]*>', opf)
                cover_id = attr(meta.group(0), "content") if meta else ""
                for tag in items:
                    if cover_id and attr(tag, "id") == cover_id:
                        href = attr(tag, "href")
                        break
            if not href:
                for tag in items:
                    h = attr(tag, "href")
                    if attr(tag, "media-type").startswith("image/") and "cover" in h.lower():
                        href = h
                        break
            if not href:
                return None
            name = str((base / href).as_posix()).lstrip("./") if str(base) != "." else href
            try:
                return z.read(name)
            except KeyError:
                return z.read(href)
    except (OSError, KeyError, AttributeError, zipfile.BadZipFile):
        return None
