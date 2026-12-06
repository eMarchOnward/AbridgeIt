"""Import, matching and chapter extraction, using a generated EPUB and ffmpeg-made audio."""
from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from abridgeit.library import Book, add_to_book, import_paths, same_book, scan_library, title_key

HAS_FFMPEG = shutil.which("ffmpeg") is not None
LOREM = ("It was a bright cold day in April and the clocks were striking thirteen. " * 12).strip()


def make_epub(path: Path, title="The Test Book", author="Jane Q. Writer") -> Path:
    chapters = [("part1.xhtml", "Part One", "<h1>Part One</h1>"),
                ("ch1.xhtml", "Chapter 1: Arrival", f"<h2>Chapter 1</h2><p>{LOREM}</p>"),
                ("ch2.xhtml", "Chapter 2: Departure",
                 f'<h2 id="c2">Chapter 2</h2><p>{LOREM}</p><h2 id="c3">Chapter 3</h2><p>{LOREM}</p>')]
    nav_items = ('<li><a href="part1.xhtml">Part One</a><ol>'
                 '<li><a href="ch1.xhtml">Chapter 1: Arrival</a></li>'
                 '<li><a href="ch2.xhtml#c2">Chapter 2: Departure</a></li>'
                 '<li><a href="ch2.xhtml#c3">Chapter 3: Return</a></li></ol></li>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        manifest = "".join(f'<item id="i{n}" href="{f}" media-type="application/xhtml+xml"/>'
                           for n, (f, _, _) in enumerate(chapters))
        spine = "".join(f'<itemref idref="i{n}"/>' for n in range(len(chapters)))
        z.writestr("OEBPS/content.opf",
                   f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                   f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title>'
                   f'<dc:creator>{author}</dc:creator></metadata>'
                   f'<manifest>{manifest}<item id="nav" href="nav.xhtml" properties="nav" '
                   f'media-type="application/xhtml+xml"/></manifest><spine>{spine}</spine></package>')
        z.writestr("OEBPS/nav.xhtml",
                   f'<html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>{nav_items}'
                   f'</ol></nav></body></html>')
        for f, _, body in chapters:
            z.writestr(f"OEBPS/{f}", f"<html><body>{body}</body></html>")
    return path


def make_audio(path: Path, album: str, artist: str, seconds: float = 1.0, chapters: int = 0) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if chapters:
        meta = path.with_suffix(".ffmeta")
        step = int(seconds * 1000 / chapters)
        meta.write_text(";FFMETADATA1\n" + "".join(
            f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={i * step}\nEND={(i + 1) * step}\ntitle=Chapter {i + 1}\n"
            for i in range(chapters)), encoding="utf-8")
        cmd += ["-i", str(meta), "-map_metadata", "1", "-map_chapters", "1", "-c:a", "aac", "-f", "mp4"]
    cmd += ["-metadata", f"album={album}", "-metadata", f"artist={artist}", str(path)]
    subprocess.run(cmd, check=True)
    return path


def test_title_matching():
    assert title_key("The Hobbit: Or There and Back Again") == "hobbit"
    assert title_key("Hobbit (Unabridged)") == "hobbit"
    assert same_book("The Hobbit", "J.R.R. Tolkien", "Hobbit [Unabridged]", "Tolkien")
    assert not same_book("The Hobbit", "J.R.R. Tolkien", "The Hobbit", "Someone Else")
    assert same_book("Dune", "", "Dune", "Frank Herbert")


