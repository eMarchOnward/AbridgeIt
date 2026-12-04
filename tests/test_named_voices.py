"""Named voices (once NarrateIt's conversion settings), and text prepared for the voice."""
import json
from types import SimpleNamespace as NS

from abridgeit import bridge_audio, voice_sets, voices


def _appdata(monkeypatch, tmp_path):
    monkeypatch.setattr(voice_sets, "_appdata", lambda: tmp_path)


def test_named_voices_come_from_narrateit_until_abridgeit_has_its_own(monkeypatch, tmp_path):
    _appdata(monkeypatch, tmp_path)
    assert voice_sets.names() == ["Default"]                      # nothing saved anywhere
    sets, settings = voice_sets.narrateit_paths()
    sets.parent.mkdir()
    sets.write_text(json.dumps({"Warm": {"voice": "am_onyx"}, "Bright": {"voice": "af_bella"}}), encoding="utf-8")
    settings.write_text(json.dumps({"default_conversion": "Warm"}), encoding="utf-8")
    assert voice_sets.names() == ["Warm", "Bright"]               # the default first
    assert voice_sets.get("Bright")["speed"] == 1.0              # every setting filled in
    assert voice_sets.get("Gone")["voice"] == "am_onyx"          # no such voice: the default
    voice_sets.path().parent.mkdir()
    voice_sets.path().write_text(json.dumps({"Mine": {"voice": "bf_emma"}, "_default": "Mine"}), encoding="utf-8")
    assert voice_sets.names() == ["Mine"]                         # AbridgeIt's own, once it has them


def test_a_voice_can_be_a_named_voice(monkeypatch, tmp_path):
    _appdata(monkeypatch, tmp_path)
    voice_sets.path().parent.mkdir()
    voice_sets.path().write_text(json.dumps({
        "Warm": {"engine": "onnx", "voice": "am_onyx", "blend_voice": "bm_george", "blend_amount": 50,
                 "speed": 1.1, "read_titles": True},
        "Chirp": {"engine": "google-chirp"}}), encoding="utf-8")
    p = voices.with_named_voice({"conversion": "Warm", "voice": "af_heart", "dictionaries": ["a.txt"]})
    assert (p["voice"], p["blend_voice"], p["speed"], p["dictionaries"]) == ("am_onyx", "bm_george", 1.1, ["a.txt"])
    app = NS(tts_model_path="m.onnx", tts_voices_path="v.bin")
    s = voices.tts_settings(p, app)
    assert (s.voice, s.blend_amount, s.dictionaries, s.read_titles, s.model_path) == \
        ("am_onyx", 0.5, ["a.txt"], False, "m.onnx")              # its values, with our dictionaries
    assert voices.describe(p) == "“Warm” (Onyx (American male) + 50% George, 1.1×)"
    # the app's bridge voice is a named voice; a book's own voice from before named voices stays its own
    settings = NS(tts_conversion="Chirp", tts_engine="onnx", tts_voice="af_heart", tts_dictionaries=[])
    assert voices.app_profile(settings, "bridge")["engine"] == "google-chirp"
    book = NS(voices={"bridge": {"engine": "onnx", "voice": "bf_emma"}}, folder=tmp_path)
    own = voices.profile(book, settings, "bridge")
    assert (own["conversion"], own["engine"], own["voice"]) == ("", "onnx", "bf_emma")
    assert voices.profile(book, settings, "bridge", own_voice=False)["conversion"] == "Chirp"


def test_the_voice_gets_prepared_text_and_old_clips_still_play(monkeypatch):
    assert bridge_audio.speakable("Henry VIII met Dr. Smith.") == "Henry the Eighth met Doctor Smith."
    monkeypatch.setattr(bridge_audio, "speakable", lambda t, forms=None: t.replace("e.g.", "for example"))
    old = bridge_audio._clip_name(30, 0, "k", "Cats, e.g. Misty, *purr*.", prepared=False)
    new = bridge_audio._clip_name(30, 0, "k", "Cats, e.g. Misty, *purr*.")
    assert old != new
    same = "Cats purr."                     # nothing to prepare: the clip keeps its name
    assert bridge_audio._clip_name(30, 0, "k", same) == bridge_audio._clip_name(30, 0, "k", same, prepared=False)


def test_saving_named_voices_makes_them_abridgeits_own(monkeypatch, tmp_path):
    _appdata(monkeypatch, tmp_path)
    sets, default = voice_sets.load_all()
    assert default == "Default" and sets["Default"]["paragraphs"] is True       # narrate a paragraph at a time
    sets["Slow"] = {**sets["Default"], "speed": 0.9, "paragraphs": False}
    voice_sets.save_all(sets, "Slow")
    assert voice_sets.names() == ["Slow", "Default"]
    assert voice_sets.get("Slow")["paragraphs"] is False
    p = voices.with_named_voice({"conversion": "Slow"})
    assert (p["speed"], p["paragraphs"], p["piece_chars"]) == (0.9, False, 1000)
