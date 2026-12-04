"""Fixing how the bridge voice says a book's names and unusual words, with the AI's help.

Kokoro's Misaki phonemizer knows about 90,000 English words; any other word it guesses at with espeak,
which is where names, places and invented words go wrong. So:

    1. unknown(book)  the words in the book's bridges (the version each chapter plays) that Misaki
                      doesn't know and no pronunciation dictionary has, each with a sentence it's in
    2. now_saying     what the bridge voice says for each now, in phonemes
    3. ask            the AI is given the book, each word in its sentence and how it's said now, and
                      sends back standard IPA for the ones said wrong
    4. the reader checks them (gui/pronunciation_dialog.py), and they go into the book's own
       pronunciation.txt (pronounce.save), ahead of the voices' other dictionaries.

Only for Kokoro with the Misaki phonemizer: other engines (Edge) need other kinds of entries.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from .library import Book

Progress = Callable[[str, float], None]
WORD = re.compile(r"[^\W\d_][^\W\d_']*")       # letters, accented ones too (José, Ahuachapán)
MAX_WORDS = 250                    # sent to the AI at most (the most frequent)


@dataclass
class Word:
    word: str                      # as written in the bridges
    count: int                     # how many times the bridges say it
    context: str                   # a sentence it's in
    now: str = ""                  # the phonemes the bridge voice says now
    ipa: str = ""                  # the AI's fix ("" = it's said right already)
    respelling: str = ""           # the same as a sounds-like spelling, for voices that can't take IPA
    note: str = ""                 # what the AI says about it


def supported(profile: dict) -> str:
    """Why words can't be fixed for this voice profile ("" if they can)."""
    if profile.get("engine", "onnx") not in ("onnx", "torch"):
        return "Fixing pronunciations works with Kokoro voices; the bridge voice is another engine's."
    if profile.get("engine", "onnx") == "onnx" and profile.get("phonemizer", "misaki") != "misaki":
        return "Fixing pronunciations works with Kokoro's Misaki phonemizer; the bridge voice uses espeak."
    return ""


def british(profile: dict) -> bool:
    return str(profile.get("voice", "")).startswith("b")


def bridge_texts(book: Book) -> list[str]:
    """The bridges the reader hears: each chapter's playing version's, chapters with audio."""
    from .bridge_audio import _plain, speakable
    store, out = book.store, []
    for ch in book.chapters():
        keep = store.active(ch)
        if keep is None or store.no_audio(ch):
            continue
        v = store.version(ch, keep)
        out += [speakable(_plain(b.text)) for b in (v.bridges if v else []) if b.text.strip()]   # as the voice gets them
    return out


