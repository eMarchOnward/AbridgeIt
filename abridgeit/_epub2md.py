#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Vendored from ../epub2md/epub2md.py (originally epub2txt.py). Used for EPUB parsing only.
#
# Author: SPACESODA / ANTHONYC
# GitHub: https://github.com/SPACESODA/epub2txt
# License: MIT License

import sys
import os
import argparse
import zipfile
import xml.etree.ElementTree as ET
import urllib.parse
import shlex
import re
import posixpath
import shutil

# Graceful import for the mobi/AZW extraction library
try:
    import mobi as _mobi_lib
    MOBI_AVAILABLE = True
except ImportError:
    _mobi_lib = None
    MOBI_AVAILABLE = False

# Graceful import for the PDF extraction library
try:
    import pymupdf4llm
    import pymupdf
    PYMUPDF_AVAILABLE = True
except ImportError:
    pymupdf4llm = None
    pymupdf = None
    PYMUPDF_AVAILABLE = False

# Graceful import handling for BeautifulSoup
# Wraps this in a try-except block to provide an error message if the user hasn't installed the required 'beautifulsoup4' library yet.
try:
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    from bs4.element import NavigableString, Tag
    import warnings
    # Suppress warnings about parsing XML as HTML (common in EPUBs)
    # EPUBs often use XHTML which can trigger benign warnings in BeautifulSoup.
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
except ImportError:
    print("Error: Required library 'beautifulsoup4' is not installed. You may use the helper script to auto-install dependencies:")
    print("Mac/Linux: ./run.sh ")
    print("Windows: run.bat ")
    sys.exit(1)

# XML Namespaces used in EPUB standards.
# These URLs are required to correctly find tags within the EPUB's internal XML files.
NAMESPACES = {
    'n': 'urn:oasis:names:tc:opendocument:xmlns:container',
    'pkg': 'http://www.idpf.org/2007/opf',
    'dc': 'http://purl.org/dc/elements/1.1/'
}

BLOCK_TAGS = {
    'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'li', 'ul', 'ol', 'dl', 'dt', 'dd',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
    'article', 'section', 'main', 'header', 'footer', 'nav', 'aside',
    'blockquote', 'pre', 'hr'
}

PRE_TAGS = {'pre', 'code', 'samp', 'kbd', 'tt'}

SKIP_TAGS = {'script', 'style', 'title', 'meta', 'noscript'}

HEADING_TAGS = {
    'h1': 1,
    'h2': 2,
    'h3': 3,
    'h4': 4,
    'h5': 5,
    'h6': 6
}
MAX_HEADING_LEVEL = 6
ANCHOR_MARKER_TAG = 'epub2txt-sep'

def resolve_zip_path(base_dir: str, href: str) -> str:
    if not href:
        return ""
    href = urllib.parse.unquote(href)
    href = href.split('#', 1)[0]
    if not href:
        return ""
    if base_dir:
        return posixpath.normpath(posixpath.join(base_dir, href))
    return posixpath.normpath(href)

def split_toc_href(base_dir: str, href: str):
    if not href:
        return "", ""
    path_part, _, fragment = href.partition('#')
    path = resolve_zip_path(base_dir, path_part)
    fragment = urllib.parse.unquote(fragment) if fragment else ""
    return path, fragment


def get_epub_rootfile(zip_ref: zipfile.ZipFile) -> str:
    """
    Read META-INF/container.xml to find the path of the .opf file.
    
    Every valid EPUB must have a 'META-INF/container.xml' file.
    This file points to the 'rootfile' (usually ends in .opf), which contains the book's metadata and file structure.
    """
    try:
        # Read the container.xml file from inside the zip
        container_xml = zip_ref.read('META-INF/container.xml')
        root = ET.fromstring(container_xml)
        
        # Find the <rootfile> tag using the namespace
        rootfile_path = root.find(".//n:rootfile", NAMESPACES).attrib['full-path']
        return rootfile_path
    except Exception:
        # Fallback: If container.xml is missing or broken, search effectively
        # for any file ending in '.opf' to try and salvage the book.
        for name in zip_ref.namelist():
            if name.endswith('.opf'):
                return name
        raise ValueError(
            "Could not locate OPF rootfile in EPUB\n"
        )

def parse_opf(zip_ref: zipfile.ZipFile, opf_path: str):
    """
    Parse the OPF file to determine the reading order (spine) of the book.
    Returns the spine file paths and the TOC file path (if found).
    
    The OPF file has two critical sections:
    1. <manifest>: Lists ALL files in the book (images, styles, chapters).
    2. <spine>: Lists ONLY the reading order of the chapters (by ID).
    """
    # Read the OPF file content
    opf_content = zip_ref.read(opf_path)
    root = ET.fromstring(opf_content)
    
    # Create the OPF namespace map dynamically to handle varying versions (2.0 vs 3.0).
    # Some OPFs are un-namespaced; handle both cases.
    has_namespace = '}' in root.tag
    ns = {'pkg': root.tag.split('}')[0].strip('{')} if has_namespace else {}
    
    # 1. Parse Manifest: Map ID -> Href (File Path)
    # Creates a dictionary where valid IDs point to their actual file locations.
    manifest_items = {}
    nav_href = None
    ncx_href = None
    if has_namespace:
        manifest_items_iter = root.findall(".//pkg:manifest/pkg:item", ns)
    else:
        manifest_items_iter = root.findall(".//manifest/item")
    for item in manifest_items_iter:
        item_id = item.attrib.get('id')
        href = item.attrib.get('href')
        if not item_id or not href:
            continue
        properties = item.attrib.get('properties', '')
        if properties and 'nav' in properties.split():
            nav_href = href
        media_type = item.attrib.get('media-type', '')
        if media_type == 'application/x-dtbncx+xml':
            ncx_href = href
        manifest_items[item_id] = href
        
    # 2. Parse Spine: Get linear reading order
    # The spine tells the parser the order in which to display the items found in the manifest.
    spine_hrefs = []
    spine = root.find(".//pkg:spine", ns) if has_namespace else root.find(".//spine")
    if spine is not None:
        toc_id = spine.attrib.get('toc')
        if toc_id and toc_id in manifest_items:
            ncx_href = manifest_items[toc_id]
        if has_namespace:
            spine_items = spine.findall(".//pkg:itemref", ns)
        else:
            spine_items = spine.findall(".//itemref")
        for itemref in spine_items:
            # linear="no" marks auxiliary content (answer keys, pop-up notes)
            # outside the main reading flow
            if itemref.attrib.get('linear', 'yes').lower() == 'no':
                continue
            item_id = itemref.attrib.get('idref')
            if item_id in manifest_items:
                spine_hrefs.append(manifest_items[item_id])
            
    # 3. Resolve paths relative to the OPF file location
    # Sometimes the OPF file is inside a subdirectory (e.g., 'OEBPS/content.opf').
    # Prepends that directory to the file paths to find them in the zip.
    opf_dir = posixpath.dirname(opf_path)
    full_paths = []
    for href in spine_hrefs:
        path = resolve_zip_path(opf_dir, href)
        if path:
            full_paths.append(path)

    toc_href = nav_href or ncx_href
    toc_path = resolve_zip_path(opf_dir, toc_href) if toc_href else None

    return full_paths, toc_path

def parse_nav_toc_entries(nav_content: str, toc_dir: str):
    soup = BeautifulSoup(nav_content, 'html.parser')
    nav = (
        soup.find('nav', attrs={'epub:type': 'toc'})
        or soup.find('nav', attrs={'role': 'doc-toc'})
        or soup.find('nav')
    )
    if not nav:
        return []
    list_root = nav.find(['ol', 'ul'])
    if not list_root:
        return []

    entries = []

    def walk_list(list_tag, depth):
        for li in list_tag.find_all('li', recursive=False):
            link = li.find('a', href=True)
            if link:
                title = " ".join(link.get_text(" ", strip=True).split())
                path, fragment = split_toc_href(toc_dir, link.get('href'))
                if path:
                    entries.append({'path': path, 'fragment': fragment, 'title': title, 'depth': depth})
            child_list = li.find(['ol', 'ul'], recursive=False)
            if child_list:
                walk_list(child_list, depth + 1)

    walk_list(list_root, 1)
    return entries

def parse_ncx_toc_entries(ncx_content: str, toc_dir: str):
    try:
        root = ET.fromstring(ncx_content)
    except ET.ParseError:
        return []

    def local_name(elem):
        return elem.tag.split('}')[-1]

    def child_by_local_name(elem, name):
        for child in list(elem):
            if local_name(child) == name:
                return child
        return None

    entries = []

    def walk_nav_point(nav_point, depth):
        content = child_by_local_name(nav_point, 'content')
        src = content.attrib.get('src') if content is not None else ''
        nav_label = child_by_local_name(nav_point, 'navLabel')
        title = ""
        if nav_label is not None:
            text_el = child_by_local_name(nav_label, 'text')
            if text_el is not None and text_el.text:
                title = text_el.text.strip()
        path, fragment = split_toc_href(toc_dir, src)
        if path:
            entries.append({'path': path, 'fragment': fragment, 'title': title, 'depth': depth})
        for child in list(nav_point):
            if local_name(child) == 'navPoint':
                walk_nav_point(child, depth + 1)

    nav_map = None
    for elem in root.iter():
        if local_name(elem) == 'navMap':
            nav_map = elem
            break

    if nav_map is None:
        return entries

    for child in list(nav_map):
        if local_name(child) == 'navPoint':
            walk_nav_point(child, 1)

    return entries

def parse_toc_entries(zip_ref: zipfile.ZipFile, toc_path: str):
    if not toc_path:
        return []
    try:
        toc_content = zip_ref.read(toc_path)
    except KeyError:
        return []

    toc_dir = posixpath.dirname(toc_path)
    if toc_path.lower().endswith('.ncx'):
        return parse_ncx_toc_entries(toc_content, toc_dir)
    return parse_nav_toc_entries(toc_content, toc_dir)

def select_toc_chapter_anchors(entries):
    if not entries:
        return {}

    anchors = {}
    for entry in entries:
        if entry.get('depth') != 1:
            continue
        path = entry.get('path') or ''
        fragment = entry.get('fragment') or ''
        if not path.lower().endswith(('.html', '.htm', '.xhtml')):
            continue
        if not fragment:
            continue
        path = posixpath.normpath(path)
        anchor_list = anchors.setdefault(path, [])
        if fragment not in anchor_list:
            anchor_list.append(fragment)
    return anchors

