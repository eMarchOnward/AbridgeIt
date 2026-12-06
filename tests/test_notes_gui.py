"""Notes from the page: Add to notes in the player and the summary, the faint marks, and the Notes window."""
from __future__ import annotations

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from abridgeit import booknotes as bn


def _select(page, words: str):
    doc = page.document()
    c = doc.find(words)
    assert not c.isNull(), words
    page.setTextCursor(c)


def test_adding_a_note_in_the_player_marks_it_and_lists_it(tmp_path):
    from abridgeit.gui.notes_window import NotesWindow
    from abridgeit.gui.player_view import PlayerView
    from abridgeit.settings import Settings
    from test_booknotes import _book
    app = QApplication.instance() or QApplication([])
    book = _book(tmp_path, "Quorvanthe met Zorblax by the sea. They talked for hours.")
    ch = book.chapters()[1]
    v = PlayerView(Settings())
    v.resize(700, 800)
    v.open_chapter(book, ch)
    app.processEvents()
    _select(v.reader, "Zorblax by the sea")
    parts = v.reader.selection_parts()
    assert parts[2] == "Zorblax by the sea" and parts[3].endswith("Quorvanthe met ")
    v._add_note()
    notes = bn.load(book)
    assert len(notes) == 1 and notes[0]["where"]["in"] == "book" and notes[0]["where"]["chapter"] == ch.path.stem
    assert not v.reader.textCursor().hasSelection()
    (a, b, nid, _tip), = v.reader.noted                         # marked, on exactly its words
    c = QTextCursor(v.reader.document())
    c.setPosition(a)
    c.setPosition(b, QTextCursor.KeepAnchor)
    assert c.selectedText() == "Zorblax by the sea" and nid == notes[0]["id"]
    v.reader.grab()                                             # paints its hairline without trouble

    w = NotesWindow(Settings())
    w.open_book(book, nid)
    assert "Zorblax by the sea" in w.page.toPlainText()
    assert [w.list.item(i).text() for i in range(w.list.count())] == [ch.title, "Zorblax by the sea"]
    bn.update(book, nid, comment="Who is this?")
    from abridgeit.gui import note_marks
    note_marks.changed(book)                                    # every window hears of it
    assert "Who is this?" in w.page.toPlainText()
    assert "Who is this?" in v.reader.noted[0][3]
    w.close()
    v.stop()
    app.processEvents()


def test_adding_a_note_in_the_summary(tmp_path, monkeypatch):
    from abridgeit import summary as sm
    from abridgeit.gui.summary_view import SummaryWindow
    from abridgeit.settings import Settings
    from test_summary import _book, _fake
    app = QApplication.instance() or QApplication([])
    book, calls = _book(tmp_path), []
    monkeypatch.setattr(sm, "ask_claude", _fake(calls))
    monkeypatch.setattr(sm, "MIN_CHAPTER", 50)
    sm.make(book, sm.Options())
    book.epub = None
    w = SummaryWindow(Settings())
    w.open_book(book)
    app.processEvents()
    text = w.page.toPlainText()
    words = next(line for line in text.splitlines() if len(line.split()) > 6).split()[1:4]
    _select(w.page, " ".join(words))
    w._add_note()
    note, = bn.load(book)
    assert note["text"] == " ".join(words)
    assert len(w.page.noted) == 1
    w.show_note(note["id"])
    assert w.page.textCursor().selectedText() == " ".join(words)
    w.close()
    app.processEvents()


def test_explaining_runs_in_batches_and_saves(tmp_path, monkeypatch):
    import json
    from abridgeit import planner
    from abridgeit.gui import notes_window as nw
    from test_booknotes import _book, _note
    book = _book(tmp_path, "Quorvanthe met Zorblax by the sea. They talked for hours.")
    ch = book.chapters()[1]
    for words in ("Quorvanthe", "Zorblax", "the sea", "talked"):
        bn.add(book, _note(book, ch, words))
    monkeypatch.setattr(nw, "BATCH", 3)
    asked = []

    def fake(prompt, *a, **k):
        ids = [line[4:] for line in prompt.splitlines() if line.startswith("id: ")]
        asked.append(ids)
        return json.dumps({"notes": [{"id": i, "explanation": f"About {i}."} for i in ids]})
    monkeypatch.setattr(planner, "ask_claude", fake)
    w = nw.ExplainWorker(book, [n["id"] for n in bn.load(book)])
    done = []
    w.finished.connect(lambda msg, ok: done.append((msg, ok)))
    w.run()
    assert [len(x) for x in asked] == [3, 1]
    assert done == [("Explained 4 notes", True)]
    assert all(n["ai"] == f"About {n['id']}." for n in bn.load(book))
    assert "*Explained:* About" in bn.markdown(book)
