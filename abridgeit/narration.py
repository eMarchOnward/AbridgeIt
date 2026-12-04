"""AbridgeIt's own audiobook for EPUB-only books: chapters read aloud by the narrator voice.

Each sentence is spoken on its own and cached (narration/sentences/<hash>.flac), so re-narrating
after a change only speaks what changed. The sentences are then joined, with pauses like a reader's
(a beat between sentences, more between paragraphs and around headings), into one file per chapter,
narration/narration.flac. Since AbridgeIt places every sentence itself, the chapter's alignment
(every sentence's time) is exact: follow-along, clicking a sentence, abridged playback and spoken
bridges work as they do with a real audiobook.

A chapter is narrated "full" (every sentence: both the full and the abridged reading work) or
"abridged" (only the kept sentences of its active version: faster to make, abridged reading only).
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Callable

import numpy as np

from . import voices
from .audiotools import Stopped
from .library import Book, Chapter
from .store import Alignment, Segment, Sentence
from .textprep import chapter_sentences

SR = 24000
NARRATION_VERSION = 1            # bump when joining/levels change, so chapters are re-joined
SENTENCE_GAP = 0.30              # silence between sentences of a paragraph, seconds
HEADING_BEFORE, HEADING_AFTER = 1.2, 0.9
TARGET_LUFS = -19.0              # spoken-word level, near commercial audiobooks
WORDS_PER_MINUTE = 160           # for estimates

Progress = Callable[[str, float], None]


def _plain(text: str) -> str:
    text = re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def narrated(book: Book, ch: Chapter) -> str:
    """"full", "abridged" or "" (not narrated by AbridgeIt)."""
    al = book.store.alignment(ch)
    if not al or not al.method.startswith("tts"):
        return ""
    return "abridged" if al.method.endswith(":abridged") else "full"


def estimate_minutes(words: int) -> float:
    return words / WORDS_PER_MINUTE


def text_alignment(ch: Chapter) -> Alignment:
    """The chapter's sentences with no times: for abridging or reading a book without audio."""
    sents = chapter_sentences(ch.path.read_text(encoding="utf-8"))
    return Alignment([], [], [Sentence(s.id, s.para, s.text, s.kind, note=s.note, refs=list(s.refs))
                              for s in sents], method="text")


def segments_from_times(al: Alignment, keep: list[list[int]]) -> list[Segment]:
    """Playable parts of an abridged version, from exact sentence times: one per kept stretch."""
    by_id = {s.id: s for s in al.sentences}
    out = []
    for a, b in keep:
        timed = [by_id[i] for i in range(a, b + 1) if i in by_id and by_id[i].start is not None]
        if timed:
            out.append(Segment(timed[0].file, max(0.0, timed[0].start - 0.05), timed[-1].end + 0.25))
    return out