def insert_anchor_markers(soup: BeautifulSoup, anchor_ids):
    if not anchor_ids:
        return
    seen_targets = set()
    for anchor_id in anchor_ids:
        if not anchor_id:
            continue
        target = soup.find(id=anchor_id) or soup.find(attrs={'name': anchor_id})
        if not target:
            continue
        heading_target = target.find_parent(list(HEADING_TAGS.keys()))
        target = heading_target or target
        target_key = id(target)
        if target_key in seen_targets:
            continue
        seen_targets.add(target_key)
        marker = soup.new_tag(ANCHOR_MARKER_TAG)
        target.insert_before(marker)

def epub_to_text(epub_path: str, output_txt_path: str) -> None:
    """
    Optimized extraction that streams text chapter-by-chapter.
    
    Instead of loading the entire book into memory, this function:
    1. Opens the EPUB as a Zip archive.
    2. Determines the reading order.
    3. Reads one chapter at a time, extracts text, writes to disk, and forgets it.
    """
    if not os.path.exists(epub_path):
        raise FileNotFoundError(
            f"Input file not found: {epub_path}\n"
        )

    print(f"Opening: {epub_path}")
    
    # Open the EPUB file as a standard ZIP file
    try:
        with zipfile.ZipFile(epub_path, 'r') as zip_ref:
            try:
                # Step 1: Find the structure file (OPF)
                opf_path = get_epub_rootfile(zip_ref)
                
                # Step 2: Get the list of chapter files in the correct order
                ordered_files, toc_path = parse_opf(zip_ref, opf_path)
            except Exception as e:
                raise ValueError(
                    f"Failed to parse EPUB structure: {e}\n"
                )

            if not ordered_files:
                # Fallback: if spine is empty, grab HTML-ish files directly.
                ordered_files = sorted(
                    f for f in zip_ref.namelist()
                    if f.lower().endswith(('.html', '.htm', '.xhtml'))
                )
                print("Warning: No spine found; falling back to HTML file order in archive")

            if not ordered_files:
                raise ValueError(
                    "No readable HTML/XHTML content found in EPUB\n"
                )

            toc_entries = parse_toc_entries(zip_ref, toc_path)
            chapter_anchors = select_toc_chapter_anchors(toc_entries)

            print(f"Found {len(ordered_files)} chapters/files, extracting...")
            
            # Open the output text file for writing
            output_dir = os.path.dirname(os.path.abspath(output_txt_path))
            if output_dir:
                os.makedirs(output_dir, exist_ok=True)
            with open(output_txt_path, 'w', encoding='utf-8') as txt_file:
                # Iterate through each file in the spine
                wrote_content = False
                chapter_separator = "\n\n---\n\n"

                for file_path in ordered_files:
                    try:
                        # Read the raw bytes of the chapter from the zip
                        content = zip_ref.read(file_path)
                        
                        # Check if file is HTML/XHTML based on extension
                        # Skips images, CSS, and other non-text files here.
                        lower_path = file_path.lower()
                        if not lower_path.endswith(('.html', '.xhtml', '.htm')):
                            continue

                        # Step 3: Parse HTML using BeautifulSoup
                        soup = BeautifulSoup(content, 'html.parser')
                        
                        # Remove non-content elements that are not desired in the text file
                        # Keep MathJax/TeX scripts for math extraction.
                        for script in soup.find_all('script'):
                            script_type = (script.get('type') or '').lower()
                            if 'math/tex' not in script_type and 'math/latex' not in script_type:
                                script.decompose()
                        for element in soup(['style', 'title', 'meta', 'noscript']):
                            element.decompose()
                            
                        # Step 4: Extract text
                        # Use helper function to handle spacing intelligently
                        normalized_path = posixpath.normpath(file_path)
                        anchor_ids = chapter_anchors.get(normalized_path, [])
                        insert_anchor_markers(soup, anchor_ids)
                        text = get_clean_text(soup)
                        
                        if text.strip():
                            if wrote_content:
                                txt_file.write(chapter_separator)
                            txt_file.write(text)
                            wrote_content = True
                            
                    except KeyError:
                        # This happens if the OPF lists a file that doesn't actually exist in the zip
                        print(f"Missing file: {file_path}")
                    except Exception as e:
                        print(f"Error processing: {file_path} - {e}")
                
                if wrote_content:
                    txt_file.write("\n")
    except zipfile.BadZipFile as e:
        raise ValueError(
            f"Invalid EPUB file: {e}\n"
        )

    print(f"Done! TXT file saved to: {output_txt_path}")

