"""The library: one folder per book under the root folder.

    <root>/<Title> - <Author>/
        book.json          title, author, settings, and links to the source files
        <name>.epub        the source EPUB, when it was moved or copied in (otherwise linked)
        audio/             the audiobook, when moved or copied in: one .m4b or several files
        audio/abridgeit/   timings and abridgment versions (see store.py); audio files are never cut
        chapters/NN *.md   chapters extracted from the EPUB (delete the ones you don't want)

Linked books leave the EPUB and audiobook where they are: book.json records each file's
path, size and modified time, and the book reports files that went missing or changed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from send2trash import send2trash

from . import audio as aud
from . import dict_paths as dp
from .epub import epub_metadata, extract_chapters, read_chunks, sanitize_filename, word_count


# A spoken bridge's typical length, its silences included (measured on Kokoro clips at normal speed)
BRIDGE_SECONDS = 1.5
BRIDGE_SECONDS_PER_WORD = 0.42

# ---------------------------------------------------------------- matching

_ARTICLE_RE = re.compile(r"^(the|a|an)\s+")


def title_key(title: str) -> str:
    """Loose form of a title for matching an EPUB to its audiobook."""
    t = title.lower()
    t = re.sub(r"[\(\[][^)\]]*[\)\]]", " ", t)      # (Unabridged), [Book 2]
    t = re.split(r"\s*[:—–]\s*", t)[0]              # drop subtitles
    t = t.replace("&", " and ")
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return _ARTICLE_RE.sub("", t)


def author_tokens(author: str) -> set[str]:
    return {w for w in re.findall(r"\w+", author.lower()) if len(w) > 1}


def same_book(title_a: str, author_a: str, title_b: str, author_b: str) -> bool:
    if not title_a or title_key(title_a) != title_key(title_b):
        return False
    if author_a and author_b:
        return bool(author_tokens(author_a) & author_tokens(author_b))
    return True


_SMALL = {"the", "and", "of", "a", "an", "to", "in", "for", "on", "with", "how", "what", "why", "from", "book",
          "unabridged", "abridged", "edition", "novel"}


def looks_like(title: str, author: str, book: "Book") -> bool:
    """Could files with this title and author be this book? Looser than same_book: dropping them on the book's
    card says the user thinks so, and only a clear mismatch is questioned (no title shared word for word, or
    authors with no name in common)."""
    if not title or same_book(title, author, book.title, book.author):
        return True
    if author and book.author and not (author_tokens(author) & author_tokens(book.author)):
        return False
    words = lambda t: {w for w in title_key(t).split() if len(w) > 2 and w not in _SMALL}
    a, b = words(title), words(book.title or book.folder.name)
    return not a or not b or 2 * len(a & b) >= min(len(a), len(b))


TEXT_DIR = "text"          # a book's own copy of its .txt/.md text (textbook.py)


# ---------------------------------------------------------------- book

@dataclass
class Chapter:
    path: Path

    @property
    def number(self) -> str:
        return self.path.stem.split(" ", 1)[0]

    @property
    def title(self) -> str:
        parts = self.path.stem.split(" ", 1)
        return parts[1] if len(parts) > 1 else parts[0]

    def words(self) -> int:
        """Words of the chapter's own text (its footnotes don't count); kept until the file changes."""
        from .filecache import get
        return get(self.path, "words", self._count_words)

    def _count_words(self) -> int:
        from .notes import NOTE_LINE, strip_refs
        try:
            md = self.path.read_text(encoding="utf-8")
        except OSError:
            return 0
        return word_count(strip_refs("\n".join(ln for ln in md.splitlines() if not NOTE_LINE.match(ln.strip()))))


@dataclass
class Book:
    folder: Path
    title: str = ""
    author: str = ""
    style: str = ""                      # abridgment style for this book; "" = the app setting
    genre: str = "nonfiction"            # "nonfiction" or "fiction": picks the prompt's guidance
    kind: str = ""                       # for nonfiction, its type (styles.NONFICTION_TYPES); "" = General
    instructions: str = ""               # the reader's own instructions to Claude for this book
    for_listening: bool = False          # bridges are written to be heard (no asides in brackets, no and/or)
    default_keep: int = 0                # % for chapters without a target; 0 = the app setting
    voices: dict = field(default_factory=dict)   # per-book voice overrides by role (voices.py)
    dictionaries: list = field(default_factory=list)   # its pronunciation dictionaries, first in every voice's
    divided: bool = False                # its chapters were divided further than the EPUB's contents (divide.py)
    added: float = 0                     # when the book was imported (epoch seconds)
    output_folder: str = ""              # where its exported audiobook goes ("" = Settings' outputs folder)
    epub: Path | None = None
    audio_files: list[Path] = field(default_factory=list)
    linked_epub: dict | None = None      # {"path", "size", "mtime"}: an EPUB left where it was
    linked_audio: list[dict] = field(default_factory=list)   # the same for each audio file, in order
    text_source: Path | None = None      # a book without an EPUB: its .txt/.md file or folder (textbook.py)
    linked_text: dict | None = None      # the same, left where it was
    missing: list[str] = field(default_factory=list)   # linked files that aren't there (computed)
    changed: list[str] = field(default_factory=list)   # linked files whose size changed (computed)

    @property
    def meta_path(self) -> Path:
        return self.folder / "book.json"

    @property
    def chapters_dir(self) -> Path:
        return self.folder / "chapters"

    @property
    def store(self):
        from .store import BookStore
        return BookStore(self)

    @property
    def display_title(self) -> str:
        return self.title or self.folder.name

    @classmethod
    def load(cls, folder: Path) -> "Book":
        book = cls(folder)
        try:
            book._apply(json.loads(book.meta_path.read_text(encoding="utf-8")))
            book._seen = copy.deepcopy(book._fields())
        except (OSError, ValueError):
            pass
        book.refresh()
        if not book.added and book.meta_path.exists():
            # imported before dates were kept: the folder was made when the book was imported
            try:
                book.added = round(book.folder.stat().st_ctime)
                book.save_meta()
            except OSError:
                pass
        if not book.title:
            if book.epub:
                book.title, book.author = epub_metadata(book.epub)
            elif book.text_source:
                try:
                    from .textbook import read_source
                    book.title, book.author = read_source(book.text_source)[:2]
                except (OSError, ValueError):
                    pass
            elif book.audio_files:
                book.title, book.author = aud.audio_tags(book.audio_files[0])
        return book

    def refresh(self) -> None:
        """Find the book's EPUB and audio: linked files if it has any, else files in its folder."""
        self.missing, self.changed = [], []
        if self.linked_epub:
            self.epub = self._check(self.linked_epub)
        else:
            epubs = sorted(self.folder.glob("*.epub"))
            self.epub = epubs[0] if epubs else None
        if self.linked_text:
            self.text_source = self._check(self.linked_text)
        else:
            own = self.folder / TEXT_DIR
            self.text_source = own if own.is_dir() else None
        if self.linked_audio:
            files = [self._check(link) for link in self.linked_audio]
            # All or nothing: segment and transcript bookkeeping assume the whole audiobook is there.
            self.audio_files = files if all(files) else []
        else:
            self.audio_files = aud.find_audio(self.folder)
        if getattr(self, "_relinked", False):
            self._relinked = False
            try:
                self.save_meta()
            except OSError:
                pass

    def _check(self, link: dict) -> Path | None:
        p = Path(link["path"])
        try:
            st = p.stat()
        except OSError:
            self.missing.append(link["path"])
            return None
        if link.get("size") and st.st_size != link["size"]:
            if _same_text(p, link):
                link.update(_link(p))         # only a reader's bookmarks were added: keep the new size, no warning
                self._relinked = True
            else:
                self.changed.append(link["path"])
        return p

    @property
    def is_linked(self) -> bool:
        return bool(self.linked_epub or self.linked_audio or self.linked_text)

    @property
    def has_text(self) -> bool:
        """It has an EPUB, or .txt/.md text, to read chapters from."""
        return self.epub is not None or self.text_source is not None

    @property
    def source_name(self) -> str:
        """"EPUB", "text" or "" (neither)."""
        return "EPUB" if self.epub else "text" if self.text_source else ""

    def file_ref(self, path: Path) -> str:
        """How timing data refers to an audio file: relative to the book folder if inside it, else absolute."""
        try:
            return str(path.relative_to(self.folder))
        except ValueError:
            return str(path)

    def resolve_audio(self, refs: list[str]) -> list[Path]:
        """Audio paths for refs saved in timing data. A file that was moved, or re-added by linking
        instead of copying, is found again by its name among the book's current audio files."""
        by_name = {f.name.lower(): f for f in self.audio_files}
        out = []
        for ref in refs:
            p = Path(ref)
            p = p if p.is_absolute() else self.folder / p
            out.append(p if p.exists() else by_name.get(p.name.lower(), p))
        if len(refs) == 1 and len(self.audio_files) == 1 and not out[0].exists():
            out = list(self.audio_files)          # a one-file audiobook re-added under another name
        return out

    def link_epub(self, path: Path) -> None:
        self.linked_epub = _link(path)
        self.save_meta()
        self.refresh()

    def remove_epub(self) -> None:
        """Take the EPUB out of the book (a linked file is left where it is, one in the book's folder goes to the
        Recycle Bin) with everything made from its text. The audiobook and its transcripts stay."""
        root = self.store.root
        own = [] if self.linked_epub or not self.epub else [self.epub]
        if not self.linked_text and self.text_source:
            own.append(self.text_source)          # .txt/.md text instead of an EPUB: the same
        trash([*own, self.chapters_dir, root / "chapters", root / "summary", root / "book_map.json"])
        self.linked_epub, self.linked_text, self.divided = None, None, False
        self.save_meta()
        self.store.forget_text()
        self.refresh()

    def replace_epub(self, path: Path, mode: str = "link") -> int:
        """Use another EPUB (or .txt/.md file or folder) for this book. Returns how many chapters it has. Reads it
        first, so a file that can't be read changes nothing. The book keeps its title, audiobook and settings."""
        from .textbook import is_text, read_source
        if path.is_dir() or is_text(path):
            read_source(path)                       # raises if there's no text
            self.remove_epub()
            self.set_text(path, mode)
            return len(self.extract_chapters())
        if not read_chunks(path):
            raise ValueError(f"{path.name} has no text.")
        if not self.linked_epub and self.epub and path.resolve() == self.epub.resolve():
            raise ValueError("That's the EPUB this book already has. To read its chapters again, use Re-extract.")
        target = self.folder / path.name
        if mode != "link" and path.resolve() != target.resolve() and target.exists() and target != self.epub:
            raise FileExistsError(f"{target} already exists")
        self.remove_epub()
        if mode == "link":
            self.link_epub(path)
        else:
            if path.resolve() != target.resolve():
                _transfer(path, target, mode)
            self.refresh()
        return len(self.extract_chapters())

    def set_text(self, path: Path, mode: str = "link") -> None:
        """Use a .txt/.md file or folder as the book's text: linked where it is, or moved or copied into the
        book's text folder."""
        from .textbook import text_files
        if mode == "link":
            self.linked_text = _link(path)
        else:
            own = self.folder / TEXT_DIR
            files = [path] if path.is_file() else text_files(path)
            for f in files:
                _transfer(f, own / f.name, mode)
            if mode == "move" and path.is_dir():
                _remove_empty_dirs(path)
            self.linked_text = None
        self.save_meta()
        self.refresh()

    def link_audio(self, files: list[Path]) -> None:
        self.linked_audio = [_link(f) for f in files]
        self.save_meta()
        self.refresh()

    def unlink_audio(self, files: list[Path]) -> None:
        """Stop using some linked audio files (the files themselves are left alone)."""
        drop = {str(f) for f in files}
        self.linked_audio = [a for a in self.linked_audio if a["path"] not in drop]
        self.save_meta()
        self.refresh()

    def relink(self, found: Path) -> list[str]:
        """Point missing links at their new place, given one file the user located.
        Other missing files are looked for by name next to it. Returns what is still missing."""
        folder = found.parent
        if self.linked_epub and self.linked_epub["path"] in self.missing and found.suffix.lower() == ".epub":
            self.linked_epub = _link(found)
        for i, a in enumerate(self.linked_audio):
            if a["path"] not in self.missing:
                continue
            name = Path(a["path"]).name
            candidate = found if found.name.lower() == name.lower() else folder / name
            if not candidate.exists() and len(self.linked_audio) == 1 and aud.is_audio(found):
                candidate = found                 # a single-file audiobook that was renamed
            if candidate.exists():
                self.linked_audio[i] = _link(candidate)
        self.save_meta()
        self.refresh()
        return self.missing

    def missing_under(self, folder: str) -> bool:
        """Some missing linked file was somewhere in this folder."""
        return any(_under(m, folder) is not None for m in self.missing)

    def repoint(self, old: str, new: str) -> int:
        """A folder moved (or is on another drive here): point each missing link that was in the old folder at
        the same place in the new one, where the file is there. Returns how many were found."""
        def moved(link: dict | None) -> dict | None:
            if not link or link["path"] not in self.missing:
                return None
            rest = _under(link["path"], old)
            p = Path(new) / rest if rest is not None else None
            return _link(p) if p is not None and p.exists() else None
        found = 0
        if (link := moved(self.linked_epub)):
            self.linked_epub, found = link, found + 1
        if (link := moved(self.linked_text)):
            self.linked_text, found = link, found + 1
        for i, a in enumerate(self.linked_audio):
            if (link := moved(a)):
                self.linked_audio[i], found = link, found + 1
        if found:
            self.save_meta()
            self.refresh()
        return found

    # ------------------------------------------------------------ book.json
    # Several windows can hold their own copy of a book (the book page, the summary, the player). Each copy
    # remembers book.json as it last read or wrote it (_seen): saving writes only what this copy changed since,
    # and takes the rest from the file as it is now, so an older copy can't put back settings another saved.
    _seen = None                         # (not a dataclass field)

    def _apply(self, meta: dict) -> None:
        self.title, self.author = meta.get("title", ""), meta.get("author", "")
        self.style = meta.get("style", "")
        self.genre = meta.get("genre", "nonfiction") or "nonfiction"
        self.kind = str(meta.get("kind") or "")
        self.instructions = meta.get("instructions", "")
        self.for_listening = bool(meta.get("for_listening", False))
        self.default_keep = int(meta.get("default_keep", 0) or 0)
        root = self.folder.parent                  # dictionaries are saved by name (dict_paths): full paths here
        self.voices = {role: dp.profile(p, dp.full, root) for role, p in (meta.get("voices") or {}).items()}
        self.dictionaries = dp.full([d for d in meta.get("dictionaries") or [] if isinstance(d, str) and d], root)
        self.divided = bool(meta.get("divided"))
        self.added = float(meta.get("added") or 0)
        self.output_folder = str(meta.get("output_folder") or "")
        links = meta.get("links") or {}
        self.linked_epub = links.get("epub")
        self.linked_audio = list(links.get("audio") or [])
        self.linked_text = links.get("text")

    def _fields(self) -> dict:
        return {"title": self.title, "author": self.author, "style": self.style, "genre": self.genre,
                "kind": self.kind,
                "instructions": self.instructions, "for_listening": self.for_listening,
                "default_keep": self.default_keep, "voices": self.voices, "added": self.added,
                "divided": self.divided, "dictionaries": self.dictionaries, "output_folder": self.output_folder,
                "links": {"epub": self.linked_epub, "audio": self.linked_audio, "text": self.linked_text}}

    def _merged(self) -> dict:
        """This copy's settings where it changed them, the file's where it didn't."""
        mine = self._fields()
        if self._seen is None:
            return mine
        try:
            disk = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return mine
        other = Book(self.folder)
        other._apply(disk)
        theirs = other._fields()
        return {k: (theirs[k] if mine[k] == self._seen.get(k) else mine[k]) for k in mine}

    def sync(self) -> None:
        """Take up settings another copy of the book saved (keeping this copy's own unsaved changes)."""
        if self._seen is None:
            return
        merged = self._merged()
        if merged != self._fields():
            changed = {k for k in merged if merged[k] != self._fields()[k]}
            self._apply(merged)
            self._seen = {**self._seen, **copy.deepcopy({k: merged[k] for k in changed})}

    def save_meta(self) -> None:
        fields = self._merged()
        self._apply(fields)
        out = {k: v for k, v in fields.items()
               if k not in ("dictionaries", "output_folder") or v}       # left out when empty, as before
        root = self.folder.parent
        if "dictionaries" in out:
            out["dictionaries"] = dp.stored(out["dictionaries"], root)
        out["voices"] = {role: dp.profile(p, dp.stored, root) for role, p in (out.get("voices") or {}).items()}
        self.meta_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        self._seen = copy.deepcopy(self._fields())

    def chapters(self) -> list[Chapter]:
        # asked for many times over (each library card, a few times): the file names are kept until the folder
        # changes (adding, removing or renaming a chapter file changes the folder's time)
        from .filecache import memo
        d = self.chapters_dir
        if not d.is_dir():
            return []
        names = memo(d, lambda: tuple(p.name for p in sorted(d.glob("*.md"), key=aud.natural_key)))
        return [Chapter(d / n) for n in names]

    def abridged_count(self) -> int:
        store = self.store
        return sum(1 for c in self.chapters() if store.active(c) is not None)

    def audio_summary(self) -> str:
        files = self.audio_files
        if not files:
            return ""
        if len(files) == 1:
            return files[0].suffix.lstrip(".").upper()
        exts = {f.suffix.lstrip(".").upper() for f in files}
        return f"{len(files)} {'/'.join(sorted(exts))} files"

    def audio_length(self) -> float:
        return sum(aud.duration(f) for f in self.audio_files)

    def abridged_length(self, full: float) -> tuple[float, bool] | None:
        """The audiobook's length played with each abridged chapter's active version, its spoken bridges
        included, and the rest in full; None if no chapter with audio is abridged. full: the whole
        audiobook's length. Also whether it's an estimate: bridges not spoken yet are timed from their words,
        at the pace of the book's spoken bridges (or a typical Kokoro pace if it has none)."""
        import hashlib
        from . import bridge_audio
        from .filecache import get
        from .spoken_forms import load as spoken_forms
        store, saved, found = self.store, 0.0, False
        spoken, guess, unspoken = 0.0, 0.0, 0.0     # clips' real seconds, the same guessed; guesses for the rest
        forms = hashlib.sha1(json.dumps(spoken_forms(self), sort_keys=True).encode()).hexdigest()[:10]

        def chapter(ch, keep) -> list | None:
            """[seconds saved, bridges' spoken seconds, the same guessed, guesses for bridges not spoken]"""
            v, al = store.version(ch, keep), store.alignment(ch)
            if not v or not v.segments or not al:
                return None
            out = [max(0.0, sum(s.length for s in al.span) - v.seconds), 0.0, 0.0, 0.0]
            clips = bridge_audio.clips(self, ch, keep) if v.bridges else None
            for i, b in enumerate(v.bridges):
                g = BRIDGE_SECONDS + BRIDGE_SECONDS_PER_WORD * len(bridge_audio._plain(b.text).split())
                if clips:
                    out[1] += clips[i].seconds
                    out[2] += g
                else:
                    out[3] += g
            return out

        for ch in self.chapters():
            keep = store.active(ch)
            if keep is None or store.no_audio(ch):
                continue
            d = store.chapter_dir(ch)
            # worked out again only when the version, the matching, the spoken bridges or the spoken forms change
            part = get([d / f"keep{keep}.json", d / "alignment.json", d / f"keep{keep}_bridges.json", d / "bridges"],
                       f"abridged:{forms}", lambda ch=ch, keep=keep: chapter(ch, keep))
            if part is None:
                continue
            found = True
            saved += part[0]
            spoken += part[1]
            guess += part[2]
            unspoken += part[3]
        if not found:
            return None
        pace = spoken / guess if guess else 1.0       # this book's voice and speed against the typical
        return max(0.0, full - saved) + spoken + unspoken * pace, unspoken > 0

    def length_text(self) -> str:
        """"12h 04m", or "12h 04m (7h 30m abridged)" when chapters are abridged; "(~7h 30m abridged)" when
        some of the bridges' time is an estimate."""
        full = self.audio_length()
        if not full:
            return ""
        text = aud.format_duration(full)
        short = self.abridged_length(full)
        if short is None:
            return text
        seconds, estimated = short
        return text + f" ({'~' if estimated else ''}{aud.format_duration(seconds)} abridged)"

    def extract_chapters(self, replace: bool = False, divide: bool | None = None) -> list[Path]:
        """Extract chapters from the EPUB. With replace, old chapter files go to the recycle bin first. divide:
        whether to divide chapters that are far too long (None: for a book's first extraction, else as before)."""
        if not self.epub and not self.text_source:
            raise ValueError("This book has no EPUB or text.")
        if not self.epub:                         # .txt/.md: read the chapters before the old ones go
            from .textbook import read_source, write_chapters
            chapters = read_source(self.text_source)[2]
        if self.chapters_dir.exists():
            if not replace and any(self.chapters_dir.iterdir()):
                return [c.path for c in self.chapters()]
            if divide is None and any(self.chapters_dir.iterdir()):
                divide = self.divided
            send2trash(str(self.chapters_dir))
            # the chapters' timing and abridged versions describe the old text (its sentences may now be
            # numbered differently), so they go too; transcripts stay, so matching again is quick
            stored = self.store.root / "chapters"
            if stored.exists():
                send2trash(str(stored))
        if not self.epub:
            return write_chapters(chapters, self.chapters_dir)
        divide = divide is not False
        if divide:                                # remembered only if it makes a difference
            divide = len(read_chunks(self.epub, True)) != len(read_chunks(self.epub))
        if divide != self.divided:
            self.divided = divide
            self.save_meta()
        return extract_chapters(self.epub, self.chapters_dir, divide)


