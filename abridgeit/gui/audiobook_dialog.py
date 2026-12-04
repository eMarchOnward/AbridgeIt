"""Export audiobook: choose, per chapter, the abridged version, the full chapter, or leaving it out, and write
one audio file per chapter in the audiobook's own format, one file, or an M4B with chapter marks."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QMessageBox, QProgressBar, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import audiobook_export as ax
from .. import bridge_audio
from ..audio import format_duration
from ..audiotools import Stopped
from ..epub import sanitize_filename
from ..library import Book
from ..settings import Settings
from . import theme as th
from .common import button, show_in_explorer


class _Worker(QObject):
    """Speaks the bridges of the given chapters (row indices), then exports, unless folder is None."""
    progress = Signal(str, float)
    finished = Signal(object, str)          # report (None if only speaking), error ("stopped" if stopped)

    def __init__(self, book: Book, rows, folder: Path | None, bridges: bool, speak: list[int],
                 settings: Settings, kind: str = "chapters", bitrate: int = 0):
        super().__init__()
        self.book, self.rows, self.folder, self.bridges = book, rows, folder, bridges
        self.kind, self.bitrate = kind, bitrate
        self.speak, self.settings = speak, settings
        self.problems: list[str] = []
        self.stop = False

    def run(self):
        try:
            share = 1.0 if self.folder is None else 0.5 if self.speak else 0.0      # of the bar, for speaking
            n = len(self.speak)
            for k, i in enumerate(self.speak):
                r = self.rows[i]
                if self.stop:
                    raise Stopped()

                def progress(msg, f, k=k, r=r):
                    self.progress.emit(f"[{k + 1}/{n}] {r.chapter.title}: {msg}", share * (k + f) / n)
                try:
                    bridge_audio.generate(self.book, r.chapter, r.keep, self.settings, progress, lambda: self.stop)
                except Stopped:
                    raise
                except Exception as exc:
                    self.problems.append(f"{r.chapter.title}: {type(exc).__name__}: {exc}")
            if self.folder is None:
                self.finished.emit(None, "")
                return
            report = ax.export(self.book, self.rows, self.folder, self.bridges,
                               lambda m, f: self.progress.emit(m, share + (1 - share) * f), lambda: self.stop,
                               self.kind, self.bitrate)
            self.finished.emit(report, "")
        except Stopped:
            self.finished.emit(None, "stopped")
        except Exception as exc:
            self.finished.emit(None, f"{type(exc).__name__}: {exc}")


class AudiobookDialog(QDialog):
    def __init__(self, book: Book, settings: Settings, parent=None):
        super().__init__(parent)
        self.book, self.settings = book, settings
        self.setWindowTitle(f"Export audiobook: {book.display_title}")
        self.thread: QThread | None = None
        self.worker: _Worker | None = None
        self.rows = ax.chapter_rows(book)
        self.info = {}                            # row -> (abridged seconds, bridges, spoken seconds, all spoken)
        self._load_info()

        intro = QLabel(("Choose what each chapter becomes. The audiobook's own audio is copied, not re-encoded "
                        "(an M4B's chapters become M4A files); only spoken bridges are encoded to match it. "
                        if book.audio_files else
                        "The chapters AbridgeIt narrated can be exported; others show as No audio. ")
                       + "Select several rows (Shift/Ctrl-click, Ctrl+A) and pick a choice for all of them.")
        intro.setWordWrap(True)
        intro.setObjectName("DropHint")

        t = self.table = QTableWidget(len(self.rows), 5)
        t.setHorizontalHeaderLabels(["#", "Chapter", "Full", "Abridged", "In the export"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(5):
            h.setSectionResizeMode(c, QHeaderView.Stretch if c == 1 else QHeaderView.ResizeToContents)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        t.doubleClicked.connect(lambda idx: self._cycle(idx.row()))
        for key, choice in (("A", "abridged"), ("F", "full"), ("L", "omit")):
            QShortcut(QKeySequence(key), t, lambda c=choice: self._set(c))

        choose = QHBoxLayout()
        choose.addWidget(QLabel("Set selected to:"))
        for choice, label in (("abridged", "Abridged (A)"), ("full", "Full (F)"), ("omit", "Leave out (L)")):
            b = button(label)
            b.clicked.connect(lambda _=False, c=choice: self._set(c))
            choose.addWidget(b)
        choose.addStretch(1)

        self.bridges = QCheckBox("Include spoken bridges")
        self.bridges.setChecked(settings.audiobook_bridges)
        self.bridges.setToolTip("The bridge voice's short summaries of what was cut, where they sit. Without "
                                "them, the kept parts of an abridged chapter play straight on.")
        self.bridges.toggled.connect(lambda _: self._summarize())
        # chapters chosen abridged whose bridges have no audio yet: they'd play straight on without them
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(f"color: {th.current().warn};")
        self.speak_btn = button("Speak them now")
        self.speak_btn.setToolTip("Make the missing spoken bridges with the bridge voice from Settings "
                                  "(as right-click → Create TTS bridges on the book page)")
        self.speak_btn.clicked.connect(lambda: self._start(None, self._unspoken()))
        warn_row = QHBoxLayout()
        warn_row.addWidget(self.warning, 1)
        warn_row.addWidget(self.speak_btn)
        self.warn_box = QWidget()
        self.warn_box.setLayout(warn_row)
        warn_row.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel()
        self.summary.setObjectName("Meta")
        self.summary.setWordWrap(True)
        self._fmt, note = ax.target_format(book, {})
        self.format_note = QLabel(note)
        self.format_note.setObjectName("DropHint")
        self.format_note.setWordWrap(True)
        self.format_note.setVisible(bool(note))

        # not in the library: every folder there is a book, and a book folder's audio is the book's
        library = Path(settings.root_folder) if settings.root_folder else book.folder.parent
        base = settings.audiobook_base(library.parent)
        self.library = library
        self.kind = QComboBox()
        for k, label in ax.KINDS.items():
            self.kind.addItem(label, k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(settings.audiobook_kind)))
        self.kind.setToolTip("One file per chapter, numbered in book order; the chapters joined into one file; or "
                             "an M4B audiobook with a chapter mark at each chapter (an MP3 book is encoded as AAC)")
        self.bitrate = QComboBox()
        for b in ax.BITRATES:
            self.bitrate.addItem("Automatic" if not b else f"{b} kbit/s", b)
        self.bitrate.setCurrentIndex(max(0, self.bitrate.findData(settings.audiobook_bitrate)))
        self.bitrate.setToolTip(
            "For what has to be encoded: narration by AbridgeIt (automatic: "
            f"{ax.NARRATED_BITRATE} kbit/s, plenty for one voice), and an MP3 audiobook made into an M4B "
            "(automatic: its own bitrate). Bridges in a book's own audio always match it.")
        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel("Make"))
        kind_row.addWidget(self.kind)
        kind_row.addSpacing(16)
        self.bitrate_label = QLabel("Bitrate")
        kind_row.addWidget(self.bitrate_label)
        kind_row.addWidget(self.bitrate)
        kind_row.addStretch(1)
        self._name = sanitize_filename(f"{book.display_title} (Abridged)")
        self._base = base
        if book.output_folder:              # the book's own (as NarrateIt had it): its audiobook goes there
            own = Path(book.output_folder)
            self._base, self._name = own.parent, own.name
        self.path = QLineEdit()
        browse = button("Browse…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        self.path_label = QLabel()
        path_row.addWidget(self.path_label)
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.bitrate.currentIndexChanged.connect(lambda *_: self._kind_changed())
        self._kind_changed()

        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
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
        layout.addWidget(t, 1)
        layout.addLayout(choose)
        layout.addWidget(self.bridges)
        layout.addWidget(self.warn_box)
        layout.addWidget(self.format_note)
        layout.addWidget(self.summary)
        layout.addLayout(kind_row)
        layout.addLayout(path_row)
        layout.addLayout(bottom)
        self.resize(760, 640)
        self._fill()

    def _load_info(self):
        store = self.book.store
        self.info = {}
        for i, r in enumerate(self.rows):
            if r.keep is not None and r.has_audio:
                v = store.version(r.chapter, r.keep)
                if v:
                    clips = bridge_audio.clips(self.book, r.chapter, r.keep) if v.bridges else []
                    self.info[i] = (v.seconds, len(v.bridges), sum(c.seconds for c in clips or []),
                                    clips is not None)

    def _unspoken(self) -> list[int]:
        """Rows exported abridged whose bridges aren't all spoken."""
        return [i for i, r in enumerate(self.rows)
                if r.choice == "abridged" and i in self.info and self.info[i][1] and not self.info[i][3]]

    # ------------------------------------------------------------ table
    def _fill(self):
        t, theme = self.table, th.current()
        muted = self.palette().placeholderText()
        for row, r in enumerate(self.rows):
            num = QTableWidgetItem(r.chapter.number)
            title = QTableWidgetItem(r.chapter.title)
            full = QTableWidgetItem(format_duration(r.seconds) if r.has_audio else "—")
            full.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            info = self.info.get(row)
            abr = QTableWidgetItem(format_duration(info[0]) if info else "")
            abr.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if r.has_audio:
                label = ax.CHOICES[r.choice] + (f" ({r.keep}%)" if r.choice == "abridged" and r.keep else "")
            else:
                label = "No audio"
                for item in (title, full):
                    item.setToolTip("Not matched to the audio (or marked No audio), so it can't be included")
            what = QTableWidgetItem(label)
            if r.choice == "abridged":
                what.setForeground(QBrush(QColor(theme.accent)))
            elif r.choice == "omit":
                what.setForeground(muted)
            if not r.has_audio:
                for item in (num, title, full):
                    item.setForeground(muted)
            for c, item in enumerate((num, title, full, abr, what)):
                t.setItem(row, c, item)
        self._summarize()

    def _summarize(self):
        seconds = 0.0
        bridges = self.bridges.isChecked()
        for i, r in enumerate(self.rows):
            if r.choice == "full":
                seconds += r.seconds
            elif r.choice == "abridged" and i in self.info:
                abr, n, spoken, ok = self.info[i]
                seconds += abr + (spoken if bridges else 0)
        counts = {c: sum(r.choice == c for r in self.rows if r.has_audio) for c in ax.CHOICES}
        self.summary.setText(f"{counts['abridged']} abridged, {counts['full']} full, {counts['omit']} left out · "
                             f"about {format_duration(seconds)}")
        unspoken = [self.rows[i].chapter.title for i in self._unspoken()] if bridges else []
        self.warn_box.setVisible(bool(unspoken))
        if unspoken:
            n = sum(self.info[i][1] for i in self._unspoken())
            more = f" and {len(unspoken) - 3} more" if len(unspoken) > 3 else ""
            why = bridge_audio.unavailable()
            self.warning.setText(
                f"⚠ {len(unspoken)} abridged chapter(s) have bridges that aren't spoken yet ({n} bridges): "
                f"{', '.join(unspoken[:3])}{more}. Exported as they are, their kept parts play straight on, "
                "with no summary of what was cut." + (f"\n{why}" if why else ""))
            self.speak_btn.setEnabled(not why and not self.thread)

    def _selected(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _set(self, choice: str):
        skipped = 0
        for row in self._selected():
            r = self.rows[row]
            if not r.has_audio or (choice == "abridged" and r.keep is None):
                skipped += 1
                continue
            r.choice = choice
        self._fill()
        self.status.setText(f"{skipped} selected chapter(s) can't be {ax.CHOICES[choice].lower()}, so they stay "
                            "as they were." if skipped else "")

    def _cycle(self, row: int):
        r = self.rows[row]
        if not r.has_audio:
            return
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

    def _ext(self) -> str:
        fmt = ax.target_format(self.book, {}, self.bitrate.currentData())[0] if not self.book.audio_files else self._fmt
        return ax.out_ext(self.kind.currentData(), fmt)

    def _kind_changed(self, *_):
        """The path is a folder for one file per chapter, else a file with the kind's extension."""
        kind = self.kind.currentData()
        current = Path(self.path.text().strip()) if self.path.text().strip() else self._base / self._name
        stem = current.stem if current.suffix.lower() in (".m4b", ".m4a", ".mp3") else current.name
        self.path.setText(str(current.with_name(stem + self._ext())))
        self.path_label.setText("Save in folder" if kind == "chapters" else "Save as")
        encodes = not self.book.audio_files or (kind == "m4b" and self._fmt.codec != "aac")
        self.bitrate.setEnabled(encodes)
        self.bitrate_label.setEnabled(encodes)

    def _browse(self):
        current = Path(self.path.text())
        if self.kind.currentData() == "chapters":
            f = QFileDialog.getExistingDirectory(self, "Folder for the audiobook", str(current.parent))
            if f:
                self.path.setText(str(Path(f) / current.name))
        else:
            ext = self._ext()
            f, _ = QFileDialog.getSaveFileName(self, "Save the audiobook", str(current), f"Audio (*{ext})")
            if f:
                self.path.setText(str(Path(f).with_suffix(ext)))

    # ------------------------------------------------------------ export
    def _export(self):
        if self.thread:
            return
        folder = Path(self.path.text().strip())
        if not folder.name:
            return
        if folder.resolve().is_relative_to(self.library.resolve()):
            QMessageBox.warning(self, "Export audiobook", "Choose a folder outside the library: there, the "
                                "exported files would show up as a book of their own, or join this one.")
            return
        if not any(r.choice in ("abridged", "full") and r.has_audio for r in self.rows):
            self.status.setText("Choose at least one chapter.")
            return
        kind = self.kind.currentData()
        if kind == "chapters" and folder.is_dir() and any(folder.iterdir()) and QMessageBox.question(
                self, "Export audiobook", f"{folder.name} already has files in it. Files with the same names are "
                "replaced; others are left. Go on?") != QMessageBox.Yes:
            return
        if kind != "chapters" and folder.exists() and QMessageBox.question(
                self, "Export audiobook", f"{folder.name} already exists. Replace it?") != QMessageBox.Yes:
            return
        speak = self._unspoken() if self.bridges.isChecked() else []
        if speak:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Export audiobook")
            n = sum(self.info[i][1] for i in speak)
            box.setText(f"{len(speak)} abridged chapter(s) have bridges that aren't spoken yet ({n} bridges). "
                        "Without them, those chapters' kept parts play straight on.")
            first = box.addButton("Speak them, then export", QMessageBox.AcceptRole)
            without = box.addButton("Export without them", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            if bridge_audio.unavailable():
                first.setEnabled(False)
                box.setInformativeText(bridge_audio.unavailable())
            box.setDefaultButton(first if first.isEnabled() else without)
            box.exec()
            if box.clickedButton() is without:
                speak = []
            elif box.clickedButton() is not first:
                return
        ax.save_choices(self.book, self.rows)
        self.settings.audiobook_dir = str(folder.parent)
        self.settings.audiobook_bridges = self.bridges.isChecked()
        self.settings.audiobook_kind = kind
        self.settings.audiobook_bitrate = self.bitrate.currentData()
        self.settings.save()
        self._start(folder, speak)

    def _start(self, folder: Path | None, speak: list[int]):
        """Speak the given rows' bridges, then export to folder (None: only speak)."""
        if self.thread or (folder is None and not speak):
            return
        self.export_btn.setEnabled(False)
        self.speak_btn.setEnabled(False)
        self.close_btn.setText("Stop")
        self.bar.setValue(0)
        self.bar.show()
        self.worker = _Worker(self.book, self.rows, folder, self.bridges.isChecked(), speak, Settings.load(),
                              self.kind.currentData(), self.bitrate.currentData())
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(lambda m, f: (self.status.setText(m), self.bar.setValue(int(f * 100))))
        self.worker.finished.connect(self._done)
        self.thread.start()

    def _close_or_stop(self):
        if self.worker and self.thread:
            self.worker.stop = True
            self.status.setText("Stopping after this part…")
            return
        self.reject()

    def _done(self, report, error: str):
        self.thread.quit()
        self.thread.wait()
        exporting, problems = self.worker.folder is not None, self.worker.problems
        self.thread = None
        self.worker = None
        self.bar.hide()
        self.export_btn.setEnabled(True)
        self.close_btn.setText("Close")
        self._load_info()                  # bridges spoken (even before a stop) now count
        self._fill()
        unspoken = ("\nBridges not spoken: " + "; ".join(problems[:4]) + ("…" if len(problems) > 4 else "")
                    if problems else "")
        if error == "stopped":
            self.status.setText(("Stopped. The chapters finished so far are in the folder." if exporting else
                                 "Stopped. The bridges spoken so far are kept.") + unspoken)
            return
        if error:
            self.status.setText(f"{'Export' if exporting else 'Speaking bridges'} failed: {error}{unspoken}")
            return
        if report is None:
            self.status.setText(("Some bridges couldn't be spoken." if problems else "Bridges spoken.") + unspoken)
            return
        saved = (f"Saved {report.files[0].name}" if len(report.files) == 1 and self.kind.currentData() != "chapters"
                 else f"Saved {len(report.files)} file(s) in {report.folder.name}")
        msg = f"{saved}: {report.abridged} abridged, {report.full} full · {format_duration(report.seconds)}."
        if self.book.audio_files:
            msg = msg[:-1] + f". The audiobook's audio was copied as it is ({report.copied} cuts)"
            msg += f"; {report.encoded} part(s) encoded to match it (bridges, narration)." if report.encoded else "."
        if report.reencoded:
            msg += f" {report.reencoded} chapter(s) with bridges were re-encoded as standard AAC."
        if report.format_note:
            msg += "\n\n" + report.format_note
        if report.notes:
            msg += "\n\nNotes: " + "; ".join(report.notes[:6]) + ("…" if len(report.notes) > 6 else "")
        if problems:
            msg += "\n\nThese chapters went without bridges, which couldn't be spoken: " + "; ".join(problems[:4])
        self.status.setText(msg)
        box = QMessageBox(self)
        box.setWindowTitle("Export audiobook")
        box.setText(msg)
        show = box.addButton("Show in Explorer", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is show and report.files:
            show_in_explorer(report.files[0])

    def done(self, r):
        if self.thread:
            return                       # let a running export finish (or Stop it)
        super().done(r)