def normalize_extracted_text(segments) -> str:
    output = []
    normal_buffer = []

    def flush_normal():
        if not normal_buffer:
            return
        text = "".join(normal_buffer)
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        text = re.sub(r"[ \t\f\v]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        output.append(text)
        normal_buffer.clear()

    for text, is_pre in segments:
        if is_pre:
            flush_normal()
            pre_text = text.replace('\r\n', '\n').replace('\r', '\n')
            output.append(pre_text)
        else:
            normal_buffer.append(text)

    flush_normal()
    combined = "".join(output)
    combined = re.sub(r"^\n+", "", combined)
    combined = re.sub(r"\n+$", "", combined)

    # Merge consecutive same-level headers and print top-3 headers to terminal
    combined = _merge_consecutive_headers_and_print(combined)

    return combined


def _merge_consecutive_headers_and_print(text: str) -> str:
    """
    Post-process extracted text to:
    1. Merge consecutive markdown headers of the same level (with only
       whitespace between them) into a single header joined by " - ".
       E.g.  "## Chapter 2\n## The New Deal." -> "## Chapter 2 - The New Deal."
    2. Print every #, ##, and ### header to the terminal as encountered
       (after any merging).
    """
    lines = text.split('\n')
    result = []
    i = 0
    header_re = re.compile(r'^(#{1,6}) (.+)$')

    while i < len(lines):
        line = lines[i]
        m = header_re.match(line)
        if m:
            hashes = m.group(1)
            level = len(hashes)
            title_parts = [m.group(2).rstrip()]

            # Look ahead: consume consecutive headers of the same level
            # separated only by blank/whitespace lines
            j = i + 1
            while j < len(lines):
                if lines[j].strip() == '':
                    j += 1
                    continue
                m2 = header_re.match(lines[j])
                if m2 and len(m2.group(1)) == level:
                    title_parts.append(m2.group(2).rstrip())
                    j += 1
                else:
                    break

            merged_title = ' - '.join(title_parts)
            merged_line = f"{hashes} {merged_title}"
            result.append(merged_line)

            # Print #, ##, ### headers to terminal during processing
            if level <= 3:
                print(merged_line)

            i = j
        else:
            result.append(line)
            i += 1

    return '\n'.join(result)

def get_clean_text(soup: BeautifulSoup) -> str:
    """
    Extract text from BeautifulSoup object with intelligent whitespace handling.
    Preserves sentence structure for LLMs while maintaining paragraph separation.
    
    This function traverses the DOM tree recursively:
    - Block elements (p, div, etc.) trigger line breaks.
    - Lists are flattened with indentation to preserve hierarchy.
    - Script/Style/Meta tags are ignored.
    """
    root = soup.body or soup
    if not root:
        return ""

    parts = []
    state = {'has_content': False, 'last_sep': False}

    def is_math_block(tag: Tag) -> bool:
        display_attr = (tag.get('display') or '').lower()
        if display_attr == 'block':
            return True
        classes = [c.lower() for c in (tag.get('class') or []) if isinstance(c, str)]
        return any('block' in c or 'display' in c for c in classes)

    def is_math_like_class(tag: Tag) -> bool:
        classes = [c.lower() for c in (tag.get('class') or []) if isinstance(c, str)]
        return any(key in c for c in classes for key in ('math', 'katex', 'latex', 'equation'))

    def looks_like_latex(text: str) -> bool:
        return bool(re.search(r"(\\[A-Za-z]+|[_^]|\\frac|\\sum|\\int)", text))

    def get_math_annotation_latex(tag: Tag) -> str:
        for ann in tag.find_all('annotation'):
            encoding = (ann.get('encoding') or '').lower()
            if 'tex' in encoding or 'latex' in encoding:
                text = ann.get_text(strip=True)
                if text:
                    return text
        return ""

    def add_text(text: str, is_pre: bool, is_content: bool = False):
        if not text:
            return
        parts.append((text, is_pre))
        if is_content:
            state['has_content'] = True
            state['last_sep'] = False

    def add_separator():
        if state['has_content'] and not state['last_sep']:
            parts.append(("\n\n---\n\n", False))
            state['last_sep'] = True

    def walk(node, in_pre: bool = False, list_depth: int = 0):
        for child in node.children:
            if isinstance(child, NavigableString):
                text = str(child)
                if in_pre:
                    if text:
                        add_text(text, True, is_content=bool(text.strip()))
                else:
                    text = re.sub(r"\s+", " ", text)
                    if text:
                        add_text(text, False, is_content=bool(text.strip()))
                continue

            if isinstance(child, Tag):
                name = child.name.lower()
                if name == 'script':
                    script_type = (child.get('type') or '').lower()
                    if 'math/tex' in script_type or 'math/latex' in script_type:
                        latex = child.get_text(strip=True)
                        if latex:
                            is_block = 'mode=display' in script_type
                            if not in_pre and is_block:
                                add_text("\n", False)
                            wrapper = f"$${latex}$$" if is_block else f"${latex}$"
                            add_text(wrapper, False, is_content=True)
                            if not in_pre and is_block:
                                add_text("\n", False)
                    continue
                if name in SKIP_TAGS:
                    continue
                if name == ANCHOR_MARKER_TAG:
                    add_separator()
                    continue
                if name == 'br':
                    add_text("\n", in_pre)
                    continue

                if name == 'math':
                    latex = get_math_annotation_latex(child)
                    is_block = is_math_block(child)
                    if latex:
                        if not in_pre and is_block:
                            add_text("\n", False)
                        wrapper = f"$${latex}$$" if is_block else f"${latex}$"
                        add_text(wrapper, False, is_content=True)
                        if not in_pre and is_block:
                            add_text("\n", False)
                        continue
                    if is_block and not in_pre:
                        add_text("\n", False)
                    walk(child, in_pre, list_depth)
                    if is_block and not in_pre:
                        add_text("\n", False)
                    continue

                if name == 'img':
                    alt_text = child.get('alt') or child.get('aria-label') or child.get('title') or ""
                    if alt_text and (is_math_like_class(child) or looks_like_latex(alt_text) or child.get('role') == 'math'):
                        is_block = is_math_block(child)
                        if not in_pre and is_block:
                            add_text("\n", False)
                        add_text(f"[MATH: {alt_text.strip()}]", False, is_content=True)
                        if not in_pre and is_block:
                            add_text("\n", False)
                        continue
                    if alt_text.strip():
                        add_text(f"[IMAGE: {alt_text.strip()}]", False, is_content=True)
                    continue

                if name == 'a' and not in_pre:
                    href = (child.get('href') or '').strip()
                    # Only external targets are worth keeping; internal hrefs
                    # point at files/anchors that don't exist in the output.
                    if href.lower().startswith(('http://', 'https://', 'mailto:')):
                        link_text = re.sub(r"\s+", " ", child.get_text(" ", strip=True))
                        if link_text:
                            add_text(f"[{link_text}]({href})", False, is_content=True)
                            continue
                    walk(child, in_pre, list_depth)
                    continue

                if name in ('b', 'strong', 'i', 'em'):
                    if in_pre:
                        walk(child, in_pre, list_depth)
                        continue
                    marker = "**" if name in ('b', 'strong') else "*"
                    # Walk first, then wrap: boundary whitespace must end up
                    # outside the markers or the emphasis is invalid markdown.
                    start_idx = len(parts)
                    walk(child, in_pre, list_depth)
                    seg = "".join(t for t, _ in parts[start_idx:])
                    del parts[start_idx:]
                    core = seg.strip()
                    if core:
                        if seg != seg.lstrip():
                            add_text(" ", False)
                        add_text(f"{marker}{core}{marker}", False, is_content=True)
                        if seg != seg.rstrip():
                            add_text(" ", False)
                    elif seg:
                        # Whitespace-only emphasis: keep the gap, skip the markers
                        add_text(" ", False)
                    continue

                # Handle Lists
                if name in ('ul', 'ol'):
                    if not in_pre:
                        add_text("\n", False)
                    walk(child, in_pre, list_depth + 1)
                    if not in_pre:
                        add_text("\n", False)
                    continue

                if name == 'li':
                    if not in_pre:
                        add_text("\n", False)
                        # Indent based on depth (depth 1 = no indent, depth 2 = 2 spaces, etc.)
                        indent = "    " * max(0, list_depth - 1)
                        add_text(indent + "- ", True)
                    walk(child, in_pre, list_depth)
                    if not in_pre:
                        add_text("\n", False)
                    continue

                heading_level = HEADING_TAGS.get(name)
                if heading_level and not in_pre:
                    heading_text = child.get_text(" ", strip=True)
                    if heading_text:
                        add_text("\n", False)
                        level = min(heading_level, MAX_HEADING_LEVEL)
                        add_text("#" * level + " " + heading_text, False, is_content=True)
                        add_text("\n", False)
                        continue

                is_block = name in BLOCK_TAGS
                next_pre = in_pre or name in PRE_TAGS
                if is_block and not in_pre:
                    add_text("\n", False)

                walk(child, next_pre, list_depth)

                if is_block and not in_pre:
                    add_text("\n", False)

    walk(root)
    return normalize_extracted_text(parts)


def parse_max_size(max_str: str) -> int:
    """Parse a size string like '110k', '2m', '500' into bytes (characters)."""
    max_str = max_str.strip().lower()
    if max_str.endswith('k'):
        return int(float(max_str[:-1]) * 1024)
    elif max_str.endswith('m'):
        return int(float(max_str[:-1]) * 1024 * 1024)
    else:
        return int(max_str)


def _resolve_size_args(args):
    """Parse and validate --min/--max/--minwc/--maxwc from parsed CLI args.

    Exits with an error message on invalid input. Returns
    (max_size, min_size, min_words, max_words, size_info) where size_info is a
    list of human-readable strings describing whichever bounds were set.
    """
    if args.min and args.minwc:
        print("Error: Cannot use --min and --minwc together. Pick one unit.")
        sys.exit(1)
    # --max and --maxwc CAN be combined: a chunk must then satisfy both limits.

    max_size = None
    if args.max:
        try:
            max_size = parse_max_size(args.max)
        except ValueError:
            print(f"Error: Invalid --max value '{args.max}'. Use formats like 110k, 2m, or 50000.")
            sys.exit(1)
    min_size = None
    if args.min:
        try:
            min_size = parse_max_size(args.min)
        except ValueError:
            print(f"Error: Invalid --min value '{args.min}'. Use formats like 30k, 1m, or 20000.")
            sys.exit(1)
    if min_size is not None and max_size is not None and min_size >= max_size:
        print(f"Error: --min ({args.min}) must be smaller than --max ({args.max}).")
        sys.exit(1)

    max_words = args.maxwc if args.maxwc else None
    min_words = args.minwc if args.minwc else None
    if max_words is not None and max_words <= 0:
        print("Error: --maxwc must be a positive integer.")
        sys.exit(1)
    if min_words is not None and min_words <= 0:
        print("Error: --minwc must be a positive integer.")
        sys.exit(1)
    if min_words is not None and max_words is not None and min_words >= max_words:
        print(f"Error: --minwc ({min_words}) must be smaller than --maxwc ({max_words}).")
        sys.exit(1)

    size_info = []
    if min_size:
        size_info.append(f"min {args.min}")
    if max_size:
        size_info.append(f"max {args.max}")
    if min_words:
        size_info.append(f"minwc {min_words}")
    if max_words:
        size_info.append(f"maxwc {max_words}")

    return max_size, min_size, min_words, max_words, size_info


def split_by_size_constraints(input_path: str, max_size: int = None, min_size: int = None,
                              min_words: int = None, max_words: int = None,
                              output_base: str = None, preview: bool = False) -> None:
    """Split a .md/.txt file into sequential parts using --max/--maxwc (and
    optionally --min/--minwc), with no heading or regex markers involved —
    useful for satisfying a raw upload limit (chars and/or words).

    At least one of max_size/max_words must be given. The file is cut into
    consecutive chunks that satisfy every active max constraint, then (if
    --min/--minwc is set) small chunks are merged forward using the same
    logic as -s/-r splitting.

    The first chunk overwrites (or replaces) the original file; subsequent
    parts are written as <basename>_2<ext>, <basename>_3<ext>, etc.
    Pass preview=True to print what would be created without writing any files.
    """
    with open(input_path, 'r', encoding='utf-8') as f:
        content = f.read()

    basename_no_ext, ext = os.path.splitext(os.path.basename(input_path))
    constraints = _resolve_max_constraints(max_size, max_words)

    if _fits_constraints(content, constraints):
        size_desc = _format_counts(len(content), _word_count(content), max_size, max_words)
        if preview:
            print(f"[PREVIEW] '{os.path.basename(input_path)}' fits in one part "
                  f"{size_desc} — no split needed.")
            return
        src_dir = os.path.dirname(input_path)
        out_dir = output_base if output_base else src_dir
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, basename_no_ext + ext)
        if output_base and os.path.abspath(dest) != os.path.abspath(input_path):
            with open(dest, 'w', encoding='utf-8') as f:
                f.write(content)
            print(f"File fits in one part {size_desc}. Copied to: {dest}")
        else:
            print(f"File is {size_desc} which fits within the limit. No split needed.")
        return

    # Build chunks, cutting wherever any active constraint would otherwise be violated
    chunks = []
    remaining = content
    while remaining:
        if _fits_constraints(remaining, constraints):
            chunks.append(remaining)
            break
        split_at = _constraint_split_pos(remaining, constraints)
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:]

    merge_min, merge_cap, merge_measure = _resolve_merge_params(min_size, max_size, min_words, max_words)
    if merge_min is not None:
        items = _apply_min_merging([('', c) for c in chunks], merge_min, merge_cap, '',
                                   measure_fn=merge_measure)
        chunks = [text for _, text in items]

    def _name(i):
        return basename_no_ext + ext if i == 1 else f"{basename_no_ext}_{i}{ext}"

    if preview:
        print(f"[PREVIEW] Split '{os.path.basename(input_path)}' into "
              f"{len(chunks)} parts (no files written):")
        for i, chunk in enumerate(chunks, start=1):
            desc = _format_counts(len(chunk), _word_count(chunk), max_size, max_words)
            print(f"  {_name(i)}  {desc}")
        return

    # Determine output paths and write
    src_dir = os.path.dirname(input_path)
    out_dir = output_base if output_base else src_dir
    os.makedirs(out_dir, exist_ok=True)

    written = []
    for i, chunk in enumerate(chunks, start=1):
        part_path = os.path.join(out_dir, _name(i))
        with open(part_path, 'w', encoding='utf-8') as f:
            f.write(chunk)
        written.append(part_path)

    print(f"Split '{os.path.basename(input_path)}' into {len(chunks)} parts:")
    for path, chunk in zip(written, chunks):
        desc = _format_counts(len(chunk), _word_count(chunk), max_size, max_words)
        print(f"  {os.path.basename(path)}  {desc}")


_ARTICLES = ('The ', 'An ', 'A ')

def _move_article(title: str) -> str:
    """'The Incas' -> 'Incas, The'  |  'An Affair' -> 'Affair, An'  |  else unchanged."""
    for article in _ARTICLES:
        if title.startswith(article):
            return title[len(article):].strip() + ', ' + article.strip()
    return title


def get_epub_metadata(epub_path: str) -> tuple[str, str]:
    """Return (title, author) from EPUB OPF dc: metadata. Returns ('', '') on any failure."""
    DC = 'http://purl.org/dc/elements/1.1/'
    try:
        with zipfile.ZipFile(epub_path, 'r') as zf:
            opf_path    = get_epub_rootfile(zf)
            opf_content = zf.read(opf_path)
        root      = ET.fromstring(opf_content)
        title_el  = root.find(f'.//{{{DC}}}title')
        author_el = root.find(f'.//{{{DC}}}creator')
        title  = (title_el.text.strip()  if title_el  is not None and title_el.text  else '')
        author = (author_el.text.strip() if author_el is not None and author_el.text else '')
        return title, author
    except Exception:
        return '', ''


def epub_output_stem(epub_path: str) -> str:
    """Build the output filename stem from EPUB metadata.

    Format: '<title> - <author>.md' with leading articles moved to the end.
    Example: 'The Incas' by 'Roger Goo' -> 'Incas, The - Roger Goo'
    Falls back to the EPUB's own filename stem if metadata is missing.
    """
    title, author = get_epub_metadata(epub_path)
    if not title:
        return os.path.splitext(os.path.basename(epub_path))[0]
    safe_title = sanitize_filename(_move_article(title))
    if author:
        safe_author = sanitize_filename(author)
        return f"{safe_title} - {safe_author}"
    return safe_title


