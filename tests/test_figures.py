"""Pictures and section breaks for the reader: found in the EPUB, placed between paragraphs, and kept or left
out of abridged chapters by the rules in figures.insert."""
from __future__ import annotations

import struct
import zipfile
import zlib

from abridgeit import figures as fg
from abridgeit.library import Book
from abridgeit.textprep import FIGURE, paragraphs, paragraphs_and_marks

TEXT = "It was a bright cold day in April and the clocks were striking thirteen. " * 8


def _png(w: int, h: int) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x00" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _epub(path):
    orn = '<p class="c"><img src="images/orn.png" alt=""/></p>'
    pages = [
        ("ch1.xhtml", "One", f'<h1>One <img src="images/icon.png"/></h1><p>{TEXT}</p>{orn}<p>Second {TEXT}</p>'
                             f'<p><img src="images/map.png" alt="A map"/></p><p>Map of the river.</p><p>{TEXT}</p>'),
        ("ch2.xhtml", "Two", f"<h1>Two</h1><p>{TEXT}</p>{orn}<p>More {TEXT}</p><hr/><p>Last {TEXT}</p>{orn}"),
    ]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        manifest = "".join(f'<item id="i{n}" href="{f}" media-type="application/xhtml+xml"/>'
                           for n, (f, _, _) in enumerate(pages))
        spine = "".join(f'<itemref idref="i{n}"/>' for n in range(len(pages)))
        z.writestr("OEBPS/content.opf",
                   f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                   f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Figures</dc:title></metadata>'
                   f'<manifest>{manifest}<item id="nav" href="nav.xhtml" properties="nav" '
                   f'media-type="application/xhtml+xml"/></manifest><spine>{spine}</spine></package>')
        items = "".join(f'<li><a href="{f}">{t}</a></li>' for f, t, _ in pages)
        z.writestr("OEBPS/nav.xhtml", f'<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
                                      f'<nav epub:type="toc"><ol>{items}</ol></nav></body></html>')
        for f, _, body in pages:
            z.writestr(f"OEBPS/{f}", f"<html><body>{body}</body></html>")
        z.writestr("OEBPS/images/orn.png", _png(40, 10))
        z.writestr("OEBPS/images/icon.png", _png(12, 12))
        z.writestr("OEBPS/images/map.png", _png(300, 200))
    return path


def test_ornament_lines_are_marks_and_paragraphs_stay_the_same():
    md = "# T\n\nOne two.\n\n* * *\n\nThree four.\n\n" + FIGURE + "\n\nFive.\n\n* * *\nSix.\n\n- item one\n"
    paras, marks = paragraphs_and_marks(md)
    assert [p.text for p in paras] == ["T", "One two.", "Three four.", "Five.", "* * Six.", "item one"]
    assert marks == [(2, "* * *"), (3, FIGURE)]               # "* * *" running into text stays as it was
    assert [p.text for p in paragraphs(md)] == [p.text for p in paras]


def test_image_sizes_and_dividers():
    assert fg.image_size(_png(43, 13)) == (43, 13)
    assert fg.is_divider(43, 43, 13) and fg.is_divider(1, 470, 46)      # reused; a thin strip
    assert not fg.is_divider(1, 379, 310) and not fg.is_divider(5, 600, 400)


def test_line_up_allows_a_title_line():
    assert fg._line_up(["a", "b", "c"], ["Title", "a", "b", "c"]) == [1, 2, 3, 4]
    assert fg._line_up(["a", "b", "c", "d"], ["w", "x", "y", "z"]) is None


def test_figures_are_found_between_the_right_paragraphs(tmp_path):
    b = Book(tmp_path / "Book")
    b.folder.mkdir()
    b.epub = _epub(b.folder / "figures.epub")
    b.extract_chapters()
    found = fg.chapter_figures(b)
    one, two = b.chapters()
    ps = paragraphs(one.path.read_text(encoding="utf-8"))
    f1 = found[one.path.stem]
    assert [(f.kind, f.src.split("/")[-1]) for f in f1] == [("divider", "orn.png"), ("picture", "map.png")]
    assert ps[f1[0].para].text.startswith("Second") and ps[f1[1].para].text == "Map of the river."
    assert (f1[1].width, f1[1].height, f1[1].text) == (300, 200, "A map")
    assert [f.kind for f in found[two.path.stem]] == ["divider", "divider", "divider"]   # ornament, rule, ornament
    assert fg.chapter_figures(b) == found                                   # kept, not worked out again


def _blocks(kinds_paras):
    blocks = [(k, [(None, "x")]) for k, _ in kinds_paras]
    return blocks, [p for _, p in kinds_paras]


def test_full_chapter_shows_everything():
    blocks, paras = _blocks([("heading", 0), ("para", 1), ("para", 2)])
    figs = [fg.Figure(2, "divider", "o.png"), fg.Figure(3, "picture", "m.png")]
    out = fg.insert(blocks, paras, figs, None)
    assert [k for k, _ in out] == ["heading", "para", "divider", "para", "picture"]


def test_abridged_dividers_stay_once_and_pictures_need_their_text():
    # kept: 1 and 6; cut: 2-5. Dividers before 3 and 5 (a whole section cut): one stays, after the bridge.
    blocks, paras = _blocks([("heading", 0), ("para", 1), ("bridge", None), ("para", 6)])
    figs = [fg.Figure(3, "divider", "o.png"), fg.Figure(5, "divider", "o.png"),
            fg.Figure(4, "picture", "m.png"),          # between cut paragraphs: left out
            fg.Figure(6, "picture", "k.png"),          # before a kept paragraph: stays
            fg.Figure(1, "divider", "o.png"),          # right after the heading: left out
            fg.Figure(7, "divider", "o.png")]          # after the last kept text: left out
    out = fg.insert(blocks, paras, figs, {0, 1, 6})
    assert [(k, t[0][1]) for k, t in out] == [("heading", "x"), ("para", "x"), ("bridge", "x"),
                                             ("divider", "image:o.png"), ("picture", "k.png"), ("para", "x")]
