"""Footnotes in EPUB pages (notes.py) and finding where each is read (align.note_times)."""
from __future__ import annotations

from bs4 import BeautifulSoup

from abridgeit import notes
from abridgeit.align import note_times, rough_times
from abridgeit.audiotools import Word
from abridgeit.textprep import chapter_sentences


def _extract(html: str, name: str = "OEBPS/ch2.xhtml") -> str:
    soup = BeautifulSoup(html, "html.parser")
    notes.extract(soup, name)
    return " ".join(soup.get_text(" ").split()).replace(" [^", "[^").replace(" ,", ",")


def test_marked_footnote_with_hidden_endnote_and_heading():
    """More Everything Forever's layout: a hidden endnote marker, a 'Footnote' heading, a doc-footnote."""
    out = _extract("""<body><section>
      <p>There is no trend here.<a href="#fn9fn" id="fn9"><sup>i</sup></a> The text goes on.</p>
      <p style="visibility:hidden;"><a epub:type="noteref" href="notes.xhtml#en3" role="doc-noteref"><sup>1</sup></a></p>
      <h1>Footnote</h1>
      <p class="footnote" id="fn9fn" role="doc-footnote"><a href="ch2.xhtml#fn9" role="doc-backlink">i</a> Going through the flaws.<br/>1. One more.</p>
    </section></body>""")
    assert "There is no trend here.[^fn9fn] The text goes on." in out
    assert out.endswith("[^fn9fn]: Going through the flaws. 1. One more.")
    assert "Footnote" not in out.replace("[^fn9fn]", "")         # the heading went with the note


def test_chapter_notes_list_citations_and_endnotes():
    """Philosophy of AI's layout: a Notes list at the chapter's end, and citations that must stay."""
    out = _extract("""<body>
      <p>Published in <a epub:type="biblioref" role="doc-biblioref" href="#ref7">1641</a>, with 80 per annum.<sup><a href="#en1" id="R1">1</a></sup></p>
      <p>Elsewhere a note at the back.<sup><a href="notes.xhtml#n44" role="doc-noteref">44</a></sup></p>
      <h2>Notes</h2>
      <ol><li epub:type="endnote" id="en1">Hodges (1983, p. 57). <a href="#R1" role="doc-backlink">⏎</a></li></ol>
      <section role="doc-bibliography"><ul><li id="ref7">Descartes (1641).</li></ul></section>
    </body>""")
    assert "Published in 1641, with 80 per annum.[^en1]" in out          # the citation year stays
    assert "Elsewhere a note at the back." in out and "44" not in out  # a back-of-book number goes
    assert "[^en1]: Hodges (1983, p. 57)." in out
    assert "Notes" not in out.split("[^en1]:")[0].split("back.")[1]     # the emptied list's heading went


def test_contents_and_index_pages_are_left_alone():
    links = "".join(f'<p>Entry {n}, <a href="ch{n}.xhtml#p{n}">{n}</a></p>' for n in range(1, 40))
    out = _extract(f"<body>{links}</body>", "OEBPS/index.xhtml")
    assert "Entry 7, 7" in out


def test_notes_become_sentences_and_are_timed_where_read():
    md = ("# Chapter\n\nThe author makes a claim.[^a] Then she goes on with more text here.\n\n"
          "[^a]: A side remark about the claim, read aloud.\n")
    sents = chapter_sentences(md)
    assert [s.kind for s in sents] == ["heading", "text", "text", "note"]
    assert sents[1].refs == ("a",) and sents[3].note == "a"
    spoken = ("chapter the author makes a claim a side remark about the claim read aloud "
              "then she goes on with more text here").split()
    heard = [Word(w, 0, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(spoken)]
    body = [s for s in sents if s.kind != "note"]
    times = dict(zip((s.id for s in body), rough_times(body, heard)))
    found = note_times(sents, [times.get(s.id) for s in sents], heard)
    assert found[3][1] == 3.0                     # "a side remark" starts at word 6: 6 * 0.5 s


def test_a_link_inside_a_removed_link_is_skipped():
    # a reference to another page's notes, with a second link nested in it: removing the outer one takes both
    html = ('<html><body><p>Words of the chapter run on here.<sup><a href="notes.html#n1">'
            '<a href="notes.html#n1">1</a></a></sup> More words.</p></body></html>')
    soup = BeautifulSoup(html, "html.parser")
    assert notes.extract(soup, "ch1.html") == 0
    assert "1" not in soup.get_text()
