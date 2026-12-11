"""How a nonfiction summary is written (a novel's recap is always plain): plainly, in the manner of its book, or simpler than it.

Matching the book: Claude writes a short style guide from passages of it (saved, so it's made once), and the
guide and passages go with the requests that write the summary. Nothing is added for the plain style, so
what was written plainly stays up to date.
"""
from __future__ import annotations

import re
from typing import Callable

from .textprep import Sent, plain, word_count

STYLES = {"plain": "Plain: clear, direct prose", "match": "Match the book: its level, tone and way of explaining",
          "simpler": "Simpler than the book: everyday words, terms explained"}
NOT_TYPICAL = re.compile(r"glossar|acknowledg|appendi|prologue|epilogue|author|preface|foreword|timeline|chronolog", re.I)
PASSAGE_WORDS, PASSAGES = 260, 5

GUIDE_PROMPT = """Below are passages from one nonfiction book. Write a style guide for someone summarizing the book, so the summary
reads at the same level and in the same manner without imitating the author's personality.

Cover, in 150-220 words of short imperative notes: reading level and vocabulary; sentence length and rhythm; tone and
formality; how ideas are introduced, argued and made concrete; how evidence, numbers and technical terms are
handled; use of analogy, questions or humor; what to avoid overdoing. Describe only what's in the passages, and only their manner: name no
people, places or events from them. Reply with the notes only.

{passages}"""
MATCH = """
STYLE: write your prose to match the book's reading level, tone and way of explaining, following this guide.
{guide}
Samples of the book's prose, for manner only (don't use their content or their wording):
{passages}
Limits on the matching: stay in the third person; never write as the author ("I", "we" for the author's own acts).
Invent no jokes, anecdotes, examples, images or opinions that aren't in the notes. Don't reuse the book's phrases: no
run of six or more words from the samples, notes or passages. Say early what the concept is, even if you open with an
example. Where the style and clarity pull apart, choose clarity; the style is no reason to leave out ideas.
"""
SIMPLER = """
STYLE: write more simply than the book, for a bright reader new to the subject. Everyday words; sentences mostly under
18 words; one step at a time. Explain each technical term in a few words when it first comes up, and prefer a concrete
case from the notes to an abstract statement. Keep every idea, number, name and hedge you would otherwise include:
simpler wording, not less content, and never talking down.
"""


def _passage(sents: list[Sent], where: float) -> str:
    body = [s for s in sents if s.kind == "text"]
    i = int(len(body) * where)
    while i and body[i].para == body[i - 1].para:
        i -= 1
    out, n = [], 0
    for s in body[i:]:
        out.append(plain(s.text))
        n += word_count(out[-1])
        if n >= PASSAGE_WORDS:
            break
    return " ".join(out)


def passages(chapters: list[tuple[str, list[Sent]]], title_of: dict[str, str]) -> list[str]:
    """Typical passages from across a nonfiction book."""
    size = lambda body: sum(word_count(plain(s.text)) for s in body)
    good = [b for stem, b in chapters if not NOT_TYPICAL.search(title_of.get(stem, "")) and size(b) > 2000] \
        or [b for _, b in chapters]
    places = [0.02, 0.3, 0.55, 0.7, 0.4]
    return [_passage(good[round(k * (len(good) - 1) / (PASSAGES - 1))], places[k]) for k in range(PASSAGES)]


def instructions(style: str, samples: Callable[[], list[str]], saved: Callable, write: Callable,
                 ask: Callable[[str], str]) -> str:
    """What to add to the writing requests. saved(key) and write(key, guide) keep the guide; ask makes it."""
    if style == "simpler":
        return SIMPLER
    if style != "match":
        return ""
    block = "\n\n".join(samples())
    prompt = GUIDE_PROMPT.format(passages=block)
    guide = saved(prompt)
    if guide is None:
        guide = ask(prompt).strip()
        write(prompt, guide)
    return MATCH.format(guide=guide, passages=block)


def copied(text: str, book_words: set[tuple[str, ...]], n: int) -> list[str]:
    """Runs of n words a text shares with the book."""
    w = re.findall(r"\w+", plain(text).lower())
    out, i = [], 0
    while i <= len(w) - n:
        if tuple(w[i:i + n]) in book_words:
            out.append(" ".join(w[i:i + n]))
            i += n
        else:
            i += 1
    return out


def runs(text: str, n: int) -> set[tuple[str, ...]]:
    w = re.findall(r"\w+", plain(text).lower())
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
