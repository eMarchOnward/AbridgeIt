"""EPUB 3 Media Overlays for an exported EPUB: the audio plays with the text highlighted, in any
reader that supports them (Thorium, Storyteller, Apple Books, …).

After the export has abridged the pages, each sentence with timing is wrapped in a
<span id="…"> (one per run of text, when italics or links split it), and each page gets a SMIL
file listing, in order, which span plays which stretch of which audio file. The audio itself
goes into the EPUB: the book's original files as they are (MP3 or M4B/M4A), other formats
(FLAC narration, WAV bridges) converted to MP3. Spoken bridges play where their text sits;
footnotes play where the narrator reads them.

Readers need EPUB 3 for this: an EPUB 2 book is raised to 3.0 (a navigation page made from its
table of contents, and the modified date EPUB 3 asks for).
"""
from __future__ import annotations

import io
import posixpath
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

SMIL = "http://www.w3.org/ns/SMIL"
EPUB_NS = "http://www.idpf.org/2007/ops"
ACTIVE = "-epub-media-overlay-active"
ACTIVE_STYLE = f".{ACTIVE} {{ background-color: rgba(255, 214, 102, 0.55); }}"
CORE = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".mp4": "audio/mp4", ".aac": "audio/mp4"}
JOIN_GAP = 1.5          # seconds of pause between sentences that play on, rather than being skipped
NO_CREATE = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


@dataclass
class Timed:                   # where a sentence (or a bridge) is in the audio
    audio: int                 # index into Overlay.audio
    start: float
    end: float
    note: bool = False


@dataclass
class Overlay:
    folder: str                                           # the OPF's folder inside the zip ("" or "OEBPS")
    audio: list[tuple[str, Path]] = field(default_factory=list)      # (zip name, file to store)
    smil: dict[str, tuple[str, float]] = field(default_factory=dict)   # page name -> (smil name, seconds)
    files: dict[str, bytes] = field(default_factory=dict)              # smil files (and a nav page)
    nav: str | None = None                                # a made navigation page (EPUB 2 books)
    synced: set[int] = field(default_factory=set)         # chapters (chunk index) with audio
    tmp: tempfile.TemporaryDirectory | None = None

    @property
    def seconds(self) -> float:
        return sum(s for _, s in self.smil.values())

    def close(self):
        if self.tmp:
            self.tmp.cleanup()


def _clock(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    return f"{h}:{m:02d}:{rest / 1000:06.3f}"


def _transcode(src: Path, dest: Path) -> None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-c:a", "libmp3lame",
                        "-b:a", "96k", str(dest)], capture_output=True, text=True, creationflags=NO_CREATE)
    if r.returncode != 0:
        raise RuntimeError(f"Couldn't convert {src.name} to MP3: {r.stderr.strip()[:300]}")


class AudioFiles:
    """The audio the overlay refers to, each file stored once."""

    def __init__(self, ov: Overlay):
        self.ov = ov
        self.index: dict[str, int] = {}

    def add(self, path: Path) -> int:
        key = str(Path(path).resolve()).lower()
        if key in self.index:
            return self.index[key]
        n = len(self.ov.audio) + 1
        suffix = path.suffix.lower()
        if suffix in CORE:
            store = path
            name = f"a{n:03d}{'.m4a' if CORE[suffix] == 'audio/mp4' else suffix}"
        else:
            if self.ov.tmp is None:
                self.ov.tmp = tempfile.TemporaryDirectory(prefix="abridgeit-overlay-")
            store = Path(self.ov.tmp.name) / f"a{n:03d}.mp3"
            _transcode(path, store)
            name = store.name
        zip_name = posixpath.join(self.ov.folder, "audio", name) if self.ov.folder else f"audio/{name}"
        self.ov.audio.append((zip_name, store))
        self.index[key] = len(self.ov.audio) - 1
        return self.index[key]


def media_type(zip_name: str) -> str:
    return CORE.get(posixpath.splitext(zip_name)[1].lower(), "audio/mpeg")


# ---------------------------------------------------------------- timing of every sentence

