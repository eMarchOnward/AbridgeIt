"""Fixing how a book's voices say its names and unusual words, with the AI's help.

Kokoro's Misaki phonemizer knows about 90,000 English words; any other word a voice has to guess at from
its spelling, which is where names, places and invented words go wrong. So:

    1. unknown(book, source)  the words in the book's bridges, chapter text or summary that Misaki doesn't
                              know and no pronunciation dictionary has, each with a sentence it's in, and
                              (for Kokoro) what the voice says for each now, in phonemes
    2. ask                    the AI is given the book, each word in its sentence (and how it's said now),
                              and sends back standard IPA and a sounds-like respelling for the ones a
                              listener would hear said wrong, in batches of BATCH words
    3. the reader checks them (gui/pronunciation_dialog.py), and they go into the book's own
       pronunciation.txt (pronounce.save), ahead of the voices' other dictionaries, and maybe a shared one.

Kokoro uses the IPA; voices that can't take phonemes (Edge, Google) the respelling.

Sources: "bridges" (the bridge voice), "chapters" and "summary" (the narrator).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from .library import Book

Progress = Callable[[str, float], None]
WORD = re.compile(r"[^\W\d_](?:[^\W\d_]|'(?=[^\W\d_]))*")    # letters, accented ones too (José, Ahuachapán),
                                                              # with apostrophes inside (isn't, O'Brien)
BATCH = 250                        # words sent to the AI in one request
SOURCES = {"bridges": "Bridges", "chapters": "Chapter text", "summary": "Summary"}


@dataclass
class Word:
    word: str                      # as written
    count: int                     # how many times the text says it
    context: str                   # a sentence it's in
    now: str = ""                  # the phonemes the voice says now (Kokoro only)
    ipa: str = ""                  # the AI's fix ("" = it's said right already)
    respelling: str = ""           # the same as a sounds-like spelling, for voices that can't take IPA
    note: str = ""                 # what the AI says about it
    marked: bool = False           # Edge and Gemini use the respelling (else they say the word their own way)


def role(source: str) -> str:
    """The voice that speaks a source's text."""
    return "bridge" if source == "bridges" else "narrator"


def phoneme_voice(profile: dict) -> bool:
    """Whether the voice says what it would speak as phonemes (Kokoro), so they can be shown and compared."""
    return profile.get("engine", "onnx") in ("onnx", "torch")


def supported(profile: dict) -> str:
    """Why words can't be fixed for this voice profile ("" if they can): Misaki's word list tells which
    words a voice would have to guess at, so it's needed whatever the voice."""
    try:
        import misaki.en  # noqa: F401
    except Exception:  # noqa: BLE001
        return "Fixing pronunciations needs Kokoro's Misaki (the tts extra: uv sync --extra tts)."
    return ""


def british(profile: dict) -> bool:
    voice = str(profile.get("edge_voice") or "") if profile.get("engine") == "edge" else str(profile.get("voice", ""))
    return voice.startswith(("b", "en-GB"))


def voice_name(profile: dict) -> str:
    return {"edge": "Microsoft Edge", "google-chirp": "Google Chirp", "google-gemini": "Google Gemini"}.get(
        profile.get("engine", "onnx"), "Kokoro")


def bridge_texts(book: Book, chapters: list | None = None) -> list[str]:
    """The bridges the reader hears: each chapter's playing version's, chapters with audio."""
    from .bridge_audio import _plain, speakable
    store, out = book.store, []
    for ch in chapters if chapters is not None else book.chapters():
        keep = store.active(ch)
        if keep is None or store.no_audio(ch):
            continue
        v = store.version(ch, keep)
        out += [speakable(_plain(b.text)) for b in (v.bridges if v else []) if b.text.strip()]   # as the voice gets them
    return out


