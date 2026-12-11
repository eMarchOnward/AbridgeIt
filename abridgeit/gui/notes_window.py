"""A book's notes, laid out like the summary: the list down the left (by chapter, then those from the summary, then
any that can't be found any more), each note on the right with the passage round it, your comment and the AI's
explanation."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QSplitter, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import booknotes as bn
from ..library import Book
from ..settings import Settings
from . import note_marks, theme as th
from .comment_editor import CommentDialog, comment_html
from .common import WindowMemory, button

BATCH = 8            # notes explained per request to the AI


class ExplainWorker(QObject):
    progress = Signal(str)
    finished = Signal(str, bool)

    def __init__(self, book: Book, ids: list[str]):
        super().__init__()
        self.book, self.ids, self._stop = book, ids, False

    def stop(self):
        self._stop = True

    def run(self):
        from .. import planner
        try:
            s = Settings.load()
            done = 0
            for i in range(0, len(self.ids), BATCH):
                if self._stop:
                    break
                notes, places = bn.ordered(self.book)
                batch = [n for n in notes if n["id"] in set(self.ids[i:i + BATCH])]
                if not batch:
                    continue
                self.progress.emit(f"Explaining notes: {i + 1}–{min(i + BATCH, len(self.ids))} of {len(self.ids)}…")
                reply = planner.ask_claude(bn.explain_prompt(self.book, batch, places), s.chapter_model(),
                                           "explain notes", "", self.book.store.log_usage)
                done += bn.apply_explanations(self.book, planner.parse_json(reply))
            self.finished.emit(f"Explained {done} note{'' if done == 1 else 's'}", True)
        except Exception as e:                 # noqa: BLE001 — shown to the reader
            self.finished.emit(f"Couldn't explain the notes: {e}", False)


class NotesWindow(QMainWindow):
    open_in_book = Signal(object, str, int)      # Book, chapter stem, sentence id
    open_bridge = Signal(object, str)            # Book, chapter stem: its abridged version
    open_in_summary = Signal(object, str)        # Book, note id

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.book: Book | None = None
        self.notes: list[dict] = []
        self.places: dict[str, dict] = {}
        self.thread: QThread | None = None
        self.worker: ExplainWorker | None = None

        self.title = QLabel("Notes")
        self.title.setObjectName("PlayerTitle")
        self.title.setWordWrap(True)
        self.meta = QLabel()
        self.meta.setObjectName("Meta")
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(self.title)
        names.addWidget(self.meta)
        self.explain_btn = button("Explain with AI", tip="Ask the AI to explain the notes it hasn't explained yet, "
                                  "using the passage round each")
        self.explain_btn.clicked.connect(lambda: self.explain(None))
        self.copy_btn = button("Copy as Markdown")
        self.copy_btn.clicked.connect(self._copy)
        more = button("⋯", tip="Export, explain again")
        menu = QMenu(self)
        menu.addAction("Export as Markdown…", self._export)
        menu.addAction("Copy as Markdown", self._copy)
        menu.addSeparator()
        menu.addAction("Explain all again…", self._explain_all)
        more.setMenu(menu)
        bar = QWidget()
        bar.setObjectName("ReaderBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 10, 16, 10)
        bl.addLayout(names, 1)
        for b in (self.explain_btn, self.copy_btn, more):
            bl.addWidget(b, 0, Qt.AlignTop)

        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setStyleSheet("QListWidget { border: none; border-radius: 0; padding: 8px 4px; } "
                                "QListWidget::item { padding: 6px 8px; }")
        self.list.setMinimumWidth(150)
        self.list.itemClicked.connect(self._picked)
        self.page = QTextBrowser()
        self.page.setObjectName("Reader")
        self.page.setOpenLinks(False)
        self.page.anchorClicked.connect(self._link)
        self.page.document().setDocumentMargin(24)
        split = QSplitter()
        split.addWidget(self.list)
        split.addWidget(self.page)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 680])
        split.setCollapsible(1, False)
        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setContentsMargins(16, 6, 16, 8)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        lay.addWidget(split, 1)
        lay.addWidget(self.status)
        self.setCentralWidget(w)
        self.memory = WindowMemory(self, settings, "notes_geometry", (940, 760))
        note_marks.hub().changed.connect(lambda b: note_marks.same(b, self.book) and self.reload())

    # ------------------------------------------------------------ showing
    def open_book(self, book: Book, note_id: str = ""):
        self.book = book
        self.setWindowTitle(f"Notes · {book.display_title}")
        self.title.setText(book.display_title)
        self.status.clear()
        self.reload()
        self.show()
        self.raise_()
        self.activateWindow()
        if note_id:
            self.show_note(note_id)

    def reload(self):
        if self.book is None:
            return
        self.notes, self.places = bn.ordered(self.book)
        n = len(self.notes)
        unexplained = sum(1 for x in self.notes if not x.get("ai"))
        self.meta.setText(f"{n} note{'' if n == 1 else 's'}" + (f" · {unexplained} not explained yet"
                                                               if unexplained and n else ""))
        busy = self.thread is not None
        self.explain_btn.setEnabled(bool(unexplained) and not busy)
        self.copy_btn.setEnabled(bool(n))
        value = self.page.verticalScrollBar().value()
        self._fill_list()
        self._render()
        self.page.verticalScrollBar().setValue(value)

    def _fill_list(self):
        self.list.clear()
        group = None
        for note in self.notes:
            g = self.places[note["id"]]["group"]
            if g != group:
                head = QListWidgetItem(g)
                f = head.font()
                f.setBold(True)
                head.setFont(f)
                head.setFlags(Qt.NoItemFlags)
                head.setForeground(Qt.gray)
                self.list.addItem(head)
                group = g
            words = note["text"] if len(note["text"]) <= 70 else note["text"][:68].rstrip() + "…"
            item = QListWidgetItem(words)
            item.setData(Qt.UserRole, note["id"])
            item.setToolTip(note["text"])
            self.list.addItem(item)

    def _render(self):
        t, s = th.get(self.settings.theme), self.settings
        size, lh = s.reader_font_size, s.reader_line_height
        small = f"color:{t.muted}; font-size:{size * .72:.1f}pt;"
        p = f"margin-top:0; margin-bottom:{size * .6:.0f}px; line-height:{lh}%;"
        out = [f"<html><body style='font-family:{th.css_family(s.reader_font)}; font-size:{size}pt; color:{t.reader_text};'>"
               f"<style>a {{ color:{t.accent}; text-decoration:none; }}</style>"]
        if not self.notes:
            out.append(f"<p style='{p} color:{t.muted};'>No notes yet. Select words in the player or the summary, "
                       f"right-click and choose Add to notes (Ctrl+Shift+N).</p>")
        group = None
        for note in self.notes:
            place = self.places[note["id"]]
            if place["group"] != group:
                group = place["group"]
                out.append(f"<h2 style='font-size:{size * 1.15:.0f}pt; margin-top:{size:.0f}px;'>"
                           f"{escape(group)}</h2>")
            else:                       # between a chapter's notes, as a book parts its sections
                out.append(f"<p align='center' style='margin-top:0; margin-bottom:{size * 1.2:.0f}px; "
                           f"font-size:{size}pt; color:{t.muted};'>&#10087;</p>")
            out.append(self._card(note, place, t, p, small, size))
        out.append("</body></html>")
        self.page.setHtml("".join(out))

    def _card(self, note: dict, place: dict, t, p: str, small: str, size: int) -> str:
        nid = note["id"]
        ctx = note.get("context") or ""
        hit = bn.find(ctx, note) if ctx else None
        if hit is None:
            quote = escape(note["text"])
        else:
            ctx, a, b = bn.around(ctx, *hit)
            # the noted words in the page's ink, the sentences round them softer: no bold, which tires the eye
            quote = (f"<span style='color:{t.muted};'>{escape(ctx[:a])}</span>{escape(ctx[a:b])}"
                     f"<span style='color:{t.muted};'>{escape(ctx[b:])}</span>")
        parts = [f"<a name='n{nid}'></a><p style='{p}'>{quote}</p>"]
        if note.get("comment"):
            html = comment_html(note["comment"], size, self.settings.reader_line_height)
            label = f"<span style='{small}'>COMMENT &nbsp;</span>"
            if html.startswith("<p "):                 # the label goes on the first line, or above a list or heading
                html = html.replace(">", ">" + label, 1)
            else:
                html = f"<p style='margin-top:0; margin-bottom:2px;'>{label}</p>" + html
            parts.append(html)
        if note.get("ai"):
            parts.append(f"<p style='{p}'><span style='{small}'>EXPLAINED &nbsp;</span>{escape(note['ai'])}</p>")
        links = []
        w = note.get("where") or {}
        if place["linked"] and w.get("in") == "book":
            links.append(f"<a href='book:{nid}'>Open in book</a>")
        elif place["linked"] and w.get("in") == "bridge":
            links.append(f"<a href='bridge:{nid}'>Open in the abridged chapter</a>")
        if place["summary"]:
            links.append(f"<a href='summary:{nid}'>Open in summary</a>")
        links.append(f"<a href='comment:{nid}'>{'Edit comment' if note.get('comment') else 'Comment'}</a>")
        links.append(f"<a href='explain:{nid}'>{'Explain again' if note.get('ai') else 'Explain'}</a>")
        links.append(f"<a href='delete:{nid}'>Delete</a>")
        if not place["linked"]:
            links.insert(0, "<span>No longer found where it was taken from</span>")
        parts.append(f"<p style='margin-top:0; margin-bottom:{size * 1.2:.0f}px; {small}'>"
                     + " &nbsp;·&nbsp; ".join(links) + "</p>")
        return "".join(parts)

    def show_note(self, note_id: str):
        self.page.scrollToAnchor(f"n{note_id}")
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == note_id:
                self.list.setCurrentRow(i)
                break

    def _picked(self, item: QListWidgetItem):
        nid = item.data(Qt.UserRole)
        if nid:
            self.page.scrollToAnchor(f"n{nid}")

    def apply_style(self):
        if self.book is not None:
            self.reload()

    # ------------------------------------------------------------ links
    def _note(self, nid: str) -> dict | None:
        return next((n for n in self.notes if n["id"] == nid), None)

    def _link(self, url: QUrl):
        if url.scheme() in ("http", "https", "mailto"):         # a link in a comment
            QDesktopServices.openUrl(url)
            return
        kind, _, nid = url.toString().partition(":")
        note = self._note(nid)
        if note is None or self.book is None:
            return
        w = note.get("where") or {}
        if kind == "book":
            self.open_in_book.emit(self.book, w["chapter"], int(w.get("first", 0)))
        elif kind == "bridge":
            self.open_bridge.emit(self.book, w["chapter"])
        elif kind == "summary":
            self.open_in_summary.emit(self.book, nid)
        elif kind == "comment":
            d = CommentDialog(f"On “{note['text'][:80]}”:", note.get("comment", ""), self.settings, self)
            if d.exec():
                bn.update(self.book, nid, comment=d.text())
                note_marks.changed(self.book)
        elif kind == "explain":
            self.explain([nid])
        elif kind == "delete":
            if QMessageBox.question(self, "Delete note", f"Delete the note on “{note['text'][:80]}”?",
                                    QMessageBox.Yes | QMessageBox.Cancel) == QMessageBox.Yes:
                bn.delete(self.book, nid)
                note_marks.changed(self.book)

    # ------------------------------------------------------------ Markdown
    def _copy(self):
        if self.book is not None:
            QApplication.clipboard().setText(bn.markdown(self.book))
            self.status.setText("Copied the notes as Markdown")

    def _export(self):
        if self.book is None:
            return
        from pathlib import Path
        start = str(Path(self.settings.root or Path.home()) / f"{self.book.display_title} - notes.md")
        path, _ = QFileDialog.getSaveFileName(self, "Export notes as Markdown", start, "Markdown (*.md)")
        if path:
            Path(path).write_text(bn.markdown(self.book), encoding="utf-8")
            self.status.setText(f"Exported the notes to {path}")

    # ------------------------------------------------------------ explaining
    def _explain_all(self):
        if self.notes and QMessageBox.question(
                self, "Explain all again", f"Ask the AI to explain all {len(self.notes)} notes again? Their "
                "explanations are replaced.", QMessageBox.Yes | QMessageBox.Cancel) == QMessageBox.Yes:
            self.explain([n["id"] for n in self.notes])

    def explain(self, ids: list[str] | None):
        """Explain these notes (None: those not explained yet), in the background."""
        if self.book is None or self.thread is not None:
            return
        ids = ids if ids is not None else [n["id"] for n in self.notes if not n.get("ai")]
        if not ids:
            return
        self.thread = QThread(self)
        self.worker = ExplainWorker(self.book, ids)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self._explained)
        self.explain_btn.setEnabled(False)
        self.status.setText("Explaining notes…")
        self.thread.start()

    def _explained(self, msg: str, _ok: bool):
        book = self.worker.book if self.worker else self.book
        self.thread.quit()
        self.thread.wait()
        self.thread = self.worker = None
        self.status.setText(msg)
        if book is not None:
            note_marks.changed(book)

    def closeEvent(self, e):
        if self.worker is not None:
            self.worker.stop()
        super().closeEvent(e)