def _link(path: Path) -> dict:
    st = path.stat()
    link = {"path": str(path.resolve()), "size": st.st_size, "mtime": round(st.st_mtime, 1)}
    if path.suffix.lower() == ".epub" and (fp := _epub_print(path)):
        link["content"] = fp
    return link


def _reader_note(name: str) -> bool:
    """A file e-book readers write into an EPUB, not part of the book (Calibre's viewer keeps its bookmarks and
    reading position in META-INF/calibre_bookmarks.txt)."""
    return name.startswith("META-INF/") and "bookmark" in name.lower()


def _epub_print(path: Path) -> str | None:
    """A fingerprint of an EPUB's book: each file's name and checksum, from the zip's contents list (nothing is
    unpacked), leaving out what readers write into it."""
    try:
        with zipfile.ZipFile(path) as z:
            items = sorted((i.filename, i.CRC, i.file_size) for i in z.infolist() if not _reader_note(i.filename))
    except (OSError, zipfile.BadZipFile):
        return None
    return hashlib.sha1(repr(items).encode()).hexdigest()[:16]


def _same_text(path: Path, link: dict) -> bool:
    """A linked EPUB whose size changed still holds the same book: only reader bookmarks differ. Links saved
    before fingerprints were kept are judged by date: every file in the EPUB written after the book was linked
    is a reader's note (a tool that rewrote the book would date its files anew)."""
    if path.suffix.lower() != ".epub":
        return False
    if link.get("content"):
        return _epub_print(path) == link["content"]
    try:
        with zipfile.ZipFile(path) as z:
            newer = [i.filename for i in z.infolist()
                     if time.mktime(i.date_time + (0, 0, -1)) > float(link.get("mtime") or 0) + 2]
    except (OSError, zipfile.BadZipFile, OverflowError, ValueError):
        return False
    return bool(newer) and all(_reader_note(n) for n in newer)


