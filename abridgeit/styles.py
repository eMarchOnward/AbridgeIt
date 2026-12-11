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


# Kinds of nonfiction, which keep different things: what drives the book decides what can go. "general" is the
# nonfiction guidance above, for any book. Older prompts are kept in prompt_backups/.
_AUTHOR = """- Refer to the author as "the author" (repeat it rather than using a pronoun), unless the book itself
  makes clear how the author refers to themself."""
_NF = GENRE_TEXT["nonfiction"]

NONFICTION_TYPES: dict[str, tuple[str, str]] = {
    "general": ("General", "The all-round nonfiction guidance: the chapter's argument and its best evidence "
                           "stay; repeated examples, previews, recaps and colour go."),
    "argument": ("Ideas and argument", "Popular science, economics, politics, big-idea books: every step of the "
                                       "argument stays, in order, with the evidence that carries it; extra "
                                       "examples and restatements go."),
    "history": ("Narrative history and biography", "History told as a story, and lives: the story itself is the "
                                                   "substance, so its scenes, people and turning points stay; "
                                                   "digressions, lists and side episodes go."),
    "memoir": ("Memoir and essays", "Personal and literary nonfiction, where the writing is much of the point: "
                                    "whole episodes stay or go, and what stays is never thinned."),
    "practical": ("Practical and self-help", "How-to, self-help, business advice: every method, step and exercise "
                                             "stays, with why it works; testimonials, backstory and pep talks go."),
}

TYPE_TEXT: dict[str, Genre] = {
    "argument": Genre(
        keep="""- Keep the heading(s), the chapter's main claim and each step of the argument that leads to it, in
  order: someone reading only the abridgment should be able to follow how the author gets from the
  premises to the conclusion. Keep the chapter's conclusion.
- Keep the evidence that carries each step (the key study, figure or case), with enough of its detail to
  be believed. Keep definitions, frameworks and terms the author coins that later chapters rely on.
- Keep the author's answer to an objection when it moves the argument on; cut one that only restates it.
- For each point, keep the one example that illustrates it best, whole. Cut the second and third examples
  of the same point, restatements, previews ("In this chapter I will…") and recaps of earlier chapters,
  long biographical or scene-setting colour, asides, and study details beyond what the reader needs to
  trust the finding.""",
        dangling=_NF.dangling,
        bridges="""- Say what the cut part argued or showed, including the result of any study or example it described
  ("The author describes a 2019 study of hospital staff, which found …"). If a cut removes a step of the
  argument, the bridge states that step as a claim, so the chain stays unbroken. Keep names and figures
  that later text refers to.
""" + _AUTHOR,
        voice_author=_NF.voice_author,
        voice_plain=_NF.voice_plain,
        book_pass="Keep more of chapters that set up the framework, carry the core argument, or conclude; less "
                  "of chapters that apply it to further cases, repeat earlier points, or are mostly anecdote.",
    ),
    "history": Genre(
        keep="""- Keep the heading(s) and the story the chapter tells: the main events in order, who did what, and the
  causes and consequences the author draws from them.
- Keep the scenes the author builds. In narrative history and biography the stories are the substance,
  not illustrations of a point, so a scene that carries the narrative stays whole, with its people and
  setting. Keep the passages where the author steps back to say what the events meant.
- Keep the people the story follows and the places it returns to, above all where they are introduced.
- Cut digressions from the main thread, side episodes, campaigns and journeys the story doesn't build on,
  lists (of names, goods, titles, dates of reigns), long quotations from sources where the author's own
  telling says the same, debates among historians, and description of buildings, objects or landscapes
  beyond what sets the scene.""",
        dangling='"He…", "The following year…", "After the siege…", "This…", "As we have seen…"',
        bridges="""- Say what happens or is shown in the cut part, keeping the thread of the story: who, what, where
  and roughly when. Keep the dates, rulers and places that later text refers to.
""" + _AUTHOR,
        voice_author='Write bridges as a narrator describing the book, e.g. "The author describes how …", or, for '
                     'events, simply say what happened: "Over the next decade, the Kushans …".',
        voice_plain="Write bridges as a plain, neutral account of what happens or is shown, without mentioning "
                    "the author.",
        book_pass="Keep more of chapters that carry the main narrative, its turning points and its central "
                  "people; less of chapters that are mostly background, digression, historiography or a survey "
                  "of sources.",
    ),
    "memoir": Genre(
        keep="""- Keep the heading(s) and the episodes and reflections that carry the chapter, whole. In memoir and
  essays the writing itself is much of the point: keep fewer, longer stretches rather than many short
  ones, and never thin a passage down to its events.
- Keep the passages that open and close the chapter when they frame it, the moments of change or
  realisation, and the passages most characteristic of the author's voice.
- Cut whole episodes and digressions the chapter doesn't build on, rather than trimming inside the ones you
  keep: background the reader doesn't need, minor people and incidents, and reflection that returns to a
  point already made.""",
        dangling='"I…", "That summer…", "It…", "She never…", "Afterwards…"',
        bridges="""- Say briefly what happens, or what the author reflects on, in the cut part, keeping the people and
  places later text refers to. Don't interpret the author's feelings beyond what the text says.
""" + _AUTHOR,
        voice_author='Write bridges as a narrator describing the book, e.g. "The author recalls …".',
        voice_plain="Write bridges as a plain, neutral account of what happens or is reflected on, without "
                    "mentioning the author.",
        book_pass="Keep more of chapters that hold the book's central experiences, turning points and best "
                  "writing; less of chapters that are mostly background or minor episodes. These books lose "
                  "more than most by being cut thin: favour keeping more of fewer chapters.",
    ),
    "practical": Genre(
        keep="""- Keep the heading(s) and every method, step, framework, rule, exercise and checklist the chapter
  teaches, with the instructions needed to apply it, and its key warnings and exceptions.
- Keep the reason given for each method, briefly: the one study or case that shows why it works, and one
  example of it in use.
- Keep the chapter's own summary or list of takeaways if it has one: in a practical book it's useful, not
  repetition. Cut previews of what's coming.
- Cut further testimonials and success stories, the author's personal backstory, motivational passages and
  pep talks, restatements of what the book promises, and repeated encouragement.""",
        dangling=_NF.dangling,
        bridges="""- Say what the cut part taught or showed, and name any method, step or term it introduced that later
  text uses.
""" + _AUTHOR,
        voice_author=_NF.voice_author,
        voice_plain=_NF.voice_plain,
        book_pass="Keep more of chapters that teach methods, steps and tools; less of chapters that are mostly "
                  "motivation, backstory or testimonials.",
    ),
}


def genre(name: str, kind: str = "") -> Genre:
    """The guidance for a book: a novel's, or for nonfiction its type's (General if none is chosen)."""
    if name != "fiction" and kind in TYPE_TEXT:
        return TYPE_TEXT[kind]
    return GENRE_TEXT.get(name, GENRE_TEXT[DEFAULT_GENRE])


def type_name(name: str, kind: str = "") -> str:
    """How the book's type is shown: "Fiction", or the kind of nonfiction ("Nonfiction" for General)."""
    if name == "fiction":
        return "Fiction"
    return NONFICTION_TYPES[kind][0] if kind in TYPE_TEXT else "Nonfiction"


def voice(genre_name: str, voice_name: str, kind: str = "") -> str:
    g = genre(genre_name, kind)
    return g.voice_plain if voice_name == "plain" else g.voice_author


def get(name: str) -> Style:
    return STYLES.get(name, STYLES[DEFAULT_STYLE])
