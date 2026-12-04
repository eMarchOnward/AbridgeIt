"""What an engine looks like to the renderer."""

from typing import Protocol

import numpy as np

from ..text import sentence_case
from ..settings import TtsSettings


class Speaker(Protocol):
    s: TtsSettings

    def speak(self, text: str) -> np.ndarray:
        """One paragraph -> mono float32 audio at model.SAMPLE_RATE."""

    def speak_many(self, texts: list[str]) -> list[np.ndarray]:
        """Several paragraphs at once (engines that can work in parallel override this)."""

    def phonemes(self, text: str) -> str:
        """The phonemes the engine would speak, for writing dictionary entries."""


class SpeakerBase:
    # How many paragraphs render_chapter hands to speak_many between checks for Stop
    batch_size = 1

    def speak_many(self, texts: list[str]) -> list[np.ndarray]:
        return [self.speak(t) for t in texts]


def prepare_text(text: str) -> str:
    from nltk.tokenize import sent_tokenize
    return " ".join(sentence_case(s.strip()) for s in sent_tokenize(text))
