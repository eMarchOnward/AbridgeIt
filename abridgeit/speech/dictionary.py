"""Pronunciation dictionary: 'word = /phonemes/' and 'word = respelling' entries.

A phoneme entry can carry a respelling too, for engines that can't take phonemes (Edge, Gemini):
'Kimeu = /kɪmˈeɪu/ | ki MAY oo'. They use it only when it's marked with '!' ('|! ki MAY oo'): otherwise they say
the word their own way, which for names they know is usually better than any respelling. Phonemes are kept as standard IPA; Misaki's one-letter
diphthongs (A, I, O, W…) are understood too, and to_ipa turns them into IPA.
"""

import re
from pathlib import Path

_DICT_LINE = re.compile(r"^(.+?)\s*=\s*(.+)$")


def load_dictionary(path: str) -> dict[str, str]:
    """Read 'word = /phonemes/' and 'word = respelling' lines ('#' starts a comment)."""
    entries = {}
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line or line.startswith("#"):
            continue
        m = _DICT_LINE.match(line)
        if not m:
            raise ValueError(f"{path} line {n}: expected 'word = /phonemes/' or 'word = respelling'")
        entries[m.group(1).strip().lower()] = m.group(2).strip()
    return entries


def read_entries(path: str) -> list[tuple[str, str]]:
    """A dictionary's (word, value) pairs in file order, with the word's spelling as written.

    A word listed twice appears once, with its last value, which is the one that's used.
    """
    entries = {}
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", raw).strip())
        if m:
            word = m.group(1).strip()
            entries[word.lower()] = (word, m.group(2).strip())
    return list(entries.values())


def _entry_index(lines: list[str], word: str) -> int | None:
    """Where word's entry is; the last one if it's listed twice, since that's the one used."""
    for i in range(len(lines) - 1, -1, -1):
        m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", lines[i]).strip())
        if m and m.group(1).strip().lower() == word.strip().lower():
            return i
    return None


def entry_line(path: str, word: str) -> str | None:
    """The line holding word's entry in a dictionary file, if it has one."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    i = _entry_index(lines, word)
    return None if i is None else lines[i]


def set_entry(path: str, line: str, old_word: str | None = None):
    """Add a 'word = …' line to a dictionary file, replacing the word's old entry if it has one.

    old_word: the entry to replace, when the word itself is being changed. A comment on the
    old line is kept, unless the new line has its own.
    """
    line = line.strip()
    m = _DICT_LINE.match(line)
    if not m:
        raise ValueError("expected 'word = /phonemes/' or 'word = respelling'")
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig") if p.exists() else ""
    nl = "\r\n" if "\r\n" in data else "\n"
    lines = data.splitlines()
    i = _entry_index(lines, old_word or m.group(1))
    if i is None:
        lines.append(line)
    else:
        comment = re.search(r"\s#.*$", lines[i])
        lines[i] = line + (comment.group(0) if comment and not re.search(r"(^|\s)#", line) else "")
    p.write_text(nl.join(lines) + nl, encoding="utf-8", newline="")


def remove_entry(path: str, word: str):
    """Delete word's lines from a dictionary file, all of them if it's listed more than once."""
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in data else "\n"
    lines = data.splitlines()
    while (i := _entry_index(lines, word)) is not None:
        del lines[i]
    p.write_text(nl.join(lines) + nl if lines else "", encoding="utf-8", newline="")


NEW_DICTIONARY = """\
# Pronunciation dictionary: one entry per line, '#' starts a comment.
#   word = /phonemes/                 exact sounds (IPA), e.g.  Smolin = /smˈoʊlɪn/
#   word = respelling                 sounds-like spelling, e.g.  Nguyen = win
#   word = /phonemes/ | respelling    both: Kokoro and Google Chirp use the phonemes; Edge and
#                                     Gemini (which can't take phonemes) say the word their own way
#   word = /phonemes/ |! respelling   ... and Edge and Gemini use the respelling
# Matching is whole-word and ignores case. Build entries in the Dictionaries window.
"""

_PHONEME_VALUE = re.compile(r"^/(.+?)/\s*(?:\|(!?)\s*(.*?))?\s*$")


def parse_value(value: str) -> tuple[str | None, str | None]:
    """An entry's value as (phonemes, respelling): '/kɪmˈeɪu/ | ki may oo', '/kɪmˈeɪu/' or 'win'."""
    m = _PHONEME_VALUE.match(value.strip())
    if m:
        return m.group(1).strip() or None, (m.group(3) or "").strip() or None
    return None, value.strip() or None


def respelling_marked(value: str) -> bool:
    """Whether a phoneme entry's respelling is marked for Edge and Gemini to use ('/…/ |! respelling')."""
    m = _PHONEME_VALUE.match(value.strip())
    return bool(m and m.group(2) and (m.group(3) or "").strip())