def _under(path: str, folder: str) -> str | None:
    """path relative to folder ("a\\b.mp3"), or None if it isn't in it (letter case aside, as on Windows)."""
    prefix = str(folder).rstrip("\\/")
    if len(path) <= len(prefix) + 1 or path[len(prefix)] not in "\\/":
        return None
    return path[len(prefix) + 1:] if path[:len(prefix)].lower() == prefix.lower() else None


def moved_folder(old: str, new: Path) -> tuple[str, str] | None:
    """Where a folder moved, from one file's old and new paths: what's left of each once the end they share
    (the file's name and the folders it's in) is set aside. Z:\\audio\\B\\1.mp3 → D:\\Z\\audio\\B\\1.mp3 gives
    (Z:\\, D:\\Z). None if the names differ, or nothing moved."""
    a, b = Path(old).parts, Path(new).parts
    n = 0
    while n < min(len(a), len(b)) - 1 and a[-1 - n].lower() == b[-1 - n].lower():
        n += 1
    if not n:
        return None
    before, after = str(Path(*a[:len(a) - n])), str(Path(*b[:len(b) - n]))
    return None if before.lower() == after.lower() else (before, after)


def scan_library(root: Path) -> list[Book]:
    if not root or not root.is_dir():
        return []
    books = [Book.load(d) for d in root.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != dp.FOLDER]
    return sorted(books, key=lambda b: title_key(b.display_title))