def get_mobi_metadata(mobi_path: str) -> tuple[str, str]:
    """Return (title, author) from a MOBI/AZW file. Returns ('', '') on any failure."""
    if not MOBI_AVAILABLE:
        return '', ''
    tempdir = None
    try:
        tempdir, extracted_path = _mobi_lib.extract(mobi_path)
        if extracted_path.lower().endswith('.epub'):
            # KF8/AZW3: the extracted file is a real EPUB — reuse existing logic
            return get_epub_metadata(extracted_path)
        if extracted_path.lower().endswith('.html'):
            # MOBI7: look for an OPF in the same directory
            opf_dir = os.path.dirname(extracted_path)
            opf_files = [f for f in os.listdir(opf_dir) if f.lower().endswith('.opf')]
            if opf_files:
                DC = 'http://purl.org/dc/elements/1.1/'
                root = ET.fromstring(open(os.path.join(opf_dir, opf_files[0]), 'rb').read())
                title_el  = root.find(f'.//{{{DC}}}title')
                author_el = root.find(f'.//{{{DC}}}creator')
                title  = title_el.text.strip()  if title_el  is not None and title_el.text  else ''
                author = author_el.text.strip() if author_el is not None and author_el.text else ''
                return title, author
        return '', ''
    except Exception:
        return '', ''
    finally:
        if tempdir and os.path.isdir(tempdir):
            shutil.rmtree(tempdir, ignore_errors=True)


def mobi_output_stem(mobi_path: str) -> str:
    """Build the output filename stem from MOBI/AZW metadata (same logic as epub_output_stem)."""
    title, author = get_mobi_metadata(mobi_path)
    if not title:
        return os.path.splitext(os.path.basename(mobi_path))[0]
    safe_title = sanitize_filename(_move_article(title))
    if author:
        safe_author = sanitize_filename(author)
        return f"{safe_title} - {safe_author}"
    return safe_title


def _inject_mobi7_toc_headings(soup: BeautifulSoup) -> int:
    """Best-effort: turn a MOBI7 book's embedded Contents list into real headings.

    Old MOBI7 conversions have no <h1>-<h6> tags — chapter titles are just bold /
    font-sized text — so get_clean_text() has nothing to turn into a '#' heading.
    Many of them do carry an OPF-style <guide><reference type="toc" filepos=.../>
    pointing at an in-body Contents block full of <a href="#filepos...">Title</a>
    links, which is close enough to an EPUB NCX to reuse the same idea: treat each
    link as a chapter marker and give its target a real heading tag.

    This only trusts documents that match that exact shape. Anything else (missing
    guide/toc reference, no matching anchor, no page-break boundary found within a
    sane scan window) returns 0 immediately and leaves the soup untouched, so the
    caller's plain conversion is unaffected — this must never raise.
    """
    try:
        toc_ref = soup.find('reference', attrs={'type': 'toc'})
        if not toc_ref or not toc_ref.get('filepos'):
            return 0
        anchor_id = 'filepos' + str(int(toc_ref['filepos']))
        toc_anchor = soup.find(id=anchor_id) or soup.find(attrs={'name': anchor_id})
        if not toc_anchor:
            return 0

        # Collect (fragment, title) pairs from internal links between the TOC
        # anchor and the next page break — that span is the Contents list itself.
        # If no boundary shows up within a sane scan window, bail rather than
        # risk sweeping up unrelated links from the rest of the book.
        entries = []
        for scanned, el in enumerate(toc_anchor.find_all_next()):
            if scanned > 4000 or len(entries) > 200:
                return 0
            if not isinstance(el, Tag):
                continue
            if el.name == 'mbp:pagebreak':
                break
            if el.name == 'a' and (el.get('href') or '').startswith('#'):
                title = el.get_text(' ', strip=True)
                if title:
                    entries.append((el['href'][1:], title))
        else:
            return 0  # reached the end of the document without a boundary

        injected = 0
        for fragment, title in entries:
            target = soup.find(id=fragment) or soup.find(attrs={'name': fragment})
            if not target:
                continue
            if target.name in HEADING_TAGS or target.find_parent(list(HEADING_TAGS.keys())):
                continue  # already a real heading; get_clean_text() will render it
            heading = soup.new_tag('h1')
            heading.string = title
            target.insert_before(heading)
            injected += 1
        return injected
    except Exception:
        return 0


def mobi_to_text(mobi_path: str, output_txt_path: str) -> None:
    """Convert a DRM-free MOBI/AZW/AZW3 file to markdown, writing to output_txt_path.

    KF8/AZW3 files are extracted to a real EPUB internally and processed through the
    full epub_to_text pipeline (TOC, spine order, anchor markers, etc.).
    Older MOBI7 files are extracted to a single HTML file and parsed directly.
    """
    if not MOBI_AVAILABLE:
        raise ImportError(
            "The 'mobi' package is required for MOBI/AZW conversion.\n"
            "Install it with: pip install mobi"
        )
    print(f"Opening: {mobi_path}")
    tempdir = None
    try:
        tempdir, extracted_path = _mobi_lib.extract(mobi_path)
        output_dir = os.path.dirname(os.path.abspath(output_txt_path))
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)

        if extracted_path.lower().endswith('.epub'):
            print("Detected KF8/AZW3 format — processing via EPUB pipeline...")
            epub_to_text(extracted_path, output_txt_path)
        elif extracted_path.lower().endswith('.html'):
            print("Detected MOBI7 format — processing HTML...")
            with open(extracted_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            soup = BeautifulSoup(content, 'html.parser')
            for element in soup(['script', 'style', 'title', 'meta', 'noscript']):
                element.decompose()
            heading_count = _inject_mobi7_toc_headings(soup)
            if heading_count:
                print(f"  Found an embedded table of contents — added {heading_count} chapter heading(s)")
            text = get_clean_text(soup)
            with open(output_txt_path, 'w', encoding='utf-8') as f:
                f.write(text)
            print(f"Done! File saved to: {output_txt_path}")
        else:
            raise ValueError(
                f"Unsupported MOBI variant (Print Replica / PDF not supported): "
                f"{os.path.basename(extracted_path)}"
            )
    finally:
        if tempdir and os.path.isdir(tempdir):
            shutil.rmtree(tempdir, ignore_errors=True)


def get_pdf_metadata(pdf_path: str) -> tuple[str, str]:
    """Return (title, author) from PDF document metadata. Returns ('', '') on any failure."""
    if not PYMUPDF_AVAILABLE:
        return '', ''
    try:
        with pymupdf.open(pdf_path) as doc:
            meta = doc.metadata or {}
            title  = (meta.get('title')  or '').strip()
            author = (meta.get('author') or '').strip()
            return title, author
    except Exception:
        return '', ''


def pdf_output_stem(pdf_path: str) -> str:
    """Build the output filename stem from PDF metadata (same logic as epub_output_stem)."""
    title, author = get_pdf_metadata(pdf_path)
    if not title:
        return os.path.splitext(os.path.basename(pdf_path))[0]
    safe_title = sanitize_filename(_move_article(title))
    if author:
        safe_author = sanitize_filename(author)
        return f"{safe_title} - {safe_author}"
    return safe_title


def pdf_to_text(pdf_path: str, output_txt_path: str) -> None:
    """Convert a PDF file to markdown, writing to output_txt_path.

    Uses pymupdf4llm's font-size/style heuristics to detect headings, tables,
    and other structure directly from the PDF's layout.
    """
    if not PYMUPDF_AVAILABLE:
        raise ImportError(
            "The 'pymupdf4llm' package is required for PDF conversion.\n"
            "Install it with: uv pip install pymupdf4llm"
        )
    print(f"Opening: {pdf_path}")
    try:
        text = pymupdf4llm.to_markdown(pdf_path)
    except Exception as e:
        raise ValueError(f"Failed to parse PDF: {e}\n")

    output_dir = os.path.dirname(os.path.abspath(output_txt_path))
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    with open(output_txt_path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f"Done! File saved to: {output_txt_path}")


def sanitize_filename(name: str) -> str:
    """Remove or replace characters not safe for filenames."""
    name = re.sub(r'[\\/*?:"<>|]', '', name)
    # Strip leading non-alphanumeric characters so markers like ## or ^ never
    # appear at the start of a filename (e.g. "## Chapter One" → "Chapter One")
    name = re.sub(r'^[^a-zA-Z0-9]+', '', name)
    name = name.strip().strip('.')
    return name or "untitled"


def _word_count(text: str) -> int:
    return len(text.split())


def _apply_min_merging(items: list, min_size: int, max_size: int | None,
                       preamble_title: str = '', measure_fn=len) -> list:
    """Greedily merge (title, text) items until each reaches min_size.

    measure_fn determines the unit (chars by default, words when merging
    by word count) and is applied consistently to both min_size and max_size.
    """
    merged = []
    i = 0
    while i < len(items):
        title, text = items[i]
        while measure_fn(text) < min_size and i + 1 < len(items):
            next_title, next_text = items[i + 1]
            combined = text + next_text
            if max_size is not None and measure_fn(combined) > max_size:
                break
            if not text.strip() and title == preamble_title:
                title = next_title
            text = combined
            i += 1
        merged.append((title, text))
        i += 1
    return merged


def _write_section(output_dir: str, file_number_str: str, title: str, text: str):
    safe_title = sanitize_filename(title) if title else ''
    filename = f"{file_number_str} {safe_title}.txt" if safe_title else f"{file_number_str}.txt"
    out_path = os.path.join(output_dir, filename)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f"  Wrote: {filename}")


def _char_split_pos(text: str, max_size: int) -> int:
    """Char index to cut `text` at, preferring the last newline at/before max_size."""
    split_at = text.rfind('\n', 0, max_size)
    if split_at == -1:
        return max_size
    return split_at + 1


def _word_split_pos(text: str, max_words: int) -> int:
    """Char index to cut `text` at so the piece has at most max_words words,
    preferring to land on the last newline at/before that word boundary."""
    matches = list(re.finditer(r'\S+', text))
    if len(matches) <= max_words:
        return len(text)
    limit = matches[max_words - 1].end()
    split_at = text.rfind('\n', 0, limit)
    if split_at == -1:
        return limit
    return split_at + 1


def _fits_constraints(text: str, constraints: list) -> bool:
    """True if text satisfies every (limit, measure_fn, split_pos_fn) constraint."""
    return all(measure_fn(text) <= limit for limit, measure_fn, _ in constraints)


def _constraint_split_pos(text: str, constraints: list) -> int:
    """Earliest cut point that keeps the prefix within every constraint at once.

    A shorter prefix always has fewer-or-equal chars *and* fewer-or-equal words,
    so taking the minimum of each constraint's individual split point satisfies
    all of them simultaneously.
    """
    positions = []
    for limit, measure_fn, split_pos_fn in constraints:
        if measure_fn(text) <= limit:
            positions.append(len(text))
        else:
            positions.append(split_pos_fn(text, limit))
    return min(positions) if positions else len(text)