def format_value(phonemes: str | None, respelling: str | None, marked: bool = False) -> str:
    if phonemes:
        return f"/{phonemes}/" + (f" |{'!' if marked else ''} {respelling}" if respelling else "")
    return respelling or ""


# Misaki's notation (what Kokoro's Show Phonemes prints) -> standard IPA
_FROM_MISAKI = [("A", "eɪ"), ("I", "aɪ"), ("W", "aʊ"), ("Y", "ɔɪ"), ("O", "oʊ"), ("Q", "əʊ"),
                ("ʤ", "dʒ"), ("ʧ", "tʃ"), ("T", "ɾ")]


def to_ipa(ps: str) -> str:
    """Phonemes in standard IPA: Misaki's capitals spelled out (ɹˈIt -> ɹˈaɪt). IPA is unchanged."""
    for a, b in _FROM_MISAKI:
        ps = ps.replace(a, b)
    return ps


def is_misaki(ps: str) -> bool:
    return any(a in ps for a, _ in _FROM_MISAKI)


# Symbols Kokoro uses that Google's IPA doesn't take, and what to send instead
_GOOGLE_IPA = str.maketrans({"ᵊ": "ə", "ᵻ": "ɪ", "ɐ": "ə", "ʔ": "", "\u0303": ""})


def syllable_stress(ps: str) -> str:
    """Stress marks at the start of their syllable, as standard IPA has them (ˈtɛmpəltən), not
    before the vowel as Kokoro wants them (tˈɛmpəltən): other engines (Google) read a mark
    before the vowel as a syllable break and drop the consonants in front of it.

    The consonants that go with the stressed vowel: at the start of a word, all of them; after
    a vowel, just the last one (tʃ and dʒ count as one).
    """
    v = _VOWELS + "ɪʊ"
    at_start = rf"(?<!\S)([^{v}ˈˌ\s]+)([ˈˌ])"
    mid = rf"(?<=[{v}ː])([^{v}ˈˌ\s]*?)(tʃ|dʒ|[^{v}ˈˌ\sː])([ˈˌ])"
    ps = re.sub(at_start, r"\2\1", ps)
    return re.sub(mid, r"\1\3\2", ps)


def google_ipa(ps: str) -> str:
    ps = to_ipa(ps).translate(_PHONEME_LOOKALIKES).translate(_DROP).translate(_GOOGLE_IPA)
    return syllable_stress(ps)


# Keyboard lookalikes the model doesn't know -> the IPA symbols they're meant to be
_PHONEME_LOOKALIKES = str.maketrans({"g": "ɡ", "'": "ˈ", "’": "ˈ"})

# Dictionaries put a stress mark at the start of the syllable (/ˈɡoʊldbɑːx/), but Kokoro learned
# it from espeak, which puts it just before the vowel (ɡˈoʊldbɑːx). Before a consonant the model
# says it as an extra "uh" sound ("a-Goldbach"), so move each mark up to its vowel.
_VOWELS = "aeiouyæɐɑɒɔəɚɛɜɝɪɨʊʌøœɤɯɵɘɞʏᵻAIOQWY"
_EARLY_STRESS = re.compile(f"([ˈˌ])([^{_VOWELS}ˈˌ\\s]+)(?=[{_VOWELS}])")


# Syllable dots (ˈɡoʊld.bɑːx) would be read as full stops, and the model has no tie bars (t͡ʃ)
_DROP = str.maketrans("", "", ".͜͡")


def _fix_phonemes(ps: str, english: bool = True) -> str:
    """Standard IPA, as dictionaries and Gemini write it, in the form Kokoro learned."""
    ps = ps.translate(_PHONEME_LOOKALIKES).translate(_DROP)
    if english:  # English IPA often writes the English r as r, which is the model's rolled r
        ps = ps.replace("r", "ɹ")
    return _EARLY_STRESS.sub(r"\2\1", ps)


# Misaki, the phonemizer Kokoro was trained with, writes each diphthong as one capital letter
_MISAKI = [("eɪ", "A"), ("aɪ", "I"), ("aʊ", "W"), ("ɔɪ", "Y"), ("dʒ", "ʤ"), ("tʃ", "ʧ")]
# American: the "o" in go is O, r-coloured vowels are vowel + ɹ, and there are no long vowels
_MISAKI_US = [("əʊ", "O"), ("oʊ", "O"), ("ɝ", "ɜɹ"), ("ɚ", "əɹ"), ("ː", ""), ("ɾ", "T")]
# British: the "o" in go is Q, and there are no r-coloured vowels
_MISAKI_GB = [("əʊ", "Q"), ("oʊ", "Q"), ("ɝ", "ɜː"), ("ɚ", "ə")]


