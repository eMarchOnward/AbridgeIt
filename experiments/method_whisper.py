"""Method A: faster-whisper word timestamps, matched to the EPUB text with a word-sequence diff.

    uv run python method_whisper.py intro [model]
"""
from __future__ import annotations

import difflib
import json
import sys
import time

from common import OUT, TESTS, chapter_text, clip, norm_tokens, save


def transcribe(name: str, model_name: str) -> tuple[list[dict], float]:
    cache = OUT / f"{name}.whisper-{model_name}.words.json"
    if cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        return data["words"], data["seconds"]
    from faster_whisper import WhisperModel
    wav, _ = clip(name)
    t0 = time.time()
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model.transcribe(str(wav), language="en", word_timestamps=True, beam_size=1,
                                   condition_on_previous_text=False, vad_filter=False)
    words = [{"w": w.word, "s": w.start, "e": w.end, "p": w.probability}
             for seg in segments for w in seg.words]
    secs = time.time() - t0
    cache.write_text(json.dumps({"words": words, "seconds": secs}), encoding="utf-8")
    return words, secs


def match(name: str, words: list[dict]):
    text, sents = chapter_text(name)
    book = norm_tokens(text)                         # (token, char offset)
    heard, heard_t = [], []
    for w in words:
        for tok, _ in norm_tokens(w["w"]):
            heard.append(tok)
            heard_t.append((w["s"], w["e"]))
    sm = difflib.SequenceMatcher(None, [t for t, _ in book], heard, autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(book)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            times[a + k] = heard_t[b + k]

    rows = []
    for s in sents:
        idx = [i for i, (_, off) in enumerate(book) if s.start <= off < s.end]
        hit = [times[i] for i in idx if times[i]]
        rows.append({
            "id": s.id, "para": s.para, "text": s.text,
            "start": hit[0][0] if hit else None,
            "end": hit[-1][1] if hit else None,
            "matched": round(len(hit) / len(idx), 3) if idx else 0,
            "first_word_matched": bool(idx and times[idx[0]]),
            "last_word_matched": bool(idx and times[idx[-1]]),
        })
    matched = sum(1 for t in times if t) / len(times)
    return rows, matched, len(book), len(heard)


if __name__ == "__main__":
    name = sys.argv[1]
    model_name = sys.argv[2] if len(sys.argv) > 2 else "base.en"
    words, secs = transcribe(name, model_name)
    rows, matched, n_book, n_heard = match(name, words)
    wav, _ = clip(name)
    audio_s = wav.stat().st_size / 32000
    path = save(name, f"whisper-{model_name}", rows,
                {"seconds": secs, "audio_seconds": audio_s, "book_words": n_book,
                 "heard_words": n_heard, "word_match": matched})
    print(f"{name} whisper {model_name}: {secs:.0f}s for {audio_s:.0f}s audio "
          f"({audio_s / secs:.1f}x realtime); {matched:.1%} of book words matched "
          f"({n_book} book / {n_heard} heard) -> {path.name}")