def _write_with_max(output_dir: str, file_number: int, title: str, text: str,
                    pad: int, constraints: list):
    """Write a section, splitting into sub-files if text violates any constraint
    (each a (limit, measure_fn, split_pos_fn) tuple, e.g. char size and/or word count)."""
    num_str = str(file_number).zfill(pad)
    if not constraints or _fits_constraints(text, constraints):
        _write_section(output_dir, num_str, title, text)
    else:
        chunks = []
        remaining = text
        while remaining:
            if _fits_constraints(remaining, constraints):
                chunks.append(remaining)
                break
            split_at = _constraint_split_pos(remaining, constraints)
            chunks.append(remaining[:split_at])
            remaining = remaining[split_at:]
        for i, chunk in enumerate(chunks, 1):
            _write_section(output_dir, f"{num_str}.{i}", title, chunk)


def _section_filenames(file_number: int, title: str, text: str, pad: int, constraints: list):
    """Return list of (filename, char_count, word_count) that _write_with_max would produce."""
    safe_title = sanitize_filename(title) if title else ''
    num_str = str(file_number).zfill(pad)
    def _fn(num):
        return f"{num} {safe_title}.txt" if safe_title else f"{num}.txt"
    if not constraints or _fits_constraints(text, constraints):
        return [(_fn(num_str), len(text), _word_count(text))]
    chunks = []
    remaining = text
    while remaining:
        if _fits_constraints(remaining, constraints):
            chunks.append(remaining)
            break
        split_at = _constraint_split_pos(remaining, constraints)
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:]
    return [(_fn(f"{num_str}.{i}"), len(chunk), _word_count(chunk)) for i, chunk in enumerate(chunks, 1)]


def _resolve_merge_params(min_size, max_size, min_words, max_words):
    """Pick the (threshold, cap, measure_fn) used for min-size merging.

    min_words/min_size are mutually exclusive at the CLI level, so whichever
    is set determines the unit; its same-unit max acts as the merge cap.
    """
    if min_words is not None:
        return min_words, max_words, _word_count
    if min_size is not None:
        return min_size, max_size, len
    return None, None, len


def _resolve_max_constraints(max_size, max_words):
    """Build the constraint list used for oversized-section subdivision.

    --max and --maxwc can be combined: a chunk is only left whole if it
    satisfies *both*, since each is added as its own (limit, measure_fn,
    split_pos_fn) constraint.
    """
    constraints = []
    if max_size is not None:
        constraints.append((max_size, len, _char_split_pos))
    if max_words is not None:
        constraints.append((max_words, _word_count, _word_split_pos))
    return constraints


def _format_counts(char_count: int, word_count: int, max_size, max_words) -> str:
    """Format a preview count string using whichever units are actually constrained."""
    if max_size is not None and max_words is not None:
        return f"({char_count:,} chars, {word_count:,} words)"
    if max_words is not None:
        return f"({word_count:,} words)"
    return f"({char_count:,} chars)"


