"""Prepare a book's text for narration: find what the voices would read wrong, and suggest
how it should be said.

Each finding is a span of a line in a chapter file, with a suggested replacement. Nothing is
changed until the reviewed findings are applied; then the chapter files are rewritten (the
first time, a copy of each goes in the book's _originals folder).

Only what isn't already fixed when a book is read aloud is suggested: textnorm's
normalize() runs on every paragraph, and spoken_numbers() before Kokoro speaks, so years,
decades, money, times, ranges, "Dr.", "e.g." and the like are left alone. Misaki reads
acronyms, initials, "&", "%" and ordinals well. What's left:

    Roman numerals after a name   Henry VIII -> Henry the Eighth, World War II -> World War Two
    units after a number          11.07 mm -> 11.07 millimeters (Misaki says "m")
    fractions and year pairs      3/4 -> three quarters, 1860/1859 -> 1860, first published 1859
    symbols                       a = b -> a equals b, #3 -> number 3, ~40 -> about 40
"""
from __future__ import annotations

import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .text import clean_text


ORIGINALS = "_originals"     # copies of the chapter files as they were before the first change

KIND_NAMES = {
    "roman": "Roman numerals",
    "unit": "Units",
    "fraction": "Fractions and slashes",
    "symbol": "Symbols",
}


def kind_name(kind: str) -> str:
    return KIND_NAMES.get(kind, kind)


@dataclass
class Finding:
    path: Path          # the chapter file
    line: int           # 0-based line number
    start: int          # span in that line
    end: int
    original: str
    suggestion: str
    kind: str           # a KIND_NAMES key
    context: str = ""   # the words around it

    @property
    def key(self) -> str:
        """Findings with the same key are reviewed together."""
        return f"{self.kind}|{self.original.strip()}|{self.suggestion.strip()}"

    @property
    def skip_key(self) -> str:
        """What "skipped before" remembers: this text, whatever was suggested for it."""
        return f"{self.kind}|{self.original.strip()}"


# ── Number words ─────────────────────────────────────────────────────────────

def _words(n: int, to: str = "cardinal") -> str:
    from num2words import num2words
    return num2words(n, to=to)


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50}


def _roman_value(s: str) -> int:
    total = 0
    for i, c in enumerate(s):
        v = _ROMAN_VALUES[c]
        total += -v if i + 1 < len(s) and _ROMAN_VALUES[s[i + 1]] > v else v
    return total


# ── Rules ────────────────────────────────────────────────────────────────────

# II to XXX (not I or X alone: "I" is a word, "Malcolm X" a name; CD, MV, DC are left alone)
_ROMAN = re.compile(r"\b(?P<prev>[A-Z][\w'’-]*) (?P<num>(?:XX|X)?(?:IX|IV|V?I{1,3}|V)|XX|X{2,3})"
                    r"(?P<poss>['’]s)?\b(?![-'’]?\w)")
# After these the numeral is a number ("World War Two", "Type Two"), not a monarch's ordinal
_CARDINAL_AFTER = {
    "War", "Type", "Types", "Class", "Phase", "Phases", "Stage", "Stages", "Grade", "Category", "Level",
    "Apollo", "Vatican", "Mark", "Mk", "Super", "Book", "Books", "Part", "Parts", "Volume", "Volumes", "Vol",
    "Chapter", "Chapters", "Act", "Acts", "Scene", "Article", "Articles", "Title", "Appendix", "Section",
    "Plate", "Plates", "Figure", "Fig", "Table", "Map", "Year", "Gemini", "Saturn", "Rocky", "Lecture",
    "Lectures", "Lesson", "Unit", "Mode", "Version", "Model", "Series", "Area", "Zone", "Region", "Group",
    "Period", "Era", "Temple", "Tomb", "Stela", "Stele", "Altar", "Structure", "Building", "Room", "Burial",
    "Lot", "Level", "Layer", "Site", "Operation", "Intercept", "Programme", "Program", "Project", "Plan",
    "Canto", "Psalm", "Psalms", "Sonnet", "Symphony", "Op", "No", "Number", "Amendment", "Rule", "Clause",
    "Law", "Laws", "Treaty", "Council", "Synod", "Congress", "Dynasty", "Corps", "Army", "Legion", "Fleet",
    "Siglo", "Siglos", "Tome", "Livre", "Henry's", "Star", "Final", "Fantasy", "Grand", "Prix", "Formula",
}
# Capitalised only because they start a sentence: not names
_NOT_NAMES = {"In", "The", "A", "An", "And", "Of", "On", "At", "To", "By", "For", "With", "From", "As",
              "Or", "But", "Is", "It", "If", "So", "We", "He", "She", "They", "This", "That", "I"}

