"""Make book text read well aloud.

normalize() and normalize_title() run on every paragraph and title when an EPUB is
extracted (so the results are visible in the .txt files) and again when a book is loaded,
so they must be idempotent: running them twice gives the same text as running them once.

spoken_numbers() runs just before the onnx engine phonemizes. espeak-ng does no number
normalisation of its own (Misaki does), and its results would look odd in the .txt files.
"""

import re

# ── Invisible characters and odd spaces ──────────────────────────────────────

_INVISIBLE = re.compile("[­​‌‍⁠﻿]")  # soft hyphen, zero-width
_ODD_SPACES = re.compile("[  -   　]")

# ── Footnote markers and bullets ─────────────────────────────────────────────

_MARKS = "*†‡"
# 'constants.*', 'australopithecines*', 'Concestor:*' -- a mark stuck to the end of a word
_TRAILING_MARK = re.compile(rf"(?<=[\w.,;:!?)\]\"'’”])[{_MARKS}]+(?=[\s.,;:!?)\]\"'’”]|$)")
# '· This many universes idea', '* A footnote', '† Another'
_LEADING_BULLET = re.compile(rf"^\s*[·•◦▪▫‣∙⁃{_MARKS}]+\s*")
_MID_BULLET = re.compile(r"\s+[·•◦▪‣∙]\s+")
# Numbered source citations: 'Adapted from Templeton [284]', '[12, 15]', '[3–5]'
_CITATION = re.compile(r"\s?\[\d+(?:\s?[,–-]\s?\d+)*\]")
_URL_PREFIX = re.compile(r"\b(?:https?://(?:www\.)?|www\.)(?=\w)")

# ── Superscripts ─────────────────────────────────────────────────────────────

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹⁻"
_UNIT = r"(\d|\b(?:mm|cm|km|m|ft|in|mi|yd))"
_SQUARED = re.compile(rf"{_UNIT}²(?![{_SUP}])")
_CUBED = re.compile(rf"{_UNIT}³(?![{_SUP}])")
_POWER = re.compile(rf"(?<=\d)([{_SUP}]+)")
_SUP_MARK = re.compile(rf"[{_SUP}]+")  # anything left is a footnote marker

# ── Symbols ──────────────────────────────────────────────────────────────────

_MICRO_UNITS = {"m": "micrometres", "g": "micrograms", "s": "microseconds",
                "l": "microlitres", "L": "microlitres", "M": "micromolar"}
_MICRO = re.compile(r"[μµ]([mgslLM])\b")
_TIMES = re.compile(r"(?<=\d)\s*×\s*(?=\d)")
_FRACTION_AFTER_DIGIT = re.compile(r"(?<=\d)([½⅓⅔¼¾⅛])")
_FRACTIONS = {"½": "a half", "⅓": "a third", "⅔": "two thirds", "¼": "a quarter",
              "¾": "three quarters", "⅛": "an eighth"}
_SYMBOLS = {
    "°C": " degrees Celsius", "°F": " degrees Fahrenheit", "°": " degrees",
    "±": " plus or minus ", "×": " cross ", "÷": " divided by ", "≈": " approximately ",
    "≠": " is not equal to ", "≤": " is less than or equal to ",
    "≥": " is greater than or equal to ", "∞": " infinity ", "√": " the square root of ",
    "‰": " per thousand", "π": "pi", "μ": "mu", "µ": "mu",
    "…": "...", "⋯": "...",
}

# ── Cladogram formulae: {{humans + {chimpanzees + bonobos}} + gorillas} ───────

_BRACE_GROUP = re.compile(r"\{[^{}]*(?:\{[^{}]*(?:\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}[^{}]*)*\}[^{}]*)*\}")
_PLUS_WORDS = re.compile(r"(?<=[^\W\d])\s*\+\s*(?=[^\W\d])")
_PLUS_NUMBERS = re.compile(r"(?<=\d)\s*\+\s*(?=\d)")

# ── Abbreviations ────────────────────────────────────────────────────────────