def trash(paths: list[Path]) -> None:
    """Move files or folders to the recycle bin."""
    for p in paths:
        if p.exists():
            send2trash(str(p))


# ---------------------------------------------------------------- importing

@dataclass
class _Item:
    kind: str                 # "epub", "text" (.txt/.md, a file or a folder) or "audio"
    files: list[Path]
    title: str
    author: str
    source_dir: Path | None = None   # a dropped folder, removed afterwards if moving leaves it empty


@dataclass
class ImportReport:
    messages: list[str] = field(default_factory=list)
    books: list[Book] = field(default_factory=list)

    def note(self, msg: str) -> None:
        self.messages.append(msg)


def _guess_from_name(name: str) -> tuple[str, str]:
    """'Author - Title' or 'Title - Author' folder names; we can't tell which, so assume Author - Title."""
    if " - " in name:
        left, right = name.split(" - ", 1)
        return right.strip(), left.strip()
    return name.strip(), ""


def _audio_item(files: list[Path], source_dir: Path | None) -> _Item:
    title, author = aud.audio_tags(files[0])
    if not title:
        base = source_dir.name if source_dir else files[0].stem
        title, guessed_author = _guess_from_name(base)
        author = author or guessed_author
    return _Item("audio", files, title, author, source_dir)


def _epub_item(path: Path) -> _Item:
    title, author = epub_metadata(path)
    return _Item("epub", [path], title or path.stem, author)


