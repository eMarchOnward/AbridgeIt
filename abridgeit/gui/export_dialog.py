"""Export an abridged EPUB: choose, per chapter, the abridged version, the full text, or leaving it out."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QMessageBox, QProgressBar, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .. import epub_export as ex
from ..epub import sanitize_filename
from ..library import Book
from ..settings import Settings
from . import theme as th
from .common import button, show_in_explorer


class _Worker(QObject):
    progress = Signal(str, float)
    finished = Signal(object, str)          # report, error

    def __init__(self, book: Book, rows, out: Path, overlay: bool = False, bridge_style: str = "italic"):
        super().__init__()
        self.book, self.rows, self.out, self.overlay = book, rows, out, overlay
        self.bridge_style = bridge_style

    def run(self):
        try:
            report = ex.export(self.book, self.rows, self.out, self.progress.emit, overlay=self.overlay,
                               bridge_style=self.bridge_style)
            self.finished.emit(report, "")
        except Exception as exc:
            self.finished.emit(None, f"{type(exc).__name__}: {exc}")


class ExportDialog(QDialog):
    def __init__(self, book: Book, settings: Settings, parent=None):
        super().__init__(parent)
        self.book, self.settings = book, settings
        self.setWindowTitle(f"Export EPUB: {book.display_title}")
        self.thread: QThread | None = None
        self.rows = ex.chapter_rows(book)

        intro = QLabel("Choose what each chapter becomes in the exported EPUB. Select several rows "
                       "(Shift/Ctrl-click, or Ctrl+A) and pick a choice for all of them. Everything else in "
                       "the book (cover, contents, styles, pictures) is kept as the publisher made it.")
        intro.setWordWrap(True)
        intro.setObjectName("DropHint")

        t = self.table = QTableWidget(len(self.rows), 4)
        t.setHorizontalHeaderLabels(["#", "Chapter", "Words", "In the export"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(4):
            h.setSectionResizeMode(c, QHeaderView.Stretch if c == 1 else QHeaderView.ResizeToContents)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        t.doubleClicked.connect(lambda idx: self._cycle(idx.row()))
        for key, choice in (("A", "abridged"), ("F", "full"), ("L", "omit")):
            QShortcut(QKeySequence(key), t, lambda c=choice: self._set(c))

        self.set_btns = []
        choose = QHBoxLayout()
        choose.addWidget(QLabel("Set selected to:"))
        for choice, label in (("abridged", "Abridged (A)"), ("full", "Full (F)"), ("omit", "Leave out (L)")):
            b = button(label)
            b.clicked.connect(lambda _=False, c=choice: self._set(c))
            choose.addWidget(b)
            self.set_btns.append(b)
        choose.addStretch(1)
        self.summary = QLabel()
        self.summary.setObjectName("Meta")

        name = sanitize_filename(f"{book.display_title} (Abridged)") + ".epub"
        folder = Path(settings.export_dir) if settings.export_dir else book.folder
        self.path = QLineEdit(str(folder / name))
        browse = button("Browse…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Save as"))
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)

        ok, why = ex.can_sync(book)
        self.audio = QCheckBox("Include synced audio (EPUB 3 Media Overlays)")
        self.audio.setEnabled(ok)
        self.audio.setChecked(ok and settings.export_audio)
        self.audio.setToolTip(
            "Puts the audiobook inside the EPUB with the timing of every sentence, so readers that "
            "support Media Overlays (Thorium, Storyteller, Apple Books…) play it with the text highlighted. "
            "Abridged chapters play only what's kept, with spoken bridges if you made them. The file gets "
            "as big as the audio. " + ("" if ok else why))
        if not ok:
            self.audio.setText(self.audio.text() + f": {why}")

        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.export_btn = button("Export", accent=True)
        self.export_btn.clicked.connect(self._export)
        close = button("Close")
        close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.bar)
        bottom.addWidget(close)
        bottom.addWidget(self.export_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(t, 1)
        layout.addLayout(choose)
        layout.addWidget(self.summary)
        layout.addLayout(path_row)
        layout.addWidget(self.audio)
        layout.addLayout(bottom)
        self.resize(720, 640)
        self._fill()

    # ------------------------------------------------------------ table
    def _fill(self):
        t, theme = self.table, th.current()
        muted = self.palette().placeholderText()
        for row, r in enumerate(self.rows):
            num = QTableWidgetItem(str(r.number))
            title = QTableWidgetItem(r.title)
            if r.chapter is None:
                title.setToolTip("Deleted from this book in AbridgeIt, but still in the EPUB")
                title.setForeground(muted)
            words = QTableWidgetItem(f"{r.words:,}")
            words.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            label = ex.CHOICES[r.choice] + (f" ({r.keep}%)" if r.choice == "abridged" and r.keep else "")
            what = QTableWidgetItem(label)
            if r.choice == "abridged":
                what.setForeground(self._color(theme.accent))
            elif r.choice == "omit":
                what.setForeground(muted)
            for c, item in enumerate((num, title, words, what)):
                t.setItem(row, c, item)
        self._summarize()

    @staticmethod
    def _color(hex_):
        from PySide6.QtGui import QBrush, QColor
        return QBrush(QColor(hex_))

    def _summarize(self):
        total = sum(r.words for r in self.rows)
        kept = 0
        for r in self.rows:
            if r.choice == "full":
                kept += r.words
            elif r.choice == "abridged" and r.chapter is not None and r.keep is not None:
                v = self.book.store.version(r.chapter, r.keep)
                kept += v.words_kept if v else r.words
        counts = {c: sum(r.choice == c for r in self.rows) for c in ex.CHOICES}
        self.summary.setText(f"{counts['abridged']} abridged, {counts['full']} full, {counts['omit']} left out · "
                             f"about {kept:,} of {total:,} words ({kept / max(1, total):.0%}), plus bridges")

    def _selected(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _set(self, choice: str):
        skipped = 0
        for row in self._selected():
            r = self.rows[row]
            if choice == "abridged" and r.keep is None:
                skipped += 1
                continue
            r.choice = choice
        self._fill()
        if skipped:
            self.status.setText(f"{skipped} selected chapter(s) have no abridged version, so they stay as they were.")

    def _cycle(self, row: int):
        r = self.rows[row]
        order = ["abridged", "full", "omit"] if r.keep is not None else ["full", "omit"]
        r.choice = order[(order.index(r.choice) + 1) % len(order)] if r.choice in order else order[0]
        self._fill()

    def _menu(self, pos):
        if not self._selected():
            return
        m = QMenu(self)
        for choice, label in (("abridged", "Abridged"), ("full", "Full"), ("omit", "Leave out")):
            m.addAction(label, lambda c=choice: self._set(c))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save the abridged EPUB", self.path.text(), "EPUB (*.epub)")
        if f:
            self.path.setText(f if f.lower().endswith(".epub") else f + ".epub")

    # ------------------------------------------------------------ export
    def _export(self):
        if self.thread:
            return
        out = Path(self.path.text().strip())
        if not out.name:
            return
        if self.book.epub and out.resolve() == Path(self.book.epub).resolve():
            QMessageBox.warning(self, "Export", "That's the original EPUB. Choose another file name.")
            return
        if out.exists() and QMessageBox.question(self, "Export", f"Replace {out.name}?") != QMessageBox.Yes:
            return
        ex.save_choices(self.book, self.rows)
        self.settings.export_dir = str(out.parent)
        overlay = self.audio.isEnabled() and self.audio.isChecked()
        if self.audio.isEnabled():
            self.settings.export_audio = self.audio.isChecked()
        self.settings.save()
        self.export_btn.setEnabled(False)
        self.audio.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.worker = _Worker(self.book, self.rows, out, overlay, self.settings.bridge_style)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(lambda m, f: (self.status.setText(m), self.bar.setValue(int(f * 100))))
        self.worker.finished.connect(self._done)
        self.thread.start()

    def _done(self, report, error: str):
        self.thread.quit()
        self.thread.wait()
        self.thread = None
        self.bar.hide()
        self.export_btn.setEnabled(True)
        self.audio.setEnabled(ex.can_sync(self.book)[0])
        if error:
            self.status.setText(f"Export failed: {error}")
            return
        msg = (f"Saved {report.path.name}: {report.abridged} abridged, {report.full} full, "
               f"{report.omitted} left out · {report.words_after:,} of {report.words_before:,} words.")
        if report.unmatched:
            msg += " Couldn't find in the EPUB's pages (left as they were): " + ", ".join(report.unmatched[:5])
        if report.synced:
            hours = report.audio_seconds / 3600
            msg += (f"\n\nSynced audio: {report.synced} chapter(s), {hours:.1f} h"
                    f" ({report.path.stat().st_size / 1e6:,.0f} MB).")
            if report.upgraded:
                msg += " The book was EPUB 2, so it was raised to EPUB 3 (needed for synced audio)."
            text_only = [t for t in report.unsynced if t not in report.unmatched]
            if text_only:
                more = f" and {len(text_only) - 5} more" if len(text_only) > 5 else ""
                msg += " Text only (no timing): " + ", ".join(text_only[:5]) + more + "."
        self.status.setText(msg)
        box = QMessageBox(self)
        box.setWindowTitle("Export")
        box.setText(msg)
        show = box.addButton("Show in Explorer", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is show:
            show_in_explorer(report.path)

    def done(self, r):
        if self.thread:
            return                       # let a running export finish
        super().done(r)
