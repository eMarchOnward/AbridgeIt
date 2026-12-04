"""The Wiktionary dictionary (built from a small Kaikki-style sample) and per-book pronunciations."""
from __future__ import annotations

import gzip
import json

import pytest

from abridgeit import dictionary as dic

SAMPLE = [
    {"word": "mouse", "lang_code": "en", "pos": "noun",
     "sounds": [{"ipa": "/maʊs/", "tags": ["US"]}, {"ipa": "[mʌʊs]", "tags": ["UK"]}],
     "forms": [{"form": "mice", "tags": ["plural"]}],
     "senses": [{"glosses": ["A small rodent."], "examples": [{"text": "The cat chased a mouse."}]}],
     "etymology_text": "From Old English mūs."},
    {"word": "mice", "lang_code": "en", "pos": "noun",
     "senses": [{"glosses": ["plural of mouse"], "form_of": [{"word": "mouse"}]}]},
    {"word": "run", "lang_code": "en", "pos": "verb", "sounds": [{"ipa": "/ɹʌn/"}],
     "forms": [{"form": "running", "tags": ["present", "participle"]}, {"form": "ran", "tags": ["past"]}],
     "senses": [{"glosses": ["To move swiftly on foot."]}]},
    {"word": "cat", "lang_code": "en", "pos": "noun", "sounds": [{"ipa": "/kæt/"}],
     "senses": [{"glosses": ["A small domesticated feline."]}]},
    {"word": "walk", "lang_code": "en", "pos": "verb", "senses": [{"glosses": ["To move on foot."]}]},
    {"word": "Katze", "lang_code": "de", "pos": "noun", "senses": [{"glosses": ["cat"]}]},
]


@pytest.fixture
def d(tmp_path):
    src = tmp_path / "sample.jsonl.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        for e in SAMPLE:
            f.write(json.dumps(e) + "\n")
    meta = dic.build(src, out=tmp_path / "dict.sqlite")
    assert meta["entries"] == "5"                                   # the German entry is skipped
    return dic.Dictionary(tmp_path / "dict.sqlite")


def test_lookup_forms_and_cleanup(d):
    r = d.lookup("Mice,")
    assert {e.word for e in r.entries} == {"mice", "mouse"} and r.via == "mouse"
    assert [p.ipa for p in r.pronunciations] == ["maʊs", "mʌʊs"]       # slashes and brackets removed
    assert r.pronunciations[0].label == "US"
    assert d.lookup("running").entries[0].word == "run"                 # through its forms
    assert d.lookup("Cats’").entries[0].word == "cat"                   # curly apostrophe, plural
    assert d.lookup("walked").entries[0].word == "walk"                 # suffix guess
    assert d.lookup("“Cat”").entries[0].data["senses"][0]["glosses"] == ["A small domesticated feline."]
    assert d.lookup("Katze").entries == []
    assert d.lookup("zzzz").entries == []


def test_book_dictionary_respeaks_only_sentences_using_the_word(tmp_path, monkeypatch):
    pytest.importorskip("soundfile")
    import numpy as np
    import abridgeit.speech.engines as engines
    from abridgeit import narration, pronounce
    from abridgeit.library import Book, import_paths
    from abridgeit.settings import Settings
    from test_library import make_epub

    spoken = []

    class Fake:
        def __init__(self, *_):
            pass

        def speak(self, text):
            spoken.append(text)
            return np.zeros(2400, dtype=np.float32)

    monkeypatch.setattr(engines, "make_speaker", Fake)
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    ch = book.chapters()[1]                       # "Chapter 2" heading + 12 identical sentences
    sentences = Settings(narrator_voice={"paragraphs": False})   # a sentence at a time
    narration.narrate_chapter(book, ch, "full", sentences)
    first = len(spoken)
    pronounce.save(book, "April", "ˈeɪpɹəl")                            # in each of the 12 sentences
    assert "April = /ˈeɪpɹəl/" in pronounce.book_dictionary(book).read_text(encoding="utf-8")
    narration.narrate_chapter(book, ch, "full", sentences)
    again = spoken[first:]
    # the 12 sentences are identical, so they share one clip: spoken once, the heading not at all
    assert len(again) == 1 and "April" in again[0]
    pronounce.save(book, "Zorblax", "ˈzɔɹblæks")                        # in no sentence
    narration.narrate_chapter(book, ch, "full", sentences)
    assert len(spoken) == first + 1