def chapter_texts(book: Book, chapters: list | None = None) -> list[str]:
    """The chapters' text, a paragraph at a time, as the narrator gets it."""
    from .bridge_audio import _plain, speakable
    from .textprep import chapter_sentences
    out = []
    for ch in chapters if chapters is not None else book.chapters():
        try:
            sents = chapter_sentences(ch.path.read_text(encoding="utf-8"))
        except OSError:
            continue
        paras: dict = {}
        for x in sents:
            paras.setdefault(x.para, []).append(_plain(x.text))
        out += [speakable(" ".join(p)) for p in paras.values()]
    return out


def summary_texts(book: Book) -> list[str]:
    """The summary's headings and paragraphs, as the narrator reads them."""
    from . import summary as sm, summary_audio as sa
    from .bridge_audio import _plain, speakable
    s = sm.load(book)
    if not s:
        return []
    try:
        its = sa.items(s)
    except Exception:  # noqa: BLE001 - a summary of another shape: nothing to read
        return []
    return [speakable(_plain(it.text)) for it in its if it.text.strip()]


def texts(book: Book, source: str, chapters: list | None = None) -> list[str]:
    if source == "bridges":
        return bridge_texts(book, chapters)
    if source == "chapters":
        return chapter_texts(book, chapters)
    return summary_texts(book)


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


def examples(texts: list[str], words: list[str]) -> dict[str, tuple[int, str]]:
    """Where the words (a dictionary's) are said in these texts: {word lowercase: (times, a sentence it's in)}.
    Whole words, ignoring case and possessives, as a dictionary matches them; words not said aren't listed."""
    want = {w.lower().replace("’", "'") for w in words if w.strip()}
    if not want:
        return {}
    pattern = re.compile(r"(?<![\w'])(" + "|".join(re.escape(w) for w in sorted(want, key=len, reverse=True))
                         + r")(?![\w])", re.IGNORECASE)
    out: dict[str, tuple[int, str]] = {}
    for text in texts:
        flat = text.replace("’", "'")
        for m in pattern.finditer(flat):
            lc = m.group(1).lower()
            n, sentence = out.get(lc, (0, ""))
            out[lc] = (n + 1, sentence or _sentence(text, m.start()))
    return out


def candidates(texts: list[str], known: Callable[[str], bool], listed: set[str]) -> list[Word]:
    """The words Misaki doesn't know, most frequent first. listed: words (lowercase) a dictionary has."""
    counts: Counter = Counter()
    where: dict[str, tuple[str, int]] = {}
    spelling: dict[str, str] = {}
    for text in texts:
        flat = text.replace("’", "'")
        for m in WORD.finditer(flat):
            w = re.sub(r"'s?$", "", m.group())          # possessives: Gurgeh's -> Gurgeh
            if len(w) < 2:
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


def listed_words(profile: dict, also: list[str] | None = None) -> set[str]:
    """Every word the voice's dictionaries (and also these) already have, lowercase."""
    from .bridge_audio import dictionary_tools
    tools, out = dictionary_tools(), set()
    for path in [*(profile.get("dictionaries") or []), *(also or [])]:
        try:
            out |= set(tools.load_dictionary(path))
        except (OSError, ValueError):
            pass
    return out


def unknown(book: Book, settings, progress: Progress = lambda *_: None, source: str = "bridges",
            chapters: list | None = None, also: list[str] | None = None) -> list[Word]:
    """Step 1: every word to ask about, most frequent first, with what the voice says now (Kokoro).
    also: dictionaries whose words are known too (a shared one being added to)."""
    from . import voices
    profile = voices.profile(book, settings, role(source))
    progress(f"Reading the {SOURCES[source].lower()}…", 0.0)
    found = texts(book, source, chapters)
    if not found:
        return []
    progress("Looking the words up in Kokoro's dictionary…", 0.05)
    words = candidates(found, misaki_known(british(profile)), listed_words(profile, also))
    if words and phoneme_voice(profile):
        progress("Hearing how the voice says them…", 0.3)
        from .speech.engines import make_speaker
        speaker = make_speaker(voices.tts_settings(profile, settings))
        for i, w in enumerate(words):
            if i % 25 == 0:
                progress(f"Hearing how the voice says them… {i + 1} of {len(words)}", 0.3 + 0.3 * i / len(words))
            try:
                w.now = speaker.phonemes(w.word).strip()
            except Exception:
                w.now = ""
    return words


