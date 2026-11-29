"""Compare sentence timings from the methods.

Without hand-made ground truth we use two checks:
  * agreement: how far apart the methods put each sentence's start and end
  * pauses: a good boundary between two sentences falls in the narrator's pause.
    For each boundary we take the midpoint between sentence i's end and i+1's start
    and check whether it lies in a real silence (from the audio's energy).

    uv run python compare.py intro whisper-base.en ea-wav2vec2-base-960h ...
"""
from __future__ import annotations

import json
import statistics as st
import sys
import wave

import numpy as np

from common import OUT, clip

FRAME = 0.01   # seconds


def energy_db(name: str) -> np.ndarray:
    wav, _ = clip(name)
    with wave.open(str(wav)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    n = int(16000 * FRAME)
    frames = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)


def silences(db: np.ndarray, min_len: float = 0.12) -> list[tuple[float, float]]:
    """Pauses: runs of frames well below the speech level."""
    speech_level = np.percentile(db, 90)
    quiet = db < speech_level - 30
    out, start = [], None
    for i, q in enumerate(np.append(quiet, False)):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * FRAME >= min_len:
                out.append((start * FRAME, i * FRAME))
            start = None
    return out


def load(name: str, method: str) -> dict:
    return json.loads((OUT / f"{name}.{method}.json").read_text(encoding="utf-8"))


def boundary_stats(rows: list[dict], pauses: list[tuple[float, float]]) -> dict:
    starts = np.array([p[0] for p in pauses])
    ends = np.array([p[1] for p in pauses])
    inside, near, dists, overlaps = 0, 0, [], 0
    total = 0
    for a, b in zip(rows, rows[1:]):
        if a["end"] is None or b["start"] is None:
            continue
        total += 1
        if a["end"] > b["start"] + 0.05:
            overlaps += 1
        mid = (a["end"] + b["start"]) / 2
        k = np.searchsorted(starts, mid) - 1
        if k >= 0 and starts[k] <= mid <= ends[k]:
            inside += 1
            dists.append(0.0)
            continue
        d = min([abs(mid - ends[k]) if k >= 0 else 9e9] +
                [abs(starts[k + 1] - mid) if k + 1 < len(starts) else 9e9])
        dists.append(d)
        near += d <= 0.25
    return {"boundaries": total, "in_pause": inside / total, "within_0.25s": (inside + near) / total,
            "median_miss_s": st.median([d for d in dists if d > 0] or [0]),
            "worst_s": max(dists), "overlaps": overlaps}


def agreement(a: list[dict], b: list[dict]) -> dict:
    ds, de = [], []
    for x, y in zip(a, b):
        if None in (x["start"], y["start"], x["end"], y["end"]):
            continue
        ds.append(abs(x["start"] - y["start"]))
        de.append(abs(x["end"] - y["end"]))
    pct = lambda v, q: float(np.percentile(v, q))
    return {"n": len(ds), "start_median": st.median(ds), "start_p90": pct(ds, 90),
            "end_median": st.median(de), "end_p90": pct(de, 90),
            "over_1s": sum(1 for s, e in zip(ds, de) if max(s, e) > 1.0)}


if __name__ == "__main__":
    name, methods = sys.argv[1], sys.argv[2:]
    pauses = silences(energy_db(name))
    print(f"{name}: {len(pauses)} pauses found in the audio")
    data = {m: load(name, m) for m in methods}
    for m, d in data.items():
        meta = d["meta"]
        speed = meta["audio_seconds"] / meta["seconds"]
        print(f"\n{m}: {speed:.1f}x realtime" +
              (f", {meta['word_match']:.1%} words matched" if "word_match" in meta else ""))
        missing = sum(1 for r in d["sentences"] if r["start"] is None)
        if missing:
            print(f"  {missing} sentences got no timing")
        for k, v in boundary_stats(d["sentences"], pauses).items():
            print(f"  {k:14} {v:.3f}" if isinstance(v, float) else f"  {k:14} {v}")
    for i, a in enumerate(methods):
        for b in methods[i + 1:]:
            print(f"\n{a} vs {b}:")
            for k, v in agreement(data[a]["sentences"], data[b]["sentences"]).items():
                print(f"  {k:14} {v:.3f}" if isinstance(v, float) else f"  {k:14} {v}")
