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


def test_any_voice_can_have_its_words_fixed():
    assert bw.supported({"engine": "onnx", "phonemizer": "misaki"}) == ""
    assert bw.supported({"engine": "edge"}) == ""                  # Misaki's word list tells what it'd guess at
    assert bw.phoneme_voice({"engine": "onnx"}) and not bw.phoneme_voice({"engine": "edge"})
    assert bw.british({"engine": "edge", "edge_voice": "en-GB-SoniaNeural"})
    assert not bw.british({"engine": "edge", "edge_voice": "en-US-AvaNeural", "voice": "bf_emma"})
    assert bw.role("bridges") == "bridge" and bw.role("chapters") == bw.role("summary") == "narrator"


def test_a_voice_without_phonemes_is_asked_about_by_spelling():
    book = NS(display_title="The Ancestor's Tale", author="Richard Dawkins", epub=None, title="", folder=NS(name="x"))
    words = [bw.Word("Tiktaalik", 3, "Tiktaalik crawled.")]
    p = bw.prompt(book, words, True, "Microsoft Edge", "chapters")
    assert "British English,\nMicrosoft Edge" in p and "from the text of the book" in p
    assert "now:" not in p and "reading it from its spelling would likely say wrong" in p


def test_many_words_are_asked_about_in_batches(monkeypatch):
    import abridgeit.planner as planner
    from abridgeit import voices
    asked = []

    def ask_claude(text, model, purpose, chapter, log):
        names = [line.split(" — ")[0] for line in text.split("WORDS\n", 1)[1].splitlines() if line]
        asked.append(names)
        return '{"fixes": [{"word": "%s", "ipa": "x", "respelling": "X"}]}' % names[0]
    monkeypatch.setattr(planner, "ask_claude", ask_claude)
    monkeypatch.setattr(voices, "profile", lambda *a, **k: {"engine": "edge"})
    book = NS(display_title="T", author="A", epub=None, title="", folder=NS(name="x"), store=NS(log_usage=None))
    words = [bw.Word(f"Word{i}", 1, "s") for i in range(bw.BATCH * 2 + 5)]
    settings = NS(chapter_model=lambda: "m")
    fixed = bw.ask(book, words, settings, source="chapters")
    assert [len(a) for a in asked] == [bw.BATCH, bw.BATCH, 5]
    assert [w.word for w in fixed] == ["Word0", f"Word{bw.BATCH}", f"Word{bw.BATCH * 2}"]
    asked.clear()
    assert bw.ask(book, words, settings, source="chapters", should_stop=lambda: True) == [] and not asked


def test_words_from_chapter_text_skip_what_a_dictionary_has(tmp_path):
    from abridgeit.library import Book, import_paths
    from abridgeit.settings import Settings
    from test_library import make_epub
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    book = Book.load(next(root.iterdir()))
    ch = book.chapters()[1]
    ch.path.write_text(ch.path.read_text(encoding="utf-8") + "\n\nQuorvanthe met Zorblax. Quorvanthe swam.\n",
                       encoding="utf-8")
    s = Settings(narrator_voice={"engine": "edge"})
    assert any("Quorvanthe met Zorblax." in t for t in bw.chapter_texts(book, [ch]))
    words = bw.unknown(book, s, source="chapters", chapters=[ch])
    assert [(w.word, w.count) for w in words[:2]] == [("Quorvanthe", 2), ("Zorblax", 1)]
    assert words[0].now == ""                                     # Edge: nothing to show
    shared = tmp_path / "shared.txt"
    shared.write_text("Zorblax = ZOR blaks\n", encoding="utf-8")
    assert "Zorblax" not in [w.word for w in bw.unknown(book, s, source="chapters", chapters=[ch], also=[str(shared)])]
    assert bw.chapters_narrated(book, [ch]) == []                 # not narrated yet


def test_contractions_are_whole_words():
    from abridgeit.bridge_words import candidates
    text = "It isn’t true, I’ll say, we’ve seen O’Brien’s notes and the dogs’ bones."
    words = [w.word for w in candidates([text], lambda w: False, set())]
    assert "isn't" in words and "I'll" in words and "we've" in words and "O'Brien" in words
    assert not {"isn", "ll", "ve", "Brien"} & set(words)
    assert "dogs" in words


