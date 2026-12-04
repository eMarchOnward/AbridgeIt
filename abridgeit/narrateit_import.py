"""Bring NarrateIt's library over (once, before NarrateIt goes).

NarrateIt kept one folder per book: book.json (title, author, the linked EPUB or text, its conversion settings,
dictionaries, chapters left out, output folder), the chapters as "NN Title.txt", and cover.png. Each book
becomes an AbridgeIt book made from that text:

  - the .txt chapters are copied into the book's text folder and read as its chapters, so edits made in
    NarrateIt are kept (an EPUB it came from isn't linked: AbridgeIt would read the EPUB instead; the report
    names it, for Book settings → Files);
  - the cover is copied;
  - its conversion settings become the book's narrator voice (a named voice; a book's own settings become a
    named voice called after the book), with its dictionaries, unless they're the same as AbridgeIt's narrator;
  - chapters it left out are Don't narrate; chapters it narrated that AbridgeIt would leave out are narrated;
  - a custom output folder becomes the book's (Export audiobook saves there).

Books AbridgeIt already has (same_book) are skipped, and finished audiobooks are left where they are. NarrateIt's
own files aren't changed.

The app's settings come too, where AbridgeIt has none of its own: the outputs and dictionaries folders, the
default dictionaries (the narrator's), and the named voices (written as AbridgeIt's own voices.json, so they
outlive NarrateIt's settings).

    narrateit_settings()                NarrateIt's settings.json
    find(library, root)                 [Found] for each book folder, with what AbridgeIt already has
    import_books(found, root, settings) -> report lines
    import_settings(settings, dry)      -> report lines (dry: what it would bring)
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import voices
from .library import TEXT_DIR, Book, book_folder_name, same_book, scan_library
from .textbook import _NUMBER_PREFIX, _read, apparatus_reason, split_text, text_files

COVER_NAMES = ("cover.png", "cover.jpg", "cover.jpeg")


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / ".config")


def narrateit_settings() -> dict:
    try:
        data = json.loads((_appdata() / "NarrateIt" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def library_folder() -> str:
    return str(narrateit_settings().get("library_folder") or "")


@dataclass
class Found:
    folder: Path
    title: str
    author: str
    files: list[Path]                       # the chapter files, in order
    meta: dict = field(default_factory=dict)
    existing: Book | None = None            # the book AbridgeIt already has

    @property
    def display(self) -> str:
        return f"{self.title} – {self.author}" if self.author else self.title

    @property
    def epub(self) -> Path | None:
        src = self.meta.get("source") or {}
        p = Path(src["path"]) if src.get("path") else None
        return p if p is not None and src.get("kind", "epub") == "epub" and p.suffix.lower() == ".epub" else None


def find(library: Path, root: Path | None) -> list[Found]:
    """NarrateIt's books (folders with chapter files), each with the AbridgeIt book it already is, if any."""
    library = Path(library)
    if not library.is_dir():
        return []
    have = scan_library(root) if root else []
    out = []
    for d in sorted(p for p in library.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        try:
            meta = json.loads((d / "book.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        try:
            files = text_files(d)
        except OSError:
            files = []
        if not files:
            continue
        title, author = meta.get("title") or "", meta.get("author") or ""
        if not title:                                  # "Title - Author", as NarrateIt named its folders
            title, _, author = d.name.partition(" - ")
            title, author = title.strip(), author.strip()
        f = Found(d, title, author, files, meta)
        f.existing = next((b for b in have if same_book(title, author, b.title, b.author)), None)
        out.append(f)
    return out


def import_books(found: list[Found], root: Path, settings) -> list[str]:
    """Make an AbridgeIt book of each one AbridgeIt doesn't have yet. Returns what happened, a line each."""
    report = []
    for f in found:
        if f.existing is not None:
            report.append(f"Skipped “{f.display}”: AbridgeIt has it already ({f.existing.folder.name}).")
            continue
        try:
            book = import_book(f, root, settings)
        except (OSError, ValueError) as e:
            report.append(f"Couldn't import “{f.display}”: {e}")
            continue
        n = len(book.chapters())
        line = f"Imported “{f.display}”: {n} chapter{'s' if n != 1 else ''}"
        skipped = sum(v == "skip" for v in book.store._state().get("narrate_choices", {}).values())
        if skipped:
            line += f", {skipped} not narrated"
        own = (book.voices or {}).get("narrator")
        if own:
            line += f"; narrator {own.get('conversion') or 'its own'}"
            if own.get("dictionaries"):
                line += f" with {len(own['dictionaries'])} dictionar{'ies' if len(own['dictionaries']) != 1 else 'y'}"
        report.append(line + ".")
        if f.epub is not None:
            report.append(f"   Its EPUB ({f.epub}) isn't linked, so NarrateIt's edited text is kept: Book settings → "
                          "Files → Replace… uses the EPUB instead.")
    return report


def import_book(f: Found, root: Path, settings) -> Book:
    folder = root / book_folder_name(f.title, f.author)
    n = 2
    while folder.exists():                              # a folder of that name that isn't the same book
        folder = root / f"{book_folder_name(f.title, f.author)} ({n})"
        n += 1
    folder.mkdir(parents=True)
    book = Book(folder, f.title, f.author, added=float(f.meta.get("added") or time.time()))
    text = folder / TEXT_DIR
    text.mkdir()
    for p in f.files:
        shutil.copy2(p, text / p.name)
    for name in COVER_NAMES:
        if (f.folder / name).is_file():
            shutil.copy2(f.folder / name, folder / name)
            break
    out = str(f.meta.get("output_folder") or "").strip()
    if out:                                            # NarrateIt's: a full path, or one in its outputs folder
        outputs = str(narrateit_settings().get("outputs_folder") or "")
        book.output_folder = out if Path(out).is_absolute() else (str(Path(outputs) / out) if outputs else "")
    narrator = _narrator(f, book, settings)
    if narrator:
        book.voices = {"narrator": narrator}
    book.save_meta()
    book.refresh()
    book.extract_chapters()
    _narrate_choices(f, book)
    return book


def _chapter_files(f: Found) -> list[str]:
    """For each chapter AbridgeIt makes from the text (textbook.read_source), the name of its file."""
    names = []
    for p in f.files:
        _t, _a, chapters = split_text(_read(p), _NUMBER_PREFIX.sub("", p.stem).strip() or p.stem)
        names += [p.name] * len(chapters)
    return names


def _narrate_choices(f: Found, book: Book) -> None:
    left_out = set(f.meta.get("not_narrated") or [])
    chapters = book.chapters()
    names = _chapter_files(f)
    if len(names) != len(chapters):
        return
    store = book.store
    state = store._state()
    saved = state.setdefault("narrate_choices", {})
    for ch, name in zip(chapters, names):
        if name in left_out:
            saved[ch.path.stem] = "skip"
        elif apparatus_reason(ch.path):               # AbridgeIt would leave it out; NarrateIt narrated it
            saved[ch.path.stem] = "full"
    if saved:
        store._save_state(state)
    else:
        state.pop("narrate_choices", None)


def _narrator(f: Found, book: Book, settings) -> dict:
    """The book's narrator voice from its NarrateIt settings: {} when it's the same as AbridgeIt's narrator."""
    from . import voice_sets
    ns = narrateit_settings()
    custom = f.meta.get("custom_conversion")
    if isinstance(custom, dict) and custom:
        sets, default = voice_sets.load_all()
        name = book.display_title
        n = 2
        while name in sets and sets[name] != voice_sets.complete(custom):
            name = f"{book.display_title} ({n})"
            n += 1
        sets[name] = voice_sets.complete(custom)
        voice_sets.save_all(sets, default)
    else:
        name = f.meta.get("conversion") or ns.get("default_conversion") or ""
        if name and name not in voice_sets.names():
            name = ""
    dicts = f.meta.get("dictionaries")
    dicts = list(dicts) if isinstance(dicts, list) else list(ns.get("default_dictionaries") or [])
    app = voices.app_profile(settings, "narrator")
    own = {}
    if name and name != app.get("conversion"):
        own["conversion"] = name
    if dicts != list(app.get("dictionaries") or []):
        own["dictionaries"] = dicts
    if own and "conversion" not in own and app.get("conversion"):
        own["conversion"] = app["conversion"]          # the app's named voice, with the book's dictionaries
    return own


def import_settings(settings, dry: bool = False) -> list[str]:
    """NarrateIt's app settings, where AbridgeIt has none of its own. Changes settings (not saved here); dry:
    only says what it would bring (settings should then be a copy)."""
    from . import voice_sets
    ns = narrateit_settings()
    report = []
    if not settings.outputs_folder and ns.get("outputs_folder"):
        settings.outputs_folder = ns["outputs_folder"]
        report.append(f"Outputs folder: {settings.outputs_folder}")
    if not settings.dictionaries_folder and ns.get("dictionaries_folder"):
        settings.dictionaries_folder = ns["dictionaries_folder"]
        report.append(f"Dictionaries folder: {settings.dictionaries_folder}")
    defaults = [d for d in ns.get("default_dictionaries") or [] if d]
    narrator = voices.app_profile(settings, "narrator")
    if defaults and not narrator.get("dictionaries"):
        own = dict(settings.narrator_voice or {})
        own["dictionaries"] = defaults
        settings.narrator_voice = own
        report.append(f"The narrator's dictionaries: {', '.join(Path(d).stem for d in defaults)}")
    if not voice_sets.path().exists() and (_appdata() / "NarrateIt" / "conversion_settings.json").exists():
        sets, default = voice_sets.load_all()
        if not dry:
            voice_sets.save_all(sets, default)
        report.append(f"Named voices: {len(sets)}, now AbridgeIt's own ({voice_sets.path().name})")
    from .bridge_audio import model_files
    own_files = model_files(type(settings)())         # AbridgeIt's models folder
    for k, own_file in zip(("model_path", "voices_path"), own_files):
        mine = "tts_" + k
        # only when AbridgeIt has no model of its own: NarrateIt's are usually in its program folder, which goes
        if not getattr(settings, mine) and not (own_file and Path(own_file).is_file()) \
                and ns.get(k) and Path(ns[k]).is_file():
            setattr(settings, mine, ns[k])
            report.append(f"Kokoro {'model' if k == 'model_path' else 'voices file'}: {ns[k]}")
    if not settings.tts_provider and ns.get("provider"):
        settings.tts_provider = ns["provider"]
        report.append(f"ONNX Runtime provider: {ns['provider']}")
    return report
