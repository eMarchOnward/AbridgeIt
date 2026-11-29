"""End-to-end sample: AI abridgment plan -> abridged Markdown + cut/stitched audio.

    uv run python abridge_sample.py intro ea-wav2vec2-base-960h 50

The AI only chooses sentence IDs to keep and writes bridge text; kept text is never rewritten.
Cuts are snapped into the narrator's pauses; joins get short fades.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

from common import M4B, OUT, audio_range, chapter_text, TESTS
from compare import energy_db, load, silences

SR = 44100
FADE = 0.015        # seconds of fade at each cut
PAUSE_KEEP = 0.30   # max seconds of the original pause kept on each side of a cut

PROMPT = """You are abridging one chapter of a nonfiction book to about {pct}% of its length.
The chapter is below as paragraphs [P#] of numbered sentences (S#).

Choose which sentences to KEEP. Rules:
- Keep whole sentences exactly as they are; never rewrite them. Only choose IDs.
- Aim for {target} words kept (the chapter has {total}). Stay within 5% of that.
- Prefer keeping long contiguous runs and whole paragraphs; avoid choppy single-sentence gaps.
- Keep the chapter heading, the core argument, key examples and the chapter's ending.
- Cut digressions, repeated points, secondary examples and extended asides.
- A kept sentence must still make sense after the cut (no dangling "This", "As I said above").

Where a cut removes something a reader would miss, add a BRIDGE: one or two short sentences,
in plain present-tense summary voice, saying what was skipped (e.g. "The author recounts how ...").
Not every cut needs one; skip bridges for small cuts.

Reply with JSON only, no prose, in this form:
{{"keep": [[first_id, last_id], ...], "bridges": [{{"after": sentence_id, "text": "..."}}]}}
"after" is the last kept sentence before the cut (use -1 for a cut at the very start).

{chapter}
"""


def claude(prompt: str) -> str:
    env = {k: v for k, v in os.environ.items() if not (k.startswith("ANTHROPIC_") or k.startswith("CLAUDE"))}
    r = subprocess.run(["claude", "-p", "--tools", "", "--output-format", "json", "--no-session-persistence"],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", env=env,
                       cwd=tempfile.gettempdir())
    data = json.loads(r.stdout)
    if data.get("is_error"):
        raise RuntimeError(data.get("result"))
    return data["result"]


def words(s: str) -> int:
    return len(re.findall(r"[\w'’-]+", s))


def make_plan(name: str, pct: int, sents) -> dict:
    path = OUT / f"{name}.plan{pct}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    total = sum(words(s.text) for s in sents)
    paras, cur = [], None
    for s in sents:
        if s.para != cur:
            paras.append(f"\n[P{s.para}]")
            cur = s.para
        paras.append(f"(S{s.id}) {s.text.strip()}")
    prompt = PROMPT.format(pct=pct, target=round(total * pct / 100), total=total, chapter="\n".join(paras))
    reply = claude(prompt)
    plan = json.loads(re.search(r"\{.*\}", reply, re.S).group())
    path.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return plan


def kept_ids(plan: dict, n: int) -> list[int]:
    keep = set()
    for a, b in plan["keep"]:
        keep.update(range(max(0, a), min(n - 1, b) + 1))
    return sorted(keep)


def runs(ids: list[int]) -> list[tuple[int, int]]:
    out = []
    for i in ids:
        if out and i == out[-1][1] + 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def render_text(name: str, sents, plan: dict, pct: int) -> Path:
    ids = set(kept_ids(plan, len(sents)))
    bridges = {b["after"]: b["text"] for b in plan.get("bridges", [])}
    lines, para, buf = [], None, []

    def flush():
        if buf:
            lines.append(" ".join(buf))
            buf.clear()

    if -1 in bridges:
        lines.append(f"> *{bridges[-1]}*")
    for s in sents:
        if s.id in ids:
            if s.para != para:
                flush()
                para = s.para
            buf.append(s.text.strip())
        if s.id in bridges and s.id >= 0:
            flush()
            lines.append(f"> *{bridges[s.id]}*")
            para = None
    flush()
    path = OUT / f"{name}.abridged{pct}.md"
    path.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return path


def cut_points(rows, pauses, first: int, last: int) -> tuple[float, float]:
    """Start/end (seconds in the chapter clip) for kept sentences first..last, snapped into pauses."""
    S = np.array([p[0] for p in pauses])
    E = np.array([p[1] for p in pauses])

    def pause_near(t: float, window: float = 0.6):
        k = np.searchsorted(S, t) - 1
        cands = [j for j in (k, k + 1) if 0 <= j < len(S)]
        best = min(cands, key=lambda j: 0 if S[j] <= t <= E[j] else min(abs(t - S[j]), abs(t - E[j])))
        dist = 0 if S[best] <= t <= E[best] else min(abs(t - S[best]), abs(t - E[best]))
        return (S[best], E[best]) if dist <= window else None

    start = rows[first]["start"]
    prev_end = rows[first - 1]["end"] if first > 0 else None
    p = pause_near((start + prev_end) / 2 if prev_end else start - 0.1)
    if p:
        start = max(p[0], p[1] - PAUSE_KEEP)

    end = rows[last]["end"]
    next_start = rows[last + 1]["start"] if last + 1 < len(rows) else None
    p = pause_near((end + next_start) / 2 if next_start else end + 0.1)
    if p:
        end = min(p[1], p[0] + PAUSE_KEEP)
    return start, end


def render_audio(name: str, rows, plan: dict, pct: int) -> tuple[Path, float, float]:
    clip_start, clip_end = audio_range(TESTS[name][1])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(clip_start), "-to", str(clip_end), "-i", str(M4B),
                          "-ac", "2", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2).astype(np.float32)
    pauses = silences(energy_db(name))
    fade = int(FADE * SR)
    ramp = np.linspace(0, 1, fade)[:, None]
    pieces = []
    for a, b in runs(kept_ids(plan, len(rows))):
        s, e = cut_points(rows, pauses, a, b)
        seg = audio[int(s * SR): int(e * SR)].copy()
        seg[:fade] *= ramp
        seg[-fade:] *= ramp[::-1]
        pieces.append(seg)
    out = np.concatenate(pieces).astype(np.int16)
    wav = OUT / f"{name}.abridged{pct}.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out.tobytes())
    m4a = wav.with_suffix(".m4a")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-c:a", "aac", "-b:a", "128k", str(m4a)],
                   check=True)
    wav.unlink()
    return m4a, len(out) / SR, clip_end - clip_start


if __name__ == "__main__":
    name, method, pct = sys.argv[1], sys.argv[2], int(sys.argv[3])
    text, sents = chapter_text(name)
    rows = load(name, method)["sentences"]
    plan = make_plan(name, pct, sents)
    ids = kept_ids(plan, len(sents))
    kept_w = sum(words(sents[i].text) for i in ids)
    total_w = sum(words(s.text) for s in sents)
    md = render_text(name, sents, plan, pct)
    m4a, new_len, old_len = render_audio(name, rows, plan, pct)
    print(f"kept {len(ids)}/{len(sents)} sentences in {len(runs(ids))} runs, "
          f"{kept_w}/{total_w} words ({kept_w / total_w:.0%}), {len(plan.get('bridges', []))} bridges")
    print(f"audio {old_len / 60:.1f} min -> {new_len / 60:.1f} min ({new_len / old_len:.0%})")
    print(md)
    print(m4a)