def _sentence(text: str, at: int, most: int = 30) -> str:
    """The sentence around position `at`, cut to about `most` words."""
    a = max(text.rfind(". ", 0, at), text.rfind("? ", 0, at), text.rfind("! ", 0, at))
    a = 0 if a < 0 else a + 2
    ends = [i for i in (text.find(". ", at), text.find("? ", at), text.find("! ", at)) if i >= 0]
    b = min(ends) + 1 if ends else len(text)
    words = text[a:b].split()
    if len(words) > most:                    # keep the part around the word
        w = len(text[a:at].split())
        lo = max(0, min(w - most // 2, len(words) - most))
        words = (["…"] if lo else []) + words[lo:lo + most] + (["…"] if lo + most < len(words) else [])
    return " ".join(words)


def candidates(texts: list[str], known: Callable[[str], bool], listed: set[str]) -> list[Word]:
    """The words Misaki doesn't know, most frequent first. listed: words (lowercase) a dictionary has."""
    counts: Counter = Counter()
    where: dict[str, tuple[str, int]] = {}
    spelling: dict[str, str] = {}
    for text in texts:
        flat = text.replace("’", "'")
        for m in WORD.finditer(flat):
            w = re.sub(r"'s?$", "", m.group())          # possessives: Gurgeh's -> Gurgeh
            if len(w) < 2 or "'" in w:
                continue
            lc = w.lower()
            if lc in listed:
                continue
            counts[lc] += 1
            if lc not in where:
                where[lc], spelling[lc] = (text, m.start()), w
    out = []
    for lc, n in counts.most_common():
        if not known(spelling[lc]):
            text, at = where[lc]
            out.append(Word(spelling[lc], n, _sentence(text, at)))
    return out


def misaki_known(is_british: bool) -> Callable[[str], bool]:
    """Whether Misaki has its own pronunciation for a word (as a name if it's capitalised)."""
    from misaki import en
    lex, ctx = en.Lexicon(is_british), en.TokenContext()

    def known(word: str) -> bool:
        tag = "NNP" if word[:1].isupper() else "NN"
        try:
            return lex.get_word(word, tag, None, ctx)[0] is not None
        except Exception:
            return False
    return known


def listed_words(profile: dict) -> set[str]:
    """Every word the voice's dictionaries already have, lowercase."""
    from .bridge_audio import dictionary_tools
    tools, out = dictionary_tools(), set()
    for path in profile.get("dictionaries") or []:
        try:
            out |= set(tools.load_dictionary(path))
        except (OSError, ValueError):
            pass
    return out


def unknown(book: Book, settings, progress: Progress = lambda *_: None) -> list[Word]:
    """Step 1 and 2: the words to ask about, with what the bridge voice says now."""
    from . import voices
    profile = voices.profile(book, settings, "bridge")
    progress("Reading the bridges…", 0.0)
    texts = bridge_texts(book)
    if not texts:
        return []
    progress("Looking the words up in Kokoro's dictionary…", 0.05)
    words = candidates(texts, misaki_known(british(profile)), listed_words(profile))[:MAX_WORDS]
    if words:
        progress("Hearing how the bridge voice says them…", 0.3)
        from epub2tts_kokoro.engines import make_speaker
        speaker = make_speaker(voices.tts_settings(profile, settings))
        for i, w in enumerate(words):
            progress(f"Hearing how the bridge voice says them… {i + 1} of {len(words)}", 0.3 + 0.3 * i / len(words))
            try:
                w.now = speaker.phonemes(w.word).strip()
            except Exception:
                w.now = ""
    return words


PROMPT = """Below are words from the spoken summaries ("bridges") of the book "{book}" by {author}. A text-to-speech
voice ({accent} English, Kokoro) reads them. Its dictionary doesn't have these words, so it guesses at them from the
spelling; after each word is a sentence it's in, then how the voice says it now, in phonemes ("now").

For each word the voice says wrong, give how it should be said, as a speaker of {accent} English would say it in this
book: the name's or word's real pronunciation if it has one (a person, a place, a company, a term), the author's or
the audiobook's if it's known, and otherwise the most natural reading of an invented word. Leave out the words the
voice already says right or near enough: only list the ones a listener would notice.

Write the pronunciation in standard IPA for {accent} English, with ˈ before the stressed syllable (and ˌ before a
secondary stress), no slashes or dots, e.g. "Hassabis": "həˈsɑːbɪs". "respelling": the same as a sounds-like
spelling that a voice reading ordinary English words would say right, syllables apart and the stressed one in capitals,
e.g. "huh SAH biss". "note": a few words on why, e.g. "Greek name", "said like 'gur-geh' in the audiobook",
"invented word: the usual reading".

Reply with JSON only:
{{"fixes": [{{"word": "...", "ipa": "...", "respelling": "...", "note": "..."}}]}}

WORDS
{words}
"""


def prompt(book: Book, words: list[Word], is_british: bool) -> str:
    from .summary import author
    lines = "\n".join(f"{w.word} — “{w.context}” — now: {w.now or '?'}" for w in words)
    return PROMPT.format(book=book.display_title, author=author(book) or "unknown author",
                         accent="British" if is_british else "American", words=lines)


def apply_reply(words: list[Word], data: dict) -> list[Word]:
    """The words the AI fixed, with its IPA, in the order they were asked about."""
    by = {w.word.lower(): w for w in words}
    for f in data.get("fixes") or []:
        w = by.get(str(f.get("word", "")).strip().lower())
        ipa = str(f.get("ipa", "")).strip().strip("/[]").strip()
        if w is not None and ipa:
            w.ipa, w.note = ipa, str(f.get("note", "")).strip()
            w.respelling = " ".join(str(f.get("respelling", "")).replace("|", " ").split())
    return [w for w in words if w.ipa]


def ask(book: Book, words: list[Word], settings, progress: Progress = lambda *_: None) -> list[Word]:
    """Step 3: the AI's fixes for the words said wrong."""
    from . import voices
    from .planner import ask_claude, parse_json
    if not words:
        return []
    progress(f"Asking the AI about {len(words)} words…", 0.65)
    is_british = british(voices.profile(book, settings, "bridge"))
    text = prompt(book, words, is_british)
    problem = ""
    for attempt in range(2):
        reply = ask_claude(text + problem, settings.chapter_model(), "pronunciations" + (" (retry)" if attempt else ""),
                           "", book.store.log_usage)
        try:
            data = parse_json(reply)
            if not isinstance(data.get("fixes"), list):
                raise ValueError('no "fixes" list')
            return apply_reply(words, data)
        except (ValueError, TypeError, AttributeError) as exc:
            if attempt:
                raise RuntimeError(f"The AI's reply couldn't be used ({exc}).") from exc
            problem = f"\n\nYour previous reply couldn't be used: {exc}. Reply with valid JSON in the format above only."
    return []


def chapters_to_respeak(book: Book) -> list:
    """Chapters whose playing version already has spoken bridges, to speak again with the new entries."""
    from .bridge_audio import manifest_path
    store = book.store
    return [c for c in book.chapters() if (k := store.active(c)) is not None and not store.no_audio(c)
            and manifest_path(book, c, k).exists()]
