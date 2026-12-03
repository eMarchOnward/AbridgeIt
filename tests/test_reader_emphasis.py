"""The book's *italics* show as italics on the page, **bold** as plain text, the markers gone."""
from abridgeit.gui.reader import emphasis


def test_italics_and_bold():
    assert emphasis(["On July 3, 1988, USS *Vincennes* was there."]) == [
        [("On July 3, 1988, USS ", False), ("Vincennes", True), (" was there.", False)]]
    assert emphasis(["**XIV** Jade vase."]) == [[("XIV Jade vase.", False)]]
    assert emphasis(["***Both*** here."]) == [[("Both", True), (" here.", False)]]


def test_italics_across_sentences_and_lone_asterisks():
    assert emphasis(["*One.", "Two.*", "Three."]) == [[("One.", True)], [("Two.", True)], [("Three.", False)]]
    assert emphasis(["A note* here.", "5 * 3 = 15."]) == [[("A note* here.", False)], [("5 * 3 = 15.", False)]]
