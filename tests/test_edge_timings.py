"""Edge's word timings, matched to the sentences they belong to (no network)."""
import pytest

from abridgeit.speech.engines.edge import sentence_spans


def test_words_are_found_in_their_sentences():
    text = "Fish breathe water. Tom & Jerry ran!  Done"
    starts = [0, text.index("Tom"), text.index("Done")]
    words = [("Fish", 0.1, 0.2), ("breathe", 0.3, 0.3), ("water", 0.6, 0.3),
             ("Tom", 1.2, 0.2), ("&amp;", 1.4, 0.1), ("jerry", 1.5, 0.2), ("ran", 1.7, 0.2),
             ("zzz", 2.0, 0.1),                                   # a word not in the text: skipped
             ("Done", 2.3, 0.3)]
    got = sentence_spans(starts, text, words)
    assert [pytest.approx(x) for x in got] == [(0.1, 0.9), (1.2, 1.9), (2.3, 2.6)]


def test_a_sentence_with_no_words_has_no_span():
    text = "One two. ... Three."
    assert sentence_spans([0, 9, 13], text, [("One", 0.0, 0.2), ("two", 0.2, 0.2), ("Three", 1.0, 0.3)]) \
        == [(0.0, 0.4), None, (1.0, 1.3)]
