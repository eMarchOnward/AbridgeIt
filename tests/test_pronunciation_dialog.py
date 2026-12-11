"""The Pronunciations dialog's playing, with the voice faked."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from test_summary import _book  # noqa: E402

app = QApplication.instance() or QApplication([])


def test_a_word_playing_can_be_stopped_from_its_button(tmp_path, monkeypatch):
    """Pronunciations: the play button says Stop while its word is spoken or played."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from PySide6.QtCore import QObject, Signal
    from abridgeit.bridge_words import Word
    from abridgeit.gui import pronunciation_dialog as pd
    from abridgeit.settings import Settings

    class Say(QObject):                          # spoken at once, without a voice
        done = Signal(str, str)

        def __init__(self, *args):
            super().__init__()

        def run(self):
            self.done.emit("clip.wav", "")

    monkeypatch.setattr(pd, "_Say", Say)
    played = []
    monkeypatch.setattr(pd.PronunciationDialog, "_play_file", lambda self, path: played.append(path))
    book = _book(tmp_path)
    book.genre, book.voices = "nonfiction", {}
    dlg = pd.PronunciationDialog(book, Settings.load(), None)
    dlg._asked = 1
    dlg._found([Word("Ashoka", 2, "Ashoka ruled.", ipa="əˈʃoʊkə", respelling="uh SHOH kuh")], "")
    label = dlg.play_fix.text()
    dlg.play_fix.click()
    assert dlg.play_fix.text() == "■  Stop"
    for _ in range(200):                         # the word is spoken on its thread, then played
        app.processEvents()
        time.sleep(0.01)
        if played:
            break
    assert played == ["clip.wav"] and dlg.play_fix.text() == "■  Stop"
    dlg.play_fix.click()                         # Stop
    assert dlg.play_fix.text() == label and dlg._single is None
    dlg.play_now.click()                         # the other button: its own Stop
    assert dlg.play_now.text() == "■  Stop" and dlg.play_fix.text() == label
    dlg.done(0)


def test_a_saved_dictionary_is_reviewed_with_any_voice_and_edited(tmp_path, monkeypatch):
    """Review…: a dictionary's words in the same window, played by the current settings or a named voice
    (without it: without that dictionary), with the book's sentences; Save writes edits and takes out unticked."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from abridgeit import voices
    from abridgeit.gui import pronunciation_dialog as pd
    from abridgeit.settings import Settings

    monkeypatch.setattr(voices.named_voices(), "names", lambda: ["Brian", "Heart"])
    monkeypatch.setattr(voices, "with_named_voice", lambda p: {**p, "engine": "edge"} if p.get("conversion") else p)
    names = tmp_path / "names.txt"
    names.write_text("# names\nAlpha = /ˈælfə/ | AL fuh\nBeta = BAY tuh\nGamma = /ˈɡæmə/\n", encoding="utf-8")
    other = str(tmp_path / "other.txt")
    book = _book(tmp_path)
    book.genre, book.voices = "nonfiction", {}
    profile = {**voices.app_profile(Settings.load(), "narrator"), "dictionaries": [str(names), other]}
    dlg = pd.PronunciationDialog(book, Settings.load(), None, dictionary=str(names), role="narrator",
                                 profile=profile, custom=True)
    assert [w.word for w in dlg.fixes] == ["Alpha", "Beta", "Gamma"]
    assert (dlg.fixes[1].ipa, dlg.fixes[1].respelling) == ("", "BAY tuh")      # a respelling alone
    assert [dlg.voice.itemText(i) for i in range(dlg.voice.count())] == [
        "Current settings (book custom)", "Brian", "Heart"]
    assert dlg._say_profile(False)["dictionaries"] == [other]                  # without it
    assert str(names) in dlg._say_profile(True)["dictionaries"]
    dlg.voice.setCurrentIndex(1)
    assert dlg._say_profile(True)["conversion"] == "Brian"

    for _ in range(3000):                        # the book is searched for the words on a thread
        app.processEvents()
        time.sleep(0.01)
        if "this book says" in dlg.status.text():
            break
    assert "this book says" in dlg.status.text()

    dlg.table.item(0, 3).setText("AL fa")                                        # edited
    dlg.table.item(0, 3).setCheckState(Qt.Checked)                               # and Edge is to use it
    dlg.table.item(2, 0).setCheckState(Qt.Unchecked)                             # taken out
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg.save_btn.click()
    text = names.read_text(encoding="utf-8")
    assert "Alpha = /ˈælfə/ |! AL fa" in text and "Beta = BAY tuh" in text and "Gamma" not in text
    assert "# names" in text and dlg.changed == 2


def test_fixes_are_saved_to_a_new_dictionary_named_for_the_book_or_one_there_is(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from abridgeit.bridge_words import Word
    from abridgeit.gui import pronunciation_dialog as pd
    from abridgeit.settings import Settings
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    folder = tmp_path / "_dictionaries"
    folder.mkdir()
    (folder / "India.txt").write_text("Delhi = DEL ee\n", encoding="utf-8")
    book = _book(tmp_path)
    book.title, book.author, book.genre, book.voices, book.dictionaries = "The Golden Road", "W. D.", "nonfiction", {}, []
    book.save_meta = lambda: None
    settings = Settings(root_folder=str(tmp_path))
    dlg = pd.PronunciationDialog(book, settings, None)
    assert dlg.also.currentData() == pd.NEW and dlg.new_name.text() == "The Golden Road - W. D"
    dlg._asked = 1
    dlg._found([Word("Ashoka", 2, "Ashoka ruled.", ipa="əˈʃoʊkə", respelling="uh SHOH kuh")], "")
    dlg.save_btn.click()
    made = folder / "The Golden Road - W. D.txt"
    assert "Ashoka = /əˈʃoʊkə/ | uh SHOH kuh" in made.read_text(encoding="utf-8")
    assert book.dictionaries == [str(made)]

    # next time it's the book's own that's offered first; another one there is can be picked instead
    dlg = pd.PronunciationDialog(book, settings, None)
    assert dlg.also.currentData() == str(made) and "(this book's)" in dlg.also.currentText()
    dlg.also.setCurrentIndex(dlg.also.findData(str(folder / "India.txt")))
    dlg._asked = 1
    dlg._found([Word("Kanishka", 1, "Kanishka ruled.", ipa="kəˈnɪʃkə")], "")
    dlg.save_btn.click()
    assert "Kanishka = /kəˈnɪʃkə/" in (folder / "India.txt").read_text(encoding="utf-8")
    assert book.dictionaries == [str(folder / "India.txt"), str(made)]


def test_the_chapter_list_fills_the_window_until_words_are_found(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from abridgeit.bridge_words import Word
    from abridgeit.gui import pronunciation_dialog as pd
    from abridgeit.settings import Settings
    book = _book(tmp_path)
    book.genre, book.voices = "nonfiction", {}
    dlg = pd.PronunciationDialog(book, Settings.load(), None)
    dlg.source.setCurrentIndex(dlg.source.findData("chapters"))
    dlg.show()
    app.processEvents()
    assert dlg.chapter_list.height() > 300
    shot = os.environ.get("ABRIDGEIT_SHOTS")
    if shot:
        dlg.grab().save(os.path.join(shot, "pron_before.png"))
    dlg._asked = 1
    dlg._found([Word("Ashoka", 2, "Ashoka ruled.", ipa="əˈʃoʊkə", respelling="uh SHOH kuh")], "")
    app.processEvents()
    assert dlg.chapter_list.height() <= 170 and dlg.table.height() > 200
    if shot:
        dlg.grab().save(os.path.join(shot, "pron_after.png"))
    dlg.close()