def split_markdown_file(input_path: str, split_marker: str,
                        max_size: int = None, min_size: int = None,
                        min_words: int = None, max_words: int = None,
                        output_base: str = None, preview: bool = False) -> None:
    """
    Split a markdown or txt file at the given header level marker (e.g. '###').

    Creates a directory alongside the input file named "<basename>/"
    containing:
      - 0 <basename>.txt        -- full copy of the original file
      - 1 <basename> start.txt  -- content before the first header
      - 2 <title>.txt           -- content of each section
      - ...

    If min_size (chars) or min_words (words) is given, small sections are merged
    with the next section(s) until the combined size meets the minimum (or until
    adding the next section would exceed the same-unit max, if also set).

    If max_size is given (in characters), sections larger than max_size are
    further split into sub-files using decimal notation (e.g. 02.1 ..., 02.2 ...).
    """
    if not os.path.isfile(input_path):
        print(f"Error: File not found: {input_path}")
        sys.exit(1)

    ext = os.path.splitext(input_path)[1].lower()
    if ext not in ('.txt', '.md', '.markdown'):
        print(f"Warning: Unexpected file extension '{ext}'. Proceeding anyway.")

    basename = os.path.splitext(os.path.basename(input_path))[0]
    input_dir = os.path.dirname(os.path.abspath(input_path))
    chapters_dir_name = basename

    if output_base is not None:
        output_dir = os.path.join(output_base, chapters_dir_name)
    else:
        output_dir = os.path.join(input_dir, chapters_dir_name)

    if not preview:
        import shutil
        if output_base is not None:
            os.makedirs(output_base, exist_ok=True)
        if os.path.isdir(output_dir):
            shutil.rmtree(output_dir)
        os.makedirs(output_dir)

    with open(input_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Write full copy with "0" prefix
    full_copy_name = f"0 {basename}.txt"
    if not preview:
        with open(os.path.join(output_dir, full_copy_name), 'w', encoding='utf-8') as f:
            f.write(content)
        print(f"  Wrote: {full_copy_name}")

    # Split at header markers
    # We match lines that START with exactly the split_marker followed by a space or end-of-line
    # For example split_marker='###' matches lines starting with '### ' but NOT '####'
    escaped = re.escape(split_marker)
    # Pattern: line starts with the marker, followed by space+text OR end of line
    # Must NOT be followed by more '#' characters (to avoid matching deeper headers)
    pattern = re.compile(
        r'^(' + escaped + r')(?!#)([ \t].*)?\n?',
        re.MULTILINE
    )

    sections = []  # list of (title, header_line, text, body_start) tuples
    last_end = 0
    preamble = None

    for match in pattern.finditer(content):
        start = match.start()
        if preamble is None:
            # Everything before the first header
            preamble = content[:start]
        else:
            # Close previous section (update text, drop the body_start sentinel)
            prev_title, prev_header, _, prev_body_start = sections[-1]
            sections[-1] = (prev_title, prev_header, content[prev_body_start:start], prev_body_start)
        title_text = (match.group(2) or '').strip() if match.lastindex and match.lastindex >= 2 else ''
        # Capture the full header line so we can prepend it into the output file
        header_line = content[start:match.end()].rstrip('\n').rstrip('\r')
        # Store (title, header_line, text_so_far, start_of_body)
        body_start = match.end()
        sections.append((title_text, header_line, '', body_start))
        last_end = match.end()

    if preamble is None:
        # No headers found at all
        preamble = content

    # Close last section
    if sections:
        last_title, last_header, _, last_body_start = sections[-1]
        sections[-1] = (last_title, last_header, content[last_body_start:], last_body_start)

    # ── Apply min-size merging ──────────────────────────────────────────────
    # Build a flat list of (title, text) items: preamble first, then sections.
    # Each section's text is prefixed with its header line so the file is
    # self-contained and all split files can be concatenated to recreate the original.
    # The preamble uses "<basename> start" as its title.
    preamble_title = f"{basename} start"
    items = [(preamble_title, preamble)] + [
        (t, hdr + '\n\n' + tx) for t, hdr, tx, *_ in sections
    ]

    merge_min, merge_cap, merge_measure = _resolve_merge_params(min_size, max_size, min_words, max_words)
    if merge_min is not None:
        items = _apply_min_merging(items, merge_min, merge_cap, preamble_title, measure_fn=merge_measure)

    sub_constraints = _resolve_max_constraints(max_size, max_words)

    # ── Determine zero-padding width ────────────────────────────────────────
    pad_width = max(2, len(str(len(items))))

    if preview:
        print(f"[PREVIEW] Split '{basename}' at '{split_marker}' → "
              f"{len(items)} section(s) (no files written):")
        print(f"  Would create: {output_dir}/")
        print(f"    {full_copy_name}  ({len(content):,} chars, full copy)")
        for idx, (title, text) in enumerate(items, 1):
            for fname, char_count, word_count in _section_filenames(idx, title, text, pad_width, sub_constraints):
                print(f"    {fname}  {_format_counts(char_count, word_count, max_size, max_words)}")
        return

    # ── Write all output files ───────────────────────────────────────────────
    for idx, (title, text) in enumerate(items, 1):
        _write_with_max(output_dir, idx, title, text, pad_width, sub_constraints)

    split_file_count = len(items)
    print(f"\nSplit complete! Output directory: {output_dir}")
    print(f"Total files created: {1 + split_file_count} (1 full copy + {split_file_count} split files)")



def _first_words(text: str, n: int = 5) -> str:
    """Return the first n words of text, stripped of markdown syntax."""
    # Strip leading markdown header markers
    text = re.sub(r'^#+\s*', '', text.strip())
    words = text.split()
    return ' '.join(words[:n]) if words else 'untitled'


def _get_section_name(header_title: str, body_text: str, n_words: int = 5) -> str:
    """Return a section name: use header title if available, else first words of body."""
    if header_title and header_title.strip():
        return header_title.strip()
    return _first_words(body_text, n_words)


def _split_at_header_level(content: str, level: int):
    """
    Split content at exactly the given heading level.
    Returns list of (title, text) tuples.  The 'title' is the header text
    (used for the filename); 'text' includes the header line itself so it
    appears at the top of the output file.
    The first item has an empty title and contains everything before the first header.
    """
    marker = '#' * level
    escaped = re.escape(marker)
    pattern = re.compile(r'^' + escaped + r'(?!#)([ \t].*)?\n?', re.MULTILINE)

    matches = []
    for m in pattern.finditer(content):
        title = (m.group(1) or '').strip() if m.lastindex else ''
        matches.append((m.start(), m.end(), title))

    if not matches:
        return [('', content)]

    sections = []
    # Preamble (before first header)
    sections.append(('', content[:matches[0][0]]))
    for i, (hdr_start, body_start, title) in enumerate(matches):
        # Use hdr_start (not body_start) so the header line is included in the file
        body_end = matches[i + 1][0] if i + 1 < len(matches) else len(content)
        sections.append((title, content[hdr_start:body_end]))
    return sections


def _is_balanced(sizes: list, ratio: float = 2.0) -> bool:
    """Return True if no size is more than `ratio` times any other (ignoring empty)."""
    nonempty = [s for s in sizes if s > 0]
    if len(nonempty) < 2:
        return True
    return max(nonempty) <= ratio * min(nonempty)


def _sizes_of_split(content: str, level: int) -> list:
    """Return list of section character counts when splitting at the given level."""
    return [len(text) for _, text in _split_at_header_level(content, level)]


def _all_header_splits(content: str):
    """
    Return all header positions across all levels as a flat sorted list of
    (char_pos, level, title, body_start).
    """
    pattern = re.compile(r'^(#{1,6})(?!#)([ \t]*)(.*?)\n?$', re.MULTILINE)
    results = []
    for m in pattern.finditer(content):
        level = len(m.group(1))
        title = m.group(3).strip()
        results.append((m.start(), level, title, m.end()))
    return results


def _merge_small_sections(sections, min_size, max_ratio=2.0):
    """
    Merge adjacent sections that are too small.
    Returns a new list of (title, text) with improved balance.
    This is a greedy forward pass.
    """
    if not sections:
        return sections
    merged = list(sections)
    changed = True
    while changed:
        changed = False
        i = 0
        new_merged = []
        while i < len(merged):
            title, text = merged[i]
            # If this section is smaller than the smallest in the list / max_ratio
            # and there's a next section, merge with next
            if i + 1 < len(merged):
                sizes = [len(t) for _, t in merged if t.strip()]
                if sizes:
                    min_s = min(sizes)
                    max_s = max(sizes)
                    # Merge if this piece is tiny relative to the largest
                    if len(text) > 0 and max_s > max_ratio * len(text):
                        next_title, next_text = merged[i + 1]
                        combined_title = title if title else next_title
                        new_merged.append((combined_title, text + next_text))
                        i += 2
                        changed = True
                        continue
            new_merged.append((title, text))
            i += 1
        merged = new_merged
    return merged


def _split_content_for_range(content: str, basename: str, n_min: int, n_max: int):
    """
    Core algorithm: choose the best split strategy that yields between n_min and
    n_max sections (exclusive on both ends as per spec: n_min < n < n_max means
    n_min+1 .. n_max-1 files).  Actually the spec says "> #1 and < #2", so we
    target n_min < n < n_max, i.e. [n_min+1 .. n_max-1].

    Priority:
    1. A single heading level whose count is in range AND whose file sizes are balanced.
    2. A single heading level whose count is in range (even if not balanced), then
       merge small sections to improve balance while staying in range.
    3. All headers combined (mixed levels), filtered/merged to hit the target range.
    4. Paragraph / sentence boundary splitting.

    Returns list of (name, text) pairs (not including the "0" full copy).
    """
    target_min = n_min + 1   # strictly greater than n_min
    target_max = n_max - 1   # strictly less than n_max  (inclusive upper bound)

    if target_min > target_max:
        # Range too tight — just aim for the midpoint
        target_min = target_max = (n_min + n_max) // 2

    # ── Pass 1: find a single heading level that lands in range and is balanced ──
    best_level = None
    best_sections = None
    best_balance = float('inf')

    for level in range(1, MAX_HEADING_LEVEL + 1):
        raw = _split_at_header_level(content, level)
        # raw[0] is preamble; raw[1:] are sections under headers
        # count = number of *header* sections (exclude preamble from count)
        count = len(raw) - 1
        if count < target_min or count > target_max:
            continue
        sizes = [len(t) for _, t in raw]
        nonempty = [s for s in sizes if s > 0]
        if not nonempty:
            continue
        imbalance = max(nonempty) / min(nonempty) if min(nonempty) > 0 else float('inf')
        if imbalance < best_balance:
            best_balance = imbalance
            best_level = level
            best_sections = raw

    if best_sections is not None and best_balance <= 2.0:
        # Great — balanced and in range
        return _build_named_items(best_sections, basename)

    # ── Pass 2: single level in range but not well balanced — try merging ──
    if best_sections is not None:
        # Try to merge tiny sections to improve balance, staying >= target_min
        merged = _improve_balance(best_sections, target_min, target_max)
        return _build_named_items(merged, basename)

    # ── Pass 3: try all headers combined ──
    all_hdrs = _all_header_splits(content)
    if all_hdrs:
        mixed = _build_sections_from_headers(content, all_hdrs)
        # mixed is list of (title, text); try to merge/split to hit target range
        merged = _fit_to_range(mixed, target_min, target_max)
        if target_min <= len(merged) <= target_max:
            return _build_named_items_flat(merged, basename)

    # ── Pass 4: generic paragraph/sentence split ──
    para_sections = _paragraph_split(content, target_min, target_max)
    return _build_named_items_flat(para_sections, basename)


def _build_sections_from_headers(content: str, headers: list):
    """
    Given sorted list of (pos, level, title, body_start), build (title, text) sections.
    Each section's text begins with its header line so it appears in the output file.
    """
    sections = []
    if headers:
        preamble = content[:headers[0][0]]
        if preamble.strip():
            sections.append(('', preamble))
        for i, (pos, level, title, body_start) in enumerate(headers):
            body_end = headers[i + 1][0] if i + 1 < len(headers) else len(content)
            # Use pos (not body_start) so the header line is included in the file
            sections.append((title, content[pos:body_end]))
    else:
        sections.append(('', content))
    return sections


def _fit_to_range(sections, target_min, target_max):
    """Merge or keep sections to land in [target_min, target_max] count."""
    # First try merging very small ones
    if len(sections) > target_max:
        sections = _merge_to_count(sections, target_max)
    if len(sections) < target_min:
        # Can't split further without headers — return as-is
        pass
    return sections


def _merge_to_count(sections, target_count):
    """Merge adjacent sections until we have at most target_count."""
    result = list(sections)
    while len(result) > target_count:
        # Find the two adjacent sections whose combined size is smallest
        if len(result) < 2:
            break
        min_combined = float('inf')
        merge_idx = 0
        for i in range(len(result) - 1):
            combined = len(result[i][1]) + len(result[i + 1][1])
            if combined < min_combined:
                min_combined = combined
                merge_idx = i
        t1, text1 = result[merge_idx]
        t2, text2 = result[merge_idx + 1]
        merged_title = t1 if t1 else t2
        result = result[:merge_idx] + [(merged_title, text1 + text2)] + result[merge_idx + 2:]
    return result


def _improve_balance(sections, target_min, target_max):
    """
    Merge the smallest adjacent pair to improve balance, as long as we stay
    above target_min sections.
    """
    result = list(sections)
    while True:
        sizes = [len(t) for _, t in result if t]
        if not sizes:
            break
        nonempty_sizes = [s for s in sizes if s > 0]
        if not nonempty_sizes:
            break
        ratio = max(nonempty_sizes) / min(nonempty_sizes)
        if ratio <= 2.0:
            break  # balanced enough
        if len(result) <= target_min:
            break  # can't merge further
        # Merge the smallest section with its smaller neighbour
        min_size = min(nonempty_sizes)
        for i, (_, text) in enumerate(result):
            if len(text) == min_size:
                merge_idx = i
                break
        # Decide whether to merge with prev or next
        if merge_idx == 0:
            neighbour = 1
        elif merge_idx == len(result) - 1:
            neighbour = merge_idx - 1
        else:
            # Merge with the smaller neighbour
            if len(result[merge_idx - 1][1]) <= len(result[merge_idx + 1][1]):
                neighbour = merge_idx - 1
            else:
                neighbour = merge_idx + 1
        lo, hi = min(merge_idx, neighbour), max(merge_idx, neighbour)
        t1, text1 = result[lo]
        t2, text2 = result[hi]
        merged_title = t1 if t1 else t2
        result = result[:lo] + [(merged_title, text1 + text2)] + result[hi + 1:]
    return result


def _paragraph_split(content: str, target_min: int, target_max: int):
    """Split into target_min..target_max pieces on paragraph/sentence boundaries."""
    target = (target_min + target_max) // 2
    target = max(target_min, min(target, target_max))
    chunk_size = max(1, len(content) // target)
    chunks = []
    remaining = content

    while len(chunks) < target - 1 and remaining:
        # If the remainder would be too small to justify another split, stop
        remaining_after = len(remaining) - chunk_size
        if remaining_after < chunk_size // 3:
            break
        # Try paragraph boundary near chunk_size
        search_end = min(len(remaining), chunk_size + chunk_size // 2)
        split_at = remaining.rfind('\n\n', chunk_size // 2, search_end)
        if split_at == -1:
            split_at = remaining.rfind('. ', chunk_size // 2, search_end)
            if split_at != -1:
                split_at += 2
        if split_at == -1 or split_at < chunk_size // 4:
            split_at = remaining.rfind('\n', chunk_size // 2, search_end)
        if split_at == -1 or split_at < chunk_size // 4:
            split_at = chunk_size
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:]

    if remaining:
        # Merge a tiny tail into the last chunk if it would create imbalance
        if chunks and len(remaining) < len(chunks[-1]) / 3:
            chunks[-1] += remaining
        else:
            chunks.append(remaining)

    # Build (title, text) using first words as title
    return [(_first_words(c), c) for c in chunks]


def _build_named_items(sections, basename: str):
    """
    Convert raw (header_title, text) sections list to (display_name, text).
    sections[0] is always the preamble with title=''.
    """
    result = []
    for i, (title, text) in enumerate(sections):
        if i == 0:
            # Preamble
            name = _get_section_name(title, text) if text.strip() else f"{basename} start"
        else:
            name = _get_section_name(title, text)
        result.append((name, text))
    return result


def _build_named_items_flat(sections, basename: str):
    """Same as _build_named_items but sections may not have a preamble."""
    result = []
    for i, (title, text) in enumerate(sections):
        name = _get_section_name(title, text)
        if not name:
            name = f"Part {i + 1}"
        result.append((name, text))
    return result


def _write_chapter_files(items, output_dir: str, basename: str) -> None:
    """
    Write a list of (name, text) as numbered files.
    Numbering starts at 1 (file "0" is the full copy written separately).
    """
    total = len(items)
    pad_width = max(2, len(str(total)))

    for idx, (name, text) in enumerate(items, 1):
        num_str = str(idx).zfill(pad_width)
        safe_name = sanitize_filename(name) if name else f"Part {idx}"
        filename = f"{num_str} {safe_name}.txt"
        out_path = os.path.join(output_dir, filename)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f"  Wrote: {filename}")

    print(f"\nChapter split complete! {total} section files written to: {output_dir}")


def epub_to_chapters(epub_path: str, n_min: int, n_max: int,
                     output_base: str = None, preview: bool = False) -> None:
    """
    Convert an EPUB to a chapters directory, splitting into n files where
    n_min < n < n_max, with files as evenly sized as possible.

    Steps:
    1. Determine and prepare output directory.
    2. Convert the EPUB to a single full txt file named "0 <basename>.txt".
    3. Split the content intelligently using heading levels or fallback methods.
    4. Write numbered split files.
    """
    import shutil
    import tempfile

    basename = os.path.splitext(os.path.basename(epub_path))[0]
    chapters_dir_name = basename

    if output_base is not None:
        output_dir = os.path.join(output_base, chapters_dir_name)
    else:
        epub_dir = os.path.dirname(os.path.abspath(epub_path))
        output_dir = os.path.join(epub_dir, chapters_dir_name)

    if preview:
        # Convert to a temp file to analyse, then clean up — no permanent files
        tmpdir = tempfile.mkdtemp()
        try:
            tmp_txt = os.path.join(tmpdir, f"{basename}.txt")
            epub_to_text(epub_path, tmp_txt)
            with open(tmp_txt, 'r', encoding='utf-8') as f:
                content = f.read()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        full_txt_name = f"0 {basename}.txt"
        total_chars = len(content)
        print(f"\nTotal content size: {total_chars:,} characters")
        print(f"Target: between {n_min} and {n_max} sections (exclusive), "
              f"i.e. {n_min + 1}–{n_max - 1} files")
        items = _split_content_for_range(content, basename, n_min, n_max)
        nonempty = [len(t) for _, t in items if t]
        if nonempty:
            ratio = max(nonempty) / min(nonempty)
            print(f"Split into {len(items)} sections "
                  f"(size ratio: {ratio:.1f}x, target ≤ 2.0x)")
        print(f"[PREVIEW] Would create: {output_dir}/")
        print(f"    {full_txt_name}  ({total_chars:,} chars, full copy)")
        total = len(items)
        pad_width = max(2, len(str(total)))
        for idx, (name, text) in enumerate(items, 1):
            num_str = str(idx).zfill(pad_width)
            safe_name = sanitize_filename(name) if name else f"Part {idx}"
            print(f"    {num_str} {safe_name}.txt  ({len(text):,} chars)")
        return

    # Clean or create output directory
    if output_base is not None:
        os.makedirs(output_base, exist_ok=True)
    if os.path.isdir(output_dir):
        removed = 0
        for fname in os.listdir(output_dir):
            if fname.lower().endswith('.txt'):
                os.remove(os.path.join(output_dir, fname))
                removed += 1
        print(f"Cleaned {removed} existing txt file(s) from: {output_dir}")
    else:
        os.makedirs(output_dir)
        print(f"Created output directory: {output_dir}")

    # Convert EPUB to full txt (the "0" file)
    full_txt_name = f"0 {basename}.txt"
    full_txt_path = os.path.join(output_dir, full_txt_name)
    epub_to_text(epub_path, full_txt_path)
    print(f"  Full text: {full_txt_name}")

    # Read the converted text
    with open(full_txt_path, 'r', encoding='utf-8') as f:
        content = f.read()

    total_chars = len(content)
    print(f"\nTotal content size: {total_chars:,} characters")
    print(f"Target: between {n_min} and {n_max} sections (exclusive), "
          f"i.e. {n_min + 1}–{n_max - 1} files")

    # Find the best split
    items = _split_content_for_range(content, basename, n_min, n_max)

    # Report what we found
    sizes = [len(text) for _, text in items]
    nonempty = [s for s in sizes if s > 0]
    if nonempty:
        ratio = max(nonempty) / min(nonempty)
        print(f"Split into {len(items)} sections "
              f"(size ratio: {ratio:.1f}x, target ≤ 2.0x)")

    _write_chapter_files(items, output_dir, basename)


def split_by_regex(input_path: str, pattern: str,
                   max_size: int = None, min_size: int = None,
                   min_words: int = None, max_words: int = None,
                   output_base: str = None, preview: bool = False) -> None:
    """
    Split a .txt file into pieces wherever a line matches the given regex.

    The matching line begins each new split file (it is NOT consumed as a
    separator — it becomes the first line of the next file).  Everything
    before the first match is file 1.  Files are zero-padded and named after
    the matching line (with characters unsafe for filenames removed).

    Output goes into a "<basename>/" directory alongside the input
    file, or inside output_base if supplied.  Any existing .txt files in that
    directory are deleted first.  A full copy of the original is written as
    "0 <basename>.txt".
    """
    if not os.path.isfile(input_path):
        print(f"Error: File not found: {input_path}")
        sys.exit(1)

    # Compile the regex up front so we can give a clear error if it's bad
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        print(f"Error: Invalid regex pattern: {exc}")
        sys.exit(1)

    basename = os.path.splitext(os.path.basename(input_path))[0]
    chapters_dir_name = basename

    if output_base is not None:
        output_dir = os.path.join(output_base, chapters_dir_name)
    else:
        input_dir = os.path.dirname(os.path.abspath(input_path))
        output_dir = os.path.join(input_dir, chapters_dir_name)

    if not preview:
        # Clean or create output directory
        if output_base is not None:
            os.makedirs(output_base, exist_ok=True)
        if os.path.isdir(output_dir):
            removed = sum(
                1 for fname in os.listdir(output_dir)
                if fname.lower().endswith('.txt')
                and not os.remove(os.path.join(output_dir, fname))
            )
            print(f"Cleaned {removed} existing txt file(s) from: {output_dir}")
        else:
            os.makedirs(output_dir)
            print(f"Created output directory: {output_dir}")

    # Read source
    with open(input_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Write full copy as "0 <basename>.txt"
    full_copy_name = f"0 {basename}.txt"
    if not preview:
        full_copy_path = os.path.join(output_dir, full_copy_name)
        with open(full_copy_path, 'w', encoding='utf-8') as f:
            f.write(content)
        print(f"  Wrote: {full_copy_name}")

    # Split into segments: each segment starts with the matching line
    # (except the first segment which is everything before the first match)
    lines = content.splitlines(keepends=True)
    segments = []          # list of (split_line_or_None, [lines])
    current_lines = []
    split_line = None      # the matching line that opened this segment

    for line in lines:
        if compiled.search(line):
            # Close previous segment
            segments.append((split_line, current_lines))
            # Start new segment with this matching line as its header
            split_line = line.rstrip('\n').rstrip('\r')
            current_lines = [line]
        else:
            current_lines.append(line)

    # Close final segment
    segments.append((split_line, current_lines))

    # Convert to (title, text) items
    start_title = f"{basename} start"
    items = []
    for header_line, seg_lines in segments:
        text = ''.join(seg_lines)
        title = sanitize_filename(header_line.strip()) if header_line else start_title
        items.append((title, text))

    merge_min, merge_cap, merge_measure = _resolve_merge_params(min_size, max_size, min_words, max_words)
    if merge_min is not None:
        items = _apply_min_merging(items, merge_min, merge_cap, start_title, measure_fn=merge_measure)

    sub_constraints = _resolve_max_constraints(max_size, max_words)

    pad_width = max(2, len(str(len(items))))

    if preview:
        print(f"[PREVIEW] Regex split '{basename}' → {len(items)} section(s) (no files written):")
        print(f"  Would create: {output_dir}/")
        print(f"    {full_copy_name}  ({len(content):,} chars, full copy)")
        for idx, (title, text) in enumerate(items, 1):
            for fname, char_count, word_count in _section_filenames(idx, title, text, pad_width, sub_constraints):
                print(f"    {fname}  {_format_counts(char_count, word_count, max_size, max_words)}")
        return

    for idx, (title, text) in enumerate(items, start=1):
        _write_with_max(output_dir, idx, title, text, pad_width, sub_constraints)

    print(f"\nRegex split complete! Output directory: {output_dir}")
    print(f"Total files: 1 full copy + {len(items)} split file(s)")


def split_txt_for_range(input_path: str, n_min: int, n_max: int,
                        output_base: str = None, preview: bool = False) -> None:
    """Split a .txt file into n sections where n_min < n < n_max.

    Mirrors epub_to_chapters but starts from a pre-converted .txt file
    instead of an .epub, so the GUI can apply count-based splitting to
    files that are already in the output list.
    """
    if not os.path.isfile(input_path):
        print(f"Error: File not found: {input_path}")
        return

    basename = os.path.splitext(os.path.basename(input_path))[0]
    chapters_dir_name = basename

    if output_base is not None:
        output_dir = os.path.join(output_base, chapters_dir_name)
    else:
        input_dir = os.path.dirname(os.path.abspath(input_path))
        output_dir = os.path.join(input_dir, chapters_dir_name)

    if not preview:
        if output_base is not None:
            os.makedirs(output_base, exist_ok=True)
        if os.path.isdir(output_dir):
            removed = 0
            for fname in os.listdir(output_dir):
                if fname.lower().endswith('.txt'):
                    os.remove(os.path.join(output_dir, fname))
                    removed += 1
            print(f"Cleaned {removed} existing txt file(s) from: {output_dir}")
        else:
            os.makedirs(output_dir)
            print(f"Created output directory: {output_dir}")

    with open(input_path, 'r', encoding='utf-8') as f:
        content = f.read()

    full_copy_name = f"0 {basename}.txt"
    if not preview:
        with open(os.path.join(output_dir, full_copy_name), 'w', encoding='utf-8') as f:
            f.write(content)
        print(f"  Wrote: {full_copy_name}")

    total_chars = len(content)
    print(f"\nTotal content size: {total_chars:,} characters")
    print(f"Target: between {n_min} and {n_max} sections (exclusive), "
          f"i.e. {n_min + 1}–{n_max - 1} files")

    items = _split_content_for_range(content, basename, n_min, n_max)

    nonempty = [len(t) for _, t in items if t]
    if nonempty:
        ratio = max(nonempty) / min(nonempty)
        print(f"Split into {len(items)} sections "
              f"(size ratio: {ratio:.1f}x, target ≤ 2.0x)")

    if preview:
        print(f"[PREVIEW] Would create: {output_dir}/")
        print(f"    {full_copy_name}  ({total_chars:,} chars, full copy)")
        total = len(items)
        pad_width = max(2, len(str(total)))
        for idx, (name, text) in enumerate(items, 1):
            num_str = str(idx).zfill(pad_width)
            safe_name = sanitize_filename(name) if name else f"Part {idx}"
            print(f"    {num_str} {safe_name}.txt  ({len(text):,} chars)")
        return

    _write_chapter_files(items, output_dir, basename)


if __name__ == "__main__":
    # Setup command line arguments
    parser = argparse.ArgumentParser(
        description="Convert EPUB files to markdown, or split markdown/text files into chapters.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  Convert an EPUB to markdown (output placed beside the input file):
    epub2md.py book.epub

  Convert an EPUB and write to a specific directory:
    epub2md.py book.epub -d "C:/Books/converted"

  Split a markdown file at every H2 heading:
    epub2md.py book.md -s '##'

  Split with a minimum and maximum chunk size:
    epub2md.py book.md -s '##' --min 30k --max 110k

  Split with a minimum and maximum word count instead of character size:
    epub2md.py book.md -s '##' --minwc 500 --maxwc 3000

  Split a markdown file wherever a line matches a regex:
    epub2md.py book.md -r '^## Chapter'

  Split by regex, ensuring each file has at least 100 words:
    epub2md.py book.md -r '^##' --minwc 100

  Split so each chunk stays under both a size and a word-count ceiling
  (e.g. to satisfy an upload limit like Google NotebookLM's):
    epub2md.py book.md -s '##' --max 200k --maxwc 25000

  Convert an EPUB and split into 10-15 chapters in one step:
    epub2md.py book.epub -c 10,15

  Split a markdown file into sequential parts of at most 4000k each
  (no headers or regex needed):
    epub2md.py book.md --max 4000k

  Same, but capped by word count instead of (or as well as) size:
    epub2md.py book.md --maxwc 25000
    epub2md.py book.md --max 200k --maxwc 25000

  Convert a DRM-free MOBI or AZW3 file:
    epub2md.py book.mobi
    epub2md.py book.azw3 -d "C:/Books/converted"

  Convert a PDF file:
    epub2md.py book.pdf
"""
    )
    parser.add_argument(
        "epub_paths",
        nargs='*',
        help="File or folder path(s) to convert. Accepts .epub, .mobi, .azw, .azw3, .pdf "
             "files or a folder containing them. Also accepts a .txt or .md file when used "
             "with -s, -r, or --max/--maxwc."
    )
    parser.add_argument(
        "-d",
        "--directory",
        help="Output directory for all generated files. Must already exist."
    )

    parser.add_argument(
        "-s",
        "--split",
        metavar="MARKER",
        help="Split a .txt or .md file at the given heading level. "
             "E.g. -s '##' splits at H2 headers, -s '###' at H3."
    )
    parser.add_argument(
        "--max",
        metavar="SIZE",
        help="Maximum size per split chunk (e.g. 110k, 2m, 50000). "
             "Oversized sections are subdivided using decimal numbering (02.1, 02.2, ...)."
    )
    parser.add_argument(
        "--min",
        metavar="SIZE",
        help="Minimum size per split chunk (e.g. 30k, 1m, 20000). "
             "Small sections are merged with the next until the minimum is reached."
    )
    parser.add_argument(
        "--maxwc",
        metavar="WORDS",
        type=int,
        help="Maximum word count per split chunk. Same behavior as --max, "
             "but measured in words instead of characters. Can be combined with --max: "
             "a chunk is subdivided if it exceeds either limit."
    )
    parser.add_argument(
        "--minwc",
        metavar="WORDS",
        type=int,
        help="Minimum word count per split chunk. Same behavior as --min, "
             "but measured in words instead of characters. Cannot be combined with --min."
    )
    parser.add_argument(
        "-c", "--chapters",
        metavar="N1,N2",
        help="Convert an EPUB and split into between N1 and N2 chapters. "
             "Tries heading levels for balanced output, falling back to "
             "mixed-level headers then paragraph boundaries. "
             "E.g. -c 10,15 targets 11-14 sections."
    )
    parser.add_argument(
        "-r", "--regex",
        metavar="REGEX",
        help="Split a .txt or .md file wherever a line matches REGEX. "
             "The matching line becomes the first line of each new file."
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Show what a split would produce (filenames and sizes) without writing any files."
    )

    args = parser.parse_args()

    # Validate output directory if provided
    if args.directory:
        if not os.path.isdir(args.directory):
            print(f"Error: Output directory not found: {args.directory}")
            sys.exit(1)

    # --- Split mode ---
    if args.split:
        if not args.epub_paths:
            print("Error: Please provide a path to a .txt or .md file to split.")
            sys.exit(1)
        if len(args.epub_paths) > 1:
            print("Error: -s/--split only supports a single input file.")
            sys.exit(1)
        input_file = args.epub_paths[0]
        marker = args.split
        # Validate marker is only '#' characters
        if not re.fullmatch(r'#+', marker):
            print(f"Error: Split marker must consist only of '#' characters (e.g. '#', '##', '###').")
            sys.exit(1)
        max_size, min_size, min_words, max_words, size_info = _resolve_size_args(args)
        size_str = f" ({', '.join(size_info)})" if size_info else ""
        print(f"Splitting '{input_file}' at '{marker}' headers{size_str}...")
        output_base = args.directory if args.directory else None
        split_markdown_file(input_file, marker, max_size=max_size, min_size=min_size,
                            min_words=min_words, max_words=max_words,
                            output_base=output_base, preview=args.preview)
        sys.exit(0)

    # --- Chapters mode (-c / --chapters) ---
    if args.chapters is not None:
        chapters_str = args.chapters.strip()
        parts = chapters_str.split(',')
        if len(parts) != 2:
            print("Error: --chapters requires two comma-separated integers, e.g. -c 10,15")
            sys.exit(1)
        try:
            n_min = int(parts[0].strip())
            n_max = int(parts[1].strip())
        except ValueError:
            print("Error: --chapters values must be integers, e.g. -c 10,15")
            sys.exit(1)
        if n_min < 1 or n_max < 1:
            print("Error: --chapters values must be positive integers.")
            sys.exit(1)
        if n_min >= n_max:
            print(f"Error: first value ({n_min}) must be less than the second ({n_max}).")
            sys.exit(1)
        if n_max - n_min < 2:
            print(f"Error: range must allow at least one valid count between {n_min} and {n_max}.")
            sys.exit(1)
        if not args.epub_paths:
            print("Error: Please provide an EPUB file path when using -c/--chapters.")
            sys.exit(1)
        if len(args.epub_paths) > 1:
            print("Error: -c/--chapters only supports a single EPUB file.")
            sys.exit(1)
        epub_path = args.epub_paths[0]
        if not epub_path.lower().endswith('.epub'):
            print("Error: -c/--chapters requires an .epub file as input (MOBI/AZW/PDF not supported).")
            sys.exit(1)
        output_base = args.directory if args.directory else None
        print(f"Chapter mode: splitting '{os.path.basename(epub_path)}' "
              f"into {n_min + 1}\u2013{n_max - 1} sections (N1={n_min}, N2={n_max})...")
        try:
            epub_to_chapters(epub_path, n_min=n_min, n_max=n_max,
                             output_base=output_base, preview=args.preview)
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"Error: {e}")
            sys.exit(1)
        sys.exit(0)

    # --- Regex-split mode (-r / --regex) ---
    if args.regex is not None:
        if not args.epub_paths:
            print("Error: Please provide a .txt file path when using -r/--regex.")
            sys.exit(1)
        if len(args.epub_paths) > 1:
            print("Error: -r/--regex only supports a single input file.")
            sys.exit(1)
        input_file = args.epub_paths[0]
        if not os.path.isfile(input_file):
            print(f"Error: File not found: {input_file}")
            sys.exit(1)
        max_size, min_size, min_words, max_words, size_info = _resolve_size_args(args)
        output_base = args.directory if args.directory else None
        size_str = f" ({', '.join(size_info)})" if size_info else ""
        print(f"Regex split: '{os.path.basename(input_file)}' using pattern: {args.regex!r}{size_str}")
        split_by_regex(input_file, args.regex, max_size=max_size, min_size=min_size,
                       min_words=min_words, max_words=max_words,
                       output_base=output_base, preview=args.preview)
        sys.exit(0)

    # --- Standalone size-split mode: md/txt file + --max/--maxwc (no -s, -r, -c) ---
    if (args.max or args.maxwc) and not args.split and not args.chapters and not args.regex:
        if args.epub_paths and len(args.epub_paths) == 1:
            candidate = args.epub_paths[0]
            if candidate.lower().endswith(('.md', '.txt')) and os.path.isfile(candidate):
                max_size, min_size, min_words, max_words, size_info = _resolve_size_args(args)
                output_base = args.directory if args.directory else None
                size_str = ', '.join(size_info)
                print(f"Size split: '{os.path.basename(candidate)}' → {size_str} per part")
                split_by_size_constraints(candidate, max_size=max_size, min_size=min_size,
                                          min_words=min_words, max_words=max_words,
                                          output_base=output_base, preview=args.preview)
                sys.exit(0)

    # Interactive mode: If no arguments provided, ask user for input
    if not args.epub_paths:
        print("Drag and drop EPUB files or folders here, or type the path below:")
        p = input("> ").strip()

        if p:
            # Use shlex to correctly parse shell-style arguments
            # posix=True (default) handles escaping for Mac/Linux (e.g. \ )
            # posix=False is needed for Windows to preserve backslashes in paths
            use_posix = (os.name != 'nt')
            
            try:
                args.epub_paths = shlex.split(p, posix=use_posix)
                
                # Windows Quirk: shlex in non-posix mode does not strip quotes automatically
                # This often happens when dragging multiple files, where Windows surrounds EVERY path with quotes.
                if not use_posix:
                    cleaned_paths = []
                    for path in args.epub_paths:
                        # Strip matching outer quotes cleanly
                        if path.startswith('"') and path.endswith('"'):
                            path = path[1:-1]
                        elif path.startswith("'") and path.endswith("'"):
                            path = path[1:-1]
                        cleaned_paths.append(path)
                    args.epub_paths = cleaned_paths
                    
            except ValueError:
                # Fallback: Treat as single literal string if parsing fails
                args.epub_paths = [p]
        else:
            print("No path entered")
            sys.exit(0)
    
    # Step 1: Expand folders into a list of specific files
    files_to_process = []
    
    for path in args.epub_paths:
        if os.path.isdir(path):
            # It's a folder: Scan for ebook files (one level deep, no recursion)
            print(f"Scanning folder: {path}")
            try:
                folder_epubs = [
                    os.path.join(path, f)
                    for f in os.listdir(path)
                    if f.lower().endswith(('.epub', '.mobi', '.azw', '.azw3', '.pdf'))
                ]
                if not folder_epubs:
                    print(f"  No EPUB/MOBI/PDF files found in: {path}")
                else:
                    print(f"  Found {len(folder_epubs)} ebook(s).")
                files_to_process.extend(folder_epubs)
            except Exception as e:
                print(f"  Error reading folder: {e}")
        else:
            # It's a file (or invalid path), add it directly
            files_to_process.append(path)
            
    # Remove duplicates just in case and sort
    files_to_process = sorted(list(set(files_to_process)))
            
    if not files_to_process:
        print("No files to process")
        sys.exit(0)

    # Process files
    count = 0
    total = len(files_to_process)

    for epub_path in files_to_process:
        count += 1
        is_mobi = epub_path.lower().endswith(('.mobi', '.azw', '.azw3'))
        is_pdf = epub_path.lower().endswith('.pdf')
        # Determine output path using metadata-derived stem
        if is_mobi:
            stem = mobi_output_stem(epub_path)
        elif is_pdf:
            stem = pdf_output_stem(epub_path)
        else:
            stem = epub_output_stem(epub_path)
        if args.directory:
            output_path = os.path.join(args.directory, stem + ".md")
        else:
            output_path = os.path.join(os.path.dirname(epub_path), stem + ".md")

        try:
            print(f"Processing ({count}/{total}): {os.path.basename(epub_path)}")
            if is_mobi:
                mobi_to_text(epub_path, output_path)
            elif is_pdf:
                pdf_to_text(epub_path, output_path)
            else:
                epub_to_text(epub_path, output_path)
        except Exception as e:
            print(f"Error processing {epub_path}: {e}")
            # If processing only one file, exit with error code
            if total == 1:
                sys.exit(1)
        
        # Divider
        if count < total:
            print("-" * 40)