def sentence_times(book, chunk_chapter: dict, choice: dict, versions: dict, files: AudioFiles,
                   progress=lambda *_: None) -> tuple[dict, dict]:
    """(chunk, sentence id) -> Timed, for the sentences the export keeps; and
    (chunk, bridge index) -> Timed for spoken bridges."""
    from . import bridge_audio
    times, bridges = {}, {}
    todo = [(c, ch) for c, ch in chunk_chapter.items() if choice.get(c) in ("full", "abridged")]
    for n, (c, ch) in enumerate(todo):
        al = book.store.alignment(ch)
        if al is None:
            continue
        progress(f"Gathering the audio: {ch.title}", n / max(1, len(todo)))
        paths = book.store.audio_paths(al)
        v = versions.get(c) if choice.get(c) == "abridged" else None
        kept = v.kept_ids() if v else None
        seq = [s for s in al.sentences if s.start is not None and s.end is not None and s.file is not None
               and s.end > s.start and (kept is None or s.id in kept)]
        if v is not None:
            seq = [s for s in seq if s.kind != "note"]           # an abridged chapter leaves notes out
        if not seq:
            continue
        used = {}
        for s in seq:
            if s.file not in used:
                if s.file >= len(paths) or not paths[s.file].exists():
                    continue
                used[s.file] = files.add(paths[s.file])
        main = [s for s in seq if s.kind != "note" and s.file in used]
        for i, s in enumerate(main):
            end = s.end
            nxt = main[i + 1] if i + 1 < len(main) else None
            # Play on through the pause before the next sentence, so the audio isn't chopped up
            # (not across a cut: the next kept sentence is then further on).
            if nxt is not None and nxt.file == s.file and 0 <= nxt.start - s.end < JOIN_GAP:
                end = nxt.start
            times[(c, s.id)] = Timed(used[s.file], s.start, end)
        for s in seq:
            if s.kind == "note" and s.file in used:
                times[(c, s.id)] = Timed(used[s.file], s.start, s.end, note=True)
        if v is not None and v.bridges:
            clips = bridge_audio.clips(book, ch, v.keep_percent)
            for clip in clips or []:
                if clip.path.exists():
                    bridges[(c, clip.index)] = Timed(files.add(clip.path), 0.0, clip.seconds)
    return times, bridges


# ---------------------------------------------------------------- wrapping sentences in spans

def _wrap(page, pieces: list[tuple[int, int, int, str]]) -> None:
    """pieces: (slot, start, end, id) — wrap that stretch of the slot's text in a span with the id.
    Within a slot they're done right to left, so earlier offsets stay valid."""
    ns = etree.QName(page.body).namespace
    tag = f"{{{ns}}}span" if ns else "span"
    by_slot: dict[int, list] = {}
    for p in pieces:
        by_slot.setdefault(p[0], []).append(p)
    for n, items in by_slot.items():
        s = page.slots[n]
        for _, a, b, sid in sorted(items, key=lambda p: -p[1]):
            text = s.el.text if s.kind == "text" else s.el.tail
            span = etree.Element(tag)
            span.set("id", sid)
            span.text = text[a:b]
            span.tail = text[b:]
            if s.kind == "text":
                s.el.text = text[:a]
                s.el.insert(0, span)
            else:
                s.el.tail = text[:a]
                s.el.addnext(span)


def mark_page(page, times: dict, used_ids: set[str]) -> list[tuple[object, tuple, float]]:
    """Wrap the page's timed sentences in spans. Returns (span id, sentence key, share of the
    sentence's time) for each piece."""
    runs: list[list] = []               # [key, slot, first tok, last tok]
    for t in page.toks:
        key = t.owner if t.owner and t.owner[1] is not None and t.owner in times else None
        if key is None:
            continue
        if runs and runs[-1][0] == key and runs[-1][1] == t.slot:
            runs[-1][3] = t
        else:
            runs.append([key, t.slot, t, t])
    # character ranges: the words, with an opening quote before and punctuation after
    total: dict[tuple, int] = {}
    ranges = []
    last_end: dict[int, int] = {}
    for key, slot, first, last in runs:
        s = page.slots[slot]
        text = s.el.text if s.kind == "text" else s.el.tail
        a, b = first.start, last.end
        while a > last_end.get(slot, 0) and not text[a - 1].isspace() and not text[a - 1].isalnum():
            a -= 1
        while b < len(text) and not text[b].isspace() and not text[b].isalnum():
            b += 1
        last_end[slot] = b
        ranges.append((key, slot, a, b))
        total[key] = total.get(key, 0) + (b - a)
    count: dict[tuple, int] = {}
    pieces, out = [], []
    for key, slot, a, b in ranges:
        k = count.get(key, 0)
        count[key] = k + 1
        base = f"ao{key[0] + 1}-{key[1]}" + (f"-{k}" if k else "")
        sid, extra = base, 1
        while sid in used_ids:
            sid, extra = f"{base}x{extra}", extra + 1
        used_ids.add(sid)
        pieces.append((slot, a, b, sid))
        out.append((sid, key, (b - a) / max(1, total[key])))
    _wrap(page, pieces)
    return out


