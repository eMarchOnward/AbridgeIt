"""Sentence timing, two ways.

* rough_times: match the chapter's words to the Whisper transcript (fast, whole chapter).
  Sentences Whisper heard differently get times from their neighbours.
* CtcAligner.boundary: precise forced alignment (wav2vec2 CTC) of two neighbouring sentences
  in a short window. Used only at the cut points, where precision matters.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

import numpy as np

from .audiotools import SR, Word, decode, pauses
from .textprep import Sent, norm_words


def rough_times(sents: list[Sent], heard: list[Word]) -> list[tuple[int, float, float] | None]:
    """(file, start, end) per sentence from the transcript; None only if nothing nearby matched."""
    book: list[tuple[str, int]] = []           # (word, sentence index)
    for i, s in enumerate(sents):
        book += [(w, i) for w, _ in norm_words(s.text)]
    heard_tok: list[tuple[str, Word]] = []
    for hw in heard:
        heard_tok += [(w, hw) for w, _ in norm_words(hw.w)]
    sm = difflib.SequenceMatcher(None, [w for w, _ in book], [w for w, _ in heard_tok], autojunk=False)
    times: list[Word | None] = [None] * len(book)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            times[a + k] = heard_tok[b + k][1]

    out: list[tuple[int, float, float] | None] = []
    for i in range(len(sents)):
        hits = [times[k] for k, (_, si) in enumerate(book) if si == i and times[k]]
        hits = _together(hits, len(norm_words(sents[i].text)))
        out.append((hits[0].file, hits[0].start, hits[-1].end) if hits else None)

    # Fill gaps (e.g. "ChatGPT." heard as "chat GPT") from the neighbours.
    for i, t in enumerate(out):
        if t is None:
            prev = next((out[j] for j in range(i - 1, -1, -1) if out[j]), None)
            nxt = next((out[j] for j in range(i + 1, len(out)) if out[j]), None)
            if prev and nxt and prev[0] == nxt[0] and nxt[1] > prev[2]:
                out[i] = (prev[0], prev[2], nxt[1])
    return out


def _together(hits: list[Word], words: int) -> list[Word]:
    """A sentence's words as heard, without strays. Where the audiobook has text the book doesn't, a few of a
    sentence's words can be "found" minutes away in it; then only the stretch with most of them counts."""
    if not hits or hits[0].file != hits[-1].file or hits[-1].end - hits[0].start <= 10 + 1.2 * words:
        return hits
    runs = [[hits[0]]]
    for w in hits[1:]:
        if w.start - runs[-1][-1].end > 8:
            runs.append([])
        runs[-1].append(w)
    best = max(runs, key=len)
    # a sentence that's really read in two pieces (a note read in its middle) stays whole
    return best if len(best) >= 2 / 3 * len(hits) or len(hits) < words / 2 else hits


def note_times(sents: list[Sent], body_times: list, heard: list[Word]) -> dict[int, tuple[int, float, float]]:
    """Times for footnote sentences, where the narrator reads each note: searched for just after the
    sentence citing it (narrators read a note there, or at the end of the paragraph). Notes not read
    aloud get no time."""
    out: dict[int, tuple[int, float, float]] = {}
    by_id = {s.id: s for s in sents}
    cited_by = {}
    for s in sents:
        for k in s.refs:
            cited_by.setdefault(k, s.id)
    notes: dict[str, list[Sent]] = {}
    for s in sents:
        if s.kind == "note":
            notes.setdefault(s.note, []).append(s)
    starts = [(w.file, w.start) for w in heard]
    for key, parts in notes.items():
        cite = cited_by.get(key)
        t = body_times[cite] if cite is not None and cite < len(body_times) else None
        if t is None:
            continue
        words = [w for s in parts for w, _ in norm_words(s.text)]
        if len(words) < 2:
            continue
        # from the citing sentence's start, a stretch long enough to hold the paragraph and the note
        i = next((n for n, st in enumerate(starts) if st >= (t[0], t[1])), len(heard))
        window = heard[max(0, i - 10): i + len(words) * 2 + 400]
        got = [w for hw in window for w, _ in norm_words(hw.w)]
        sm = difflib.SequenceMatcher(None, words, got, autojunk=False)
        if sum(b.size for b in sm.get_matching_blocks()) / len(words) < 0.5:
            continue                                     # not read aloud (or read elsewhere)
        for s, timed in zip(parts, rough_times(parts, window)):
            if timed:
                out[s.id] = timed
    return out


CAPTION = re.compile(r"\*\*(?:[IVXLC]+|\d{1,3})\*\*\W+\w")     # "**XIV** Jade mosaic vase…"


