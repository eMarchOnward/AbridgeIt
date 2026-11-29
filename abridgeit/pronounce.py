"""Saying a word, and fixing how a book's voices say it.

Each book can have its own pronunciation dictionary, pronunciation.txt in its folder, in the same
format as epub2tts-kokoro's ("word = /phonemes/", standard IPA as Wiktionary writes it). It comes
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
#   word = /phonemes/      exact sounds in IPA, e.g.  Smolin = /ˈsmoʊlɪn/
#   word = respelling      sounds-like spelling, e.g.  Nguyen = win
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


def save(book: Book, word: str, ipa: str) -> None:
    """Add (or replace) the word's entry in the book's dictionary."""
    p = book_dictionary(book)
    if not p.exists():
        p.write_text(HEADER, encoding="utf-8")
    dictionary_tools().set_entry(str(p), f"{word} = /{ipa.strip().strip('/[]')}/")


def remove(book: Book, word: str) -> None:
    p = book_dictionary(book)
    if p.exists():
        dictionary_tools().remove_entry(str(p), word)


def _profile(book: Book, settings, word: str, ipa: str | None) -> tuple[dict, Path | None]:
    """The book's voice profile; with an IPA guide, a one-line dictionary for the word goes first."""
    p = voices.profile(book, settings, role_for(book))
    if ipa is None:
        return p, None
    tmp = Path(tempfile.gettempdir()) / "abridgeit_word_guide.txt"
    tmp.write_text(f"{word} = /{ipa.strip().strip('/[]')}/\n", encoding="utf-8")
    return {**p, "dictionaries": [str(tmp)] + list(p.get("dictionaries") or [])}, tmp


def _speaker(settings, profile: dict):
    from epub2tts_kokoro.engines import make_speaker
    return make_speaker(voices.tts_settings(profile, settings))


def phonemes(book: Book, settings, word: str, ipa: str | None = None) -> str:
    profile, _ = _profile(book, settings, word, ipa)
    return _speaker(settings, profile).phonemes(word)


def speak_word(book: Book, settings, word: str, ipa: str | None = None) -> np.ndarray:
    profile, _ = _profile(book, settings, word, ipa)
    return np.asarray(_speaker(settings, profile).speak(word), dtype=np.float32)