def test_epub_chapters(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    epub = make_epub(tmp_path / "book.epub")
    report = import_paths(root, [epub], "copy")
    assert epub.exists()                          # copy mode leaves the source
    book = report.books[0]
    assert book.folder.name == "The Test Book - Jane Q. Writer"
    titles = [c.title for c in book.chapters()]
    # "Part One" is too short to stand alone, so it merges into chapter 1
    assert titles == ["Chapter 1 Arrival", "Chapter 2 Departure", "Chapter 3 Return"]
    assert "Part One" in book.chapters()[0].path.read_text(encoding="utf-8")
    assert all(c.words() > 50 for c in book.chapters())


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_import_mp3_folder_matches_epub(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    src = tmp_path / "download" / "Jane Writer - The Test Book"
    src.mkdir(parents=True)
    for i in range(1, 4):
        make_audio(src / f"{i:02d}.mp3", "The Test Book (Unabridged)", "Jane Writer; Narrator Person")
    import_paths(root, [make_epub(tmp_path / "book.epub")], "move")
    report = import_paths(root, [src], "move")
    books = scan_library(root)
    assert len(books) == 1, report.messages
    book = books[0]
    assert [f.name for f in book.audio_files] == ["01.mp3", "02.mp3", "03.mp3"]
    assert all(f.parent.name == "audio" for f in book.audio_files)
    assert not src.exists()                       # emptied source folder is removed


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_m4b_new_book_then_epub_on_card(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    m4b = make_audio(tmp_path / "audiobook.m4b", "Another Story", "Sam Author", seconds=3, chapters=3)
    report = import_paths(root, [m4b], "move")
    book = report.books[0]
    assert book.folder.name == "Another Story - Sam Author"
    from abridgeit.audio import audio_parts
    assert [p.title for p in audio_parts(book.audio_files)] == ["Chapter 1", "Chapter 2", "Chapter 3"]

    # An EPUB with a different title dropped on this book's card still goes in, as a copy.
    epub = make_epub(tmp_path / "other.epub", title="Different Title")
    add_to_book(book, [epub], "copy")
    book = Book.load(book.folder)
    assert book.epub and epub.exists() and len(book.chapters()) == 3

    # A second EPUB is refused.
    report = add_to_book(book, [make_epub(tmp_path / "third.epub")], "copy")
    assert "already has its EPUB" in report.messages[0]


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_link_mode_leaves_files_and_relinks(tmp_path):
    src, root = tmp_path / "originals", tmp_path / "library"
    src.mkdir()
    root.mkdir()
    epub = make_epub(src / "book.epub")
    folder = src / "Jane Q. Writer - The Test Book"
    folder.mkdir()
    a1 = make_audio(folder / "01.mp3", "The Test Book", "Jane Q. Writer")
    a2 = make_audio(folder / "02.mp3", "The Test Book", "Jane Q. Writer")

    import_paths(root, [epub, folder], "link")
    assert epub.exists() and a1.exists() and a2.exists()            # nothing moved
    [book] = scan_library(root)
    assert book.is_linked and book.epub == epub.resolve()
    assert book.audio_files == [a1.resolve(), a2.resolve()]
    assert book.chapters()                                           # extracted from the linked EPUB
    assert not list(book.folder.glob("*.epub")) and not (book.folder / "audio" / "01.mp3").exists()

    # timing data written before linking (relative paths into the book folder) finds the files by name
    assert book.resolve_audio(["audio/02.mp3"]) == [a2.resolve()]

    # the audiobook folder moves: the book reports it missing, then one located file relinks the rest
    moved = src / "moved"
    shutil.move(str(folder), str(moved))
    book = Book.load(book.folder)
    assert book.audio_files == [] and len(book.missing) == 2
    assert book.relink(moved / "02.mp3") == []
    assert [p.name for p in book.audio_files] == ["01.mp3", "02.mp3"]
    assert Book.load(book.folder).audio_files[0].parent == moved.resolve()

    # removing a linked file from the book leaves the file itself alone
    book.unlink_audio([book.audio_files[0]])
    assert [p.name for p in Book.load(book.folder).audio_files] == ["02.mp3"] and (moved / "01.mp3").exists()


def test_abridged_length_counts_abridged_chapters_as_played(tmp_path):
    from abridgeit.store import Alignment, Segment, Version
    b = Book(tmp_path / "Book")
    (b.folder / "chapters").mkdir(parents=True)
    for name in ("01 One", "02 Two", "03 Three"):
        (b.folder / "chapters" / f"{name}.md").write_text(f"# {name}\n\nText.", encoding="utf-8")
    one, two, three = b.chapters()
    assert b.abridged_length(3600) is None                    # nothing abridged: the full length only
    for ch, (a, z) in ((one, (0, 1200)), (two, (1200, 2400)), (three, (2400, 3600))):
        b.store.save_alignment(ch, Alignment(["a.mp3"], [Segment(0, a, z)], []))
    b.store.save_version(one, Version(40, [[0, 1]], [], [Segment(0, 0, 300), Segment(0, 600, 800)]), "")
    b.store.save_version(three, Version(50, [[0, 1]], [], [Segment(0, 2400, 3000)]), "")
    assert b.abridged_length(3600) == (3600 - 700 - 600, False)  # chapter two plays in full
    b.store.set_no_audio([three], True)                          # read as text: its audio isn't counted as cut
    assert b.abridged_length(3600) == (3600 - 700, False)


def test_abridged_length_adds_spoken_bridges_and_estimates_the_rest(tmp_path):
    import json
    from abridgeit import bridge_audio
    from abridgeit.library import BRIDGE_SECONDS, BRIDGE_SECONDS_PER_WORD
    from abridgeit.store import Alignment, Bridge, Segment, Version
    b = Book(tmp_path / "Book")
    (b.folder / "chapters").mkdir(parents=True)
    for name in ("01 One", "02 Two"):
        (b.folder / "chapters" / f"{name}.md").write_text(f"# {name}\n\nText.", encoding="utf-8")
    one, two = b.chapters()
    for ch in (one, two):
        b.store.save_alignment(ch, Alignment(["a.mp3"], [Segment(0, 0, 1000)], []))
        b.store.save_version(ch, Version(40, [[0, 1]], [Bridge(0, "Four words of bridge.")],
                                         [Segment(0, 0, 400)]), "")
    guess = BRIDGE_SECONDS + 4 * BRIDGE_SECONDS_PER_WORD
    seconds, estimated = b.abridged_length(2000)
    assert estimated and seconds == pytest.approx(800 + 2 * guess)
    # chapter one's bridge spoken, at half the typical pace: its real time, and chapter two's guessed at that pace
    clip = b.store.chapter_dir(one) / "bridges" / bridge_audio._clip_name(40, 0, "k", "Four words of bridge.")
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"")
    bridge_audio.manifest_path(b, one, 40).write_text(json.dumps(
        {"key": "k", "clips": [{"index": 0, "after": 0, "file": clip.name, "seconds": guess * 2}]}))
    seconds, estimated = b.abridged_length(2000)
    assert estimated and seconds == pytest.approx(800 + 4 * guess)


def _epub(path, pages, body):
    """A small EPUB of (file, contents title, id) pages; body(title, id) is each page's <body>."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        manifest = "".join(f'<item id="i{n}" href="{f}" media-type="application/xhtml+xml"/>' for n, (f, _, _) in enumerate(pages))
        z.writestr("content.opf",
                   '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title></metadata>'
                   f'<manifest>{manifest}<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
                   '</manifest><spine>' + "".join(f'<itemref idref="i{n}"/>' for n in range(len(pages))) + '</spine></package>')
        links = "".join(f'<li><a href="{f}#{i}">{t}</a></li>' for f, t, i in pages)
        z.writestr("nav.xhtml", '<html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>'
                                f'{links}</ol></nav></body></html>')
        for f, t, i in pages:
            z.writestr(f, f'<html><head><title>x</title></head>{body(t, i)}</html>')
    return path


def test_a_contents_entry_can_point_at_a_whole_page(tmp_path):
    """Calibre puts a page's id on its <body>: each such page still starts its own chapter."""
    from abridgeit.epub import read_chunks
    pages = [("p1.xhtml", "Preface", "pre"), ("p2.xhtml", "The Conceit of Hindsight", "con"),
             ("p3.xhtml", "The General Prologue", "gen")]
    path = _epub(tmp_path / "calibre.epub", pages, lambda t, i: f'<body id="{i}"><p>{t.upper()}</p><p>{LOREM}</p></body>')
    assert [c.title for c in read_chunks(path)] == [t for _, t, _ in pages]


def test_pages_named_xml_are_read_and_comments_left_out(tmp_path):
    from abridgeit.epub import read_chunks
    pages = [("c01.xml", "One", "a"), ("c02.xml", "Two", "b")]
    path = _epub(tmp_path / "xml.epub", pages,
                 lambda t, i: f'<body><h1 id="{i}">{t}</h1><!--<img src="old.jpg" alt="old"/>--><p>{LOREM}</p></body>')
    chunks = read_chunks(path)
    assert [c.title for c in chunks] == ["One", "Two"]
    assert not any("old.jpg" in c.text for c in chunks)


def test_an_older_copy_of_a_book_doesnt_put_back_what_another_saved(tmp_path):
    """The book page, the summary and the player each hold a copy: one saving mustn't undo another's settings."""
    from abridgeit import voices
    from abridgeit.library import Book
    from abridgeit.settings import Settings
    folder = tmp_path / "book"
    folder.mkdir()
    Book(folder, title="T", author="A").save_meta()
    page, summary = Book.load(folder), Book.load(folder)
    page.voices = {"narrator": {"conversion": "chirp - iapetus"}}
    page.dictionaries = ["d.txt"]
    page.save_meta()                                       # Book settings → Save, on the page's copy
    assert voices.profile(summary, Settings(), "narrator")["conversion"] == "chirp - iapetus"   # seen at once
    summary2 = Book.load(folder)
    page.voices = {}
    page.save_meta()
    summary2.genre = "fiction"                             # an older copy saves something else
    summary2.save_meta()
    again = Book.load(folder)
    assert again.voices == {} and again.genre == "fiction"
    assert again.dictionaries == [str(tmp_path / "_dictionaries" / "d.txt")]     # a bare name: the library's own
