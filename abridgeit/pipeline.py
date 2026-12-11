"""Abridging one chapter, caching each stage in the book's audio/abridgeit/ folder.

    1. locate      find the chapter's audio (by the audiobook's chapter titles, else by words)
    2. transcribe  Whisper tiny.en over that audio                     -> transcripts/
    3. align       sentence times from the transcript                  -> chapters/<ch>/alignment.json
    4. plan        Claude picks sentences to keep + writes bridges
    5. refine      precise forced alignment at each cut, snapped into the narrator's pause
    6. save        version keepNN.json (segments to play) + keepNN.md  -> chapters/<ch>/

No audio is cut: the player plays a version's segments and skips the gaps (see store.py).
Stages 1-3 run once per chapter; making another version only repeats 4-6.
"""
from __future__ import annotations

import bisect
import time
from typing import Callable

from . import locate
from .audio import audio_parts, duration
from .audiotools import Stopped, Word, transcribe, WHISPER_MODEL
from .library import Book, Chapter
from .planner import make_plan, reader_instructions
from .settings import Settings
from .store import Alignment, Bridge, Segment, Sentence, Version, version_markdown
from .textprep import Sent, chapter_sentences, norm_words, paragraphs

Progress = Callable[[str, float], None]   # (message, 0..1)
MIN_MATCH = 0.5                           # share of chapter words Whisper must hear in the located audio
GOOD_MATCH = 0.8                          # below this, another way of finding the chapter is tried too
BOOK_CHUNK = 1800.0                       # seconds per transcription chunk for whole-book transcripts


class NotReady(Exception):
    """Kept for the GUI: a stage that can't run (missing EPUB/audio, nothing to align)."""


def _noop(*_):
    pass


def _stop_check(should_stop):
    if should_stop():
        raise Stopped()


# ------------------------------------------------------------------ stages 1-3