def test_a_syllable_respelling_reaches_the_voice_as_one_lower_case_word():
    from abridgeit.speech.dictionary import Pronouncer, said_respelling
    # Edge read "uh SHOH kuh" as "This is Joe H. Koo": capitals sound like abbreviations
    p = Pronouncer({"dalrymple": "/dælˈrɪmpəl/ |! dal RIM pul", "ashoka": "/əˈʃoʊkə/ |! uh SHOH kuh",
                    "nguyen": "win"}, mode="respell")
    assert p.respell("Dalrymple wrote of ashoka and Nguyen.") == "Dal-rim-pul wrote of uh-shoh-kuh and win."
    assert said_respelling("New York") == "New York"                     # no stressed syllable: as written
    assert said_respelling("win", "Nguyen") == "win"


def test_sentences_said_with_an_old_respelling_are_spoken_again_only_by_voices_that_read_it(tmp_path):
    from abridgeit.narration import _lexicon, _sentence_id
    d = tmp_path / "d.txt"
    d.write_text("Ashoka = /əˈʃoʊkə/ | uh SHOH kuh\nNguyen = win\n", encoding="utf-8")
    profile = {"dictionaries": [str(d)]}
    text = "Ashoka met Nguyen."
    kokoro, edge = _lexicon(profile, "onnx"), _lexicon(profile, "edge")
    assert _sentence_id("k", text, kokoro) == _sentence_id("k", text, _lexicon(profile))   # Kokoro: as before
    assert _sentence_id("k", text, edge) != _sentence_id("k", text, kokoro)
    assert _sentence_id("k", "Nguyen alone.", edge) == _sentence_id("k", "Nguyen alone.", kokoro)


def test_edge_says_words_its_own_way_unless_the_respelling_is_marked(tmp_path):
    """Edge knows most names better than any respelling: an entry's respelling reaches it only when it's marked
    ('|!'). Kokoro and Chirp follow the IPA either way; a respelling alone is for every voice."""
    from abridgeit import pronounce
    from abridgeit.narration import _lexicon, _sentence_id
    from abridgeit.speech.dictionary import Pronouncer, coverage, respelling_marked
    entries = {"ashoka": "/əˈʃoʊkə/ | uh SHOH kuh", "kadphises": "/kædˈfaɪsiːz/ |! kad FIGH seez", "nguyen": "win"}
    edge = Pronouncer(entries, mode="respell")
    assert edge.respell("Ashoka, Kadphises and Nguyen.") == "Ashoka, Kad-figh-seez and win."
    kokoro = Pronouncer(entries)
    assert {w for _t, w in kokoro.split("Ashoka and Kadphises.") if w} == {"Ashoka", "Kadphises"}
    assert respelling_marked(entries["kadphises"]) and not respelling_marked(entries["ashoka"])
    assert pronounce.entry("Kadphises", "kædˈfaɪsiːz", "kad FIGH seez", True) == "Kadphises = /kædˈfaɪsiːz/ |! kad FIGH seez"
    assert pronounce.entry("Ashoka", "əˈʃoʊkə", "uh SHOH kuh") == "Ashoka = /əˈʃoʊkə/ | uh SHOH kuh"

    d = tmp_path / "d.txt"
    d.write_text("".join(f"{w} = {v}\n" for w, v in entries.items()), encoding="utf-8")
    assert coverage(str(d))["marked"] == 1
    profile = {"dictionaries": [str(d)]}
    plain = _sentence_id("k", "Ashoka ruled.", ({}, None))
    assert _sentence_id("k", "Ashoka ruled.", _lexicon(profile, "edge")) == plain       # Edge: as if no entry
    assert _sentence_id("k", "Ashoka ruled.", _lexicon(profile, "onnx")) != plain
    assert _sentence_id("k", "Kadphises ruled.", _lexicon(profile, "edge")) != _sentence_id("k", "Kadphises ruled.", ({}, None))