def narrate_chapter(book: Book, ch: Chapter, mode: str, settings, progress: Progress = lambda *_: None,
                    should_stop: Callable[[], bool] = lambda: False) -> Alignment:
    import soundfile as sf
    from epub2tts_kokoro.engines import make_speaker
    from .bridge_audio import lufs
    store = book.store
    sents = chapter_sentences(ch.path.read_text(encoding="utf-8"))
    if not sents:
        raise ValueError("This chapter has no text.")
    v = None
    if mode == "abridged":
        keep = store.active(ch)
        v = store.version(ch, keep) if keep is not None else None
        if v is None:
            mode = "full"
    need = v.kept_ids() if v else {s.id for s in sents if s.kind != "note"}   # notes aren't narrated
    profile = voices.profile(book, settings, "narrator")
    # Dictionaries count per sentence (only the entries a sentence uses), so adding a word to a
    # pronunciation dictionary re-speaks just the sentences with that word.
    key = voices.key({**profile, "dictionaries": []}, settings, NARRATION_VERSION)
    lexicon = _lexicon(profile)
    folder = store.chapter_dir(ch) / "narration"
    cache = folder / "sentences"
    cache.mkdir(parents=True, exist_ok=True)

    speaker = None
    todo = [s for s in sents if s.id in need]
    words_total = sum(len(s.text.split()) for s in todo) or 1
    words_done, clips = 0, {}
    t0 = time.time()
    for s in todo:
        if should_stop():
            raise Stopped()
        text = _spoken(s)
        path = cache / f"{_sentence_id(key, text, lexicon)}.flac"
        if path.exists():
            audio, _ = sf.read(path, dtype="float32")
        else:
            if speaker is None:
                progress("Loading the narrator voice…", words_done / words_total)
                speaker = make_speaker(voices.tts_settings(profile, settings))
            audio = np.asarray(speaker.speak(text), dtype=np.float32)
            sf.write(path, audio, SR, subtype="PCM_16")
            spent = time.time() - t0
            left = spent / max(1, words_done) * (words_total - words_done) if words_done > 50 else 0
            progress(f"Narrating: {words_done:,} of {words_total:,} words"
                     + (f", about {left / 60:.0f} min left" if left else "") + "…", words_done / words_total)
        clips[s.id] = audio
        words_done += len(s.text.split())

    progress("Joining the narration…", 0.97)
    parts, times, pos = [], {}, 0
    prev = None
    para_gap = profile.get("paragraph_pause", 0.6)
    for s in todo:
        if prev is not None:
            if s.kind == "heading":
                gap = HEADING_BEFORE
            elif prev.kind == "heading":
                gap = HEADING_AFTER
            elif s.para != prev.para or s.id != prev.id + 1:      # a new paragraph, or a cut
                gap = para_gap
            else:
                gap = SENTENCE_GAP
            silence = np.zeros(int(gap * SR), np.float32)
            parts.append(silence)
            pos += len(silence)
        audio = clips[s.id]
        times[s.id] = (pos / SR, (pos + len(audio)) / SR)
        parts.append(audio)
        pos += len(audio)
        prev = s
    parts.append(np.zeros(int(0.5 * SR), np.float32))
    audio = np.concatenate(parts)

    # bring the chapter to an audiobook's level, without clipping
    sample = audio[: SR * 180] if len(audio) > SR * 180 else audio
    level = lufs(sample)
    if level is not None:
        gain = 10 ** ((TARGET_LUFS - level) / 20)
        peak = float(np.max(np.abs(audio))) or 1.0
        audio = audio * min(gain, 0.98 / peak)

    out = folder / "narration.flac"
    tmp = folder / "narration.tmp.flac"
    sf.write(tmp, audio, SR, subtype="PCM_16")
    tmp.replace(out)
    al = Alignment(
        files=[book.file_ref(out)],
        span=[Segment(0, 0.0, len(audio) / SR)],
        sentences=[Sentence(s.id, s.para, s.text, s.kind, *((0, *times[s.id]) if s.id in times else (None, None, None)))
                   for s in sents],
        method=f"tts-{key}:{mode}",
    )
    store.save_alignment(ch, al)
    state = store._state()
    state.pop("narration_lufs", None)          # bridges match the narrator's level, measured afresh
    store._save_state(state)
    # versions play exact stretches of the new narration
    for keep in store.versions(ch):
        ver = store.version(ch, keep)
        if ver is not None:
            ver.segments = segments_from_times(al, ver.keep)
            store.save_version_data(ch, ver)
    # old sentence clips from other voices or text are dropped
    used = {_sentence_id(key, _spoken(s), lexicon) for s in todo}
    for f in cache.glob("*.flac"):
        if f.stem not in used and not _recent(f):
            f.unlink(missing_ok=True)
    progress(f"Narrated {len(todo)} sentences, {len(audio) / SR / 60:.1f} min.", 1.0)
    return al


def _spoken(s) -> str:
    """What the voice says for a sentence (as NarrateIt says it: bridge_audio.speakable)."""
    from .bridge_audio import speakable
    text = _plain(s.text)
    return speakable(text + "." if s.kind == "heading" and not re.search(r"[.!?:]$", text) else text)


def _lexicon(profile: dict) -> tuple[dict[str, str], re.Pattern | None]:
    """The profile's pronunciation entries (first dictionary wins) and a pattern finding them in text."""
    paths = [p for p in profile.get("dictionaries") or [] if p]
    if not paths:
        return {}, None
    try:
        from epub2tts_kokoro.dictionary import merge_dictionaries
        entries, _ = merge_dictionaries(paths)
    except (OSError, ValueError):
        return {}, None
    if not entries:
        return {}, None
    alts = "|".join(re.escape(w) for w in sorted(entries, key=len, reverse=True))
    return entries, re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.IGNORECASE)


def _sentence_id(key: str, text: str, lexicon) -> str:
    entries, pattern = lexicon
    hits = sorted({m.group(0).lower() for m in pattern.finditer(text)}) if pattern else []
    used = "|".join(f"{w}={entries[w]}" for w in hits if w in entries)
    return hashlib.sha1(f"{key}|{text}|{used}".encode()).hexdigest()[:14]


def _recent(path, seconds: float = 3600) -> bool:
    """Sentence clips made in the last hour are kept even if unused (e.g. a heading's two spellings)."""
    try:
        return time.time() - path.stat().st_mtime < seconds
    except OSError:
        return False
