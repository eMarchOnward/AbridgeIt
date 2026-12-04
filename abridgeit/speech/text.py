"""Text made ready for speaking (clean_text), sentence case for capitals, and NLTK's sentence splitter."""

import re

from .textnorm import normalize


_SHOUTING = re.compile(r"\b[A-Z][A-Z'’-]*\s+[A-Z][A-Z'’-]*\s+[A-Z][A-Z'’-]*\b")


def sentence_case(sentence: str) -> str:
    """A sentence written in capitals (three capitalised words in a row) in sentence case, which the
    voices read naturally rather than as letters or with shouting emphasis. Other sentences as they are."""
    sentence = " ".join(sentence.split())
    if not _SHOUTING.search(sentence):
        return sentence
    return sentence[:1].upper() + sentence[1:].lower()


def ensure_punkt() -> None:
    """NLTK's sentence splitter data, downloaded the first time it's needed."""
    import nltk
    for name in ("punkt", "punkt_tab"):
        try:
            nltk.data.find(f"tokenizers/{name}")
        except LookupError:
            nltk.download(name, quiet=True)


def clean_text(text: str) -> str:
    """Strip markdown/HTML syntax, then rewrite symbols, abbreviations, etc. for reading aloud."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[\^[^\]]*\]", "", text)                   # footnote refs
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # links
    text = re.sub(r"<[^>]+>", "", text)                        # html tags
    text = re.sub(r"`([^`]*)`", r"\1", text)                   # inline code
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)            # bold
    text = re.sub(r"(?<!\w)([*_])(.+?)\1(?!\w)", r"\2", text)  # italics
    text = text.replace("*", "").replace("|", ", ")
    text = re.sub(r"[“”]", '"', text)
    text = re.sub(r"[‘’]", "'", text)
    text = text.replace("--", ", ")
    return normalize(re.sub(r"\s+", " ", text).strip())