def add_style(page) -> None:
    root = page.tree.getroot()
    ns = etree.QName(root).namespace
    head = next((e for e in root if isinstance(e.tag, str) and etree.QName(e).localname == "head"), None)
    if head is None:
        return
    style = etree.SubElement(head, f"{{{ns}}}style" if ns else "style")
    style.set("type", "text/css")
    style.text = ACTIVE_STYLE


# ---------------------------------------------------------------- SMIL

def smil_file(page_name: str, smil_name: str, pars: list[tuple[str, str, float, float]], ov: Overlay) -> bytes:
    """pars: (element id, audio zip name, begin, end), in playing order."""
    E = lambda t: f"{{{SMIL}}}{t}"
    root = etree.Element(E("smil"), nsmap={None: SMIL, "epub": EPUB_NS}, version="3.0")
    body = etree.SubElement(root, E("body"))
    here = posixpath.dirname(smil_name)
    text_ref = posixpath.relpath(page_name, here) if here else page_name
    seq = etree.SubElement(body, E("seq"), id="seq1")
    seq.set(f"{{{EPUB_NS}}}textref", text_ref)
    for n, (el_id, audio, begin, end) in enumerate(pars, start=1):
        par = etree.SubElement(seq, E("par"), id=f"par{n}")
        etree.SubElement(par, E("text"), src=f"{text_ref}#{el_id}")
        src = posixpath.relpath(audio, here) if here else audio
        etree.SubElement(par, E("audio"), src=src, clipBegin=f"{begin:.3f}s", clipEnd=f"{end:.3f}s")
    return etree.tostring(root, xml_declaration=True, encoding="utf-8", pretty_print=True)


def build_page(page, times: dict, bridges: dict, bridge_els: list, ov: Overlay, used_ids: set[str]) -> bool:
    """Wrap and time one page; returns whether it got an overlay."""
    pieces = mark_page(page, times, used_ids)
    entries = []                                 # (element, element id, audio, begin, end, note)
    by_id = {}
    for el in page.body.iter():
        if isinstance(el.tag, str) and el.get("id"):
            by_id[el.get("id")] = el
    shares: dict[tuple, float] = {}
    for sid, key, share in pieces:
        t = times[key]
        length = t.end - t.start
        begin = t.start + length * shares.get(key, 0.0)
        shares[key] = shares.get(key, 0.0) + share
        end = t.start + length * min(1.0, shares[key])
        entries.append((by_id.get(sid), sid, t.audio, begin, end, t.note))
    for el, key in bridge_els:
        t = bridges.get(key)
        if t is None or el.getparent() is None:
            continue
        bid = f"aob{key[0] + 1}-{key[1]}"
        while bid in used_ids:
            bid += "x"
        used_ids.add(bid)
        el.set("id", bid)
        entries.append((el, bid, t.audio, t.start, t.end, False))
    if not entries:
        return False
    order = {id(e): n for n, e in enumerate(page.body.iter())}
    main = sorted((e for e in entries if not e[5]), key=lambda e: order.get(id(e[0]), 0))
    # Footnotes play where the narrator read them: after the last passage that comes before in the audio.
    for note in sorted((e for e in entries if e[5]), key=lambda e: (e[2], e[3])):
        at = 0
        for i, e in enumerate(main):
            if not e[5] and (e[2], e[3]) <= (note[2], note[3]) and e[2] == note[2]:
                at = i + 1
        main.insert(at, note)
    smil_name = re.sub(r"\.[^./]+$", "", page.name) + ".smil"
    pars = [(e[1], ov.audio[e[2]][0], e[3], e[4]) for e in main]
    ov.files[smil_name] = smil_file(page.name, smil_name, pars, ov)
    ov.smil[page.name] = (smil_name, sum(e[4] - e[3] for e in main))
    add_style(page)
    return True


# ---------------------------------------------------------------- package

