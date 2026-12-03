"""Abridged EPUB export on a generated EPUB: cuts, bridges, leaving a chapter out, title and TOC."""
from __future__ import annotations

import zipfile

from lxml import etree

from abridgeit import epub_export as ex
from abridgeit.library import Book, import_paths
from abridgeit.store import Bridge, Version

from test_library import LOREM, make_epub

SENT = "It was a bright cold day in April and the clocks were striking thirteen."
X = "{http://www.w3.org/1999/xhtml}"


def _text(z, name):
    return " ".join(" ".join(etree.fromstring(z.read(name)).itertext()).split())


def test_export_abridges_bridges_and_leaves_out(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    chapters = book.chapters()
    assert [c.title for c in chapters] == ["Chapter 1 Arrival", "Chapter 2 Departure", "Chapter 3 Return"]
    ch2 = chapters[1]
    # keep the heading and the first four sentences of chapter 2, then a bridge
    book.store.save_version(ch2, Version(40, [[0, 4]], [Bridge(4, "The *rest* of the day passes.")], [],
                                         words_kept=60, words_total=170), "")
    rows = ex.chapter_rows(book)
    assert [r.choice for r in rows] == ["full", "abridged", "full"]
    rows[2].choice = "omit"                                     # chapter 3 shares chapter 2's page
    out = tmp_path / "out.epub"
    report = ex.export(book, rows, out)
    assert (report.abridged, report.full, report.omitted, report.unmatched) == (1, 1, 1, [])

    with zipfile.ZipFile(out) as z:
        assert z.namelist()[0] == "mimetype"
        page = _text(z, "OEBPS/ch2.xhtml")
        assert page.count(SENT) == 4                           # 12 in the original chapter 2, chapter 3 gone
        assert "The rest of the day passes." in page           # the bridge, emphasis marks removed
        assert "Chapter 3" not in page
        doc = etree.fromstring(z.read("OEBPS/ch2.xhtml"))
        bridge = next(p for p in doc.iter() if p.get("class") == "abridgeit-bridge")
        assert "italic" in bridge.get("style")
        assert _text(z, "OEBPS/ch1.xhtml").count(SENT) == LOREM.count(SENT)   # untouched
        opf = z.read("OEBPS/content.opf").decode()
        assert "The Test Book (Abridged)" in opf
        nav = [a.text for a in etree.fromstring(z.read("OEBPS/nav.xhtml")).iter() if etree.QName(a).localname == "a"]
        assert "Chapter 3: Return" not in nav and "Chapter 2: Departure" in nav

    with zipfile.ZipFile(book.epub) as orig:                    # the original is never changed
        assert _text(orig, "OEBPS/ch2.xhtml").count(SENT) == 24


def test_export_with_media_overlay(tmp_path):
    from abridgeit.store import Alignment, Segment, Sentence
    from abridgeit.textprep import chapter_sentences
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    ch1, ch2, _ = book.chapters()
    (book.folder / "a.mp3").write_bytes(b"ID3 not really audio")
    sents = chapter_sentences(ch1.path.read_text(encoding="utf-8"))
    timed = [Sentence(s.id, s.para, s.text, s.kind, file=0, start=i * 2.0, end=i * 2.0 + 1.5)
             for i, s in enumerate(sents)]
    book.store.save_alignment(ch1, Alignment(["a.mp3"], [Segment(0, 0, len(sents) * 2.0)], timed))
    rows = ex.chapter_rows(book)
    assert ex.can_sync(book)[0]
    out = tmp_path / "out.epub"
    report = ex.export(book, rows, out, overlay=True)
    assert report.synced == 1 and not report.upgraded

    S = "{http://www.w3.org/ns/SMIL}"
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert "OEBPS/audio/a001.mp3" in names and "OEBPS/ch1.smil" in names
        assert z.getinfo("OEBPS/audio/a001.mp3").compress_type == zipfile.ZIP_STORED
        smil = etree.fromstring(z.read("OEBPS/ch1.smil"))
        pars = list(smil.iter(f"{S}par"))
        assert len(pars) >= sum(s.kind == "text" for s in sents)   # ("Part One" sits on another page)
        page = etree.fromstring(z.read("OEBPS/ch1.xhtml"))
        ids = {e.get("id"): e for e in page.iter() if e.get("id")}
        begins = []
        for par in pars:
            frag = par.find(f"{S}text").get("src").split("#")[1]
            assert frag in ids                                   # every timed sentence has its span
            audio = par.find(f"{S}audio")
            assert audio.get("src") == "audio/a001.mp3"
            begins.append(float(audio.get("clipBegin")[:-1]))
            # the pause before the next sentence plays on rather than being skipped
        assert begins == sorted(begins)
        first = pars[0].find(f"{S}audio")
        assert float(first.get("clipEnd")[:-1]) == float(first.get("clipBegin")[:-1]) + 2.0
        assert _text(z, "OEBPS/ch1.xhtml").count(SENT) == LOREM.count(SENT)   # text unchanged
        opf = z.read("OEBPS/content.opf").decode()
        assert 'media-overlay="mo-001"' in opf and "application/smil+xml" in opf
        assert 'property="media:active-class"' in opf and 'refines="#mo-001"' in opf
        assert "ch2.smil" not in names                           # no timing for chapter 2


def test_bridge_styles():
    italic = ex._bridge_element("The *rest* of the day passes.", None)
    assert "italic" in italic.get("style") and italic.text == "The rest of the day passes."
    accented = ex._bridge_element("Later.", None, "accented")
    style = accented.get("style")
    assert "sans-serif" in style and "border-left" in style and "currentColor" in style and "#" not in style