def _text_item(path: Path) -> _Item | None:
    from .textbook import read_source
    try:
        title, author, _ = read_source(path)
    except (OSError, ValueError):
        return None
    return _Item("text", [path], title, author, path if path.is_dir() else None)


def classify(paths: list[Path]) -> list[_Item]:
    """Turn dropped files/folders into EPUBs, texts and audiobooks (loose audio files grouped by album). A folder
    of .txt/.md files with no EPUB or audio in it is one book's text; a loose .txt/.md file is a book."""
    from .textbook import is_text, text_files
    items: list[_Item] = []
    loose_audio: dict[str, list[Path]] = {}
    for p in paths:
        if p.is_dir():
            epubs = sorted(p.rglob("*.epub"))
            for e in epubs:
                items.append(_epub_item(e))
            files = aud.find_audio(p, skip_dirs=set())
            if files:
                items.append(_audio_item(files, p))
            if not epubs and not files and text_files(p) and (t := _text_item(p)):
                items.append(t)
        elif p.suffix.lower() == ".epub":
            items.append(_epub_item(p))
        elif is_text(p):
            if t := _text_item(p):
                items.append(t)
        elif aud.is_audio(p):
            album = aud.audio_tags(p)[0] or p.parent.name
            loose_audio.setdefault(album, []).append(p)
    for files in loose_audio.values():
        items.append(_audio_item(sorted(files, key=aud.natural_key), None))
    return items