def edit_opf(root, opf_path: str, ov: Overlay, version: str) -> None:
    """Manifest items for the SMIL and audio files, media-overlay links, durations, and (for an
    EPUB 2 book) what EPUB 3 needs."""
    ns = etree.QName(root).namespace
    Q = lambda t: f"{{{ns}}}{t}" if ns else t
    local = lambda e: etree.QName(e).localname if isinstance(e.tag, str) else ""
    folder = posixpath.dirname(opf_path)
    rel = lambda name: posixpath.relpath(name, folder) if folder else name
    full = lambda href: posixpath.normpath(posixpath.join(folder, href))
    metadata = next(e for e in root if local(e) == "metadata")
    manifest = next(e for e in root if local(e) == "manifest")
    ids = {e.get("id") for e in root.iter() if isinstance(e.tag, str) and e.get("id")}

    def new_id(base: str) -> str:
        n, out = 1, base
        while out in ids:
            n += 1
            out = f"{base}-{n}"
        ids.add(out)
        return out

    items = {full(i.get("href", "")): i for i in manifest if local(i) == "item"}
    for n, (page, (smil, seconds)) in enumerate(sorted(ov.smil.items()), start=1):
        item = items.get(page)
        if item is None:
            continue
        sid = new_id(f"mo-{n:03d}")
        etree.SubElement(manifest, Q("item"), id=sid, href=rel(smil), **{"media-type": "application/smil+xml"})
        item.set("media-overlay", sid)
        meta = etree.SubElement(metadata, Q("meta"), property="media:duration", refines=f"#{sid}")
        meta.text = _clock(seconds)
    for n, (zip_name, _) in enumerate(ov.audio, start=1):
        etree.SubElement(manifest, Q("item"), id=new_id(f"audio-{n:03d}"), href=rel(zip_name),
                         **{"media-type": media_type(zip_name)})
    meta = etree.SubElement(metadata, Q("meta"), property="media:duration")
    meta.text = _clock(ov.seconds)
    meta = etree.SubElement(metadata, Q("meta"), property="media:active-class")
    meta.text = ACTIVE
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    modified = next((e for e in metadata if local(e) == "meta" and e.get("property") == "dcterms:modified"), None)
    if modified is None:
        modified = etree.SubElement(metadata, Q("meta"), property="dcterms:modified")
    modified.text = stamp
    if not version.startswith("3"):
        root.set("version", "3.0")
        if ov.nav:
            etree.SubElement(manifest, Q("item"), id=new_id("abridgeit-nav"), href=rel(ov.nav),
                             properties="nav", **{"media-type": "application/xhtml+xml"})


def nav_from_ncx(ncx: bytes, ncx_name: str, nav_name: str, title: str) -> bytes:
    """An EPUB 3 navigation page with the (edited) NCX's table of contents."""
    tree = etree.parse(io.BytesIO(ncx))
    local = lambda e: etree.QName(e).localname if isinstance(e.tag, str) else ""
    X = "http://www.w3.org/1999/xhtml"
    html = etree.Element(f"{{{X}}}html", nsmap={None: X, "epub": EPUB_NS})
    head = etree.SubElement(html, f"{{{X}}}head")
    etree.SubElement(head, f"{{{X}}}title").text = title
    body = etree.SubElement(html, f"{{{X}}}body")
    nav = etree.SubElement(body, f"{{{X}}}nav")
    nav.set(f"{{{EPUB_NS}}}type", "toc")
    nav.set("id", "toc")
    etree.SubElement(nav, f"{{{X}}}h1").text = "Contents"
    here, there = posixpath.dirname(ncx_name), posixpath.dirname(nav_name)

    def fill(parent_ol, point):
        for np in (c for c in point if local(c) == "navPoint"):
            label = "".join(next((c for c in np.iter() if local(c) == "text"), etree.Element("x")).itertext()).strip()
            content = next((c for c in np if local(c) == "content"), None)
            li = etree.SubElement(parent_ol, f"{{{X}}}li")
            a = etree.SubElement(li, f"{{{X}}}a" if content is not None else f"{{{X}}}span")
            a.text = label or "—"
            if content is not None:
                path, _, frag = content.get("src", "").partition("#")
                target = posixpath.normpath(posixpath.join(here, path))
                href = posixpath.relpath(target, there) if there else target
                a.set("href", href + (f"#{frag}" if frag else ""))
            if any(local(c) == "navPoint" for c in np):
                fill(etree.SubElement(li, f"{{{X}}}ol"), np)

    nav_map = next((e for e in tree.getroot().iter() if local(e) == "navMap"), None)
    ol = etree.SubElement(nav, f"{{{X}}}ol")
    if nav_map is not None:
        fill(ol, nav_map)
    if not len(ol):
        etree.SubElement(etree.SubElement(ol, f"{{{X}}}li"), f"{{{X}}}span").text = title
    return etree.tostring(html, xml_declaration=True, encoding="utf-8", doctype="<!DOCTYPE html>")
