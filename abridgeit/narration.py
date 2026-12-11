"""AbridgeIt's own audiobook for EPUB-only books: chapters read aloud by the narrator voice.

Each sentence is spoken on its own, or (the voice's "Speak a paragraph at a time", the default) each
piece of a paragraph is spoken in one go and cut between its sentences where the voice paused (pieces.py).
What's spoken is cached (narration/sentences/<hash>.flac), so re-narrating after a change only speaks
what changed. The sentences are then joined, with pauses like a reader's
(a beat between sentences, more between paragraphs and around headings), into one file per chapter,
narration/narration.flac. Since AbridgeIt places every sentence itself, the chapter's alignment
(every sentence's time) is exact, or near it for paragraphs: follow-along, clicking a sentence, abridged playback and spoken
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
from .pieces import pieces as pieces_of, set_off, speech_extent, split_points
from .store import Alignment, Segment, Sentence
from .textprep import chapter_sentences

SR = 24000
NARRATION_VERSION = 1            # bump when joining/levels change, so chapters are re-joined
PIECES_VERSION = 1               # bump when pieces.py groups or cuts differently
SENTENCE_GAP = 0.30              # silence between sentences of a paragraph, seconds
SET_OFF_AFTER = 0.9              # at least, after a poem, quotation or the like (pieces.set_off)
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
    ordered = sorted((s for s in al.sentences if s.start is not None), key=lambda s: s.start)
    out = []
    for a, b in keep:
        timed = [by_id[i] for i in range(a, b + 1) if i in by_id and by_id[i].start is not None]
        if timed:
            start, end = max(0.0, timed[0].start - 0.05), timed[-1].end + 0.25
            # never into the sentences either side (close together when a paragraph was spoken at once)
            before = [s.end for s in ordered if s.file == timed[0].file and s.end <= timed[0].start]
            after = [s.start for s in ordered if s.file == timed[-1].file and s.start >= timed[-1].end
                     and s.id not in range(a, b + 1)]
            if before:
                start = max(start, (before[-1] + timed[0].start) / 2)
            if after:
                end = min(end, (timed[-1].end + after[0]) / 2)
            out.append(Segment(timed[0].file, start, end))
    return out


def narrate_chapter(book: Book, ch: Chapter, mode: str, settings, progress: Progress = lambda *_: None,
                    should_stop: Callable[[], bool] = lambda: False) -> Alignment:
    import soundfile as sf
    from .speech.engines import make_speaker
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
    paragraphs = bool(profile.get("paragraphs"))
    piece_chars = int(profile.get("piece_chars") or 1000)
    # (a sentence at a time keeps the key it always had, so those narrations stay as they are)
    key = voices.key({**profile, "dictionaries": []}, settings, NARRATION_VERSION,
                     *(("paragraphs", PIECES_VERSION, piece_chars) if paragraphs else ()))
    lexicon = _lexicon(profile, voices.tts_settings(profile, settings).engine)
    from .spoken_forms import load as spoken_forms
    forms = spoken_forms(book)                     # Prepare for TTS: how this book's words are said
    folder = store.chapter_dir(ch) / "narration"
    cache = folder / "sentences"
    cache.mkdir(parents=True, exist_ok=True)

    speaker = None
    todo = [s for s in sents if s.id in need]
    words_total = sum(len(s.text.split()) for s in todo) or 1
    words_done = 0
    clips: dict[int, np.ndarray] = {}              # each sentence's audio, with any pause around it
    within: dict[int, tuple[int, int]] = {}         # paragraph mode: where its speech is in its clip
    t0 = time.time()

    def voice():
        nonlocal speaker
        if speaker is None:
            progress("Loading the narrator voice…", words_done / words_total)
            speaker = make_speaker(voices.tts_settings(profile, settings))
        return speaker

    def report():
        spent = time.time() - t0
        left = spent / max(1, words_done) * (words_total - words_done) if words_done > 50 else 0
        progress(f"Narrating: {words_done:,} of {words_total:,} words"
                 + (f", about {left / 60:.0f} min left" if left else "") + "…", words_done / words_total)

    marks, breaks = set_off(sents)
    used: set[str] = set()
    if not paragraphs:
        for s in todo:
            if should_stop():
                raise Stopped()
            text = _spoken(s, forms)
            path = cache / f"{_sentence_id(key, text, lexicon)}.flac"
            used.add(path.stem)
            if path.exists():
                audio, _ = sf.read(path, dtype="float32")
            else:
                audio = np.asarray(voice().speak(text), dtype=np.float32)
                sf.write(path, audio, SR, subtype="PCM_16")
                report()
            clips[s.id] = audio
            words_done += len(s.text.split())
    else:
        # a voice that says when each word is spoken (Edge): each piece's sentence cuts come from that, kept
        # beside its audio; a piece made before, without them, is spoken again (it costs nothing)
        from .speech.engines import engine_info
        try:
            timed = engine_info(voices.tts_settings(profile, settings).engine).word_timings
        except Exception:  # noqa: BLE001 - then the pauses decide, as for any voice
            timed = False
        said = {s.id: _spoken(s, forms) for s in todo}
        for i, mark in marks.items():               # a line with no punctuation, spoken on into the next
            if said.get(i) and not re.search(r"[.!?…,;:—–-][\"'”’)\]]*$", said[i]):
                said[i] += mark
        groups = pieces_of(todo, {i: len(t) for i, t in said.items()}, piece_chars, breaks)
        jobs = []                                   # (piece, its text, its cache file)
        for g in groups:
            text = " ".join(said[s.id] for s in g if said[s.id])
            path = cache / f"{_sentence_id(key, text, lexicon)}.flac"
            used.add(path.stem)
            jobs.append((g, text, path))
            if timed and path.exists() and _cuts(path) is None and len([s for s in g if said[s.id]]) > 1:
                path.unlink()
        batch = 1
        i = 0
        while i < len(jobs):
            if should_stop():
                raise Stopped()
            g, text, path = jobs[i]
            if path.exists() or not text:
                audio = sf.read(path, dtype="float32")[0] if path.exists() else np.zeros(0, np.float32)
                _place(g, audio, said, clips, within, _cuts(path))
                words_done += sum(len(s.text.split()) for s in g)
                i += 1
                continue
            # the next pieces not made yet, together (online voices take several at once)
            batch = max(1, getattr(voice(), "batch_size", 1))
            run = []
            while i < len(jobs) and len(run) < batch and not jobs[i][2].exists() and jobs[i][1]:
                run.append(jobs[i])
                i += 1
            sp = voice()
            if timed and hasattr(sp, "speak_timed_many"):
                made = sp.speak_timed_many([[said[s.id] for s in g if said[s.id]] for g, _, _ in run])
            else:
                said_many = sp.speak_many if hasattr(sp, "speak_many") else (lambda ts: [sp.speak(x) for x in ts])
                made = [(a, None) for a in said_many([t for _, t, _ in run])]
            for (g, text, path), (audio, spans) in zip(run, made):
                audio = np.asarray(audio, dtype=np.float32)
                cuts = _timed_cuts(spans, len(audio))
                if spans is not None:                  # timed ([] if a sentence's words weren't all found)
                    _write_cuts(path, cuts or [])
                sf.write(path, audio, SR, subtype="PCM_16")
                _place(g, audio, said, clips, within, cuts)
                words_done += sum(len(s.text.split()) for s in g)
            report()

    progress("Joining the narration…", 0.97)
    parts, times, pos = [], {}, 0
    prev = None
    para_gap = profile.get("paragraph_pause", 0.6)
    for s in todo:
        if prev is not None:
            if paragraphs and s.id in within and prev.id in within and within[s.id][2] == within[prev.id][2]:
                # the same piece: its own pause is in the clips; between paragraphs, at least para_gap
                natural = (len(clips[prev.id]) - within[prev.id][1] + within[s.id][0]) / SR
                gap = max(0.0, para_gap - natural) if s.para != prev.para else 0.0
            elif s.kind == "heading":
                gap = HEADING_BEFORE
            elif prev.kind == "heading":
                gap = HEADING_AFTER
            elif s.para != prev.para and prev.para in breaks:
                gap = max(para_gap, SET_OFF_AFTER)
            elif s.para != prev.para or s.id != prev.id + 1:      # a new paragraph, or a cut
                gap = para_gap
            else:
                gap = SENTENCE_GAP
            silence = np.zeros(int(gap * SR), np.float32)
            parts.append(silence)
            pos += len(silence)
        audio = clips[s.id]
        a, b = within[s.id][:2] if s.id in within else (0, len(audio))
        times[s.id] = ((pos + a) / SR, (pos + b) / SR)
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
    # old clips from other voices or text are dropped
    for f in [*cache.glob("*.flac"), *cache.glob("*.json")]:
        if f.stem not in used and not _recent(f):
            f.unlink(missing_ok=True)
    progress(f"Narrated {len(todo)} sentences, {len(audio) / SR / 60:.1f} min.", 1.0)
    return al


def _timed_cuts(spans, n: int) -> list[int] | None:
    """Where to cut a piece between its sentences (samples), from when the voice said each one: in the middle
    of the pause between one sentence's last word and the next one's first. None without every sentence's time."""
    if not spans or len(spans) < 2 or any(s is None for s in spans):
        return None
    cuts = []
    for (_, end), (start, _) in zip(spans, spans[1:]):
        at = round((end + max(end, start)) / 2 * SR)
        cuts.append(min(n, max(cuts[-1] if cuts else 0, at)))
    return cuts