_UNITS = {  # symbol: (singular, plural)
    "km/h": ("kilometer per hour", "kilometers per hour"), "kph": ("kilometer per hour", "kilometers per hour"),
    "mph": ("mile per hour", "miles per hour"), "m/s": ("meter per second", "meters per second"),
    "km": ("kilometer", "kilometers"), "cm": ("centimeter", "centimeters"), "mm": ("millimeter", "millimeters"),
    "nm": ("nanometer", "nanometers"), "m": ("meter", "meters"),
    "kg": ("kilogram", "kilograms"), "mg": ("milligram", "milligrams"), "g": ("gram", "grams"),
    "lb": ("pound", "pounds"), "lbs": ("pound", "pounds"), "oz": ("ounce", "ounces"),
    "ml": ("milliliter", "milliliters"), "mL": ("milliliter", "milliliters"),
    "ha": ("hectare", "hectares"), "ft": ("foot", "feet"), "yd": ("yard", "yards"), "mi": ("mile", "miles"),
    "Hz": ("hertz", "hertz"), "kHz": ("kilohertz", "kilohertz"), "MHz": ("megahertz", "megahertz"),
    "GHz": ("gigahertz", "gigahertz"), "kW": ("kilowatt", "kilowatts"), "MW": ("megawatt", "megawatts"),
    "GW": ("gigawatt", "gigawatts"), "kWh": ("kilowatt hour", "kilowatt hours"),
    "Ma": ("million years ago", "million years ago"), "mya": ("million years ago", "million years ago"),
    "kya": ("thousand years ago", "thousand years ago"),
}
_UNIT = re.compile(r"(?<![\w.,$£€])(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)(?P<sp>\s?)(?P<unit>"
                   + "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
                   + r")(?![\w/²³])")

_SLASH = re.compile(r"(?<![\w/.,])(?P<a>\d{1,4})/(?P<b>\d{1,4})(?![\w/]|[.,]\d)")
_FRACTION_DENOMINATORS = {2: ("half", "halves"), 3: ("third", "thirds"), 4: ("quarter", "quarters"),
                          5: ("fifth", "fifths"), 8: ("eighth", "eighths"), 10: ("tenth", "tenths"),
                          16: ("sixteenth", "sixteenths")}

_SYMBOL_RULES = [
    # with a space on one side, or between numbers ("2 × 2 = 4", "x=3"), not "key=value"
    (re.compile(r"\s+(?<![=<>!])=(?![=>])\s*|\s*(?<![=<>!])=(?![=>])\s+|(?<=\d)=(?=\d)"), " equals "),
    (re.compile(r"(?<![^\s(\[])#(?=\d)"), "number "),
    (re.compile(r"~\s?(?=\d)"), "about "),
    (re.compile(r"§\s?"), "section "),
    (re.compile(r"¶\s?"), "paragraph "),
    (re.compile(r"\s*→\s*"), " to "),
    (re.compile(r"(?<=\d)\s*<\s*(?=\d)"), " is less than "),
    (re.compile(r"(?<=\d)\s*>\s*(?=\d)"), " is more than "),
]


def _is_year(n: int) -> bool:
    return 1000 <= n <= 2099


