"""Paid voices: the monthly tally, what it records, the question before a job, and the Settings field."""
from __future__ import annotations

import base64
import io

import numpy as np
import pytest

from abridgeit import paid_voice
from abridgeit.speech import usage
from abridgeit.speech.engines import engine_info


@pytest.fixture(autouse=True)
def appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    return tmp_path / "appdata"


def test_the_tally_adds_up_by_month_and_can_be_set():
    assert usage.used("google-chirp") == 0
    usage.record("google-chirp", 1200)
    usage.record("google-chirp", 300)
    usage.record("google-gemini", 50)
    usage.record("google-chirp", 0)
    assert usage.used("google-chirp") == 1500 and usage.used("google-gemini") == 50
    usage.set_used("google-chirp", 65_372)
    assert usage.used("google-chirp") == 65_372
    usage.set_used("google-chirp", 9, month="2020-01")
    assert usage.used("google-chirp", "2020-01") == 9 and usage.used("google-chirp") == 65_372
    assert usage.path().exists()


def test_a_broken_file_counts_as_nothing_and_recording_never_raises(monkeypatch):
    usage.path().parent.mkdir(parents=True)
    usage.path().write_text("not json", encoding="utf-8")
    assert usage.used("google-chirp") == 0
    usage.record("google-chirp", 10)
    assert usage.used("google-chirp") == 10
    monkeypatch.setattr(usage, "_save", lambda d: (_ for _ in ()).throw(OSError("disk full")))
    usage.record("google-chirp", 10)                 # no exception


def test_chirp_records_what_it_sends(monkeypatch):
    import soundfile as sf
    from abridgeit.speech.engines import google
    from abridgeit.speech.model import SAMPLE_RATE
    buf = io.BytesIO()
    sf.write(buf, np.zeros(100, np.float32), SAMPLE_RATE, format="WAV", subtype="PCM_16")
    sent = []
    monkeypatch.setattr(google, "_request", lambda path, body, key="", timeout=0:
                        sent.append(body) or {"audioContent": base64.b64encode(buf.getvalue()).decode()})
    sp = google.ChirpSpeaker.__new__(google.ChirpSpeaker)
    sp.key, sp.characters, sp.options, sp.pronouncer, sp._no_custom = "k", 0, {}, None, False
    sp.s = type("S", (), {"speed": 1.0})()
    sp._synthesize("Hello there.")
    sp._synthesize("Again")
    assert usage.used("google-chirp") == len("Hello there.") + len("Again") == sp.characters
    assert google.GeminiSpeaker.engine_id == "google-gemini"


def test_the_question_within_and_beyond_the_free_characters():
    chirp = engine_info("google-chirp")
    usage.set_used("google-chirp", 65_372)
    text = paid_voice.message(chirp, 12_000, "Narrating the summary")
    assert "Narrating the summary uses Chirp 3 HD" in text
    assert "about 12,000 characters" in text and "so far: 65,372" in text
    assert "934,628 are left" in text and "77,372 — still free" in text
    usage.set_used("google-chirp", 990_000)
    text = paid_voice.message(chirp, 110_000, "x")
    assert "The 100,000 beyond the free ones cost about $3.00" in text
    usage.set_used("google-chirp", 1_500_000)        # all used: every character is paid for
    assert "The 1,000 beyond" in paid_voice.message(chirp, 1000, "x")
    gemini = engine_info("google-gemini")
    assert "costs about $0.25" in paid_voice.message(gemini, 10_000, "x")


@pytest.fixture
def book(tmp_path):
    from abridgeit.library import Book, import_paths
    from test_library import make_epub
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    return Book.load(next(root.iterdir()))


def test_free_voices_ask_nothing(book):
    from abridgeit.settings import Settings
    assert paid_voice.engine(book, Settings(), "bridge") is None      # Kokoro by default
    from abridgeit.gui.paid_question import confirm
    assert confirm(None, None, 5000, "x") and confirm(None, engine_info("google-chirp"), 0, "x")


def test_bridges_not_written_yet_are_guessed_from_the_chapter(book):
    from abridgeit import narrate_queue as nq
    from abridgeit.settings import Settings
    ch = book.chapters()[1]
    guess = paid_voice.bridge_chars(book, ch, None, Settings())
    assert guess == int(nq.narrated_chars(book, ch, "full") * paid_voice.BRIDGE_SHARE) > 0
    assert paid_voice.bridge_chars(book, ch, 40, Settings()) == 0          # no such version


def test_settings_accounts_tab_sets_the_count(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from abridgeit.gui.settings_dialog import SettingsDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from abridgeit.settings import Settings
    from abridgeit.speech import credentials
    monkeypatch.setattr(credentials, "get", lambda name: "")
    monkeypatch.setattr(Settings, "save", lambda self: None)
    usage.set_used("google-chirp", 65_372)
    dlg = SettingsDialog(Settings())
    spin, before = dlg.usage_spins["google-chirp"]
    assert before == spin.value() == 65_372 and "google-gemini" in dlg.usage_spins
    spin.setValue(70_000)
    dlg._save_usage()
    assert usage.used("google-chirp") == 70_000 and usage.used("google-gemini") == 0
    dlg.deleteLater()