def _transfer(src: Path, dest: Path, mode: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    if mode == "move":
        shutil.move(str(src), str(dest))
    else:
        shutil.copy2(src, dest)


def _audio_destinations(book: Book, item: _Item) -> list[tuple[Path, Path]]:
    used: set[str] = set()
    pairs = []
    for f in item.files:
        name = f.name
        if name.lower() in used and item.source_dir:
            # e.g. CD1/01.mp3 and CD2/01.mp3
            rel = f.relative_to(item.source_dir)
            name = " ".join(rel.parts)
        used.add(name.lower())
        pairs.append((f, book.folder / "audio" / name))
    return pairs


def _remove_empty_dirs(folder: Path) -> None:
    for d in sorted((p for p in folder.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass


def add_item(book: Book, item: _Item, mode: str, report: ImportReport) -> bool:
    """Add an EPUB or audiobook to a book. mode: "link" (leave it where it is), "move" or "copy"."""
    book.refresh()
    if item.kind == "text":
        if book.has_text:
            report.note(f"Skipped {item.files[0].name}: “{book.display_title}” already has its "
                        f"{book.source_name}. To use this instead: Book settings → Files → Replace…")
            return False
        book.title, book.author = book.title or item.title, book.author or item.author
        book.set_text(item.files[0], mode)
        try:
            n = len(book.extract_chapters())
            report.note(f"Added the text of “{book.display_title}”: {n} chapter{'s' if n != 1 else ''}.")
        except Exception as exc:
            report.note(f"Added the text of “{book.display_title}”, but reading its chapters failed: {exc}")
    elif item.kind == "epub":
        if book.has_text:
            report.note(f"Skipped {item.files[0].name}: “{book.display_title}” already has its {book.source_name}. To use this "
                        "one instead: Book settings → Files → Replace EPUB…")
            return False
        book.title, book.author = item.title, item.author or book.author   # EPUB metadata wins
        if mode == "link":
            book.link_epub(item.files[0])
        else:
            _transfer(item.files[0], book.folder / item.files[0].name, mode)
            book.linked_epub = None
            book.save_meta()
            book.refresh()
        try:
            n = len(book.extract_chapters())
            report.note(f"Added EPUB to “{book.display_title}” and extracted {n} chapters.")
        except Exception as exc:  # a broken EPUB shouldn't abort the whole import
            report.note(f"Added EPUB to “{book.display_title}”, but extracting chapters failed: {exc}")
    else:
        if book.audio_files:
            report.note(f"Skipped audiobook “{item.title}”: “{book.display_title}” already has audio.")
            return False
        if mode == "link":
            book.link_audio(item.files)
            report.note(f"Linked {len(item.files)} audio file(s) to “{book.display_title}”.")
            return True
        for src, dest in _audio_destinations(book, item):
            _transfer(src, dest, mode)
        book.linked_audio = []
        book.save_meta()
        if mode == "move" and item.source_dir:
            _remove_empty_dirs(item.source_dir)
            if item.source_dir.exists():
                report.note(f"Left non-audio files behind in {item.source_dir}.")
        report.note(f"Added {len(item.files)} audio file(s) to “{book.display_title}”.")
    book.refresh()
    return True


def book_folder_name(title: str, author: str) -> str:
    name = f"{title} - {author}" if author else title
    return sanitize_filename(name) or "Untitled"


def import_paths(root: Path, paths: list[Path], mode: str = "link") -> ImportReport:
    """Import dropped files/folders into the library, creating 'Title - Author' folders as needed."""
    report = ImportReport()
    books = scan_library(root)
    # EPUBs first, so a new book folder is named from the (cleaner) EPUB metadata; then text
    for item in sorted(classify(paths), key=lambda i: ("epub", "text", "audio").index(i.kind)):
        book = next((b for b in books if same_book(item.title, item.author, b.title, b.author)), None)
        if book is None:
            folder = root / book_folder_name(item.title, item.author)
            folder.mkdir(parents=True, exist_ok=True)
            book = Book(folder, item.title, item.author, added=round(time.time()))
            book.save_meta()
            books.append(book)
        try:
            if add_item(book, item, mode, report) and book not in report.books:
                report.books.append(book)
        except OSError as exc:
            report.note(f"Couldn't import {item.files[0].name}: {exc}")
    return report


def add_to_book(book: Book, paths: list[Path], mode: str = "link") -> ImportReport:
    """Add dropped files to a specific book, whatever their metadata says."""
    report = ImportReport()
    for item in classify(paths):
        try:
            if add_item(book, item, mode, report):
                report.books = [book]
        except OSError as exc:
            report.note(f"Couldn't add {item.files[0].name}: {exc}")
    return report
