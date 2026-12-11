"""Abridgment styles: how much to stay with the author's words vs summarize, as rules Claude is
given and the plan checker enforces.

    min_run           shortest kept stretch, in sentences, unless it's a whole paragraph
    summarize_below   a paragraph keeping less than this share of its sentences should be cut
                      whole and summarized in a bridge instead of picked apart
    bridge_min_words  cuts longer than this need a bridge
    bridge_max        most sentences in one bridge
"""
from __future__ import annotations

from dataclasses import dataclass

DEFAULT_STYLE = "Balanced"


@dataclass(frozen=True)
class Style:
    name: str
    min_run: int
    summarize_below: float
    bridge_min_words: int
    bridge_max: int
    description: str
    guidance: str


STYLES: dict[str, Style] = {s.name: s for s in [
    Style("Faithful", 3, 0.20, 300, 2,
          "Almost all original text; few, short bridges.",
          "Stay with the author's words. Cut whole paragraphs and longer passages rather than trimming "
          "sentences here and there. Use bridges sparingly, only for substantial cuts."),
    Style("Balanced", 2, 0.35, 150, 3,
          "Mostly original text; thinned passages become short summaries.",
          "Keep the author's words for the core material. Where a passage would only survive as scattered "
          "sentences, cut it whole and summarize it in a bridge instead."),
    Style("Condensed", 3, 0.50, 80, 3,
          "Bigger cuts with more summaries; keeps only the strongest passages verbatim.",
          "Keep only the strongest passages in the author's words, as whole paragraphs. Summarize most other "
          "material in bridges, so the reader still gets the full line of argument or story."),
]}

GENRES = ("nonfiction", "fiction")
DEFAULT_GENRE = "nonfiction"


@dataclass(frozen=True)
class Genre:
    keep: str           # WHAT TO KEEP bullets
    dangling: str       # examples of openings that point back at cut text
    bridges: str        # extra BRIDGES bullets
    voice_author: str   # bridge voice "author"
    voice_plain: str    # bridge voice "plain"
    book_pass: str      # how the whole-book pass should weigh chapters


GENRE_TEXT: dict[str, Genre] = {
    "nonfiction": Genre(
        keep="""- Keep the heading(s), the chapter's main claim and its line of argument, the evidence that carries
  each point, definitions and frameworks that later chapters rely on, and the chapter's conclusion.
- For each point, keep the one example or story that illustrates it best, whole. Cut the second and
  third examples of the same point.
- Cut restatements of a point already made, previews ("In this chapter I will…") and recaps of earlier
  chapters, long biographical or scene-setting colour, asides, and study details beyond what the reader
  needs to trust the finding.""",
        dangling='"But the answer…", "This…", "These findings…", "As mentioned…", "He…"',
        bridges="""- Say what the cut part argued or showed, including the result of any study or example it described
  ("The author describes a 2019 study of hospital staff, which found …"). Keep names and figures
  that later text refers to.
- Refer to the author as "the author" (repeat it rather than using a pronoun), unless the book itself
  makes clear how the author refers to themself.""",
        voice_author='Write bridges as a narrator describing the book, e.g. "The author describes how …".',
        voice_plain="Write bridges as a plain, neutral summary of what is argued or shown, without mentioning "
                    "the author.",
        book_pass="Keep more of chapters that set up the framework, carry the core argument, or conclude; less "
                  "of chapters that repeat earlier points or are mostly anecdote and illustration.",
    ),
    "fiction": Genre(
        keep="""- Keep the heading(s), the scenes that move the plot, reveal character or set up later events, and
  the chapter's ending.
- Cut between scenes rather than inside them. Keep or cut a conversation as a whole; never keep half
  of an exchange.
- Cut extended description, minor beats of subplots, repeated inner reflection, and transitional
  passages.""",
        dangling='"She…", "Then…", "\'No,\' he said.", "The next morning…" (pointing back at a cut scene)',
        bridges="""- Say what happens in the cut part, using the characters' names. Don't reveal anything the story
  hasn't revealed yet, and don't interpret themes.""",
        voice_author='Write bridges as a narrator summarizing the story, e.g. "Over the next week, Ellen …".',
        voice_plain="Write bridges as a plain, neutral summary of what happens.",
        book_pass="Keep more of chapters that carry the main plot, turning points and the ending; less of "
                  "chapters that are mostly description, subplot or transition.",
    ),
}


def genre(name: str) -> Genre:
    return GENRE_TEXT.get(name, GENRE_TEXT[DEFAULT_GENRE])


def voice(genre_name: str, voice_name: str) -> str:
    g = genre(genre_name)
    return g.voice_plain if voice_name == "plain" else g.voice_author


def get(name: str) -> Style:
    return STYLES.get(name, STYLES[DEFAULT_STYLE])