def prepare_chapter(book: Book, ch: Chapter, progress: Progress = _noop,
                    should_stop: Callable[[], bool] = lambda: False) -> Alignment:
    """The chapter's alignment, building it if needed."""
    store = book.store
    if store.no_audio(ch):
        raise NotReady("It's marked as having no audio (right-click → No audio to unmark it).")
    al = store.alignment(ch)
    if al:
        _time_versions(book, ch, al, progress, should_stop)
        return al
    if not book.audio_files:
        raise NotReady("This book has no audiobook.")
    files = book.audio_files
    md = ch.path.read_text(encoding="utf-8")
    sents = chapter_sentences(md)
    if not sents:
        raise NotReady("This chapter has no text.")
    headings = [p.text for p in paragraphs(md) if p.kind == "heading"]
    cache = store.root / "transcripts"

    progress("Finding the chapter in the audiobook…", 0.02)
    from .align import match_rate, rough_times, without_unread_captions
    body = [s for s in sents if s.kind != "note"]          # footnotes are timed apart (align.note_times)
    lengths = [duration(f) for f in files]
    parts = audio_parts(files)
    book_heard: list[Word] | None = None

    def heard_in(span) -> list[Word]:
        """Whisper's words for a stretch: from the whole-book transcript if there is one, else transcribed."""
        if book_heard is not None:
            return [w for w in book_heard
                    if any(w.file == seg.file and seg.start - 0.5 <= w.start < seg.end for seg in span)]
        out, total, done = [], sum(x.length for x in span), 0.0
        for seg in _file_chunks(span, lengths):
            def sub(frac, seg=seg, done=done):
                progress(f"Transcribing the chapter's audio ({total / 60:.0f} min)…",
                         0.05 + 0.35 * (done + frac * seg.length) / total)
            out += transcribe(cache, files[seg.file], seg.file, seg.start, seg.end, sub, should_stop)
            done += seg.length
        return out

    problem, how = "", "title"
    span = locate.by_title(ch.title, headings, parts, files)
    titled = span is not None or (
        sum(locate.by_title(c.title, [], parts, files) is not None for c in book.chapters())
        >= max(2, len(book.chapters()) // 2))
    if span is None and titled:
        problem = f"“{ch.title}” isn't in the audiobook's chapter list"
    elif span is None:
        book_heard = book_transcript(book, progress, should_stop)
        body = without_unread_captions(body, book_heard)
        try:
            span, how = _locate_by_words(body, book_heard, lengths), "words"
        except NotReady:
            problem = "its opening and closing words weren't found in the audiobook"
    heard, rate = [], 0.0
    if span:
        heard = heard_in(span)
        if book_heard is None:
            body = without_unread_captions(body, heard)
        rate = match_rate(body, heard)
        if rate < MIN_MATCH:
            problem = f"only {rate:.0%} of its words were heard in {_describe(span, files)}"
        elif how == "title" and (own := _own_part(book, ch, body, span, heard, lengths, rate)):
            # the audio so titled holds other chapters too ("Part 3: Rodents" = its opening and its tales)
            span, heard, how = *own, "within"
            rate = match_rate(body, heard)

    if rate < GOOD_MATCH and book_heard is not None:
        # Backup: all the chapter's words together, rather than its opening and closing ones (which can be
        # found too early, if the audiobook has text the EPUB doesn't).
        progress("Looking for the chapter by all its words…", 0.25)
        voted = locate.by_votes([w for s in body for w, _ in norm_words(s.text)], book_heard, lengths)
        if voted:
            voted_heard = heard_in(voted)
            voted_rate = match_rate(body, voted_heard)
            if voted_rate >= max(MIN_MATCH, rate + 0.03):
                span, heard, rate, how = voted, voted_heard, voted_rate, "votes"

    if rate < MIN_MATCH:
        # Backup: the audio between the nearest chapters before and after that can be found.
        progress("Looking between the chapters around it…", 0.3)
        gap = _between_neighbours(book, ch, body, parts, files, lengths, book_heard)
        if gap:
            gap_heard = heard_in(gap)
            gap_rate = match_rate(body, gap_heard)
            if gap_rate >= MIN_MATCH:
                span, heard, rate, how = gap, gap_heard, gap_rate, "neighbours"
                problem = ""
        if problem:
            raise NotReady(problem[0].upper() + problem[1:] + ", nor between the chapters around it, so it's "
                           "probably not narrated (front matter, notes…), or the EPUB and audiobook differ here.")

    progress("Matching the text to the audio…", 0.4)
    from .align import moved_passages, note_times
    times = rough_times(body, heard)
    by_id = dict(zip((s.id for s in body), times))
    # passages read somewhere else than printed (boxes read at the chapter's end): placed where they're read
    moved, missed = moved_passages(body, heard)
    if missed and (more := _after(book, ch, span, lengths)):
        # not in the chapter's audio: perhaps just after it, where finding the chapter by its words stopped
        longer = heard + heard_in(more)
        more_moved, more_missed = moved_passages(body, longer)
        if more_missed < missed:
            heard, moved = longer, more_moved
            times = rough_times(body, heard)
            by_id = dict(zip((s.id for s in body), times))
            ends = [t[2] for t in [*by_id.values(), *moved.values()] if t and t[0] == span[-1].file]
            if ends and max(ends) > span[-1].end:
                span = [*span[:-1], Segment(span[-1].file, span[-1].start, min(more[0].end, max(ends) + 0.5))]
    by_id.update(moved)
    by_id.update(note_times(sents, [by_id.get(s.id) for s in sents], heard))
    times = [by_id.get(s.id) for s in sents]
    al = Alignment(
        files=[book.file_ref(f) for f in files],
        span=span,
        sentences=[Sentence(s.id, s.para, s.text, s.kind, *(t if t else (None, None, None)),
                            note=s.note, refs=list(s.refs), moved=s.id in moved)
                   for s, t in zip(sents, times)],
        method=f"whisper-{WHISPER_MODEL}",
        located=how,
    )
    store.save_alignment(ch, al)
    _time_versions(book, ch, al, progress, should_stop)
    return al


OVERLONG = 1.6                  # audio with this many times a chapter's words may hold other chapters as well


def _file_chunks(span: list[Segment], lengths: list[float]) -> list[Segment]:
    """Whole files cut up as book_transcript cuts them, so that neither transcribes what the other has."""
    out: list[Segment] = []
    for s in span:
        if s.start > 0.5 or s.end < lengths[s.file] - 0.5 or s.length <= BOOK_CHUNK:
            out.append(s)
            continue
        t = 0.0
        while t < lengths[s.file]:
            out.append(Segment(s.file, t, min(lengths[s.file], t + BOOK_CHUNK)))
            t += BOOK_CHUNK
    return out


def _own_part(book: Book, ch: Chapter, body: list[Sent], span: list[Segment], heard: list[Word],
              lengths: list[float], rate: float) -> tuple[list[Segment], list[Word]] | None:
    """The part of its titled audio that a chapter is read in, and its words, when that audio also holds
    other chapters; None if it doesn't. (Audio that's long for another reason, such as text the EPUB
    doesn't print, stays the chapter's own.)"""
    from .align import match_rate
    from .audio_gaps import _grams
    words = [w for s in body for w, _ in norm_words(s.text)]
    if len(heard) < OVERLONG * len(words) + 100:
        return None
    for find in (locate.by_words, locate.by_votes):
        part = find(words, heard, lengths)
        if not part:
            continue
        # the titled audio's own beginning or end, if it's that near
        if part[0].file == span[0].file and part[0].start - span[0].start < 10:
            part[0].start = span[0].start
        if part[-1].file == span[-1].file and span[-1].end - part[-1].end < 10:
            part[-1].end = span[-1].end
        inside = [w for w in heard if any(w.file == p.file and p.start <= w.start < p.end for p in part)]
        if match_rate(body, inside) >= max(MIN_MATCH, rate - 0.1):
            break
    else:
        return None
    kept = {id(w) for w in inside}
    rest = _grams([t for w in heard if id(w) not in kept for t, _ in norm_words(w.w)])
    for c in book.chapters():
        if c.path == ch.path:
            continue
        own = _grams([t for s in chapter_sentences(c.path.read_text(encoding="utf-8"))
                      if s.kind != "note" for t, _ in norm_words(s.text)])
        if len(own) >= 100 and len(own & rest) >= 0.4 * len(own):
            return part, inside
    return None


def swallows_others(book: Book, ch: Chapter) -> bool:
    """The chapter was given, by its title, audio that's mostly other chapters' (from before _own_part).
    Not for chapters abridged since: their cuts would go."""
    store = book.store
    al = store.alignment(ch)
    if not al or not al.span or al.located != "title" or store.versions(ch):
        return False
    ours = {al.files[s.file]: s for s in al.span}
    shared = 0.0
    for c in book.chapters():
        other = store.alignment(c) if c.path != ch.path else None
        if other is None or other.located == "title":
            continue
        for s in other.span:
            o = ours.get(other.files[s.file])
            if o:
                shared += max(0.0, min(s.end, o.end) - max(s.start, o.start))
    return shared > 0.4 * sum(s.length for s in al.span)


def found_better(book: Book, ch: Chapter, parts) -> bool:
    """The chapter was matched to less (or other) audio than the audiobook's chapter list now gives it: e.g. a
    chapter the audiobook splits in parts ("… Part One", "… Part Two") matched to its first part alone, which
    also put the chapters after it in the wrong place. Not for chapters abridged since: their cuts would go."""
    store = book.store
    al = store.alignment(ch)
    if not al or not al.span or not al.method.startswith("whisper") or al.located not in ("title", "neighbours")             or store.versions(ch):
        return False
    try:
        md = ch.path.read_text(encoding="utf-8")
    except OSError:
        return False
    files = list(book.audio_files)
    span = locate.by_title(ch.title, [p.text for p in paragraphs(md) if p.kind == "heading"], parts, files)
    if not span or book.file_ref(files[span[0].file]) != al.files[al.span[0].file]             or book.file_ref(files[span[-1].file]) != al.files[al.span[-1].file]:
        return False
    return abs(span[0].start - al.span[0].start) > 30 or span[-1].end > al.span[-1].end + 30


def _time_versions(book: Book, ch: Chapter, al: Alignment, progress: Progress, should_stop) -> None:
    """Give versions abridged as text alone (while the chapter was marked "no audio") their audio."""
    if not al.method.startswith("whisper"):
        return
    for keep in book.store.versions(ch):
        v = book.store.version(ch, keep)
        if v is not None and not v.segments:
            v.segments = refine_cuts(book, al, v.keep, progress, should_stop)
            book.store.save_version_data(ch, v)


AFTER_SECONDS = 900.0           # how far past a chapter's audio a passage read out of place is looked for


def _after(book: Book, ch: Chapter, span: list[Segment], lengths: list[float]) -> list[Segment] | None:
    """The audio just after the chapter's, in the same file, up to the next chapter matched there."""
    last = span[-1]
    end = min(lengths[last.file], last.end + AFTER_SECONDS)
    files = book.audio_files
    for c in book.chapters():
        if c.path == ch.path:
            continue
        al = book.store.alignment(c)
        if not al or not al.span:
            continue
        paths = book.resolve_audio(al.files)
        for s in al.span:
            if s.file < len(paths) and paths[s.file] == files[last.file] and s.end > last.end:
                end = min(end, max(last.end, s.start))
    return [Segment(last.file, last.end, end)] if end - last.end >= 20 else None


WORDS_PER_SECOND = 2.6          # typical narration, for sanity-checking a stretch's length


def _between_neighbours(book: Book, ch: Chapter, body: list[Sent], parts, files, lengths,
                        book_heard: list[Word] | None) -> list[Segment] | None:
    """The audio between the nearest chapters before and after this one that can be found (by saved
    timing, by chapter name, or by their words in the whole-book transcript); the start or end of the
    audiobook if there's none on that side. Within it the chapter is looked for again by its words;
    failing that the whole stretch is used if its length fits the chapter's word count."""
    chapters = book.chapters()
    i = next((n for n, c in enumerate(chapters) if c.path == ch.path), None)
    if i is None:
        return None

    def found(c: Chapter):
        if book.store.no_audio(c):
            return None
        al = book.store.alignment(c)
        if al and al.span:
            return al.span
        try:
            md = c.path.read_text(encoding="utf-8")
        except OSError:
            return None
        span = locate.by_title(c.title, [p.text for p in paragraphs(md) if p.kind == "heading"], parts, files)
        if span is None and book_heard is not None:
            words = [w for s in chapter_sentences(md) if s.kind != "note" for w, _ in norm_words(s.text)]
            # by votes: a few words alone (a contents page) can be "found" far from where they belong,
            # which would put the gap in the wrong place
            span = locate.by_votes(words, book_heard, lengths)
        return span

    before = next((sp for c in reversed(chapters[:i]) if (sp := found(c))), None)
    after = next((sp for c in chapters[i + 1:] if (sp := found(c))), None)
    if before is None and after is None:
        return None
    start = (before[-1].file, before[-1].end) if before else (0, 0.0)
    end = (after[0].file, after[0].start) if after else (len(files) - 1, lengths[-1])
    if end <= start:
        return None
    gap = _stretch(start, end, lengths)
    seconds = sum(s.length for s in gap)
    if seconds < 20:
        return None
    # look for the chapter again inside the gap, where its words can't be confused with elsewhere
    if book_heard is not None:
        inside = [w for w in book_heard if any(g.file == w.file and g.start <= w.start < g.end for g in gap)]
        words = [w for s in body for w, _ in norm_words(s.text)]
        narrowed = (locate.by_words(words, inside, lengths) or locate.by_votes(words, inside, lengths)) if inside else None
        if narrowed:
            return narrowed
    expected = sum(len(s.text.split()) for s in body) / WORDS_PER_SECOND
    return gap if 0.5 * expected <= seconds <= 1.8 * expected else None


def _stretch(start: tuple[int, float], end: tuple[int, float], lengths: list[float]) -> list[Segment]:
    """Segments covering the audio from (file, time) to (file, time), across files."""
    (fa, ta), (fb, tb) = start, end
    if fa == fb:
        return [Segment(fa, ta, tb)]
    segs = [Segment(fa, ta, lengths[fa])]
    segs += [Segment(f, 0.0, lengths[f]) for f in range(fa + 1, fb)]
    if tb > 0:
        segs.append(Segment(fb, 0.0, tb))
    return segs


def _describe(span: list[Segment], files) -> str:
    return ", ".join(f"{files[s.file].name} {s.start / 60:.1f}–{s.end / 60:.1f} min" for s in span)


_BOOK_HEARD: dict[tuple, list[Word]] = {}     # whole-book transcripts kept in memory between chapters


def book_transcript(book: Book, progress: Progress = _noop,
                    should_stop: Callable[[], bool] = lambda: False) -> list[Word]:
    """Whisper's words for the whole audiobook, transcribed once in BOOK_CHUNK pieces (cached on disk,
    and in memory while the app runs). Used to find chapters when the audio isn't split by chapter."""
    files = book.audio_files
    key = (str(book.folder), tuple(str(f) for f in files))
    if key in _BOOK_HEARD:
        return _BOOK_HEARD[key]
    cache = book.store.root / "transcripts"
    lengths = [duration(f) for f in files]
    total = sum(lengths)
    heard: list[Word] = []
    done = 0.0
    worked = [0.0, 0.0]                  # audio seconds actually transcribed now, and the time it took
    for i, (f, length) in enumerate(zip(files, lengths)):
        t = 0.0
        while t < length:
            end = min(length, t + BOOK_CHUNK)
            started = time.monotonic()

            def sub(frac, t=t, end=end, done=done, started=started):
                at = done + t + frac * (end - t)
                spent = worked[1] + time.monotonic() - started
                rate = spent / (worked[0] + frac * (end - t)) if worked[0] + frac * (end - t) > 60 else 0
                left = (f", about {max(1, round(rate * (total - at) / 60))} min left"
                        if rate and total - at > 30 else "")
                progress(f"Transcribing the whole audiobook once to find chapters: {at / 3600:.1f} of "
                         f"{total / 3600:.1f} h ({at / total:.0%}){left}…", at / total)

            sub(0.0)
            heard += transcribe(cache, f, i, t, end, sub, should_stop)
            took = time.monotonic() - started
            if took > 2:                     # transcribed now, not read back from an earlier run
                worked[0] += end - t
                worked[1] += took
            t = end
        done += length
    _BOOK_HEARD.clear()
    _BOOK_HEARD[key] = heard
    return heard


def needs_book_transcript(book: Book) -> bool:
    """Whether finding chapters means transcribing the whole audiobook: its parts aren't named after the
    chapters (e.g. "Part 01"…), so chapters are found by their words. False once it's been done."""
    files = book.audio_files
    if not files:
        return False
    key = (str(book.folder), tuple(str(f) for f in files))
    if key in _BOOK_HEARD:
        return False
    chapters = book.chapters()
    parts = audio_parts(files)
    located = sum(locate.by_title(c.title, [], parts, files) is not None for c in chapters)
    return located < max(2, len(chapters) // 2)


def _locate_by_words(sents: list[Sent], heard: list[Word], lengths: list[float]) -> list[Segment]:
    book_words = [w for s in sents for w, _ in norm_words(s.text)]
    span = locate.by_words(book_words, heard, lengths)
    if not span:
        raise NotReady("Couldn't find this chapter's opening and closing words in the audiobook, "
                       "so it's probably not narrated (front matter, notes, index…).")
    return span


# ------------------------------------------------------------------ stages 4-6

def chapter_keep(book: Book, chapter: Chapter, default: int) -> int:
    """The chapter's target % (set by hand or by the book pass), else the book's default, else `default`."""
    t = book.store.target(chapter)
    return int(t["keep"]) if t else (book.default_keep or default)


def abridge_chapter(book: Book, chapter: Chapter, keep_percent: int,
                    progress: Progress | None = None, should_stop: Callable[[], bool] = lambda: False,
                    claude_model: str = "", style: str = "", voice: str = "author") -> Version:
    from . import styles
    from .bookpass import chapter_context
    progress = progress or _noop
    if not book.epub:
        raise NotReady("This book has no EPUB.")
    from .narration import segments_from_times, text_alignment
    al = book.store.alignment(chapter)
    if al is None:
        # no audiobook: abridge the text alone (AbridgeIt can narrate it afterwards)
        al = prepare_chapter(book, chapter, progress, should_stop) \
            if book.audio_files and not book.store.no_audio(chapter) else text_alignment(chapter)
    _stop_check(should_stop)
    # footnotes stay out of the abridgment: Claude plans the chapter's own text
    sents = [Sent(s.id, s.para, s.kind, s.text) for s in al.sentences if s.kind != "note"]

    st = styles.get(book.style or style)
    progress(f"Asking Claude which sentences to keep ({keep_percent}%, {st.name})…", 0.45)
    # heading levels, from the chapter's text (the saved sentences don't have them)
    paras = paragraphs(chapter.path.read_text(encoding="utf-8"))
    levels = {s.para: paras[s.para].level for s in sents if s.kind == "heading" and s.para < len(paras)
              and paras[s.para].kind == "heading" and paras[s.para].text == s.text}
    general = Settings.load().abridge_instructions
    from .prompt_record import recording
    with recording(book.store.prompts_path(chapter, keep_percent)):
        plan = make_plan(sents, keep_percent, st, voice, genre=book.genre, kind=book.kind,
                         instructions=book.instructions, general_instructions=general,
                         book=book.title, author=book.author,
                         context=chapter_context(book, chapter), model=claude_model, chapter=chapter.path.stem,
                         log=book.store.log_usage, levels=levels, listening=book.for_listening,
                         who=_who(book, chapter))
    _stop_check(should_stop)

    if al.method.startswith("whisper"):
        progress("Placing the cuts precisely…", 0.75)
        segments = refine_cuts(book, al, plan.keep, progress, should_stop)
    else:                       # AbridgeIt's own narration (exact times) or no audio yet
        segments = segments_from_times(al, plan.keep)

    v = Version(keep_percent, plan.keep, [Bridge(**b) for b in plan.bridges], segments,
                plan.kept_words, plan.total_words, model=claude_model or "default", style=st.name,
                issues=plan.issues, genre=book.genre, kind=book.kind if book.genre != "fiction" else "",
                instructions=reader_instructions(book.instructions, general))
    book.store.save_version(chapter, v, version_markdown(al, v))
    progress(f"Done: kept {plan.kept_words:,} of {plan.total_words:,} words ({plan.share:.0%})"
             + (f", {v.seconds / 60:.1f} min of audio." if v.segments else "."), 1.0)
    return v


def _who(book: Book, chapter: Chapter) -> str:
    """The glossary's names that this chapter is the first to mention, for its bridges ("" without one)."""
    try:
        from . import glossary
        return glossary.for_chapter(book, chapter)
    except Exception:  # noqa: BLE001 - an unreadable summary: the rules alone
        return ""


def refine_cuts(book: Book, al: Alignment, keep: list[list[int]], progress: Progress = _noop,
                should_stop: Callable[[], bool] = lambda: False) -> list[Segment]:
    """Segments to play for the kept ranges, with each cut snapped into the narrator's pause."""
    from .align import cut_between
    files = book.resolve_audio(al.files)
    sents = al.sentences
    # the chapter's own sentences (footnotes come after them and aren't abridged) that were heard
    rough = {s.id: (s.file, s.start, s.end) for s in sents if s.start is not None and s.kind != "note"}
    timed = sorted(rough)
    moved = {s.id for s in sents if s.moved}
    # a kept run that holds a passage read elsewhere plays in pieces: before it, it, after it
    keep = [piece for a, b in keep for piece in _split_moved(a, b, moved)]
    try:
        from .align import CtcAligner
        aligner = CtcAligner()
    except Exception:                       # torch/transformers not installed: rough times only
        aligner = None
    cache: dict[tuple, tuple[float, float]] = {}

    def pair(li: int | None, ri: int | None, near: bool = False) -> tuple[float, float]:
        """(stop, resume) for a cut between two heard sentences. near: only if they're read one after the
        other (within a few seconds); otherwise each side ends or starts by its own times."""
        if (li, ri) in cache:
            return cache[li, ri]
        l, r = rough.get(li), rough.get(ri)
        if not l or not r or l[0] != r[0] or (near and not 0 <= r[1] - l[2] < 5):
            cache[li, ri] = ((l[2] + 0.3) if l else span_start[1], max(0.0, r[1] - 0.3) if r else span_end[1])
            return cache[li, ri]
        if aligner:
            ls = Sent(sents[li].id, sents[li].para, sents[li].kind, sents[li].text)
            rs = Sent(sents[ri].id, sents[ri].para, sents[ri].kind, sents[ri].text)
            end, start, gaps = aligner.boundary(files[l[0]], l[0], ls, rs, l, r)
        else:
            from .audiotools import decode, pauses
            end, start = l[2], r[1]
            gaps = pauses(decode(files[l[0]], end - 1.5, start + 1.5), end - 1.5)
        cache[li, ri] = cut_between(end, start, gaps)
        return cache[li, ri]

    def read_next_to(i: int, step: int) -> int | None:
        """The passage read elsewhere that's heard just after (step 1) or before (-1) sentence i, if there's
        one before the chapter's audio ends (or after it starts); else None."""
        if not moved or i in moved:
            return None
        here = rough[i]
        near = [j for j in moved if j in rough and rough[j][0] == here[0]
                and (rough[j][1] >= here[2] if step > 0 else rough[j][2] <= here[1])]
        if not near:
            return None
        j = min(near, key=lambda j: abs(rough[j][1] - here[2]) if step > 0 else abs(here[1] - rough[j][2]))
        # only if nothing of the chapter's own text is read between them
        lo, hi = sorted((here[1], rough[j][1]))
        between = [k for k in rough if k not in moved and k != i and rough[k][0] == here[0] and lo < rough[k][1] < hi]
        return None if between else j

    def boundary(x: int) -> tuple[float, float]:
        """(stop, resume) for the cut between sentence x and x+1."""
        # the nearest heard sentence on each side: some lines (a pull quote, a name) aren't read aloud
        n = bisect.bisect_right(timed, x)
        li, ri = timed[n - 1] if n else None, timed[n] if n < len(timed) else None
        if li is None or ri is None or (li in moved) == (ri in moved):
            return pair(li, ri)
        # a passage read elsewhere on one side: each side is cut against what's read next to it
        after_l = next((i for i in timed[n:] if (i in moved) == (li in moved)), None)
        before_r = next((i for i in reversed(timed[:n]) if (i in moved) == (ri in moved)), None)
        return pair(li, after_l, True)[0], pair(before_r, ri, True)[1]

    span_start = (al.span[0].file, al.span[0].start)
    span_end = (al.span[-1].file, al.span[-1].end)
    last = len(sents) - 1
    out: list[Segment] = []
    n_cuts = sum((a > 0) + (b < last) for a, b in keep) or 1
    done = 0
    for a, b in keep:
        _stop_check(should_stop)
        heard = timed[bisect.bisect_left(timed, a):bisect.bisect_right(timed, b)]
        if not heard:                        # none of it is read aloud
            done += (a > 0) + (b < last)
            continue
        if a == 0:
            f0, t0 = span_start
            if (before := read_next_to(heard[0], -1)) is not None:       # a passage read elsewhere comes first
                t0 = pair(before, heard[0], True)[1]
        else:
            f0, t0 = rough[heard[0]][0], boundary(a - 1)[1]
            done += 1
        if b == last and (after := read_next_to(heard[-1], 1)) is not None:
            f1, t1 = rough[heard[-1]][0], pair(heard[-1], after, True)[0]   # it's read after the chapter's end
        elif b == last:
            f1, t1 = span_end
        else:
            f1, t1 = rough[heard[-1]][0], boundary(b)[0]
            done += 1
        progress("Placing the cuts precisely…", 0.75 + 0.24 * done / n_cuts)
        out += _split_by_file(f0, t0, f1, t1, al.span, [rough.get(i) for i in range(a, b + 1)])
    return [s for s in out if s.length > 0.05]


def _split_moved(a: int, b: int, moved: set[int]) -> list[tuple[int, int]]:
    out, start = [], a
    for i in range(a + 1, b + 1):
        if (i in moved) != (i - 1 in moved):
            out.append((start, i - 1))
            start = i
    return [*out, (start, b)]


def _split_by_file(f0, t0, f1, t1, span: list[Segment], run_times) -> list[Segment]:
    if f0 == f1:
        return [Segment(f0, t0, t1)]
    # A kept run crossing audio files: play to the end of each file's part of the chapter span.
    segs = []
    for s in span:
        if s.file < f0 or s.file > f1:
            continue
        start = t0 if s.file == f0 else s.start
        end = t1 if s.file == f1 else s.end
        segs.append(Segment(s.file, start, end))
    return segs
