"""The summary read aloud in the book's narrator voice.

    summary/speech/<hash>.flac    one clip for each heading or paragraph
    summary/speech/<hash>.json    when each of its sentences starts, if the voice said (Edge's word timings)
    summary/speech.json           which clip speaks which text

Everything is spoken, excerpts too. An excerpt whose chapter is matched to the audiobook can play from the
audiobook instead (the summary window's ⋯ menu: Quotes from the audiobook). A clip's name
carries its text and voice, so only what changed is spoken again, and a clip never plays for text it
wasn't made from.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import summary as sm, summary_doc as sd, voices
from .audiotools import Stopped
from .library import Book
from .store import Segment, _read, _write

VERSION = 1                                  # raise when clips should be made anew
SNAP = (0.6, 0.25)    # a heard sentence start moves to a pause ending this far before or after it
GAPS = {"heading": (0.9, 0.5), "para": (0.15, 0.5)}       # seconds of silence before and after
WPM, SPEAK_RATE = 144, 0.8                   # spoken words a minute; minutes of work per minute of speech


@dataclass
class Item:
    """One heading, paragraph or excerpt, in reading order. The page draws them in this same order."""
    kind: str                    # heading, para or excerpt
    text: str
    section: int                 # 0, 1, 2…
    excerpt: int = -1            # which excerpt of the summary
    x: dict | None = None        # its data


def flatten(doc: list[sd.Section]) -> list[Item]:
    out, k = [], 0
    for n, sec in enumerate(doc):
        for b in sec.blocks:
            if b.kind == "small" or b.silent:
                continue
            kind = "heading" if b.kind in ("h", "h3") else "excerpt" if b.kind == "x" else "para"
            out.append(Item(kind, b.spoken(), n, k if b.kind == "x" else -1, b.x))
            k += b.kind == "x"
    return out


def items(s: dict) -> list[Item]:
    """A nonfiction summary's items."""
    return flatten(sd.ideas(s))


def _spoken(it: Item) -> str:
    from .bridge_audio import _plain
    text = _plain(it.text)
    return text if re.search(r"[.!?:…][”\"’')]*$", text) else text + "."


def text_id(it: Item) -> str:
    return hashlib.sha1(f"{it.kind == 'heading'}|{_spoken(it)}".encode()).hexdigest()[:14]


def folder(book: Book) -> Path:
    return sm.folder(book) / "speech"


def _manifest(book: Book) -> dict:
    return _read(sm.folder(book) / "speech.json") or {}


def started(book: Book) -> bool:
    d = folder(book)
    return d.is_dir() and any(d.glob("*.flac"))


def voice(book: Book) -> str:
    """The voice the saved narration was made with."""
    return _manifest(book).get("voice", "")


def clips(book: Book) -> dict[str, dict]:
    return _manifest(book).get("clips", {})


def track(book: Book, its: list[Item], sources: list[tuple[list[Path], list[Segment]]], from_book: bool = True
          ) -> tuple[list[Path], list[Segment], list[int]] | None:
    """The whole summary as (files, segments, the item each segment belongs to), or None if it isn't
    narrated in full. sources is each excerpt's audio from the audiobook. from_book: excerpts that have it
    play from the audiobook; otherwise they're spoken like the rest (the audiobook still fills in for an
    excerpt spoken before excerpts were)."""
    made, d = clips(book), folder(book)
    if not made:
        return None
    there = {f.name for f in d.glob("*.flac")}
    files: list[Path] = []
    segments: list[Segment] = []
    owner: list[int] = []
    number: dict[Path, int] = {}

    def add(path: Path) -> int:
        if path not in number:
            number[path] = len(files)
            files.append(path)
        return number[path]

    for n, it in enumerate(its):
        c = made.get(text_id(it))
        spoken = c is not None and c["file"] in there
        if it.excerpt >= 0 and sources[it.excerpt][1] and (from_book or not spoken):
            its_files, its_segments = sources[it.excerpt]
            for s in its_segments:
                if s.length > 0:
                    segments.append(Segment(add(its_files[s.file]), s.start, s.end))
                    owner.append(n)
            continue
        if not spoken:
            return None
        segments.append(Segment(add(d / c["file"]), 0.0, c["seconds"]))
        owner.append(n)
    return files, segments, owner


def unspoken(book: Book, its: list[Item]) -> int:
    """How many of the excerpts the voice hasn't spoken yet (made before excerpts were spoken)."""
    made, there = clips(book), {f.name for f in folder(book).glob("*.flac")} if folder(book).is_dir() else set()
    return sum(1 for it in its if it.excerpt >= 0
               and not ((c := made.get(text_id(it))) and c["file"] in there))


def _to_speak(book: Book, its: list[Item]) -> list[Item]:
    return list(its)                                 # all of it: excerpts too, so the voice can read every quote


def split_sentences(text: str) -> list[str]:
    from .textprep import _punkt
    return [text[a:b] for a, b in _punkt().span_tokenize(text)]