def to_misaki(ps: str, british: bool = False) -> str:
    """espeak-style phonemes (ɡˈoʊldbɑːx) in Misaki's notation (ɡˈOldbɑx)."""
    for a, b in _MISAKI + (_MISAKI_GB if british else _MISAKI_US):
        ps = ps.replace(a, b)
    return ps


_STRESSED = re.compile(r"^[A-Z]{2,}$")


def said_respelling(respelling: str, word: str = "") -> str:
    """A respelling as a voice should get it in place of `word`. One written in syllables with the stressed one in
    capitals ("dal RIM pul") is joined into one lower-case word ("dal-rim-pul"): voices read capitals as an
    abbreviation and loose syllables as separate words ("uh SHOH kuh" came out as "This is Joe H. Koo"). It's
    capitalised like the word it stands for. Any other respelling ("win") is used as written."""
    parts = respelling.split()
    if len(parts) < 2 or not any(_STRESSED.match(re.sub(r"[^A-Za-z]", "", p)) for p in parts):
        return respelling
    joined = "-".join(p.lower() for p in parts)
    return joined[:1].upper() + joined[1:] if word[:1].isupper() else joined


class Pronouncer:
    """Applies a pronunciation dictionary: respellings as text, phoneme entries as segments.

    mode: how the engine takes phoneme entries.
      "phonemes"  Kokoro: as phonemes in Kokoro's form (split() gives the segments)
      "ipa"       Google Chirp: as standard IPA sent alongside the text (ipa_in())
      "respell"   Edge, Gemini: not at all; their respelling is used instead where it's marked ('|!'), and
                  otherwise the voice says the word its own way
    """

    def __init__(self, entries: dict[str, str], language: str = "en-us", mode: str = "phonemes"):
        english = language.startswith("en")
        self.mode = mode
        parsed = {k: parse_value(v) for k, v in entries.items()}
        self.respellings = {k: r for k, (ps, r) in parsed.items() if not ps and r}
        phonemes = {k: ps for k, (ps, _r) in parsed.items() if ps}
        self.unusable = 0        # phoneme entries this engine leaves to the voice
        if mode == "respell":
            for k, ps in phonemes.items():
                backup = parsed[k][1]
                if backup and respelling_marked(entries[k]):
                    self.respellings[k] = backup
                else:
                    self.unusable += 1
            phonemes = {}
        self.phonemes = {k: (google_ipa(ps) if mode == "ipa" else _fix_phonemes(to_ipa(ps), english))
                         for k, ps in phonemes.items()}
        self._respell_re = self._pattern(self.respellings)
        self._phoneme_re = self._pattern(self.phonemes)

    def describe(self) -> str:
        """What the engine makes of the entries, for the log."""
        parts = []
        if self.phonemes:
            parts.append(f"{len(self.phonemes)} as phonemes" + (" (IPA)" if self.mode == "ipa" else ""))
        if self.respellings:
            parts.append(f"{len(self.respellings)} as respellings")
        if self.unusable:
            parts.append(f"{self.unusable} phoneme entries left to the voice: it can't take phonemes, so it says "
                         "those words its own way unless a respelling is marked ('word = /phonemes/ |! respelling')")
        return ", ".join(parts)

    def ipa_in(self, text: str) -> list[tuple[str, str]]:
        """(phrase as written in text, IPA) for each phoneme entry in text, for Google's custom
        pronunciations."""
        if self._phoneme_re is None:
            return []
        out = {}            # once per word whatever its capitals: Google turns down "Concestor" with "concestor"
        for m in self._phoneme_re.finditer(text):
            out.setdefault(m.group(0).lower(), (m.group(0), self.phonemes[m.group(0).lower()]))
        return list(out.values())

    @staticmethod
    def _pattern(words):
        if not words:
            return None
        alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)

    def respell(self, text: str) -> str:
        if self._respell_re is None:
            return text
        return self._respell_re.sub(lambda m: said_respelling(self.respellings[m.group(0).lower()], m.group(0)), text)

    def split(self, text: str) -> list[tuple[str, str | None]]:
        """Respell, then split into (text, None) and (phonemes, word) segments."""
        text = self.respell(text)
        if self._phoneme_re is None:
            return [(text, None)]
        segments, pos = [], 0
        for m in self._phoneme_re.finditer(text):
            segments += [(text[pos:m.start()], None), (self.phonemes[m.group(0).lower()], m.group(0))]
            pos = m.end()
        segments.append((text[pos:], None))
        return [(t, word) for t, word in segments if t]

    def check_symbols(self, vocab):
        for word, ps in self.phonemes.items():
            unknown = sorted({c for c in ps if c not in vocab and not c.isspace()})
            if unknown:
                print(f"  dictionary: '{word}' uses symbols the model doesn't know, they'll be "
                      f"dropped: {' '.join(unknown)}")