# Always followed by a name, so the full stop never ends a sentence
_TITLES = {"Mr": "Mister", "Mrs": "Missus", "Ms": "Miz", "Dr": "Doctor", "Prof": "Professor",
           "Messrs": "Messieurs", "Rev": "Reverend", "Revd": "Reverend", "Fr": "Father",
           "Sr": "Senior", "Jr": "Junior"}
_TITLE_ABBR = re.compile(rf"\b({'|'.join(_TITLES)})\.(?=\s)")
_SAINT = re.compile(r"\bSt\.(?=\s+[A-Z])")
# Might end a sentence, so keep the full stop when a capital or the end follows
_ABBREVIATIONS = {
    "e.g.": "for example", "eg.": "for example", "i.e.": "that is", "ie.": "that is",
    "etc.": "et cetera", "viz.": "namely", "cf.": "compare", "vs.": "versus", "vs": "versus",
    "approx.": "approximately", "et al.": "and colleagues", "ibid.": "ibid",
}
_ABBR = re.compile(r"(?<![\w.])(" + "|".join(re.escape(a) for a in
                   sorted(_ABBREVIATIONS, key=len, reverse=True)) + r")(?![\w])(,?)(\s+\S|\s*$)?")
# Only before a number, where they can't be mistaken for words
_BEFORE_NUMBER = {"c.": "circa", "ca.": "circa", "No.": "number", "no.": "number",
                  "Nos.": "numbers", "nos.": "numbers", "Fig.": "figure", "fig.": "figure",
                  "Figs.": "figures", "figs.": "figures", "pp.": "pages", "p.": "page",
                  "vol.": "volume", "Vol.": "volume", "ch.": "chapter", "Ch.": "chapter"}
_NUMBER_ABBR = re.compile(r"(?<![\w.])(" + "|".join(re.escape(a) for a in
                          sorted(_BEFORE_NUMBER, key=len, reverse=True)) + r")\s*(?=\d)")

# ── Ranges ───────────────────────────────────────────────────────────────────

# '12-15', '1990–1995' -> '12 to 15'; not dates like 2004-05-12 or phone numbers
_RANGE = re.compile(r"(?<![\w.\-–])(\d+)\s*[-–]\s*(\d+)(?![\w.\-–]|,\d)")

# ── Roman numerals ───────────────────────────────────────────────────────────

_ROMAN_AFTER = re.compile(r"\b(Chapter|CHAPTER|Part|PART|Book|BOOK|Volume|VOLUME|Act|ACT|"
                          r"Scene|SCENE|Canto|CANTO)\s+([IVXLCDM]+)\b")
_ROMAN_ONLY = re.compile(r"^([IVXLCDM]+)([.:]?)$")
_ROMAN_PREFIX = re.compile(r"^([IVXLCDM]+)([.:])\s+(?=\S)")
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def roman_to_int(s: str) -> int | None:
    """The value of a well-formed Roman numeral, or None."""
    if not s or any(c not in _ROMAN_VALUES for c in s):
        return None
    total = 0
    for i, c in enumerate(s):
        v = _ROMAN_VALUES[c]
        total += -v if i + 1 < len(s) and _ROMAN_VALUES[s[i + 1]] > v else v
    return total if _int_to_roman(total) == s else None


