"""Shared setup for the alignment comparison: test chapters, audio clips, spoken text, sentences."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from num2words import num2words

BOOK = Path(r"Z:\audio\audiobooks_abridged\The Collision - Eric C. So")
M4B = next(BOOK.glob("*.m4b"))
OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)

# EPUB chapter file -> M4B chapter titles that cover it (Chapter 1's file starts with the "Part 1" heading)
TESTS = {
    "intro": ("03 Introduction.md", ["Introduction"]),
    "ch1": ("04 Chapter 1 The Collision.md", ["Part 1: Why Is AI Alluring?", "Chapter 1: The Collision"]),
}


def m4b_chapters() -> list[dict]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(M4B)],
                         capture_output=True, text=True, encoding="utf-8").stdout
    return json.loads(out)["chapters"]


def audio_range(titles: list[str]) -> tuple[float, float]:
    chs = [c for c in m4b_chapters() if c["tags"]["title"] in titles]
    return float(chs[0]["start_time"]), float(chs[-1]["end_time"])


def clip(name: str) -> tuple[Path, float]:
    """16 kHz mono WAV of a test chapter's audio, and its offset in the book."""
    start, end = audio_range(TESTS[name][1])
    wav = OUT / f"{name}.wav"
    if not wav.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", str(M4B),
                        "-ac", "1", "-ar", "16000", str(wav)], check=True)
    return wav, start


# ------------------------------------------------------------------ text

FOOTNOTE_RE = re.compile(r"(?<=[A-Za-z.,!?:;”\"’')])\d{1,3}(?=\s|$)")


def spoken_text(md: str) -> str:
    """Chapter Markdown -> what the narrator reads: no markup, no footnote numbers."""
    lines = []
    for line in md.splitlines():
        if re.match(r"^#{1,6}\s+", line):
            line = re.sub(r"^#{1,6}\s+", "", line) + "\n"   # headings are their own paragraph
        line = re.sub(r"\[IMAGE:[^\]]*\]", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        line = line.replace("**", "").replace("*", "")
        line = re.sub(r"(?<!\w)_|_(?!\w)", "", line)
        line = FOOTNOTE_RE.sub("", line)
        lines.append(line.strip())
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@dataclass
class Sentence:
    id: int
    para: int
    start: int   # char span in the spoken text
    end: int
    text: str


def sentences(text: str) -> list[Sentence]:
    from nltk.tokenize.punkt import PunktTokenizer
    try:
        tok = PunktTokenizer("english")
    except LookupError:
        import nltk
        nltk.download("punkt_tab", quiet=True)
        tok = PunktTokenizer("english")
    out = []
    for p, m in enumerate(re.finditer(r"[^\n]+(?:\n(?!\n)[^\n]+)*", text)):
        for s, e in tok.span_tokenize(m.group()):
            s, e = m.start() + s, m.start() + e
            if out and out[-1].para == p and not re.search(r"\w", text[s:e]):
                # ". . ." gets split into one-dot "sentences"; fold them into the one before
                out[-1].end, out[-1].text = e, text[out[-1].start:e]
                continue
            out.append(Sentence(len(out), p, s, e, text[s:e]))
    return out


def chapter_text(name: str) -> tuple[str, list[Sentence]]:
    md = (BOOK / "chapters" / TESTS[name][0]).read_text(encoding="utf-8")
    text = spoken_text(md)
    return text, sentences(text)


def _number_words(tok: str) -> str:
    m = re.fullmatch(r"(\d+)(st|nd|rd|th|s)?", tok)
    if not m:
        return tok
    n = int(m.group(1))
    if m.group(2) in ("st", "nd", "rd", "th"):
        return num2words(n, to="ordinal")
    if 1100 <= n <= 2099 and m.group(2) in (None, "s"):
        words = num2words(n, to="year")
    else:
        words = num2words(n)
    return words + ("s" if m.group(2) == "s" else "")


def norm_tokens(text: str) -> list[tuple[str, int]]:
    """Normalized words with the char offset of the word they came from (numbers spelled out)."""
    out = []
    for m in re.finditer(r"\S+", text):
        raw = m.group().lower().replace("’", "'").replace("%", " percent")
        raw = re.sub(r"(\d),(\d)", r"\1\2", raw)
        for part in re.split(r"[-–—/\s]+", raw):
            part = re.sub(r"[^\w']", "", part).strip("'")
            if not part:
                continue
            for w in re.split(r"[\s-]+", _number_words(part)):
                w = re.sub(r"[^\w']", "", w)
                if w:
                    out.append((w, m.start()))
    return out


def save(name: str, method: str, rows: list[dict], meta: dict) -> Path:
    path = OUT / f"{name}.{method}.json"
    path.write_text(json.dumps({"meta": meta, "sentences": rows}, indent=1), encoding="utf-8")
    return path