def timed_starts(path: Path, n: int) -> list[float] | None:
    """When each of a clip's n sentences starts, as the voice said when it spoke them (kept beside the clip)."""
    import json
    try:
        starts = [float(x) for x in json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))["starts"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return starts if len(starts) == n else None


def heard_starts(path: Path, texts: list[str]) -> list[float]:
    """When each of a clip's sentences starts, for a voice that doesn't say when it speaks each word: Whisper
    listens (as when matching an audiobook), the sentences' words are found in what it heard, and each start
    moves to the end of the pause just before it. [] if the sentences can't all be placed."""
    import soundfile as sf
    from .align import rough_times
    from .audiotools import Word, _model, decode, pauses
    from .textprep import Sent
    audio = decode(path, 0.0, sf.info(path).duration + 1.0)
    segments, _ = _model().transcribe(audio, language="en", word_timestamps=True, beam_size=1,
                                      condition_on_previous_text=False, vad_filter=False)
    heard = [Word(w.word, 0, w.start, w.end) for seg in segments for w in seg.words]
    times = rough_times([Sent(i, 0, "body", t) for i, t in enumerate(texts)], heard)
    if not heard or not all(times):
        return []
    gaps = pauses(audio)
    starts = []
    for _f, a, _b in times:
        near = [g[1] for g in gaps if a - SNAP[0] <= g[1] <= a + SNAP[1]]
        starts.append(round(min(near, key=lambda e: abs(e - a)) if near else a, 3))
    return starts if all(b > a for a, b in zip(starts, starts[1:])) else []


def clip_sentences(path: Path, texts: list[str]) -> list[float]:
    """When each sentence starts in a clip that speaks them: from the times kept beside it (the voice's word timings,
    or what Whisper heard: heard_starts) if there are any, else
    the voice pauses between sentences, so the starts are the pauses that best fit the sentences' lengths."""
    timed = timed_starts(path, len(texts))
    if timed is not None:
        return timed
    import soundfile as sf
    audio, sr = sf.read(path, dtype="float32")
    n = int(sr * 0.01)
    quiet = np.abs(audio[:len(audio) // n * n].reshape(-1, n)).max(axis=1) < 0.003
    speech = np.flatnonzero(~quiet)
    if len(texts) < 2 or not len(speech):
        return [0.0] * len(texts)
    begin, finish = speech[0] * 0.01, (speech[-1] + 1) * 0.01
    gaps, start = [], None                                  # (start, end) of the pauses inside the speech
    for i, q in enumerate(quiet[:speech[-1] + 1]):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if start > speech[0] and i - start >= 10:
                gaps.append((start * 0.01, i * 0.01))
            start = None
    sizes = [len(t) for t in texts]
    k = len(texts) - 1
    if len(gaps) < k:                                       # not enough pauses: by length
        rate = (finish - begin) / sum(sizes)
        return [begin + rate * sum(sizes[:i]) for i in range(len(texts))]
    spoken = (finish - begin) - sum(b - a for a, b in gaps)
    paused = [0.0]
    for a, b in gaps:
        paused.append(paused[-1] + b - a)
    # edge j: 0 the start, 1… the gaps, last the end; speech time (without pauses) before each
    at = [0.0, *[a - begin - paused[i] for i, (a, _) in enumerate(gaps)], spoken]
    rate = spoken / sum(sizes)
    inf = float("inf")
    cost = [0.0] + [inf] * (len(at) - 1)
    back: list[list[int]] = []
    for size in sizes:
        want = size * rate
        new, came = [inf] * len(at), [0] * len(at)
        for j in range(1, len(at)):
            bonus = 0.0 if j == len(at) - 1 else 2.5 * min(0.5, gaps[j - 1][1] - gaps[j - 1][0])
            for i in range(j):
                if cost[i] < inf:
                    c = cost[i] + (at[j] - at[i] - want) ** 2 / (want + 0.3) - bonus
                    if c < new[j]:
                        new[j], came[j] = c, i
        cost = new
        back.append(came)
    j, edges = len(at) - 1, []
    for came in reversed(back):
        j = came[j]
        edges.append(j)
    edges.reverse()
    return [begin if e == 0 else gaps[e - 1][1] for e in edges]


def estimate(words: float) -> tuple[int, int]:
    """(minutes of speech, minutes to make it), roughly."""
    minutes = words / WPM
    return max(1, round(minutes)), max(1, round(minutes * SPEAK_RATE))


def words(book: Book, its: list[Item]) -> int:
    return sum(len(it.text.split()) for it in _to_speak(book, its))


def generate(book: Book, settings, progress: Callable[[str, float], None] = lambda *_: None,
             should_stop: Callable[[], bool] = lambda: False, its: list[Item] | None = None) -> float:
    """Speak the summary (reusing clips that haven't changed). Returns the minutes of speech. its: just these
    items (a novel's story so far), keeping the clips of any others made in the same voice."""
    import soundfile as sf
    from .bridge_audio import SR, book_loudness, lufs, match_loudness
    from .bridge_audio import _plain, speakable
    from .narration import TARGET_LUFS, _lexicon, _sentence_id
    s = sm.load(book)
    if s is None and its is None:
        raise ValueError("This book has no summary yet.")
    profile = voices.profile(book, settings, "narrator")
    target = None
    if settings.tts_match_loudness:
        ch = next((c for c in book.chapters()[1:] + book.chapters()[:1] if book.store.alignment(c)), None)
        target = book_loudness(book, ch) if ch else None
    target = TARGET_LUFS if target is None else target
    key = voices.key({**profile, "dictionaries": []}, settings, "summary", VERSION, round(target, 1))
    lexicon = _lexicon(profile, voices.tts_settings(profile, settings).engine)
    d = folder(book)
    d.mkdir(parents=True, exist_ok=True)
    part = its is not None
    todo = _to_speak(book, its if part else items(s))
    total = sum(len(it.text.split()) for it in todo) or 1
    from .speech.engines import engine_info
    try:
        timed = engine_info(voices.tts_settings(profile, settings).engine).word_timings
    except Exception:  # noqa: BLE001 - then the pauses decide, as for any voice
        timed = False
    speaker, done, fresh, t0, made = None, 0, 0, time.time(), {}
    for it in todo:
        if should_stop():
            raise Stopped()
        text, n = speakable(_spoken(it)), len(it.text.split())     # what the voice says (as it's said aloud)
        path = d / f"{_sentence_id(key + it.kind[:1], text, lexicon)}.flac"
        # a voice that says when each word is spoken: the page's sentences, spoken together and timed
        sentences = split_sentences(it.text) if timed and it.kind != "heading" else []
        if len(sentences) > 1 and path.exists() and not path.with_suffix(".json").exists():
            path.unlink()                                  # made before, untimed: spoken again (it costs nothing)
        if not path.exists():
            if speaker is None:
                progress("Loading the narrator voice…", done / total)
                from .speech.engines import make_speaker
                speaker = make_speaker(voices.tts_settings(profile, settings))
                t0 = time.time()
            spans = None
            if len(sentences) > 1 and hasattr(speaker, "speak_timed"):
                said = [speakable(_plain(t)) for t in sentences]
                if not re.search(r"[.!?:…][”\"’')]*$", said[-1]):
                    said[-1] += "."
                audio, spans = speaker.speak_timed(said)
                audio = np.asarray(audio, dtype=np.float32)
            else:
                audio = np.asarray(speaker.speak(text), dtype=np.float32)
            level = lufs(audio)
            if level is not None:
                audio = match_loudness(audio, target - level)
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            if peak > 0.99:
                audio = audio * (0.99 / peak)
            before, after = GAPS["heading" if it.kind == "heading" else "para"]
            audio = np.concatenate([np.zeros(int(before * SR), np.float32), audio,
                                    np.zeros(int(after * SR), np.float32)])
            if spans is not None:                        # (no starts if a sentence's words weren't found)
                import json
                starts = [round(before + sp[0], 3) for sp in spans] if all(spans) else []
                path.with_suffix(".json").write_text(json.dumps({"starts": starts}), encoding="utf-8")
            tmp = path.with_suffix(".tmp")               # a half-written clip is never taken for a whole one
            sf.write(tmp, audio, SR, subtype="PCM_16", format="FLAC")
            tmp.replace(path)
            fresh += n
        done += n
        left = (time.time() - t0) / fresh * (total - done) / 60 if fresh > 50 else 0
        progress(f"Narrating the summary: {done:,} of {total:,} words"
                 + (f", about {max(1, round(left))} min left" if left else "") + "…", done / total)
        made[text_id(it)] = {"file": path.name, "seconds": round(sf.info(path).duration, 3)}
    if not timed:                                        # the voice gave no word times: Whisper listens for them
        import json
        late = []
        for it in todo:
            p = d / made[text_id(it)]["file"]
            texts = split_sentences(it.text) if it.kind != "heading" else []
            if len(texts) > 1 and not p.with_suffix(".json").exists():
                late.append((p, texts))
        for k, (p, texts) in enumerate(late):
            if should_stop():
                raise Stopped()
            progress(f"Timing the summary's sentences: {k + 1:,} of {len(late):,} paragraphs…", k / len(late))
            try:
                starts = heard_starts(p, texts)
            except Exception:  # noqa: BLE001 - then the pauses decide
                starts = []
            p.with_suffix(".json").write_text(json.dumps({"starts": starts}), encoding="utf-8")
    old = _manifest(book)
    if part and old.get("key") == key:
        made = {**old.get("clips", {}), **made}
    _write(sm.folder(book) / "speech.json", {"voice": voices.describe(profile), "key": key, "clips": made})
    used = {c["file"] for c in made.values()} | {Path(c["file"]).with_suffix(".json").name for c in made.values()}
    for f in d.glob("*"):
        if f.name not in used:
            try:
                f.unlink()
            except OSError:                              # being played: it goes next time
                pass
    progress("Narrated the summary.", 1.0)
    return sum(made[text_id(it)]["seconds"] for it in todo) / 60


def delete(book: Book) -> None:
    from .library import trash
    (sm.folder(book) / "speech.json").unlink(missing_ok=True)
    trash([folder(book)])
