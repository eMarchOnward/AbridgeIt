"""An EPUB that isn't the audiobook's edition: replacing it, saying so, and matching it as well as possible."""
from types import SimpleNamespace as NS

import pytest

from abridgeit import library
from abridgeit.align import rough_times
from abridgeit.audio_gaps import Gap, other_edition
from abridgeit.audiotools import Word
from abridgeit.epub import read_chunks
from abridgeit.library import Book
from abridgeit.store import Segment
from abridgeit.textprep import chapter_sentences

from test_divide import _epub, _paras


def _recycle(monkeypatch):
    import shutil
    monkeypatch.setattr(library, "send2trash", lambda p: shutil.rmtree(p) if library.Path(p).is_dir() else library.Path(p).unlink())


def _book(tmp_path, body="<p>Old text. </p>" + _paras(2)):
    d = tmp_path / "old"
    d.mkdir()
    book = Book(tmp_path / "lib", title="T")
    book.folder.mkdir()
    book.link_epub(_epub(d, [body]))
    book.extract_chapters()
    root = book.store.root
    for sub in ("transcripts", "chapters/01 Book", "summary"):
        (root / sub).mkdir(parents=True)
        (root / sub / "x.json").write_text("{}")
    book.store.set_no_audio(book.chapters(), True)
    book.store.set_speed(1.5)
    book.store.set_matched_all()
    return book


def test_replace_epub(tmp_path, monkeypatch):
    _recycle(monkeypatch)
    book = _book(tmp_path)
    old = book.epub
    (tmp_path / "new").mkdir()
    new = _epub(tmp_path / "new", ["<p>New text.</p>" + _paras(2)])
    assert book.replace_epub(new) == 1
    assert book.epub == new and old.exists() and "New text" in book.chapters()[0].path.read_text(encoding="utf-8")
    assert [p.name for p in book.store.root.iterdir() if p.is_dir()] == ["transcripts"]
    assert not book.store.no_audio(book.chapters()[0]) and not book.store.matched_all() and book.store.speed() == 1.5
    assert Book.load(book.folder).epub == new


def test_replace_epub_that_cant_be_read_changes_nothing(tmp_path, monkeypatch):
    _recycle(monkeypatch)
    book = _book(tmp_path)
    bad = tmp_path / "bad.epub"
    bad.write_text("not an epub")
    with pytest.raises(Exception):
        book.replace_epub(bad)
    assert book.epub and book.chapters() and (book.store.root / "summary").exists()


def test_remove_epub_then_add_another(tmp_path, monkeypatch):
    _recycle(monkeypatch)
    book = _book(tmp_path)
    old = book.epub
    book.remove_epub()
    assert book.epub is None and not book.chapters() and old.exists()
    library.add_to_book(book, [old])
    assert book.epub == old and book.chapters()


def test_replace_epub_in_the_folder_by_one_of_the_same_name(tmp_path, monkeypatch):
    _recycle(monkeypatch)
    book = _book(tmp_path)
    path = book.epub
    book.replace_epub(path, "copy")                     # the linked file, copied in
    assert book.epub.parent == book.folder and path.exists()
    with pytest.raises(ValueError):
        book.replace_epub(book.epub, "copy")
    (tmp_path / "new").mkdir()
    book.replace_epub(_epub(tmp_path / "new", ["<p>New text.</p>" + _paras(2)]), "copy")
    assert "New text" in book.chapters()[0].path.read_text(encoding="utf-8")


def test_other_edition_hint(tmp_path):
    chapters = [NS(title=f"C{n}") for n in range(10)]
    for c in chapters:
        (tmp_path / c.title).mkdir()
        (tmp_path / c.title / "alignment.json").write_text("{}")
    book = NS(chapters=lambda: chapters, store=NS(chapter_dir=lambda c: tmp_path / c.title))
    gap = lambda where, printed=(): Gap(0, 90, [], where, 200, "", list(printed))
    inside = [gap(f"inside “C{n}”") for n in range(3)]
    assert "different edition" in other_edition(book, inside)
    assert not other_edition(book, inside[:2] + inside[:2])                        # two chapters only
    assert not other_edition(book, [gap(f"inside “C{n}”", ["A box"]) for n in range(5)])
    assert not other_edition(book, [gap("after “C9”"), gap("between “C1” and “C2”"), *inside[:2]])


