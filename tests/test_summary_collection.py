"""Several books' summaries as one EPUB and one audiobook, and which versions each book can give."""
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

from abridgeit import summary_collection as sc, summary_epub as se
from abridgeit.store import Segment
from abridgeit.summary_doc import Block, Section


def _book(title, author="A. Writer"):
    return NS(display_title=title, author=author, epub=None, audio_files=[])


def _doc(word):
    return [Section("Overview", "top", [Block("h", "Overview"), Block("p", f"The *{word}* thesis & more."),
                                        Block("h3", "Key concepts"),
                                        Block("p", "line", lead="1. First", href="#c1")]),
            Section("1. First", "c1", [Block("h", "1. First"), Block("li", "a point"),
                                       Block("x", "Quoted.\n\nSecond paragraph.", x={"title": "Chapter 2"}),
                                       Block("small", "From: Chapter 2")])]


def test_epub(tmp_path):
    a, b = _book("Alpha"), _book("Beta", "B. Other")
    brief = [Section("In brief", "top", [Block("h", "In brief"), Block("p", "x", lead="1. First", href="full:c1")])]
    parts = [se.Part(a, _doc("big"), "Summary", b"\x89PNG\r\n\x1a\n...."), se.Part(b, _doc("small"), "Summary"),
             se.Part(a, brief, "Brief")]
    out = tmp_path / "Summaries.epub"
    assert se.write(parts, out, "Summaries", sc.authors([a, b])) == 1 + 3 * 1 + 2 + 2 + 1
    z = zipfile.ZipFile(out)
    first = z.infolist()[0]
    assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
    for n in z.namelist():
        if n.endswith((".xhtml", ".opf", ".ncx", ".xml")):
            ET.fromstring(z.read(n))
    over = z.read("OEBPS/b1_top.xhtml").decode()
    assert "<em>big</em> thesis &amp; more." in over and "href='b1_c1.xhtml#c1'" in over
    concept = z.read("OEBPS/b1_c1.xhtml").decode()
    assert "<blockquote><p>Quoted.</p><p>Second paragraph.</p><p class='from'>From “Chapter 2”</p>" in concept
    assert "<ul><li>a point</li></ul>" in concept
    assert "href='b1_c1.xhtml'" in z.read("OEBPS/b3_top.xhtml").decode()     # the brief links to the full summary
    nav = z.read("OEBPS/nav.xhtml").decode()
    assert "Alpha (Summary)" in nav and "Beta (Summary)" in nav and nav.count("<ol>") == 4
    opf = z.read("OEBPS/content.opf").decode()
    assert "A. Writer, B. Other" in opf and "cover-image" in opf and "image/png" in opf
    assert not list(tmp_path.glob("*.part*"))


def test_one_book_epub_has_its_sections_as_contents(tmp_path):
    out = tmp_path / "one.epub"
    se.write([se.Part(_book("Alpha"), _doc("x"), "Brief")], out, "Alpha (Brief)")
    nav = zipfile.ZipFile(out).read("OEBPS/nav.xhtml").decode()
    assert nav.count("<ol>") == 1 and "title.xhtml" not in nav.replace("b1_title", "")


def test_choices(monkeypatch):
    book = _book("Novel")
    state = {"full": {"kind": "fiction", "whole": {"x": 1}}, "finished": False}
    monkeypatch.setattr(sc.sm, "load", lambda b: state["full"])
    monkeypatch.setattr(sc.sm, "load_brief", lambda b: None)
    monkeypatch.setattr(sc.recap, "finished", lambda b, s: state["finished"])
    kinds, why = sc.choices(book)
    assert kinds == [] and "ending" in why
    state["finished"] = True
    assert sc.choices(book) == (["recap", "recap_brief"], "")
    state["full"] = {"kind": "nonfiction"}
    assert sc.choices(book) == (["summary"], "")
    state["full"] = None
    assert sc.choices(book) == ([], "no summary yet")


def test_audio_joins_books_in_order(monkeypatch):
    a, b = _book("Alpha"), _book("Beta", "B. Other")
    tracks = {"Alpha": ([Path("a0"), Path("a1")], [Segment(0, 0, 1), Segment(1, 2, 3)], [0, 1]),
              "Beta": ([Path("b0")], [Segment(0, 0, 2)], [0])}
    docs = {"Alpha": [Section("Overview", "top"), Section("1. First", "c1")], "Beta": [Section("Overview", "top")]}
    its = {"Alpha": [NS(section=0), NS(section=1)], "Beta": [NS(section=0)]}
    monkeypatch.setattr(sc, "track", lambda e: tracks[e.book.display_title])
    monkeypatch.setattr(sc, "doc", lambda e: docs[e.book.display_title])
    monkeypatch.setattr(sc, "items", lambda e: its[e.book.display_title])
    got = {}
    from abridgeit import summary_export
    monkeypatch.setattr(summary_export, "export", lambda *a, **k: got.update(args=a, kw=k) or (6.0, 3))
    sc.export_audio([sc.Entry(b, "summary"), sc.Entry(a, "brief")], Path("x.m4b"), "Mine")
    _, files, segments, owner, sections, titles, dest, title = got["args"][:8]
    assert files == [Path("b0"), Path("a0"), Path("a1")]
    assert [(s.file, s.start) for s in segments] == [(0, 0), (1, 0), (2, 2)]
    assert owner == [0, 1, 2] and sections == [0, 1, 2]
    assert titles == ["Beta: Overview", "Alpha: Overview", "Alpha: 1. First"]
    assert got["kw"]["author"] == "B. Other, A. Writer"
