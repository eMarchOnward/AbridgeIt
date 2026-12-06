"""Saying a word, and fixing how a book's voices say it.

A book has its own pronunciation dictionaries (Book.dictionaries): files in the dictionaries folder like any other,
so other books can use them too, in the Dictionaries window's format ("word = /phonemes/ | respelling", standard IPA
as Wiktionary writes it). They come first among the voices' dictionaries for that book (voices.profile), so their
entries win. Words fixed for the book go in the first, made when it's needed and named for the book. (Without a dictionaries
folder, they go in pronunciation.txt in the book's own folder.)

    speak_word(book, settings, word)             how the voice says it on its own
    speak_word(book, settings, word, ipa)        how it says it following an IPA guide
    phonemes(book, settings, word, ipa=None)     the sounds it would make, to tell whether they differ
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np

from . import voices
from .bridge_audio import dictionary_tools
from .library import Book

HEADER = """\
# This book's pronunciation dictionary, used by its narrator and bridge voices ahead of your others.
# One entry per line, '#' starts a comment:
#   word = /phonemes/                 exact sounds in IPA, e.g.  Smolin = /ˈsmoʊlɪn/
#   word = respelling                 sounds-like spelling, e.g.  Nguyen = win
#   word = /phonemes/ | respelling    both: Kokoro uses the phonemes; voices that can't take
#                                     phonemes (Edge, Gemini) say the word their own way
#   word = /phonemes/ |! respelling   ... and Edge and Gemini use the respelling
# Matching is whole-word and ignores case. Add entries by double-clicking a word in the reader.
"""


LEGACY = "pronunciation.txt"


def legacy_dictionary(book: Book) -> Path:
    return book.folder / LEGACY


def dictionaries(book: Book) -> list[str]:
    """The book's dictionaries, in order: an old pronunciation.txt in its folder first, while it has one."""
    old = legacy_dictionary(book)
    own = [d for d in getattr(book, "dictionaries", None) or [] if d]
    return ([str(old)] if old.exists() else []) + own


def default_name(book: Book) -> str:
    """A dictionary named for the book: "Title - Author"."""
    from .speech.model import safe_filename
    title = getattr(book, "title", "") or book.folder.name
    author = getattr(book, "author", "")
    return safe_filename(f"{title} - {author}" if author else title, 100)


def new_dictionary(book: Book, folder: str, name: str = "") -> Path:
    """An empty dictionary in the dictionaries folder (named for the book unless named), made the book's first."""
    from .speech.dictionary import NEW_DICTIONARY
    from .speech.model import safe_filename, unique_path
    path = unique_path(Path(folder) / f"{safe_filename(name.removesuffix('.txt')) if name.strip() else default_name(book)}.txt")
    path.write_text(NEW_DICTIONARY, encoding="utf-8")
    use(book, str(path))
    return path


def use(book: Book, path: str) -> None:
    """Make path the book's first dictionary (where its fixes go), and save the book's settings."""
    from .dictionary_files import same
    book.dictionaries = [path] + [d for d in getattr(book, "dictionaries", None) or [] if not same(d, path)]
    book.save_meta()


def book_dictionary(book: Book, settings=None) -> Path:
    """Where a word fixed for the book goes: its first dictionary. It has none: given the app's settings, a new
    one named for it in the dictionaries folder; else (or with no folder) pronunciation.txt in its own folder."""
    from . import dictionary_files as df
    have = dictionaries(book)
    if have:
        return Path(have[0])
    folder = df.folder(settings) if settings is not None else ""
    return new_dictionary(book, folder) if folder else legacy_dictionary(book)


def role_for(book: Book) -> str:
    """The voice whose pronunciation matters for this book: the narrator if AbridgeIt reads it, else the bridges."""
    return "bridge" if book.audio_files else "narrator"


def entries(book: Book) -> dict[str, str]:
    """The book's own dictionaries' entries (the first one's win)."""
    out: dict[str, str] = {}
    for d in reversed(dictionaries(book)):
        if Path(d).exists():
            out.update(dictionary_tools().load_dictionary(d))
    return out