PROMPT = """Below are words from {what} of the book "{book}" by {author}. A text-to-speech voice ({accent} English,
{voice}) reads them. They aren't in its dictionary, so it reads them from the spelling; after each word is a sentence
it's in{now_note}.

For each word {judge}, give how it should be said, as a speaker of {accent} English would say it in this book: the
name's or word's real pronunciation if it has one (a person, a place, a species, a company, a term), the author's or
the audiobook's if it's known, and otherwise the most natural reading of an invented word. Leave out the words {leave}:
only list the ones a listener would notice.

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

WHAT = {"bridges": 'the spoken summaries ("bridges")', "chapters": "the text", "summary": "the summary"}


def prompt(book: Book, words: list[Word], is_british: bool, voice: str = "Kokoro", source: str = "bridges") -> str:
    from .summary import author
    with_now = any(w.now for w in words)
    lines = "\n".join(f"{w.word} — “{w.context}”" + (f" — now: {w.now or '?'}" if with_now else "") for w in words)
    return PROMPT.format(
        what=WHAT.get(source, "the text"), book=book.display_title, author=author(book) or "unknown author",
        accent="British" if is_british else "American", voice=voice,
        now_note=', then how the voice says it now, in phonemes ("now")' if with_now else "",
        judge="the voice says wrong" if with_now else "a voice reading it from its spelling would likely say wrong",
        leave="the voice already says right or near enough" if with_now
        else "an ordinary reading of the spelling gets right or near enough", words=lines)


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


def batches(words: list[Word], size: int = BATCH) -> list[list[Word]]:
    return [words[i:i + size] for i in range(0, len(words), size)]


def ask(book: Book, words: list[Word], settings, progress: Progress = lambda *_: None, source: str = "bridges",
        should_stop: Callable[[], bool] = lambda: False) -> list[Word]:
    """Step 2: the AI's fixes for the words said wrong, BATCH words a request."""
    from . import voices
    from .planner import ask_claude, parse_json
    if not words:
        return []
    profile = voices.profile(book, settings, role(source))
    is_british, voice = british(profile), voice_name(profile)
    parts, fixed = batches(words), []
    for n, part in enumerate(parts):
        if should_stop():
            break
        progress(f"Asking the AI about {len(words)} words…" if len(parts) == 1 else
                 f"Asking the AI about {len(words)} words: request {n + 1} of {len(parts)}…",
                 0.65 + 0.35 * n / len(parts))
        text = prompt(book, part, is_british, voice, source)
        problem = ""
        for attempt in range(2):
            reply = ask_claude(text + problem, settings.chapter_model(),
                               "pronunciations" + (" (retry)" if attempt else ""), "", book.store.log_usage)
            try:
                data = parse_json(reply)
                if not isinstance(data.get("fixes"), list):
                    raise ValueError('no "fixes" list')
                fixed += apply_reply(part, data)
                break
            except (ValueError, TypeError, AttributeError) as exc:
                if attempt:
                    raise RuntimeError(f"The AI's reply couldn't be used ({exc}).") from exc
                problem = (f"\n\nYour previous reply couldn't be used: {exc}. "
                           "Reply with valid JSON in the format above only.")
    return fixed


def chapters_to_respeak(book: Book) -> list:
    """Chapters whose playing version already has spoken bridges, to speak again with the new entries."""
    from .bridge_audio import manifest_path
    store = book.store
    return [c for c in book.chapters() if (k := store.active(c)) is not None and not store.no_audio(c)
            and manifest_path(book, c, k).exists()]


def chapters_narrated(book: Book, chapters: list) -> list:
    """Of these chapters, the ones AbridgeIt has narrated (to narrate again with the new entries: only the
    sentences with a fixed word are spoken again)."""
    store = book.store
    return [c for c in chapters if (al := store.alignment(c)) is not None and al.method != "text"
            and any(x.start is not None for x in al.sentences)]
