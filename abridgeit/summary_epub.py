"""Summaries as an EPUB 3: one book's, or several books' in order, each a part with its sections as chapters.

What the summary window shows, as pages: headings, paragraphs, lists, and excerpts set off as quotes with
the chapter they come from. Links within a summary (a concept in the overview, a key term's concept) go to
that section; links to the full summary from a brief go there only if it's in the EPUB too.
"""
from __future__ import annotations

import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from . import summary_doc as sd
from .summary import author as author_of

CSS = """\
body { font-family: serif; line-height: 1.5; margin: 0 1em; }
h1 { font-size: 1.6em; margin: 1.5em 0 .3em; line-height: 1.25; }
h2 { font-size: 1.35em; margin: 1.2em 0 .6em; line-height: 1.3; }
h3 { font-size: 1.1em; margin: 1.2em 0 .4em; }
p { margin: 0 0 .8em; }
li { margin-bottom: .4em; }
.byline { font-style: italic; margin-bottom: 2em; }
.kind { text-transform: uppercase; letter-spacing: .08em; font-size: .8em; color: #666; }
.small { font-size: .8em; color: #666; }
.cover { text-align: center; margin: 1.5em 0; }
.cover img { max-width: 70%; max-height: 60vh; }
blockquote { margin: .4em 0 1.2em; padding-left: 1em; border-left: 3px solid #999; }
blockquote .from { font-size: .8em; color: #666; font-style: italic; }
a { color: inherit; }
"""


@dataclass
class Part:
    book: object                  # a Book
    doc: list[sd.Section]
    label: str                    # "Summary", "Brief", "Recap"…
    cover: bytes | None = None


def rich(text: str) -> str:
    """Plain text with *emphasis* and **bold**, as XHTML."""
    t = escape(text.strip(), quote=False)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    return re.sub(r"(?<!\w)[*_]([^*_]+)[*_](?!\w)", r"<em>\1</em>", t)


def _page(title: str, body: str) -> str:
    return ("<?xml version='1.0' encoding='utf-8'?>\n<!DOCTYPE html>\n"
            "<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='en' xml:lang='en'>"
            f"<head><meta charset='utf-8'/><title>{escape(title)}</title>"
            "<link rel='stylesheet' type='text/css' href='style.css'/></head>"
            f"<body>{body}</body></html>")


def _image_type(data: bytes) -> tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data[:3] == b"GIF":
        return "gif", "image/gif"
    return "jpg", "image/jpeg"


def _section_html(sec: sd.Section, where: dict[str, str], full_of: str | None) -> str:
    """One section's blocks. where: a summary anchor ("c3") -> its file#anchor; full_of: the full summary's
    part prefix, for a brief's links to it (None: not in this EPUB)."""
    out, bullets = [], False

    def link(href: str, inner: str) -> str:
        if href.startswith("#") and href[1:] in where:
            return f"<a href='{where[href[1:]]}'>{inner}</a>"
        if href.startswith("full:") and full_of is not None:
            return f"<a href='{full_of}{href[5:] or 'top'}.xhtml'>{inner}</a>"
        return inner

    for b in sec.blocks:
        if (b.kind == "li") != bullets:
            out.append("</ul>" if bullets else "<ul>")
            bullets = not bullets
        if b.kind == "h":
            out.append(f"<h2 id='{sec.anchor}'>{rich(b.text)}</h2>")
        elif b.kind == "h3":
            out.append(f"<h3>{rich(b.text)}</h3>")
        elif b.kind == "li":
            out.append(f"<li>{rich(b.text)}</li>")
        elif b.kind == "small":
            out.append(f"<p class='small'>{escape(b.text)}</p>")
        elif b.kind == "x":
            paras = "".join(f"<p>{rich(q)}</p>" for q in b.text.split("\n\n") if q.strip())
            src = (b.x or {}).get("title", "")
            out.append(f"<blockquote>{paras}" + (f"<p class='from'>From “{escape(src)}”</p>" if src else "")
                       + "</blockquote>")
        else:
            lead = ""
            if b.lead:
                lead = f"<strong>{rich(b.lead)}</strong>"
                lead = link(b.href, lead) if b.href else lead
                lead += "<br/>" if b.href else ". "
            links = [link(to, escape(label)) for label, to in b.links]
            links = [x for x in links if x.startswith("<a ")]
            tail = f"<br/><span class='small'>{' · '.join(links)}</span>" if links else ""
            out.append(f"<p>{lead}{rich(b.text)}{tail}</p>")
    if bullets:
        out.append("</ul>")
    return "".join(out)