def merge_dictionaries(paths: list[str]) -> tuple[dict[str, str], int]:
    """Entries from several dictionaries, highest priority first: a word's entry in an earlier
    dictionary wins. Also returns how many words were in more than one."""
    merged, shadowed = {}, 0
    for path in paths:
        for word, value in load_dictionary(path).items():
            if word in merged:
                shadowed += 1
            else:
                merged[word] = value
    return merged, shadowed


def combine_dictionaries(paths: list[str]) -> tuple[str, dict]:
    """One dictionary's text holding just the entries that are used when paths are used together,
    highest priority first: a word's entry in an earlier dictionary wins, and within a file its
    last entry wins (as merge_dictionaries and load_dictionary do).

    Each entry keeps its line as written (with any comment on it), in the order of its file,
    under a heading naming the file. Also returns counts: 'kept', 'same' (dropped, saying the
    same as the kept one), and 'different', a list of (word, kept value, dropped value, file
    it was dropped from).
    """
    used: dict[str, tuple[int, int]] = {}     # word -> (file number, line number) of the entry used
    files = []
    for f, path in enumerate(paths):
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
        files.append(lines)
        last = {}
        for i, raw in enumerate(lines):
            m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", raw).strip())
            if m:
                last[m.group(1).strip().lower()] = i
        for word, i in last.items():
            used.setdefault(word, (f, i))

    def value(f, i):
        return _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", files[f][i]).strip()).group(2).strip()

    same, different = 0, []
    for f, lines in enumerate(files):
        for i, raw in enumerate(lines):
            m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", raw).strip())
            if not m:
                continue
            word = m.group(1).strip().lower()
            if used[word] == (f, i):
                continue
            kept, dropped = value(*used[word]), m.group(2).strip()
            if kept == dropped:
                same += 1
            else:
                different.append((m.group(1).strip(), kept, dropped, Path(paths[f]).name))

    out = [NEW_DICTIONARY.rstrip("\n"),
           "# Combined from (a word's entry in an earlier one won): " + ", ".join(Path(p).name for p in paths)]
    chosen = set(used.values())
    for f, lines in enumerate(files):
        keep = [lines[i].strip() for i in range(len(lines)) if (f, i) in chosen]
        if keep:
            out += ["", f"# ── from {Path(paths[f]).name}", *keep]
    return "\n".join(out) + "\n", {"kept": len(used), "same": same, "different": different}


def pronouncer_for(settings, mode: str = "phonemes") -> "Pronouncer | None":
    """The settings' dictionaries, for an engine taking phoneme entries as mode (see Pronouncer)."""
    if not settings.dictionaries:
        return None
    entries, shadowed = merge_dictionaries(settings.dictionaries)
    names = ", ".join(Path(p).name for p in settings.dictionaries)
    pronouncer = Pronouncer(entries, settings.language, mode)
    print(f"Loaded {len(entries)} dictionary entries from {names}"
          + (f" ({shadowed} words are in more than one: the first dictionary's entry is used)"
             if shadowed else ""))
    if pronouncer.describe():
        print(f"  used {pronouncer.describe()}")
    return pronouncer


def coverage(path: str) -> dict:
    """How a dictionary's entries serve each kind of engine: counts of respellings, phoneme
    entries, phoneme entries with a respelling too, and phoneme entries in Misaki's notation."""
    c = {"entries": 0, "respellings": 0, "phonemes": 0, "both": 0, "marked": 0, "misaki": 0}
    for _word, value in read_entries(path):
        ps, r = parse_value(value)
        c["entries"] += 1
        if ps:
            c["phonemes"] += 1
            c["both"] += bool(r)
            c["marked"] += respelling_marked(value)
            c["misaki"] += is_misaki(ps)
        else:
            c["respellings"] += 1
    return c


def tidy_to_ipa(path: str) -> int:
    """Rewrite a dictionary's Misaki-style phonemes as standard IPA, in place, keeping everything
    else on each line. How many entries changed."""
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in data else "\n"
    lines, changed = data.splitlines(), 0
    for i, raw in enumerate(lines):
        m = re.match(r"^(\s*[^#=]+?=\s*/)([^/]+)(/.*)$", raw)
        if m and is_misaki(m.group(2)):
            lines[i] = m.group(1) + to_ipa(m.group(2)) + m.group(3)
            changed += 1
    if changed:
        p.write_text(nl.join(lines) + nl, encoding="utf-8", newline="")
    return changed
