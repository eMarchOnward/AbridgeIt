"""Saying a word, and fixing how a book's voices say it.

Each book can have its own pronunciation dictionary, pronunciation.txt in its folder, in the same
format as the Dictionaries window's ("word = /phonemes/ | respelling", standard IPA as Wiktionary writes it). It comes
first among the voices' dictionaries for that book (voices.profile), so its entries win.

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
#   word = /phonemes/ | respelling    both: Kokoro uses the phonemes, voices that can't take
#                                     phonemes (Edge, Gemini) the respelling
# Matching is whole-word and ignores case. Add entries by double-clicking a word in the reader.
"""


def book_dictionary(book: Book) -> Path:
    return book.folder / "pronunciation.txt"


def role_for(book: Book) -> str:
    """The voice whose pronunciation matters for this book: the narrator if AbridgeIt reads it, else the bridges."""
    return "bridge" if book.audio_files else "narrator"


def entries(book: Book) -> dict[str, str]:
    p = book_dictionary(book)
    if not p.exists():
        return {}
    return dictionary_tools().load_dictionary(str(p))


def entry(word: str, ipa: str, respelling: str = "") -> str:
    """A dictionary line: 'word = /ipa/', or 'word = /ipa/ | respelling' for voices that can't take phonemes."""
    respelling = " ".join(respelling.replace("|", " ").split())
    return f"{word} = /{ipa.strip().strip('/[]')}/" + (f" | {respelling}" if respelling else "")


def save(book: Book, word: str, ipa: str, respelling: str = "") -> None:
    """Add (or replace) the word's entry in the book's dictionary."""
    p = book_dictionary(book)
    if not p.exists():
        p.write_text(HEADER, encoding="utf-8")
    dictionary_tools().set_entry(str(p), entry(word, ipa, respelling))


def remove(book: Book, word: str) -> None:
    p = book_dictionary(book)
    if p.exists():
        dictionary_tools().remove_entry(str(p), word)


def _profile(book: Book, settings, word: str, ipa: str | None, role: str | None = None,
             respelling: str = "") -> tuple[dict, Path | None]:
    """The book's voice profile; with an IPA guide, a one-line dictionary for the word goes first (with the
    respelling, for voices that can't take phonemes)."""
    p = voices.profile(book, settings, role or role_for(book))
    if ipa is None:
        return p, None
    tmp = Path(tempfile.gettempdir()) / "abridgeit_word_guide.txt"
    tmp.write_text(entry(word, ipa, respelling) + "\n", encoding="utf-8")
    return {**p, "dictionaries": [str(tmp)] + list(p.get("dictionaries") or [])}, tmp


def guided_speaker(book: Book, settings, guides: dict, role: str | None = None):
    """The book's voice, following guides {word: ipa or (ipa, respelling)} ahead of its dictionaries: one voice
    for many words."""
    p = voices.profile(book, settings, role or role_for(book))
    tmp = Path(tempfile.gettempdir()) / "abridgeit_word_guides.txt"
    pairs = {w: (g, "") if isinstance(g, str) else tuple(g) for w, g in guides.items()}
    tmp.write_text("".join(entry(w, ipa, sp) + "\n" for w, (ipa, sp) in pairs.items() if ipa.strip()),
                   encoding="utf-8")
    return _speaker(settings, {**p, "dictionaries": [str(tmp)] + list(p.get("dictionaries") or [])})


def _speaker(settings, profile: dict):
    from .speech.engines import make_speaker
    return make_speaker(voices.tts_settings(profile, settings))


def phonemes(book: Book, settings, word: str, ipa: str | None = None) -> str:
    profile, _ = _profile(book, settings, word, ipa)
    return _speaker(settings, profile).phonemes(word)


def speak_word(book: Book, settings, word: str, ipa: str | None = None, role: str | None = None,
               text: str | None = None, respelling: str = "") -> np.ndarray:
    """The word said by the book's voice (role: "bridge" or "narrator"; None: role_for), on its own or,
    given text, in that sentence. With an IPA guide, voices that can't take phonemes follow the respelling."""
    profile, _ = _profile(book, settings, word, ipa, role, respelling)
    from .bridge_audio import speakable
    return np.asarray(_speaker(settings, profile).speak(speakable(text or word)), dtype=np.float32)