def _int_to_roman(n: int) -> str:
    out = ""
    for v, r in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
                 (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out, n = out + r, n - v
    return out


def _roman_after_word(m: re.Match) -> str:
    n = roman_to_int(m.group(2))
    # A lone L/C/D/M is far more likely a letter ('Part C') than 50/100/500/1000
    if n is None or m.group(2) in ("L", "C", "D", "M"):
        return m.group(0)
    return f"{m.group(1)} {n}"


# ── Pieces of normalize() ────────────────────────────────────────────────────

def _superscripts(text: str) -> str:
    text = _SQUARED.sub(r"\1 squared", text)
    text = _CUBED.sub(r"\1 cubed", text)
    text = _POWER.sub(lambda m: " to the power of " + m.group(1).translate(_SUPERSCRIPTS)
                      .replace("-", "minus "), text)
    return _SUP_MARK.sub("", text)


def _symbols(text: str) -> str:
    text = _MICRO.sub(lambda m: " " + _MICRO_UNITS[m.group(1)], text)
    text = _TIMES.sub(" times ", text)
    text = _FRACTION_AFTER_DIGIT.sub(lambda m: " and " + _FRACTIONS[m.group(1)], text)
    for sym, words in _FRACTIONS.items():
        text = text.replace(sym, words)
    for sym, words in _SYMBOLS.items():
        text = text.replace(sym, words)
    return text


def _split_top_level(s: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for i, c in enumerate(s):
        depth += c == "{"
        depth -= c == "}"
        if c == "+" and depth == 0:
            parts.append(s[start:i])
            start = i + 1
    return parts + [s[start:]]


def _say_group(group: str) -> str:
    """'{humans + {chimpanzees + bonobos}}' -> 'humans, plus chimpanzees and bonobos'.

    Members that are all plain names are joined with 'and'; when a member is itself a
    group, ', plus' marks the boundary so a listener can hear the nesting.
    """
    members = [m.strip() for m in _split_top_level(group[1:-1]) if m.strip()]
    nested = any(m.startswith("{") for m in members)
    spoken = [_say_group(m) if m.startswith("{") and m.endswith("}") else m.strip("{}")
              for m in members]
    return (", plus " if nested else " and ").join(spoken)


def _cladograms(text: str) -> str:
    if "{" not in text:
        return text
    text = _BRACE_GROUP.sub(lambda m: _say_group(m.group(0)), text)
    return text.replace("{", "").replace("}", "")  # unbalanced leftovers


def _abbreviation(m: re.Match) -> str:
    words, comma, after = _ABBREVIATIONS[m.group(1)], m.group(2), m.group(3) or ""
    ends_sentence = m.group(1).endswith(".") and not comma and (
        not after.strip() or after.strip()[0].isupper())
    return words + ("." if ends_sentence else "") + comma + after


def _abbreviations(text: str) -> str:
    text = _TITLE_ABBR.sub(lambda m: _TITLES[m.group(1)], text)
    text = _SAINT.sub("Saint", text)
    text = _NUMBER_ABBR.sub(lambda m: _BEFORE_NUMBER[m.group(1)] + " ", text)
    return _ABBR.sub(_abbreviation, text)


def _tidy_punctuation(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    text = re.sub(r",(?:\s*,)+", ",", text)
    text = re.sub(r",\s*([.;:!?])", r"\1", text)
    text = re.sub(r"^[\s,;:]+", "", text)
    return re.sub(r"[\s,]+$", "", text).strip()


def normalize(text: str) -> str:
    """Rewrite symbols, footnote markers, abbreviations, etc. as they should be spoken."""
    text = _INVISIBLE.sub("", text)
    text = _ODD_SPACES.sub(" ", text)
    text = _tidy_punctuation(text)  # 'et al .' (from <span>s) must be 'et al.' to be found
    text = _LEADING_BULLET.sub("", text)
    text = _MID_BULLET.sub(", ", text)
    text = _TRAILING_MARK.sub("", text)
    text = _CITATION.sub("", text)
    text = _URL_PREFIX.sub("", text)  # 'stratigraphy.org' reads better than 'h t t p ...'
    text = _superscripts(text)
    text = _cladograms(text)
    text = _PLUS_WORDS.sub(" and ", text)
    text = _PLUS_NUMBERS.sub(" plus ", text)
    text = _symbols(text)
    text = _abbreviations(text)
    text = _RANGE.sub(r"\1 to \2", text)
    text = _ROMAN_AFTER.sub(_roman_after_word, text)
    return _tidy_punctuation(text)


_SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor",
                "of", "on", "or", "the", "to", "with"}


def _title_case(title: str) -> str:
    """'THE HOST'S RETURN' -> 'The Host's Return'; mixed-case words ('DRIPs') are kept."""
    out = ""
    for w in re.split(r"(\s+)", title):
        if not w.isupper():
            out += w
            continue
        w = w.lower()
        starts_phrase = not out.strip() or out.rstrip().endswith((":", "."))
        if starts_phrase or w not in _SMALL_WORDS:
            w = re.sub(r"[^\W\d_]", lambda m: m.group(0).upper(), w, count=1)
            w = re.sub(r"-([^\W\d_])", lambda m: "-" + m.group(1).upper(), w)
        out += w
    return out


def looks_like_heading(text: str) -> bool:
    """A short ALL-CAPS line, like 'RENDEZVOUS 17: AMPHIBIANS' (or 'RENDEZVOUS 33: DRIPs')."""
    letters = [c for c in text if c.isalpha()]
    lower = sum(c.islower() for c in letters)
    return (len(letters) >= 3 and lower <= len(letters) // 10 and text.split()[0].isupper()
            and len(text.split()) <= 10 and len(text) <= 80 and not text.endswith((".", ",")))


def normalize_title(title: str) -> str:
    """normalize(), ALL-CAPS titles in title case, and Roman numerals as numbers:
    'XIV' -> '14', 'IV. THE RETURN' -> '4. The Return'."""
    title = normalize(title)
    # Before title-casing, which would hide the numerals
    if (m := _ROMAN_ONLY.match(title)) and (n := roman_to_int(m.group(1))):
        return f"{n}{m.group(2)}"
    if (m := _ROMAN_PREFIX.match(title)) and (n := roman_to_int(m.group(1))):
        title = f"{n}{m.group(2)} " + title[m.end():]
    return _title_case(title) if looks_like_heading(title) else title


# ── Numbers, for espeak-ng ───────────────────────────────────────────────────

_CURRENCY = {"$": ("dollar", "dollars", "cent", "cents"), "£": ("pound", "pounds", "penny", "pence"),
             "€": ("euro", "euros", "cent", "cents")}
_MONEY = re.compile(r"([$£€])\s?(\d[\d,]*)(?:\.(\d{2}))?(?:\s+(thousand|million|billion|trillion))?\b")
_DECIMAL = re.compile(r"(?<![\d.,])(\d+)\.(\d+)(?![\d.]\d)")
_DECADE = re.compile(r"(?<![\d,.$£€])(1[1-9]\d0|20[1-9]0)s\b")
_YEAR = re.compile(r"(?<![\d,.$£€])(1[1-9]\d\d|20[1-9]\d)(?![\d,.]\d|\d)")
_TIME = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")


def _money(m: re.Match) -> str:
    one, many, sub_one, sub_many = _CURRENCY[m.group(1)]
    whole, cents, scale = m.group(2), m.group(3), m.group(4)
    if scale:
        return f"{whole}{'.' + cents if cents else ''} {scale} {many}"
    out = f"{whole} {one if whole == '1' else many}"
    if cents and cents != "00":
        out += f" and {int(cents)} {sub_one if cents == '01' else sub_many}"
    return out


def _year(n: int) -> str:
    from num2words import num2words
    return num2words(n, to="year")


def _decade(m: re.Match) -> str:
    words = _year(int(m.group(1)))
    return words[:-1] + "ies" if words.endswith("y") else words + "s"


def spoken_numbers(text: str) -> str:
    """Years, decimals, money and times as espeak-ng should say them."""
    text = _MONEY.sub(_money, text)
    text = _DECIMAL.sub(lambda m: f"{m.group(1)} point {' '.join(m.group(2))}", text)
    text = _DECADE.sub(_decade, text)
    text = _YEAR.sub(lambda m: _year(int(m.group(1))), text)
    return _TIME.sub(_time, text)


def _time(m: re.Match) -> str:
    hours, minutes = m.group(1), m.group(2)
    if minutes == "00":
        return f"{hours} o'clock"
    return f"{hours} oh {minutes[1]}" if minutes[0] == "0" else f"{hours} {minutes}"
