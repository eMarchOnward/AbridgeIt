"""Prepare for TTS: what the voice would say differently from how it's written (Roman numerals, units,
fractions, symbols), to review. Ported from NarrateIt, which rewrote the chapter files; here the choices are
the book's spoken forms (spoken_forms.py), so the text is shown as written and the voice says it as chosen."""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .. import spoken_forms
from ..library import Book
from .common import button
from .voices_window import _Task, note

KEY_ROLE = Qt.UserRole


class PrepareDialog(QDialog):
    def __init__(self, book: Book, chapters: list, parent=None):
        super().__init__(parent)
        from ..speech import prepare
        self.prepare = prepare
        self.book, self.chapters = book, chapters
        self.forms = spoken_forms.load(book)
        self.setWindowTitle(f"Prepare for TTS – {book.display_title}")
        self.resize(1000, 700)
        self._task: _Task | None = None
        self._stop: threading.Event | None = None
        self._progress = 0.0
        self._groups: dict[str, list] = {}
        self.saved = False

        title = QLabel(f"How the voice says “{book.display_title}”")
        title.setObjectName("DetailTitle")
        intro = note(
            "What the voice would say differently from how it's written, in the chapters it narrates. Ticked: "
            "said as shown in “Said as” (double-click to change it). Unticked: said as written. The text in the "
            "reader stays as it is; narrating again re-speaks only the sentences that change. Years, money, times, "
            "ranges and abbreviations like Dr. and e.g. are already said right, so they aren't listed.")

        self.scan_btn = button("Scan", accent=True)
        self.scan_btn.clicked.connect(self._scan)
        self.stop_btn = button("Stop")
        self.stop_btn.clicked.connect(lambda: self._stop and self._stop.set())
        self.stop_btn.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        self.status = QLabel()
        self.status.setObjectName("Meta")
        self.status.setWordWrap(True)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Written", "Said as (double-click to change)", "Times", "Example"])
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.itemDoubleClicked.connect(self._edit)
        self.tree.itemChanged.connect(lambda *_: self._count())
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 260)

        all_btn = button("Tick all")
        all_btn.clicked.connect(lambda: self._tick_all(True))
        none_btn = button("Untick all")
        none_btn.clicked.connect(lambda: self._tick_all(False))
        reset_btn = button("Suggestions", tip="Put back the suggested words for every row (and tick them)")
        reset_btn.clicked.connect(self._reset)
        self.save_btn = button("Save", accent=True)
        self.save_btn.clicked.connect(self._save)
        self.save_btn.setEnabled(False)
        close = button("Close")
        close.clicked.connect(self.reject)

        top = QHBoxLayout()
        top.addStretch(1)
        top.addWidget(self.scan_btn)
        top.addWidget(self.stop_btn)
        bottom = QHBoxLayout()
        for w in (all_btn, none_btn, reset_btn):
            bottom.addWidget(w)
        bottom.addStretch(1)
        bottom.addWidget(self.save_btn)
        bottom.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addWidget(self.tree, 1)
        lay.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.timeout.connect(lambda: self.progress.setValue(round(self._progress * 1000)))
        QTimer.singleShot(0, self._scan)

    # ── Scanning ─────────────────────────────────────────────────────────────

    def _scan(self):
        if self._task is not None:
            return
        self._stop = threading.Event()
        self._progress = 0.0
        self.tree.clear()
        self._groups = {}
        self.save_btn.setEnabled(False)
        self.status.setText(f"Reading {len(self.chapters)} chapter(s)…")
        self.progress.setValue(0)
        self.progress.show()
        self.scan_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._timer.start(200)

        def progress(fraction: float):
            self._progress = fraction
        book, chapters, stop = self.book, self.chapters, self._stop
        self._task = _Task(lambda: spoken_forms.scan(book, chapters, progress, stop))
        self._task.done.connect(self._scanned)
        self._task.failed.connect(self._failed)
        self._task.start()

    def _ended(self):
        self._timer.stop()
        self.progress.hide()
        self.scan_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if self._task is not None:
            self._task.wait()
        self._task = None

    def _failed(self, message: str):
        self._ended()
        self.status.setText(f"The scan failed: {message}")

    def _scanned(self, findings: list):
        stopped = self._stop is not None and self._stop.is_set()
        self._ended()
        self._show(spoken_forms.groups(findings))
        n = len(findings)
        if not n:
            self.status.setText("Nothing the voice would say differently." + (" (Stopped before the end.)" if stopped else ""))
        else:
            self.status.setText(f"{n} place{'s' * (n != 1)}, {len(self._groups)} different "
                                f"text{'s' * (len(self._groups) != 1)}: {self.prepare.describe(findings)}."
                                + (" Stopped before the end." if stopped else ""))

    # ── The results ──────────────────────────────────────────────────────────

    def _show(self, groups: dict[str, list]):
        self._groups = groups
        self.tree.blockSignals(True)
        self.tree.clear()
        by_kind: dict[str, list[str]] = {}
        for key, g in groups.items():
            by_kind.setdefault(g[0].kind, []).append(key)
        order = list(self.prepare.KIND_NAMES)
        for kind in sorted(by_kind, key=lambda k: (order.index(k) if k in order else 99, k)):
            keys = sorted(by_kind[kind], key=lambda k: (-len(groups[k]), groups[k][0].original.lower()))
            top = QTreeWidgetItem([self.prepare.kind_name(kind), "", str(sum(len(groups[k]) for k in keys)), ""])
            top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            for key in keys:
                g = groups[key]
                f = g[0]
                written, said = f.original.strip(), self.forms.get(key)
                child = QTreeWidgetItem([written, f.suggestion.strip() if said in (None, written) else said,
                                         str(len(g)), f.context])
                child.setData(0, KEY_ROLE, key)
                child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                child.setCheckState(0, Qt.Unchecked if said == written else Qt.Checked)
                examples = "\n\n".join(f"{x.path.stem}:\n{x.context}" for x in g[:5])
                child.setToolTip(3, examples + (f"\n\n… and {len(g) - 5} more" if len(g) > 5 else ""))
                child.setToolTip(0, examples)
                top.addChild(child)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        self.tree.blockSignals(False)
        self._count()

    def _edit(self, item: QTreeWidgetItem, column: int):
        if item.parent() is None:
            return
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        self.tree.editItem(item, 1)

    def _children(self):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                yield top.child(j)

    def _tick_all(self, on: bool):
        for i in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(i).setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    def _reset(self):
        self.tree.blockSignals(True)
        for c in self._children():
            g = self._groups.get(c.data(0, KEY_ROLE)) or []
            if g:
                c.setText(1, g[0].suggestion.strip())
                c.setCheckState(0, Qt.Checked)
        self.tree.blockSignals(False)
        self._tick_all(True)
        self._count()

    def chosen(self) -> dict[str, str]:
        """The spoken forms as the rows say: the book's others kept, the suggestion left out (it's the default)."""
        forms = {k: v for k, v in self.forms.items() if k not in self._groups}
        for c in self._children():
            key = c.data(0, KEY_ROLE)
            g = self._groups.get(key) or []
            if not g:
                continue
            written, suggestion, said = g[0].original.strip(), g[0].suggestion.strip(), c.text(1).strip()
            if c.checkState(0) != Qt.Checked or not said or said == written:
                forms[key] = written
            elif said != suggestion:
                forms[key] = said
        return forms

    def _count(self):
        changed = self.chosen() != self.forms
        as_written = sum(1 for c in self._children() if c.checkState(0) != Qt.Checked)
        self.save_btn.setEnabled(changed)
        if self._groups:
            self.save_btn.setText("Save" + (f" ({as_written} said as written)" if as_written else ""))

    def _save(self):
        self.forms = self.chosen()
        spoken_forms.save(self.book, self.forms)
        self.saved = True
        self._count()
        self.status.setText("Saved. Narrating again re-speaks only the sentences that change; so does speaking "
                            "the bridges again.")

    def reject(self):
        if self._task is not None:
            if self._stop:
                self._stop.set()
            self._task.wait(10000)
        super().reject()