def write(parts: list[Part], dest: Path, title: str, author: str = "") -> int:
    """Write the EPUB. Returns the number of pages (title pages and sections)."""
    several = len(parts) > 1
    files: list[tuple[str, str]] = []          # (name, xhtml)
    images: list[tuple[str, bytes, str]] = []  # (name, data, media type)
    nav: list[tuple[str, str, list[tuple[str, str]]]] = []      # (label, href, [(label, href)])
    # which part is the full summary of each book, for a brief's links to it
    full_part = {}
    for n, p in enumerate(parts):
        if p.label == "Summary":
            full_part[id(p.book)] = f"b{n + 1}_"
    if several:
        files.append(("title.xhtml", _page(title, f"<h1>{escape(title)}</h1>"
                                         + (f"<p class='byline'>{escape(author)}</p>" if author else "")
                                         + "<ul>" + "".join(f"<li>{escape(p.book.display_title)} "
                                                            f"<span class='small'>({escape(p.label)})</span></li>"
                                                            for p in parts) + "</ul>")))
    for n, p in enumerate(parts, 1):
        pre = f"b{n}_"
        name = p.book.display_title
        by = author_of(p.book)
        where = {sec.anchor: f"{pre}{sec.anchor}.xhtml#{sec.anchor}" for sec in p.doc}
        img = ""
        if p.cover:
            ext, media = _image_type(p.cover)
            images.append((f"{pre}cover.{ext}", p.cover, media))
            img = f"<div class='cover'><img src='{pre}cover.{ext}' alt=''/></div>"
        head = f"{pre}title.xhtml"
        files.append((head, _page(name, f"<p class='kind'>{escape(p.label)}</p><h1>{escape(name)}</h1>"
                                        + (f"<p class='byline'>{escape(by)}</p>" if by else "") + img)))
        own = full_part.get(id(p.book))
        full_of = own if own and own != pre else None
        subs = []
        for sec in p.doc:
            fname = f"{pre}{sec.anchor}.xhtml"
            files.append((fname, _page(f"{name}: {sec.title}", _section_html(sec, where, full_of))))
            subs.append((sec.title, fname, []))
        nav.append((f"{name} ({p.label})" if several else name, head, subs))
    if not several:                                   # one book: its sections are the contents
        nav = [(nav[0][0], nav[0][1], [])] + nav[0][2]

    def nav_list(items) -> str:
        return "<ol>" + "".join(f"<li><a href='{h}'>{escape(t)}</a>" + (nav_list(s) if s else "") + "</li>"
                                for t, h, s in items) + "</ol>"
    nav_page = _page("Contents", f"<nav epub:type='toc' id='toc'><h1>Contents</h1>{nav_list(nav)}</nav>")

    ident = f"urn:uuid:{uuid.uuid4()}"
    order = 0

    def ncx(items) -> str:
        nonlocal order
        out = ""
        for t, h, s in items:
            order += 1
            out += (f"<navPoint id='n{order}' playOrder='{order}'><navLabel><text>{escape(t)}</text></navLabel>"
                    f"<content src='{h}'/>" + ncx(s) + "</navPoint>")
        return out
    ncx_doc = ("<?xml version='1.0' encoding='utf-8'?>"
               "<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/' version='2005-1'>"
               f"<head><meta name='dtb:uid' content='{ident}'/></head>"
               f"<docTitle><text>{escape(title)}</text></docTitle><navMap>{ncx(nav)}</navMap></ncx>")

    manifest = ["<item id='nav' href='nav.xhtml' media-type='application/xhtml+xml' properties='nav'/>",
                "<item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/>",
                "<item id='css' href='style.css' media-type='text/css'/>"]
    cover_id = ""
    for i, (name, _, media) in enumerate(images):
        iid = f"img{i}"
        props = ""
        if i == 0:
            cover_id, props = iid, " properties='cover-image'"
        manifest.append(f"<item id='{iid}' href='{name}' media-type='{media}'{props}/>")
    spine = []
    for i, (name, _) in enumerate(files):
        manifest.append(f"<item id='p{i}' href='{name}' media-type='application/xhtml+xml'/>")
        spine.append(f"<itemref idref='p{i}'/>")
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    opf = ("<?xml version='1.0' encoding='utf-8'?>"
           "<package xmlns='http://www.idpf.org/2007/opf' version='3.0' unique-identifier='id'>"
           "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
           f"<dc:identifier id='id'>{ident}</dc:identifier><dc:title>{escape(title)}</dc:title>"
           + (f"<dc:creator>{escape(author)}</dc:creator>" if author else "")
           + f"<dc:language>en</dc:language><meta property='dcterms:modified'>{modified}</meta>"
           + (f"<meta name='cover' content='{cover_id}'/>" if cover_id else "")
           + f"</metadata><manifest>{''.join(manifest)}</manifest>"
           f"<spine toc='ncx'><itemref idref='nav' linear='no'/>{''.join(spine)}</spine></package>")
    container = ("<?xml version='1.0' encoding='utf-8'?>"
                 "<container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
                 "<rootfiles><rootfile full-path='OEBPS/content.opf' media-type='application/oebps-package+xml'/>"
                 "</rootfiles></container>")
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.stem + ".part.epub")
    with zipfile.ZipFile(partial, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav_page, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx_doc, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
        for name, data, _ in images:
            z.writestr(f"OEBPS/{name}", data, compress_type=zipfile.ZIP_STORED)
        for name, xhtml in files:
            z.writestr(f"OEBPS/{name}", xhtml, compress_type=zipfile.ZIP_DEFLATED)
    partial.replace(dest)
    return len(files)


def book_cover(book) -> bytes | None:
    """The book's cover for its title page: the EPUB's."""
    if getattr(book, "epub", None):
        from .covers import epub_cover
        try:
            return epub_cover(Path(book.epub))
        except Exception:
            return None
    return None
