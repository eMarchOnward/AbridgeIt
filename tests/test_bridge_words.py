"""Finding the words in a book's bridges that Kokoro guesses at, and taking the AI's fixes."""
from types import SimpleNamespace as NS

from abridgeit import bridge_words as bw

KNOWN = {"the", "game", "player", "plays", "a", "in", "and", "is", "on", "orbital", "of", "he", "travels", "to",
         "for", "with", "his", "drone", "loses", "nato"}


def known(word):
    return word.lower() in KNOWN


def test_candidates():
    texts = ["Gurgeh plays the game on Chiark Orbital.",
             "He travels to Azad with his drone; Gurgeh’s game is a game of Azad.",
             "NATO is in the game.", "José travels to Ahuachapán."]
    words = bw.candidates(texts, known, listed={"chiark"})
    assert [(w.word, w.count) for w in words] == [("Gurgeh", 2), ("Azad", 2), ("José", 1), ("Ahuachapán", 1)]
    # Chiark: a dictionary has it already
    assert words[0].context == "Gurgeh plays the game on Chiark Orbital."
    assert words[1].context.startswith("He travels to Azad")


def test_sentence_is_cut_round_the_word():
    text = " ".join(f"w{i}" for i in range(80)) + " Zakalwe " + " ".join(f"v{i}" for i in range(80)) + "."
    s = bw._sentence(text, text.index("Zakalwe"), most=10)
    assert "Zakalwe" in s and s.startswith("…") and s.endswith("…") and len(s.split()) == 12


def test_apply_reply_and_prompt():
    words = [bw.Word("Gurgeh", 2, "Gurgeh plays.", "ɡˈɜɹɡɛ"), bw.Word("Azad", 1, "Azad is.", "ˈæzæd")]
    fixes = bw.apply_reply(words, {"fixes": [{"word": "azad", "ipa": "/əˈzɑːd/", "respelling": "uh ZAHD", "note": "the game"},
                                             {"word": "Nobody", "ipa": "x"}]})
    assert [(w.word, w.ipa, w.respelling, w.note) for w in fixes] == [("Azad", "əˈzɑːd", "uh ZAHD", "the game")]
    from abridgeit import pronounce
    assert pronounce.entry("Azad", "/əˈzɑːd/", "uh ZAHD") == "Azad = /əˈzɑːd/ | uh ZAHD"
    assert pronounce.entry("Azad", "əˈzɑːd") == "Azad = /əˈzɑːd/"
    book = NS(display_title="The Player of Games", author="Iain M. Banks", epub=None, title="", folder=NS(name="x"))
    p = bw.prompt(book, words, False)
    assert "American English" in p and "Gurgeh — “Gurgeh plays.” — now: ɡˈɜɹɡɛ" in p


def test_supported():
    assert bw.supported({"engine": "onnx", "phonemizer": "misaki"}) == ""
    assert "Kokoro" in bw.supported({"engine": "edge"}) and bw.supported({"engine": "google-chirp"})
    assert "espeak" in bw.supported({"engine": "onnx", "phonemizer": "espeak"})