def entry(word: str, ipa: str, respelling: str = "", marked: bool = False) -> str:
    """A dictionary line: 'word = /ipa/', or 'word = /ipa/ | respelling' with a respelling, which voices that
    can't take phonemes (Edge, Gemini) use only when it's marked ('|!'): otherwise they say the word their way."""
    respelling = " ".join(respelling.replace("|", " ").replace("!", " ").split())
    ipa = ipa.strip().strip("/[]").strip()
    if not ipa:                              # a respelling alone (dictionaries can have those): every voice
        return f"{word} = {respelling}"
    return f"{word} = /{ipa}/" + (f" |{'!' if marked else ''} {respelling}" if respelling else "")


def save(book: Book, word: str, ipa: str, respelling: str = "", settings=None, path: str = "",
         marked: bool = False) -> None:
    """Add (or replace) the word's entry in the book's dictionary (path: that dictionary instead)."""
    p = Path(path) if path else book_dictionary(book, settings)
    if not p.exists():
        p.write_text(HEADER, encoding="utf-8")
    dictionary_tools().set_entry(str(p), entry(word, ipa, respelling, marked))


def remove(book: Book, word: str) -> None:
    """Take the word out of the book's own dictionaries."""
    for d in dictionaries(book):
        if Path(d).exists():
            dictionary_tools().remove_entry(d, word)


def _profile(book: Book, settings, word: str, ipa: str | None, role: str | None = None,
             respelling: str = "", profile: dict | None = None, marked: bool = False) -> tuple[dict, Path | None]:
    """The book's voice profile (or the one given); with an IPA guide, a one-line dictionary for the word goes
    first (with the respelling, for voices that can't take phonemes)."""
    p = profile if profile is not None else voices.profile(book, settings, role or role_for(book))
    if ipa is None and not respelling:
        return p, None
    tmp = Path(tempfile.gettempdir()) / "abridgeit_word_guide.txt"
    tmp.write_text(entry(word, ipa or "", respelling, marked) + "\n", encoding="utf-8")
    return {**p, "dictionaries": [str(tmp)] + list(p.get("dictionaries") or [])}, tmp


def guided_speaker(book: Book, settings, guides: dict, role: str | None = None, profile: dict | None = None):
    """The book's voice (or the profile given), following guides {word: ipa, (ipa, respelling) or (ipa,
    respelling, marked)} ahead of its dictionaries: one voice for many words."""
    p = profile if profile is not None else voices.profile(book, settings, role or role_for(book))
    tmp = Path(tempfile.gettempdir()) / "abridgeit_word_guides.txt"
    full = {w: ((g, "", False) if isinstance(g, str) else (tuple(g) + (False,))[:3]) for w, g in guides.items()}
    tmp.write_text("".join(entry(w, ipa, sp, m) + "\n" for w, (ipa, sp, m) in full.items() if ipa.strip() or sp.strip()),
                   encoding="utf-8")
    return _speaker(settings, {**p, "dictionaries": [str(tmp)] + list(p.get("dictionaries") or [])})


def _speaker(settings, profile: dict):
    from .speech.engines import make_speaker
    return make_speaker(voices.tts_settings(profile, settings))


def phonemes(book: Book, settings, word: str, ipa: str | None = None) -> str:
    profile, _ = _profile(book, settings, word, ipa)
    return _speaker(settings, profile).phonemes(word)


def speak_word(book: Book, settings, word: str, ipa: str | None = None, role: str | None = None,
               text: str | None = None, respelling: str = "", profile: dict | None = None,
               marked: bool = False) -> np.ndarray:
    """The word said by the book's voice (role: "bridge" or "narrator"; None: role_for), on its own or,
    given text, in that sentence. With an IPA guide, voices that can't take phonemes follow the respelling if
    it's marked, else say it their own way. profile: another voice to say it with (the Pronunciations window's
    Voice)."""
    profile, _ = _profile(book, settings, word, ipa, role, respelling, profile, marked)
    from .bridge_audio import speakable
    return np.asarray(_speaker(settings, profile).speak(speakable(text or word)), dtype=np.float32)
