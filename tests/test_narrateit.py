"""Voices that are NarrateIt's conversion settings, and NarrateIt's text preparation."""
from types import SimpleNamespace as NS

from abridgeit import bridge_audio, voices


class FakeApi:
    sets = {"Warm": {"engine": "onnx", "voice": "am_onyx", "blend_voice": "bm_george", "blend_amount": 50,
                     "speed": 1.1, "phonemizer": "misaki"},
            "Chirp": {"engine": "google-chirp", "voice": "af_heart", "speed": 1.0}}

    def conversion(self, name):
        return dict(self.sets[name])

    def describe(self, name):
        return "Onyx + 50% George, 1.1×"

    def tts_settings(self, name, dictionaries=None):
        return NS(name=name, dictionaries=dictionaries, read_titles=True)


def test_a_voice_can_be_a_narrateit_conversion(monkeypatch, tmp_path):
    monkeypatch.setattr(voices, "narrateit", lambda: FakeApi())
    p = voices.from_narrateit({"conversion": "Warm", "voice": "af_heart", "dictionaries": ["a.txt"]})
    assert (p["voice"], p["blend_voice"], p["speed"], p["dictionaries"]) == ("am_onyx", "bm_george", 1.1, ["a.txt"])
    s = voices.tts_settings(p, NS())
    assert (s.name, s.dictionaries, s.read_titles) == ("Warm", ["a.txt"], False)   # NarrateIt's, with our dictionaries
    assert voices.describe(p) == "NarrateIt's “Warm” (Onyx + 50% George, 1.1×)"
    # the app's bridge voice is a conversion; a book's own voice from before conversions stays its own
    settings = NS(tts_conversion="Chirp", tts_engine="onnx", tts_voice="af_heart", tts_dictionaries=[])
    assert voices.app_profile(settings, "bridge")["engine"] == "google-chirp"
    book = NS(voices={"bridge": {"engine": "onnx", "voice": "bf_emma"}}, folder=tmp_path)
    own = voices.profile(book, settings, "bridge")
    assert (own["conversion"], own["engine"], own["voice"]) == ("", "onnx", "bf_emma")
    assert voices.profile(book, settings, "bridge", own_voice=False)["conversion"] == "Chirp"
    # without NarrateIt's api the fields are used as they are
    monkeypatch.setattr(voices, "narrateit", lambda: None)
    assert voices.from_narrateit({"conversion": "Warm", "voice": "af_heart"})["voice"] == "af_heart"


def test_the_voice_gets_prepared_text_and_old_clips_still_play(monkeypatch):
    monkeypatch.setattr(bridge_audio, "speakable", lambda t: t.replace("e.g.", "for example"))
    old = bridge_audio._clip_name(30, 0, "k", "Cats, e.g. Misty, *purr*.", prepared=False)
    new = bridge_audio._clip_name(30, 0, "k", "Cats, e.g. Misty, *purr*.")
    assert old != new
    same = "Cats purr."                     # nothing to prepare: the clip keeps its name
    assert bridge_audio._clip_name(30, 0, "k", same) == bridge_audio._clip_name(30, 0, "k", same, prepared=False)