def _cuts(path) -> list[int] | None:
    """The sentence cuts kept beside a piece's audio (from the voice's word timings), if there are any."""
    import json
    try:
        return [int(c) for c in json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))["cuts"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write_cuts(path, cuts: list[int]) -> None:
    import json
    path.with_suffix(".json").write_text(json.dumps({"cuts": cuts}), encoding="utf-8")


def _place(group: list, audio: np.ndarray, said: dict[int, str], clips: dict, within: dict,
           timed: list[int] | None = None) -> None:
    """A piece's audio cut between its sentences: each sentence's clip, and where its speech is in it
    (with the piece's first sentence's id, so sentences of one piece are known). timed: the cuts from the
    voice's word timings; else they're found in the pauses."""
    sents = [s for s in group if said[s.id]]
    if timed is not None and len(timed) == len(sents) - 1:
        inner = timed
    else:
        inner = split_points(audio, [len(said[s.id]) for s in sents], SR)
    cuts = [0, *inner, len(audio)]
    for s in group:
        if not said[s.id]:                       # nothing to say: no audio
            clips[s.id] = np.zeros(0, np.float32)
            within[s.id] = (0, 0, group[0].id)
    for n, s in enumerate(sents):
        clip = audio[cuts[n]:cuts[n + 1]]
        clips[s.id] = clip
        within[s.id] = (*speech_extent(clip, SR), group[0].id)


def _spoken(s, forms: dict | None = None) -> str:
    """What the voice says for a sentence (bridge_audio.speakable), with the book's spoken forms."""
    from .bridge_audio import speakable
    text = _plain(s.text)
    return speakable(text + "." if s.kind == "heading" and not re.search(r"[.!?:]$", text) else text, forms)


def _lexicon(profile: dict, engine: str = "") -> tuple[dict[str, str], re.Pattern | None]:
    """The profile's pronunciation entries (first dictionary wins) and a pattern finding them in text. For a
    voice that reads respellings (not Kokoro), an entry says how its respelling is now given to the voice
    (speech.dictionary.said_respelling), so sentences spoken with the older form are spoken again; for one
    that can't take phonemes (Edge, Gemini), phoneme entries without a marked respelling aren't used, so
    they're left out (their sentences are spoken again, the voice's own way)."""
    paths = [p for p in profile.get("dictionaries") or [] if p]
    if not paths:
        return {}, None
    try:
        from .speech.dictionary import merge_dictionaries
        entries, _ = merge_dictionaries(paths)
    except (OSError, ValueError):
        return {}, None
    if not entries:
        return {}, None
    if engine and engine not in ("onnx", "torch"):
        from .speech.dictionary import parse_value, respelling_marked, said_respelling
        from .speech.engines import engine_info
        respell = engine_info(engine).pronunciations == "respell"
        for w, v in list(entries.items()):
            ps, r = parse_value(v)
            if respell and ps and not respelling_marked(v):
                del entries[w]
                continue
            if r and said_respelling(r) != r:
                entries[w] = f"{v} ~ {said_respelling(r)}"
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