def _slash(m: re.Match) -> str | None:
    a, b = int(m["a"]), int(m["b"])
    if _is_year(a) and _is_year(b):
        return f"{a}, first published {b}" if b < a else f"{a} to {b}"
    if _is_year(a) and len(m["b"]) == 2:          # 1947/48
        return f"{a} to {m['b']}"
    if a == b == 50:
        return "fifty-fifty"
    if 0 < a < b and b in _FRACTION_DENOMINATORS:
        one, many = _FRACTION_DENOMINATORS[b]
        return f"{'one' if a == 1 else _words(a)} {one if a == 1 else many}"
    return None


def rule_findings(line: str) -> list[tuple[int, int, str, str, str]]:
    """(start, end, original, suggestion, kind) for what the rules would change in one line."""
    out = []
    for m in _ROMAN.finditer(line):
        prev, num = m["prev"], m["num"]
        if prev in _NOT_NAMES or len(num) == 1 and num != "V":
            continue
        n = _roman_value(num)
        if not 2 <= n <= 30 and num != "V":
            continue
        said = (_words(n).title() if prev in _CARDINAL_AFTER
                else "the " + _words(n, "ordinal").title())
        out.append((m.start("num"), m.end(), m.group("num") + (m["poss"] or ""),
                    said + ("'s" if m["poss"] else ""), "roman"))
    for m in _UNIT.finditer(line):
        one, many = _UNITS[m["unit"]]
        out.append((m.start(), m.end(), m.group(0), f"{m['num']} {one if m['num'] == '1' else many}", "unit"))
    for m in _SLASH.finditer(line):
        if said := _slash(m):
            out.append((m.start(), m.end(), m.group(0), said, "fraction"))
    for rx, said in _SYMBOL_RULES:
        for m in rx.finditer(line):
            out.append((m.start(), m.end(), m.group(0), said, "symbol"))
    return out


# ── Scanning ─────────────────────────────────────────────────────────────────

def _context(line: str, start: int, end: int, width: int = 45) -> str:
    a, b = max(0, start - width), min(len(line), end + width)
    return ("…" if a else "") + line[a:b].strip() + ("…" if b < len(line) else "")


# Web addresses, file names and leftover HTML: left as they are
_LINKISH = re.compile(r"\S*(?:://|www\.|\.html?\b|\.xml\b|\.jsp\b|\.php\b|\.aspx?\b|\.com\b|\.org\b|\.net\b|"
                      r"\.edu\b|\.gov\b|\.pdf\b)\S*|<[^>]*>")


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def scan(book: Book, skipped: set[str] | None = None,
         progress: Callable[[float], None] | None = None,
         stop: threading.Event | None = None) -> list[Finding]:
    """Everything worth changing in the book's narrated chapters (not headings)."""
    skipped = skipped or set()
    files = book.narrated()
    found: list[Finding] = []
    for i, path in enumerate(files):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(i / max(1, len(files)))
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(lines):
            if not line.strip() or line.lstrip().startswith(("#", "```", "~~~")):
                continue

            def finding(s, path=path, n=n, line=line) -> Finding:
                start, end, original, suggestion, kind = s
                return Finding(path, n, start, end, original, suggestion, kind, _context(line, start, end))
            found += [finding(s) for s in line_changes(line, lambda s: finding(s).skip_key in skipped)]
    if progress:
        progress(1.0)
    return found


def line_changes(line: str, skip: Callable[[tuple], bool] | None = None) -> list[tuple[int, int, str, str, str]]:
    """What the rules would change in one line, (start, end, original, suggestion, kind) in order: no two
    overlap, web addresses are left alone, and so is what clean_text changes anyway when the line is read.
    skip(span): leave this one out (a change the reader turned down)."""
    spans = rule_findings(line)
    if not spans:
        return []
    said = clean_text(line)
    links = [(m.start(), m.end()) for m in _LINKISH.finditer(line)]
    taken: list[tuple] = []
    for s in sorted(spans, key=lambda s: (s[0], -s[1])):
        if any(_overlaps(s, t) for t in taken) or any(_overlaps(s, t) for t in links):
            continue
        # Changed (or removed) already when the book is read: nothing to do
        if s[2].strip() and s[2].strip() not in said:
            continue
        if skip is not None and skip(s):
            continue
        taken.append(s)
    return taken


