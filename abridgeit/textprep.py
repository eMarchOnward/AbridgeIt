"""Chapter Markdown -> paragraphs and sentences for display, and normalized words for alignment.

Sentence text keeps *italic* / **bold** markers for the reader; footnote numbers stuck to
words ("altman1", "mind.”2") are dropped. Spoken forms (no markup, numbers in words) are
derived from the sentence text when aligning.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass

from .notes import NOTE_LINE, REF_PATTERN, strip_refs

FOOTNOTE_RE = re.compile(r"(?<=[A-Za-z.,!?:;”\"’')*])(?<!\d[.,])\d{1,3}(?=\s|$)")
# The end of a number ("100,000", "2.5"). Footnote removal used to take these too; they're still left out
# while a paragraph is split into sentences, so sentence numbers (saved timing uses them) stay the same.
NUMBER_TAIL = re.compile(r"(?<=\d[.,])\d{1,3}(?=\s|$)")
ABBREVIATIONS = {"no", "nos", "vol", "vols", "p", "pp", "fig", "figs", "ch", "dr", "mr", "mrs", "ms", "st",
                 "jr", "sr", "vs", "etc", "e.g", "i.e", "approx", "dept", "est", "inc", "ltd", "co", "corp",
                 "gen", "gov", "lt", "col", "sgt", "capt", "prof", "rev", "u.s", "u.k", "a.m", "p.m"} \
                | set(string.ascii_lowercase)          # initials: "John A. Van de Walle"


@dataclass
class Para:
    kind: str      # "heading", "text" or "note" (a footnote; see notes.py)
    text: str      # text paragraphs may hold [^id] note references
    key: str = ""  # a note's id
    level: int = 0 # a heading's level (1 = the chapter's title)


@dataclass
class Sent:
    id: int
    para: int
    kind: str
    text: str      # display text (may contain *emphasis*), without note references
    note: str = ""          # for a note's sentences: the note's id
    refs: tuple = ()        # ids of the notes this sentence cites


FIGURE = "⟦⟧"               # epub.FIGURE: a picture or rule's place, in figures mode
ORNAMENT = re.compile(r"^(?=.*[*•·◆◇❖⁂✻✱✦~#=])[^\w]{1,20}$")   # "* * *", "⁂", "◆ ◆ ◆": a section break


def paragraphs(md: str) -> list[Para]:
    return paragraphs_and_marks(md)[0]


def paragraphs_and_marks(md: str) -> tuple[list[Para], list[tuple[int, str]]]:
    """The paragraphs, and the section breaks and pictures between them: (index of the paragraph it comes
    before, FIGURE or the ornament's text), in order. An index equal to the number of text paragraphs is
    after the last one."""
    out: list[Para] = []
    buf: list[str] = []
    marks: list[tuple[int, str]] = []          # (len(out) when seen, mark); out's indices are made final below

    def flush():
        if buf:
            out.append(Para("text", " ".join(buf)))
            buf.clear()

    notes: list[Para] = []
    lines = md.splitlines()
    for n, line in enumerate(lines):
        line = line.strip()
        alone = not buf and (n + 1 == len(lines) or not lines[n + 1].strip())   # a paragraph of its own
        if FIGURE in line:
            if line.replace(FIGURE, "").strip():          # inside a line (an icon in a heading, a drop cap): left out
                marks += [(len(out), FIGURE + "inline")] * line.count(FIGURE)
                line = line.replace(FIGURE, "").strip()
            else:
                flush()
                marks += [(len(out), FIGURE)] * line.count(FIGURE)
                continue
        elif alone and ORNAMENT.match(line):
            marks.append((len(out), line))         # (as a paragraph it had no words, so it was dropped anyway)
            continue
        if not line or line == "---":
            flush()
            continue
        m = NOTE_LINE.match(line)
        if m:                                                # "[^id]: text": a footnote
            flush()
            notes.append(Para("note", m.group(2).strip(), m.group(1)))
            continue
        line = re.sub(r"\[IMAGE:[^\]]*\]", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        line = FOOTNOTE_RE.sub("", line)
        line = re.sub(r"^[-*]\s+", "", line)                 # list bullets
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            flush()
            out.append(Para("heading", m.group(2).strip(), level=len(m.group(1))))
        elif line.strip():
            buf.append(line)
    flush()
    keep = [bool(re.search(r"\w", strip_refs(p.text))) for p in out]
    before = [0]
    for k in keep:
        before.append(before[-1] + k)
    marks = [(before[i], m) for i, m in marks]
    # notes come after the chapter's text, in their own order, so sentence ids read straight through
    return [p for p, k in zip(out, keep) if k] + [p for p in notes if re.search(r"\w", strip_refs(p.text))], marks


_tokenizer = None


def _punkt():
    global _tokenizer
    if _tokenizer is None:
        from nltk.tokenize.punkt import PunktTokenizer
        try:
            tok = PunktTokenizer("english")
        except LookupError:
            import nltk
            nltk.download("punkt_tab", quiet=True)
            tok = PunktTokenizer("english")
        tok._params.abbrev_types.update(ABBREVIATIONS)
        _tokenizer = tok
    return _tokenizer


def _before(tails: list[tuple[int, str]], at: int) -> int:
    """How many taken-out digits come before a place in the full text."""
    n = 0
    for place, digits in tails:
        if place + n < at:
            n += len(digits)
    return n


def sentences(paras: list[Para]) -> list[Sent]:
    out: list[Sent] = []
    for p_idx, p in enumerate(paras):
        # Note references come out before splitting ("advantage.[^a] Next" must still split), each
        # remembered at its place so the sentence citing it knows.
        clean, refs = "", []
        pos = 0
        for m in REF_PATTERN.finditer(p.text):
            clean += p.text[pos:m.start()]
            refs.append((len(clean), m.group(1)))
            pos = m.end()
        clean += p.text[pos:]
        tails = []                                            # (place, the digits taken out there)
        if p.kind == "text":
            full, clean, pos = clean, "", 0
            for m in NUMBER_TAIL.finditer(full):
                clean += full[pos:m.start()]
                tails.append((len(clean), m.group()))
                pos = m.end()
            clean += full[pos:]
            refs = [(at - _before(tails, at), k) for at, k in refs]
        spans = [(0, len(clean))] if p.kind == "heading" else list(_punkt().span_tokenize(clean))
        for s, e in spans:
            text = clean[s:e]
            for place, digits in reversed(tails):
                if s < place <= e:
                    text = text[:place - s] + digits + text[place - s:]
            text = text.strip()
            cites = tuple(k for at, k in refs if s < at <= e + 1)
            if out and out[-1].para == p_idx and not re.search(r"\w", text):
                out[-1].text += " " + text                    # ". . ." fragments
                out[-1].refs += cites
                continue
            out.append(Sent(len(out), p_idx, p.kind, text, p.key, cites))
    return out


def chapter_sentences(md: str) -> list[Sent]:
    return sentences(paragraphs(md))


def plain(text: str) -> str:
    """Display text without emphasis markers (or note references)."""
    return re.sub(r"\*{1,3}|(?<!\w)_|_(?!\w)", "", strip_refs(text))


def word_count(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text))


# ------------------------------------------------------------------ spoken words

def _number_words(tok: str) -> str:
    from num2words import num2words
    m = re.fullmatch(r"(\d+)(st|nd|rd|th|s)?", tok)
    if not m:
        return tok
    n = int(m.group(1))
    if m.group(2) in ("st", "nd", "rd", "th"):
        return num2words(n, to="ordinal")
    words = num2words(n, to="year") if 1100 <= n <= 2099 else num2words(n)
    return words + ("s" if m.group(2) == "s" else "")


def norm_words(text: str) -> list[tuple[str, int]]:
    """Lower-case spoken words (numbers spelled out), each with the char offset it came from."""
    out = []
    for m in re.finditer(r"\S+", plain(text)):
        raw = m.group().lower().replace("’", "'").replace("‘", "'").replace("%", " percent").replace("&", " and ")
        raw = re.sub(r"(\d),(\d)", r"\1\2", raw)
        for part in re.split(r"[-–—/\s]+", raw):
            part = re.sub(r"[^\w']", "", part).strip("'")
            if not part:
                continue
            for w in re.split(r"[\s-]+", _number_words(part)):
                w = re.sub(r"[^\w']", "", w).replace("_", "")
                if w:
                    out.append((w, m.start()))
    return out