def test_strays_dont_stretch_a_sentence():
    (a, b, c) = chapter_sentences("# T\n\nThe cat sat on the mat. The land has an uncertain future now. Dogs bark at night.")[1:]
    said = "the cat sat on the mat".split() + ["the", "land"] + ["zzz"] * 200 + "has an uncertain future now dogs bark at night".split()
    heard = [Word(w, 0, i * .5, i * .5 + .4) for i, w in enumerate(said)]
    ta, tb, tc = rough_times([a, b, c], heard)
    assert tb[1] > 100 and tb[2] - tb[1] < 5 and ta[2] < 4 and tc[1] > tb[1]


def test_footnotes_in_a_file_of_their_own(tmp_path):
    text = "<p>One fact.<a href='f1.html#n1'><sup>*1</sup></a> More.</p><p>Two.<a href='f1.html#n2'><sup>&#8224;</sup></a></p>"
    notes = ("<div id='d'><p id='n1'><sup>*1</sup> The first note.<br/><a href='f0.html#l1'>Return to text.</a></p>"
             "<p id='n2'>&#8224; The second note.</p></div>")
    (chunk,) = read_chunks(_epub(tmp_path, [text + _paras(1), notes]))
    sents = chapter_sentences(chunk.text)
    assert [s.text for s in sents if s.kind == "note" and "Return" not in s.text][0] == "The first note."
    assert len([s for s in sents if s.refs]) == 2 and "Return to text" not in chunk.text
    numbered = text.replace("*1", "1").replace("&#8224;", "2")            # endnotes at the back of the book stay there
    (chunk,) = read_chunks(_epub(tmp_path, [numbered + _paras(1), notes.replace("*1", "1").replace("&#8224;", "2")]))
    assert not [s for s in chapter_sentences(chunk.text) if s.kind == "note"]


def test_ignoring_a_stretch_and_the_report(tmp_path, monkeypatch):
    from abridgeit import audio_gaps
    from abridgeit.store import Alignment, Sentence
    book = _book(tmp_path)
    audio = tmp_path / "book.mp3"
    audio.write_bytes(b"")
    monkeypatch.setattr(audio_gaps, "duration", lambda f: 600.0)
    import abridgeit.audio as audio_mod
    monkeypatch.setattr(audio_mod, "duration", lambda f: 600.0)
    book.audio_files = [audio]
    ch = book.chapters()[0]
    book.store.set_no_audio([ch], False)
    book.store.save_alignment(ch, Alignment([str(audio)], [Segment(0, 0.0, 500.0)],
                                            [Sentence(0, 0, "Old text.", "text", 0, 1.0, 2.0)], "whisper-tiny.en", 0, "title"))
    gap = lambda a, b: Gap(a, b, [Segment(0, a, b)], "after “Book”", 300, "thanks for listening",
                           heard=["thanks for listening", "middle", "the end"])
    credits = gap(500, 600)
    audio_gaps.ignore(book, credits, "Credits or music")
    assert credits.ignored == "Credits or music"
    again = [gap(503, 598), gap(100, 200)]                  # matched again: the ends moved a little
    audio_gaps._mark_ignored(book, again)
    assert again[0].ignored == "Credits or music" and not again[1].ignored
    assert audio_gaps.active(again) == [again[1]]
    audio_gaps.ignore(book, again[0], "")                   # not ignored any more
    assert book.store.ignored_gaps() == [] and not again[0].ignored

    audio_gaps.ignore(book, again[0], "Credits or music")
    text = audio_gaps.report(book, again)
    assert "| 1 | Book |" in text and "file 1 0:00:00–0:08:20" in text and "⚠" in text and "| title |" in text
    assert "Ignored by the reader: Credits or music" in text and "- Ends: “the end”" in text
    assert "## Unmatched audio" in text and "book.mp3" in text