def without_unread_captions(sents: list[Sent], heard: list[Word]) -> list[Sent]:
    """Leave out the paragraphs that look like picture captions (a bold number, then text) and whose words
    weren't heard: narrators skip them, and they'd count against the chapter's match. Numbered paragraphs
    that are read (steps, lists) stay."""
    paras: dict[int, list[Sent]] = {}
    for s in sents:
        paras.setdefault(s.para, []).append(s)
    looks = {p: ss for p, ss in paras.items() if ss[0].kind == "text" and CAPTION.match(ss[0].text)}
    if not looks:
        return sents
    grams = lambda ws: {tuple(ws[i:i + 4]) for i in range(len(ws) - 3)}
    said = grams([w for hw in heard for w, _ in norm_words(hw.w)])
    unread = set()
    for p, ss in looks.items():
        own = grams([w for s in ss for w, _ in norm_words(s.text)])
        if own and len(own & said) < 0.3 * len(own):
            unread.add(p)
    return [s for s in sents if s.para not in unread]


MOVED_WORDS = 80        # a passage read out of place has at least this many words
MOVED_SHARE = 0.6       # and nearly all of them are heard together, in order, in narration nothing else matched
_STRAY = 3              # matching words in a row below this are chance, not a match


def moved_passages(sents: list[Sent], heard: list[Word]) -> tuple[dict[int, tuple[int, float, float] | None], int]:
    """Times for passages the narrator reads somewhere else than the book prints them (a box read at the
    end of the chapter, say). Matching in order leaves such a passage without audio and its audio without
    text; here each run of paragraphs left over is looked for in the stretches of narration left over, and
    placed only if almost all its words are there. A chapter matched cleanly has no such runs: nothing
    changes. Returns {sentence id: (file, start, end)} for the passages placed, and how many passages
    were left over but not found."""
    book: list[tuple[str, int]] = []
    for i, s in enumerate(sents):
        book += [(w, i) for w, _ in norm_words(s.text)]
    heard_tok: list[tuple[str, Word]] = []
    for hw in heard:
        heard_tok += [(w, hw) for w, _ in norm_words(hw.w)]
    if not book or not heard_tok:
        return {}, 0
    sm = difflib.SequenceMatcher(None, [w for w, _ in book], [w for w, _ in heard_tok], autojunk=False)
    book_hit, heard_hit = [False] * len(book), [False] * len(heard_tok)
    for a, b, size in sm.get_matching_blocks():
        if size >= _STRAY:
            book_hit[a:a + size] = [True] * size
            heard_hit[b:b + size] = [True] * size

    # paragraphs whose words weren't heard in order, in runs
    paras: dict[int, list[int]] = {}
    for k, (_, i) in enumerate(book):
        paras.setdefault(sents[i].para, []).append(k)
    order = list(dict.fromkeys(s.para for s in sents))
    runs, cur = [], []
    for p in order:
        ks = paras.get(p, [])
        if ks and sum(book_hit[k] for k in ks) < 0.3 * len(ks):
            cur.append(p)
        elif ks:
            if cur:
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    runs = [r for r in runs if sum(len(paras[p]) for p in r) >= MOVED_WORDS]
    if not runs:
        return {}, 0

    # stretches of narration nothing was matched to
    left: list[tuple[int, int]] = []
    j = 0
    while j < len(heard_tok):
        if heard_hit[j]:
            j += 1
            continue
        k = j
        while k < len(heard_tok) and not heard_hit[k]:
            k += 1
        if k - j >= MOVED_WORDS * MOVED_SHARE:
            left.append((j, k))
        j = k

    out: dict[int, tuple[int, float, float] | None] = {}
    missed = 0
    for run in runs:
        ids = [i for i, s in enumerate(sents) if s.para in run]
        words = [book[k][0] for p in run for k in paras[p]]
        best, where = 0.0, None
        for j, k in left:
            got = [w for w, _ in heard_tok[j:k]]
            m = difflib.SequenceMatcher(None, words, got, autojunk=False)
            blocks = [b for b in m.get_matching_blocks() if b.size >= _STRAY]
            share = sum(b.size for b in blocks) / len(words)
            if share > best:
                # just the part of the stretch where it's read (two boxes can be read one after the other)
                best, where = share, (max(j, j + blocks[0].b - 10), min(k, j + blocks[-1].b + blocks[-1].size + 10))
        if best < MOVED_SHARE or where is None:
            missed += 1
            continue
        j, k = where
        stretch = list({id(w): w for _, w in heard_tok[j:k]}.values())     # each heard word once
        run_sents = [sents[i] for i in ids]
        for i, t in zip(ids, rough_times(run_sents, stretch)):
            out[sents[i].id] = t                   # None: not heard (its in-order guess would be wrong)
    return out, missed


