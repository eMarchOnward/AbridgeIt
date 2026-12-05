"""Finding chapters in books whose contents give none."""
import zipfile

import pytest

from abridgeit import divide as dv
from abridgeit.epub import read_chunks

PARA = "He walked on through the rain and said nothing to anyone at all that day. " * 14        # 210 words


def _epub(tmp_path, files, toc=(("Book", "f0.html"),)):
    path = tmp_path / "b.epub"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="c.opf"/></rootfiles></container>')
        items = "".join(f'<item id="i{n}" href="f{n}.html" media-type="application/xhtml+xml"/>' for n in range(len(files)))
        z.writestr("c.opf", '<package xmlns="http://www.idpf.org/2007/opf"><metadata/><manifest>' + items
                   + '<item id="ncx" href="t.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine toc="ncx">'
                   + "".join(f'<itemref idref="i{n}"/>' for n in range(len(files))) + "</spine></package>")
        z.writestr("t.ncx", '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>' + "".join(
            f'<navPoint><navLabel><text>{t}</text></navLabel><content src="{h}"/></navPoint>' for t, h in toc) + "</navMap></ncx>")
        for n, body in enumerate(files):
            z.writestr(f"f{n}.html", f"<html><body>{body}</body></html>")
    return path


def _paras(n, every=0, mark=""):
    return "".join((mark if every and i and i % every == 0 else "") + f"<p>{i}x {PARA}</p>" for i in range(n))


def test_headings(tmp_path):
    body = "".join(f"<h2>The {w} day</h2>" + _paras(18) for w in "ABCDEFGHIJKLM")
    chunks = read_chunks(_epub(tmp_path, [body]), True)
    assert len(chunks) == 13 and chunks[4].title == "The E day" and chunks[4].text.lstrip().startswith("## The E day")
    assert len(read_chunks(tmp_path / "b.epub")) == 1


@pytest.mark.parametrize("label", [lambda n: f"<p>{n}</p>", lambda n: f"<p><b>Chapter {dv.NUMBERS[n - 1].title()}</b></p>",
                                   lambda n: "<p>" + "I II III IV V VI VII VIII IX X XI XII".split()[n - 1] + "</p>"])
def test_chapter_lines(tmp_path, label):
    chunks = read_chunks(_epub(tmp_path, ["".join(label(n) + _paras(18) for n in range(1, 13))]), True)
    assert len(chunks) == 12
    assert chunks[5].title.startswith("Chapter") and chunks[5].text.startswith("# ")


def test_files(tmp_path):
    chunks = read_chunks(_epub(tmp_path, [f"<p>Night {n}</p>" + _paras(18) for n in range(12)]), True)
    assert [c.title for c in chunks][1:3] == ["Night 1", "Night 2"]


def test_scene_breaks_then_paragraphs(tmp_path):
    for mark in ("<p>&#160;</p>", "<hr/>", "<p>* * *</p>"):
        chunks = read_chunks(_epub(tmp_path, [_paras(210, 5, mark)]), True)
        assert len(chunks) == 9 and chunks[3].title == "Book, part 4"
        starts = [int(c.text.replace("* * *", "").replace("---", "").split("x")[0].strip()) for c in chunks]
        assert all(n % 5 == 0 for n in starts) and starts[0] == 0
        assert not any("ABRIDGEIT" in c.text for c in chunks)
    chunks = read_chunks(_epub(tmp_path, [_paras(210)]), True)
    assert max(dv.count(c.text) for c in chunks) <= dv.MOST
    chunks = read_chunks(_epub(tmp_path, [f"<p>{PARA * 210}</p>"]), True)           # no paragraphs at all
    assert max(dv.count(c.text) for c in chunks) <= dv.MOST


def test_real_chapters_stay_whole(tmp_path):
    toc = [(f"Chapter {n}", f"f{n}.html") for n in range(4)]
    chunks = read_chunks(_epub(tmp_path, [_paras(95, 5, "<hr/>")] * 4, toc), True)  # four of 20,000 words
    assert len(chunks) == 4


def test_notes_follow_their_citation(tmp_path):
    def make(title, text):
        return type("C", (), {"title": title, "text": text})()
    paras = [f"Paragraph {i}. {PARA}" for i in range(210)]
    paras[150] += "[^n1]"
    out = dv.divide([make("Book", "\n\n".join(paras + ["[^n1]: The note."]))], [], make)
    has = [c for c in out if "The note." in c.text]
    assert len(has) == 1 and "Paragraph 150." in has[0].text


def test_printed_contents_page(tmp_path):
    links = "".join(f"<p><a href='f{1 + n // 4}.html#s{n}'>The {n} tale</a></p>" for n in range(12))
    files = [f"<p>Contents</p>{links}"] + ["".join(f"<a id='s{f * 4 + k}'></a><p>Words first.</p>" + _paras(18)
                                                   for k in range(4)) for f in range(3)]
    chunks = read_chunks(_epub(tmp_path, files, [("Start", "f0.html"), ("All", "f1.html")]), True)
    assert [c.title for c in chunks[-3:]] == ["The 9 tale", "The 10 tale", "The 11 tale"]


def test_runaway_chapters_are_the_ones_far_longer_than_the_rest():
    from abridgeit.divide import runaway
    tale = [(f"Tale {i}", 1_500) for i in range(50)] + [("Mammal-like reptiles", 149_000), ("Bibliography", 60_000)]
    assert runaway(tale) == [50]                                    # the bibliography is left whole anyway
    novel = [("Culture Plate", 36_000), ("Imperium", 51_000), ("Machina Ex Machina", 27_000), ("Ludo", 20_000),
             ("Payoff", 9_000)]
    assert runaway(novel) == []                                     # a novel in a few long parts
    assert runaway([("Notes", 100), ("The whole book", 90_000)]) == [1]    # no contents at all
    assert runaway([("Long", 30_000)] + [("Short", 2_000)] * 10) == []     # long, but not far too long


def test_notes_sections_however_titled_are_not_read():
    for title in ["Notes", "Notes 3", "Notes: Introduction", "Notes to Chapter 2", "12. Notes"]:
        assert dv.NOT_READ.match(title), title
    for title in ["Notes from Underground", "Notes on a Scandal", "Chapter 3"]:
        assert not dv.NOT_READ.match(title), title
