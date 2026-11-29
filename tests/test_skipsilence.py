from abridgeit import skipsilence as ss
from abridgeit.library import Book, import_paths
from abridgeit.settings import Settings

from test_library import make_epub


def _book(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    return Book.load(next(root.iterdir()))


def test_options_files(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "settings_path", lambda: tmp_path / "app" / "settings.json")
    monkeypatch.setenv("APPDATA", str(tmp_path / "none"))           # no mpv to copy from
    opts = ss.options()
    assert opts["threshold_db"] == "-38" and "enabled" not in opts
    assert ss.min_silence_key(opts) == "minduration"
    assert ss.min_silence_key({"lookahead": "0"}) == "threshold_duration"
    app = ss.app_conf()
    app.write_text("# mine\nskipsilence-threshold_db = -30\nenabled=yes\nspeed_max=3\n", encoding="utf-8")
    assert ss.read(app) == {"threshold_db": "-30", "speed_max": "3"}
    ss.write_values(app, {"threshold_db": "-40", "speed_max": None, "lookahead": "1"})
    assert app.read_text(encoding="utf-8") == "# mine\nthreshold_db=-40\nenabled=yes\nlookahead=1\n"

    book = _book(tmp_path)
    ss.write_values(ss.ensure_book_conf(book.store), {"threshold_db": "-50"}, ss.HEADER)
    assert ss.options(book.store) == {"threshold_db": "-50", "lookahead": "1"}


def test_mpv_conf_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "settings_path", lambda: tmp_path / "app" / "settings.json")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    (tmp_path / "mpv" / "script-opts").mkdir(parents=True)
    (tmp_path / "mpv" / "script-opts" / "skipsilence.conf").write_text("enabled=yes\nspeed_max=5\n", encoding="utf-8")
    assert ss.options() == {"speed_max": "5"}


def test_switches(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "available", lambda: True)
    monkeypatch.setattr(ss, "settings_path", lambda: tmp_path / "app" / "settings.json")
    book = _book(tmp_path)
    s = Settings(skip_silences=True)
    audio = tmp_path / "book.mp3"
    rule = ss.rule(s, book.store, [audio])
    assert rule.kind(audio) == "audiobook" and rule.kind(tmp_path / "bridge.flac") == "kokoro"
    assert rule(audio) is not None and rule(tmp_path / "bridge.flac") is None
    ss.set_book_switch(book.store, "audiobook", False)
    ss.set_book_switch(book.store, "kokoro", True)
    assert rule(audio) is None and rule(tmp_path / "bridge.flac") is not None
    ss.set_book_switch(book.store, "audiobook", None)
    ss.set_book_switch(book.store, "kokoro", None)
    assert "skip_silences" not in book.store._state() and ss.enabled(s, book.store, "audiobook")