def prepared_line(line: str, forms: dict[str, str] | None = None) -> str:
    """The line with every change line_changes suggests made (what Prepare for TTS does if all are accepted).
    forms: what to say instead, by Finding.key ("kind|text|suggestion"); the text itself to leave it as written."""
    for start, end, original, suggestion, kind in reversed(line_changes(line)):
        said = forms.get(f"{kind}|{original.strip()}|{suggestion.strip()}", suggestion) if forms else suggestion
        before, after = line[:start], line[end:]
        if said != suggestion:           # the reader's own words: keep a space between them and the text
            if said[:1].isalnum() and before[-1:].isalnum():
                said = " " + said
            if said[-1:].isalnum() and after[:1].isalnum():
                said += " "
        line = before + said + after
    return line


def group(findings: list[Finding]) -> dict[str, list[Finding]]:
    """Findings with the same text and suggestion, together, in order of first appearance."""
    groups: dict[str, list[Finding]] = {}
    for f in findings:
        groups.setdefault(f.key, []).append(f)
    return groups


# ── Applying ─────────────────────────────────────────────────────────────────

def apply(book: Book, changes: list[tuple[Finding, str]]) -> tuple[int, int, list[str]]:
    """Replace each finding's text with the given words. Returns (changes made, files changed,
    problems). A line that changed since the scan is left alone."""
    by_file: dict[Path, list[tuple[Finding, str]]] = {}
    for f, said in changes:
        by_file.setdefault(f.path, []).append((f, said))
    made, files, problems = 0, 0, []
    backup = book.folder / ORIGINALS
    for path, items in by_file.items():
        try:
            raw = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"{path.name}: {e}")
            continue
        newline = "\r\n" if "\r\n" in raw else "\n"
        lines = raw.splitlines()
        count = 0
        for f, said in sorted(items, key=lambda x: (x[0].line, -x[0].start)):
            if f.line >= len(lines) or lines[f.line][f.start:f.end] != f.original:
                problems.append(f"{path.name}: “{f.original}” has changed since the scan; left alone")
                continue
            line = lines[f.line]
            # Keep a space between the new words and the text around them
            before, after = line[:f.start], line[f.end:]
            if said[:1].isalnum() and before[-1:].isalnum():
                said = " " + said
            if said[-1:].isalnum() and after[:1].isalnum():
                said += " "
            lines[f.line] = before + said + after
            count += 1
        if not count:
            continue
        try:
            backup.mkdir(exist_ok=True)
            if not (backup / path.name).exists():
                shutil.copy2(path, backup / path.name)
            path.write_text(newline.join(lines) + (newline if raw.endswith(("\n", "\r")) else ""),
                            encoding="utf-8", newline="")
        except OSError as e:
            problems.append(f"{path.name}: {e}")
            continue
        made += count
        files += 1
    return made, files, problems


# ── Remembering what was skipped ─────────────────────────────────────────────

SKIPPED_KEY = "prepare_skipped"


def skipped_keys(book: Book) -> set[str]:
    return set(book._meta.get(SKIPPED_KEY) or [])


def remember_skipped(book: Book, keys: set[str]) -> None:
    book._meta[SKIPPED_KEY] = sorted(skipped_keys(book) | keys)
    book.save()


def forget_skipped(book: Book) -> None:
    book._meta.pop(SKIPPED_KEY, None)
    book.save()


def describe(findings: list[Finding]) -> str:
    """A short summary for the log."""
    by_kind: dict[str, int] = {}
    for f in findings:
        by_kind[kind_name(f.kind)] = by_kind.get(kind_name(f.kind), 0) + 1
    return ", ".join(f"{n} {k.lower()}" for k, n in sorted(by_kind.items(), key=lambda kv: -kv[1]))

