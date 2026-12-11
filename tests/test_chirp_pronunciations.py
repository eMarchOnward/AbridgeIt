"""Chirp's custom pronunciations: each word once whatever its capitals, and only the entries Google calls
invalid are left out (the rest of the dictionary still applies to that text)."""
import base64
import io
import wave

import numpy as np


def _wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(np.zeros(240, np.int16).tobytes())
    return base64.b64encode(buf.getvalue()).decode()


def test_only_the_refused_entries_are_left_out(tmp_path, monkeypatch):
    from abridgeit.speech.engines import google as g
    from abridgeit.speech.settings import TtsSettings
    monkeypatch.setattr("abridgeit.speech.usage.record", lambda *a: None)
    monkeypatch.setattr(g, "prepare_text", lambda t: t)          # no sentence splitter needed here
    d = tmp_path / "d.txt"
    d.write_text("concestor = /kɑnˈsɛstɚ/\nLinnaeus = /lɪˈniəs/\nbonobo = /bəˈnoʊboʊ/\n", encoding="utf-8")
    monkeypatch.setattr(g, "_key", lambda: "k")
    sent = []

    def request(path, body, key):
        phrases = [p["phrase"] for p in body["input"].get("customPronunciations", {}).get("pronunciations", [])]
        sent.append(phrases)
        if len({p.lower() for p in phrases}) < len(phrases):
            raise g.GoogleError("Google said (400): Custom pronunciation phrase `concestor` is set more than once.")
        if "Linnaeus" in phrases:
            raise g.GoogleError("Google said (400): The following custom pronunciation phrases are invalid: "
                                "Linnaeus. Please ensure the phrases are well-structured.")
        return {"audioContent": _wav()}

    monkeypatch.setattr(g, "_request", request)
    sp = g.ChirpSpeaker(TtsSettings(engine="google-chirp", dictionaries=[str(d)]), {"voice": "en-US-Chirp3-HD-Iapetus"})
    sp.speak("The Concestor, said Linnaeus, was the concestor of the bonobo.")
    assert sent[-1] == ["Concestor", "bonobo"]
    assert all(len({p.lower() for p in s}) == len(s) for s in sent)
    sp.speak("Linnaeus named the bonobo.")         # a new text starts with the whole dictionary again
    assert sent[-2] == ["Linnaeus", "bonobo"] and sent[-1] == ["bonobo"]


def test_ipa_is_sent_in_the_forms_google_takes():
    from abridgeit.speech.engines.google import google_ipa
    assert google_ipa("haɪˈpɜɹbəˌlaɪzd") == "haɪˈpɝbəˌlaɪzd"
    assert google_ipa("ˈpɜːrsɪd") == "ˈpɝsɪd"
    assert google_ipa("lɪˈniəs") == "lɪˈniːəs"
    assert google_ipa("lɪˈniːəs") == "lɪˈniːəs"
    assert google_ipa("ˌænθɹəˈpɔɪdiə") == "ˌænθɹəˈpɔɪdiːə"
    assert google_ipa("bəˈnoʊboʊ") == "bəˈnoʊboʊ"