def match_rate(sents: list[Sent], heard: list[Word]) -> float:
    book = [w for s in sents for w, _ in norm_words(s.text)]
    got = [w for hw in heard for w, _ in norm_words(hw.w)]
    sm = difflib.SequenceMatcher(None, book, got, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / max(1, len(book))


# ------------------------------------------------------------------ forced alignment

CTC_MODEL = "facebook/wav2vec2-base-960h"
FRAME = 320 / SR                     # wav2vec2 output stride: 20 ms


class CtcAligner:
    def __init__(self):
        import torch
        from transformers import AutoModelForCTC, Wav2Vec2Processor
        self.torch = torch
        self.model = AutoModelForCTC.from_pretrained(CTC_MODEL).eval()
        self.processor = Wav2Vec2Processor.from_pretrained(CTC_MODEL)
        vocab = self.processor.tokenizer.get_vocab()
        self.vocab = {k.upper(): v for k, v in vocab.items()}
        self.blank = self.processor.tokenizer.pad_token_id
        self.sep = vocab.get("|")
        self.star = len(vocab)                       # wildcard column appended to emissions

    def _targets(self, words: list[str]) -> tuple[list[int], list[tuple[int, int]]]:
        """Token ids for '* w1 | w2 ... *' and each word's (first, last) target index."""
        ids, spans = [self.star], []
        for n, w in enumerate(words):
            chars = [self.vocab[c] for c in w.upper() if c in self.vocab and c != "|"]
            if not chars:
                spans.append((-1, -1))
                continue
            if n:
                ids.append(self.sep)
            spans.append((len(ids), len(ids) + len(chars) - 1))
            ids += chars
        ids.append(self.star)
        return ids, spans

    def word_times(self, audio: np.ndarray, words: list[str], offset: float) -> list[tuple[float, float] | None]:
        torch = self.torch
        import torchaudio.functional as F
        with torch.inference_mode():
            x = self.processor(audio, sampling_rate=SR, return_tensors="pt").input_values
            logits = self.model(x).logits
            em = torch.log_softmax(logits, dim=-1)
        em = torch.cat([em, torch.zeros((1, em.size(1), 1))], dim=2)
        ids, spans = self._targets(words)
        if em.size(1) < len(ids) * 2:
            return [None] * len(words)
        targets = torch.tensor([ids], dtype=torch.int32)
        path, scores = F.forced_align(em, targets, blank=self.blank)
        token_spans = F.merge_tokens(path[0], scores[0].exp(), blank=self.blank)
        out = []
        for a, b in spans:
            if a < 0 or b >= len(token_spans):
                out.append(None)
            else:
                out.append((offset + token_spans[a].start * FRAME, offset + token_spans[b].end * FRAME))
        return out

    def boundary(self, path: Path, file: int, left: Sent, right: Sent,
                 rough_left: tuple, rough_right: tuple) -> tuple[float, float, list[tuple[float, float]]]:
        """Precise end of `left`'s last word and start of `right`'s first word, plus the pauses nearby."""
        t0 = max(0.0, rough_left[1] - 1.0)
        t1 = rough_right[2] + 1.0
        if t1 - t0 > 60:                               # very long sentences: just their facing halves
            t0 = max(t0, rough_left[2] - 20)
            t1 = min(t1, rough_right[1] + 20)
        audio = decode(path, t0, t1)
        lw = [w for w, _ in norm_words(left.text)]
        rw = [w for w, _ in norm_words(right.text)]
        if t0 > rough_left[1] - 0.5:                    # window cut into the left sentence: align its tail only
            lw = lw[-max(3, len(lw) // 2):]
        if t1 < rough_right[2] + 0.5:
            rw = rw[:max(3, len(rw) // 2)]
        times = self.word_times(audio, lw + rw, t0)
        left_end = next((t[1] for t in reversed(times[:len(lw)]) if t), rough_left[2])
        right_start = next((t[0] for t in times[len(lw):] if t), rough_right[1])
        return left_end, right_start, pauses(audio, t0)


def cut_between(left_end: float, right_start: float, gaps: list[tuple[float, float]],
                keep: float = 0.30) -> tuple[float, float]:
    """Where to stop before a cut and where to resume after one, inside the narrator's pause.

    Returns (stop, resume): keep up to `keep` s of pause after the last kept word,
    and up to `keep` s before the next kept word.
    """
    lo, hi = min(left_end, right_start), max(left_end, right_start)
    near = [g for g in gaps if g[1] > lo - 0.15 and g[0] < hi + 0.15]
    if near:
        g = max(near, key=lambda g: g[1] - g[0])
        return min(g[1], g[0] + keep), max(g[0], g[1] - keep)
    mid = (left_end + right_start) / 2
    return max(left_end, mid), min(right_start, mid)
