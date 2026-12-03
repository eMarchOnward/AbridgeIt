"""Export summaries: several books' summaries, in the order chosen, as one EPUB and/or one audiobook."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import summary_audio as sa, summary_collection as sc, summary_epub as se
from ..audiotools import Stopped
from ..epub import sanitize_filename
from ..library import Book
from ..settings import Settings
from .common import button


def _hours(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{max(1, m)} min"


class _Worker(QObject):
    """Narrates what has to be, then writes the EPUB and the audiobook."""
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self, entries: list[sc.Entry], speak: list[sc.Entry], audio: list[sc.Entry], epub: bool,
                 folder: Path, name: str):
        super().__init__()
        self.entries, self.speak, self.audio, self.epub, self.folder, self.name = entries, speak, audio, epub, folder, name
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        stages = len(self.speak) + bool(self.epub) + bool(self.audio)
        done, made = 0, []

        def step(share: float):
            return lambda msg, f: self.progress.emit(msg, (done + max(0.0, min(1.0, f)) * share) / stages)
        try:
            settings = Settings.load()                   # read only: the narrator voices
            for e in self.speak:
                sa.generate(e.book, settings, step(1.0), lambda: self._stop, sc.items(e))
                done += 1
            if self.epub:
                self.progress.emit("Writing the EPUB…", done / stages)
                path = self.folder / f"{self.name}.epub"
                parts = [se.Part(e.book, sc.doc(e), e.label, se.book_cover(e.book)) for e in self.entries]
                se.write(parts, path, self.name, sc.authors([e.book for e in self.entries]))
                made.append(f"{path.name}: {len(parts)} {'summary' if len(parts) == 1 else 'summaries'}")
                done += 1
            if self.audio:
                path = self.folder / f"{self.name}.m4b"
                seconds, n = sc.export_audio(self.audio, path, self.name, step(1.0), lambda: self._stop)
                made.append(f"{path.name}: {_hours(seconds)} in {n} chapters")
                done += 1
            self.finished.emit("Exported to " + str(self.folder) + ":\n" + "\n".join(made), True)
        except Stopped:
            self.finished.emit("Stopped." + (" Made so far:\n" + "\n".join(made) if made else ""), False)
        except Exception as exc:
            self.finished.emit(f"The export didn't finish.\n\n{type(exc).__name__}: {exc}", False)


class SummariesDialog(QDialog):
    def __init__(self, books: list[Book], settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export summaries")
        self.thread: QThread | None = None
        self.worker: _Worker | None = None
        # every book with a summary; the ones that can't be included are shown, greyed, with why
        self.rows: list[dict] = []
        for b in books:
            kinds, why = sc.choices(b)
            if kinds or why != "no summary yet":
                self.rows.append({"book": b, "kinds": kinds, "kind": kinds[0] if kinds else "", "on": False,
                                  "why": why, "info": {}})

        intro = QLabel("Tick the books to include and put them in order (▲ ▼). The EPUB and the audiobook have "
                       "them in that order, one after another. A novel's recap tells the ending, so it can be "
                       "included once you've finished the book.")
        intro.setWordWrap(True)
        self.table = t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Book", "Version", "Audio", "Length"])
        t.verticalHeader().hide()
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        t.itemChanged.connect(self._ticked)
        up, down = button("▲", tip="Earlier"), button("▼", tip="Later")
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        moves = QVBoxLayout()
        moves.addWidget(up)
        moves.addWidget(down)
        moves.addStretch(1)
        middle = QHBoxLayout()
        middle.addWidget(t, 1)
        middle.addLayout(moves)

        self.want_epub = QCheckBox("EPUB")
        self.want_epub.setChecked(True)
        self.want_audio = QCheckBox("Audiobook (M4B)")
        self.want_audio.setChecked(True)
        self.want_audio.setToolTip("One M4B with a chapter for each section of each summary, the narration with the "
                                   "excerpts from the audiobooks. Books not narrated yet can be narrated first.")
        for box in (self.want_epub, self.want_audio):
            box.toggled.connect(lambda _: self._summarize())
        wants = QHBoxLayout()
        wants.addWidget(QLabel("Make"))
        wants.addWidget(self.want_epub)
        wants.addWidget(self.want_audio)
        wants.addStretch(1)

        self.name = QLineEdit(f"Summaries {time.strftime('%Y-%m-%d')}")
        self.name.textChanged.connect(lambda _: self._summarize())
        library = Path(settings.root_folder) if settings.root_folder else Path.home()
        base = Path(settings.audiobook_dir) if settings.audiobook_dir else library.parent
        self.where = QLineEdit(str(base))
        self.where.textChanged.connect(lambda _: self._summarize())
        self.library = library
        browse = button("Browse…")
        browse.clicked.connect(self._browse)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Name"))
        name_row.addWidget(self.name, 1)
        where_row = QHBoxLayout()
        where_row.addWidget(QLabel("In folder"))
        where_row.addWidget(self.where, 1)
        where_row.addWidget(browse)

        self.summary = QLabel()
        self.summary.setObjectName("Meta")
        self.summary.setWordWrap(True)
        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.export_btn = button("Export", accent=True)
        self.export_btn.clicked.connect(self._export)
        self.close_btn = button("Close")
        self.close_btn.clicked.connect(self._close_or_stop)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.bar)
        bottom.addWidget(self.close_btn)
        bottom.addWidget(self.export_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(middle, 1)
        layout.addLayout(wants)
        layout.addLayout(name_row)
        layout.addLayout(where_row)
        layout.addWidget(self.summary)
        layout.addLayout(bottom)
        self.resize(780, 560)
        self._fill()

    # ------------------------------------------------------------ table
    def _info(self, r: dict) -> dict:
        """Narrated or not, and how long, for the row's version (worked out once)."""
        if r["kind"] not in r["info"]:
            e = sc.Entry(r["book"], r["kind"])
            got = sc.track(e)
            if got:
                info = {"narrated": True, "seconds": sum(s.length for s in got[1])}
            else:
                words = sa.words(e.book, sc.items(e))
                speech, work = sa.estimate(words)
                info = {"narrated": False, "seconds": speech * 60, "work": work}
            r["info"][r["kind"]] = info
        return r["info"][r["kind"]]

    def _fill(self, select: int = -1):
        t = self.table
        t.blockSignals(True)
        t.setRowCount(len(self.rows))
        muted = self.palette().placeholderText()
        for i, r in enumerate(self.rows):
            name = QTableWidgetItem(r["book"].display_title)
            if r["kinds"]:
                name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                name.setCheckState(Qt.Checked if r["on"] else Qt.Unchecked)
            else:
                name.setFlags(Qt.ItemIsSelectable)
                name.setForeground(muted)
                name.setToolTip(r["why"])
            t.setItem(i, 0, name)
            if r["kinds"]:
                box = QComboBox()
                for k in r["kinds"]:
                    box.addItem(sc.KINDS[k], k)
                box.setCurrentIndex(r["kinds"].index(r["kind"]))
                box.currentIndexChanged.connect(lambda _=0, row=r, b=box: self._version(row, b.currentData()))
                t.setCellWidget(i, 1, box)
                info = self._info(r)
                audio = QTableWidgetItem("Narrated" if info["narrated"] else "Not narrated")
                if not info["narrated"]:
                    audio.setToolTip(f"Narrating it takes about {info['work']} minutes on this computer")
                length = QTableWidgetItem(("" if info["narrated"] else "≈ ") + _hours(info["seconds"]))
            else:
                t.removeCellWidget(i, 1)
                t.setItem(i, 1, QTableWidgetItem(""))
                audio, length = QTableWidgetItem(r["why"]), QTableWidgetItem("")
                audio.setForeground(muted)
                audio.setToolTip(r["why"])
            for c, item in ((2, audio), (3, length)):
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                t.setItem(i, c, item)
        t.blockSignals(False)
        if select >= 0:
            t.selectRow(select)
        self._summarize()

    def _ticked(self, item: QTableWidgetItem):
        if item.column() == 0:
            self.rows[item.row()]["on"] = item.checkState() == Qt.Checked
            self._summarize()

    def _version(self, r: dict, kind: str):
        r["kind"] = kind
        self._fill(self.rows.index(r))

    def _move(self, by: int):
        i = self.table.currentRow()
        j = i + by
        if 0 <= i < len(self.rows) and 0 <= j < len(self.rows) and self.thread is None:
            self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
            self._fill(j)

    def _chosen(self) -> list[dict]:
        return [r for r in self.rows if r["on"] and r["kinds"]]

    def _summarize(self):
        chosen = self._chosen()
        if not chosen:
            self.summary.setText("Nothing ticked yet.")
        else:
            infos = [self._info(r) for r in chosen]
            todo = [i for i in infos if not i["narrated"]]
            text = (f"{len(chosen)} {'book' if len(chosen) == 1 else 'books'} · about "
                    f"{_hours(sum(i['seconds'] for i in infos))} of audio")
            if self.want_audio.isChecked() and todo:
                text += (f" · {len(todo)} not narrated yet: about {sum(i['work'] for i in todo)} minutes of work "
                         "to narrate them")
            folder = self._folder()
            if folder:
                text += f"\nSaved in {folder}"
            self.summary.setText(text)
        self.export_btn.setEnabled(bool(chosen) and (self.want_epub.isChecked() or self.want_audio.isChecked())
                                   and self._folder() is not None and self.thread is None)

    def _folder(self) -> Path | None:
        name = sanitize_filename(self.name.text().strip())
        where = self.where.text().strip()
        return Path(where) / name if name and where else None

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Save in folder", self.where.text())
        if d:
            self.where.setText(d)

    # ------------------------------------------------------------ export
    def _export(self):
        chosen, folder = self._chosen(), self._folder()
        if not chosen or folder is None or self.thread is not None:
            return
        try:
            folder.resolve().relative_to(self.library.resolve())
            QMessageBox.warning(self, "Export summaries", "Choose a folder outside the library: every folder in "
                                "it is taken for a book.")
            return
        except ValueError:
            pass
        entries = [sc.Entry(r["book"], r["kind"]) for r in chosen]
        audio, speak = [], []
        if self.want_audio.isChecked():
            todo = [e for e, r in zip(entries, chosen) if not self._info(r)["narrated"]]
            if todo:
                from .. import bridge_audio
                why = bridge_audio.unavailable()
                work = sum(self._info(r)["work"] for r in chosen if not self._info(r)["narrated"])
                names = "\n".join(f"• {e.book.display_title}" for e in todo)
                box = QMessageBox(self)
                box.setWindowTitle("Export summaries")
                box.setIcon(QMessageBox.Question)
                box.setText(f"{len(todo)} of these aren't narrated yet:\n{names}")
                if why:
                    box.setInformativeText(f"Narration isn't available ({why}), so they'd be left out of the "
                                           "audiobook (the EPUB has them).")
                    leave = box.addButton("Leave them out of the audiobook", QMessageBox.AcceptRole)
                    speak_btn = None
                else:
                    box.setInformativeText(f"Narrating them takes about {work} minutes on this computer, and costs "
                                           "nothing. Without it, they're left out of the audiobook (the EPUB has "
                                           "them).")
                    speak_btn = box.addButton("Narrate them, then export", QMessageBox.AcceptRole)
                    leave = box.addButton("Leave them out of the audiobook", QMessageBox.DestructiveRole)
                box.addButton(QMessageBox.Cancel)
                box.exec()
                clicked = box.clickedButton()
                if clicked is speak_btn and speak_btn is not None:
                    speak = todo
                elif clicked is not leave:
                    return
            audio = [e for e, r in zip(entries, chosen) if e in speak or self._info(r)["narrated"]]
        if not self.want_epub.isChecked() and not audio:
            self.status.setText("Nothing to export: none of them is narrated.")
            return
        for ext, want in ((".epub", self.want_epub.isChecked()), (".m4b", bool(audio))):
            path = folder / f"{folder.name}{ext}"
            if want and path.exists() and QMessageBox.question(
                    self, "Export summaries", f"{path.name} is already there. Replace it?") != QMessageBox.Yes:
                return
        self.worker = _Worker(entries, speak, audio, self.want_epub.isChecked(), folder, folder.name)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(lambda m, f: (self.status.setText(m), self.bar.setValue(int(f * 1000))))
        self.worker.finished.connect(self._done)
        self.bar.setValue(0)
        self.bar.show()
        self.close_btn.setText("Stop")
        self._summarize()
        self.thread.start()

    def _done(self, msg: str, ok: bool):
        self.thread.quit()
        self.thread.wait()
        self.thread = self.worker = None
        self.bar.hide()
        self.close_btn.setText("Close")
        for r in self.rows:
            r["info"] = {}                      # narration may have been made
        self._fill(self.table.currentRow())
        self.status.setText(msg.partition("\n")[0])
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Export summaries", msg)

    def _close_or_stop(self):
        if self.worker is not None:
            self.worker.stop()
            self.status.setText("Stopping…")
        else:
            self.reject()

    def reject(self):
        if self.worker is not None:
            self.worker.stop()
            return
        super().reject()
