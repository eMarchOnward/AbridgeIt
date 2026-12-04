"""Queue & Log: the narration waiting, running and done, and what it has logged.

hub() is the app's one QueueHub: it holds the NarrateQueue, runs it on a background thread, keeps the log,
and tells the windows what happens (the book page refreshes its chapters as each is narrated)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMenu, QPlainTextEdit,
                               QProgressBar, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..narrate_queue import DONE, FAILED, QUEUED, RUNNING, Job, NarrateQueue
from .common import WindowMemory, app_settings, button, show_in_explorer, show_tool_window
from . import theme as th

STATUS_TEXT = {QUEUED: "Waiting", RUNNING: "Narrating", DONE: "Done", FAILED: "Failed"}
LOG_LINES = 5000


def status_text(job: Job) -> str:
    if job.status == QUEUED and job.message:
        return "Stopped"
    return STATUS_TEXT.get(job.status, job.status)


class QueueHub(QObject):
    changed = Signal()                       # jobs added, moved, started, finished…
    log = Signal(str)                        # a line for the log
    progress = Signal(str, str, float)       # book folder, what it's doing, 0..1 of its job
    chapter_done = Signal(str, str)          # book folder, chapter stem
    job_done = Signal(str)                   # book folder

    def __init__(self, path: Path | None = None):
        super().__init__()
        self.queue = NarrateQueue(path)
        self.lines: list[str] = []
        self._thread: threading.Thread | None = None
        self._stop: threading.Event | None = None
        self.log.connect(self._keep)

    def _keep(self, line: str):
        self.lines.append(line)
        del self.lines[:-LOG_LINES]

    def note(self, text: str):
        self.log.emit(time.strftime("%H:%M  ") + text)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def add(self, book, chapters) -> tuple[Job, int]:
        job, new = self.queue.add(book, chapters)
        self.note(f"Queued {book.display_title}: {job.describe()}")
        self.changed.emit()
        return job, new

    def start(self):
        if self.running or not self.queue.pending():
            return
        stop = self._stop = threading.Event()
        self.note("Narrating the queue…")

        def run():
            try:
                self.queue.run(stop, self.note,
                               on_progress=lambda job, msg, p: self.progress.emit(job.book, msg, p),
                               on_chapter=lambda job, stem: (self.chapter_done.emit(job.book, stem),
                                                             self.changed.emit()))
            except Exception:  # noqa: BLE001 - shown in the log, not lost with the thread
                import traceback
                self.note("[ERROR]\n" + traceback.format_exc().rstrip())
            finally:
                self._thread = None
                self._finished(stop)

        self._thread = threading.Thread(target=run, name="AbridgeIt narration queue", daemon=True)
        self._thread.start()
        self.changed.emit()

    def _finished(self, stop: threading.Event):
        """(On the queue's thread.) Tell the windows; carry on with jobs added just as the last one ended."""
        for job in self.queue.snapshot():
            if job.status in (DONE, FAILED) and job.finished and job.finished > time.time() - 5:
                self.job_done.emit(job.book)
        self.changed.emit()
        if not stop.is_set():
            self.note("Queue finished.")

    def stop(self):
        if self._stop is not None and self.running:
            self._stop.set()
            self.note("Stopping after the sentence or paragraph being spoken…")

    def wait(self, seconds: float) -> bool:
        """Wait for the queue to stop (after stop()); False if it's still going."""
        t = self._thread
        if t is not None:
            t.join(seconds)
        return not self.running


_hub: QueueHub | None = None
_window: "QueueWindow | None" = None


def hub() -> QueueHub:
    global _hub
    if _hub is None:
        _hub = QueueHub()
    return _hub


def open_window(settings=None) -> "QueueWindow":
    global _window
    if _window is None:
        from ..settings import Settings
        _window = QueueWindow(hub(), app_settings(settings or Settings.load()))
    _window.refresh()
    show_tool_window(_window)
    return _window


class QueueWindow(QWidget):
    def __init__(self, hub: QueueHub, settings):
        super().__init__(None, Qt.Window)
        self.hub = hub
        self._ids: list[str] = []
        self.setWindowTitle("Queue & Log – AbridgeIt")
        self.memory = WindowMemory(self, settings, "queue_geometry", (860, 620))

        self.start_btn = button("Start", accent=True, tip="Narrate the waiting books, top to bottom")
        self.start_btn.clicked.connect(hub.start)
        self.stop_btn = button("Stop", tip="Stop after the sentence or paragraph being spoken; Start carries on "
                               "with the chapters not narrated yet")
        self.stop_btn.clicked.connect(hub.stop)
        self.buttons = {}
        row = QHBoxLayout()
        row.addWidget(self.start_btn)
        row.addWidget(self.stop_btn)
        row.addStretch(1)
        for key, label, tip in [("up", "▲", "Move up"), ("down", "▼", "Move down"),
                                ("retry", "Retry", "Narrate again (what's already spoken is reused)"),
                                ("remove", "Remove", "Take off the queue (Del)"),
                                ("clear", "Clear finished", "Remove finished and failed jobs")]:
            b = button(label, tip=tip)
            b.clicked.connect(lambda _=False, k=key: self._action(k))
            self.buttons[key] = b
            row.addWidget(b)

        table = self.table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Book", "Chapters", "Status", "Progress"])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 190), (2, 100), (3, 120)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            table.setColumnWidth(col, width)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._context_menu)
        table.doubleClicked.connect(lambda idx: self._open_book(self._job_at(idx.row())))
        table.itemSelectionChanged.connect(self._update_buttons)
        QShortcut(QKeySequence.Delete, table, lambda: self._action("remove"))
        self.current = QLabel()
        self.current.setWordWrap(True)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setStyleSheet("font-family: Consolas; font-size: 9pt;")
        self.log.setPlainText("\n".join(hub.lines))
        clear = button("Clear", tip="Clear the log")
        clear.clicked.connect(lambda: (self.log.clear(), hub.lines.clear()))

        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addLayout(row)
        tl.addWidget(table, 1)
        tl.addWidget(self.current)
        hint = QLabel("Each job reads its book with the narrator voice it has when the job starts · the queue is "
                      "kept when AbridgeIt closes · double-click a job to open its book")
        hint.setObjectName("Meta")
        hint.setWordWrap(True)
        tl.addWidget(hint)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        log_row = QHBoxLayout()
        log_row.addWidget(QLabel("<b>Log</b>"))
        log_row.addStretch(1)
        log_row.addWidget(clear)
        bl.addLayout(log_row)
        bl.addWidget(self.log, 1)
        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(bottom)
        split.setSizes([330, 260])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.addWidget(split, 1)

        hub.log.connect(self.append)
        hub.changed.connect(self.refresh)
        hub.progress.connect(self._progress)
        self.refresh()

    # -------------------------------------------------------------- log
    def append(self, line: str):
        self.log.appendPlainText(line)
        self.log.ensureCursorVisible()

    def _progress(self, folder: str, msg: str, frac: float):
        self.current.setText(msg)
        for row in range(self.table.rowCount()):
            job = self._job_at(row)
            bar = self.table.cellWidget(row, 3)
            if job is not None and job.status == RUNNING and bar is not None:
                bar.setValue(round(frac * 1000))
                bar.setFormat(f"{frac:.0%}")

    # -------------------------------------------------------------- queue
    def _job_at(self, row: int) -> Job | None:
        item = self.table.item(row, 0)
        return self.hub.queue.get(item.data(Qt.UserRole)) if item else None

    def _selected(self) -> list[Job]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [j for j in (self._job_at(r) for r in rows) if j is not None]

    def refresh(self):
        jobs = self.hub.queue.snapshot()
        table = self.table
        ids = [j.id for j in jobs]
        if ids != self._ids:
            selected = {j.id for j in self._selected()}
            table.setRowCount(len(jobs))
            for row in range(len(jobs)):
                for col in range(3):
                    table.setItem(row, col, QTableWidgetItem())
                bar = QProgressBar()
                bar.setRange(0, 1000)
                bar.setTextVisible(True)
                table.setCellWidget(row, 3, bar)
            self._ids = ids
            table.clearSelection()
            for row, job in enumerate(jobs):
                if job.id in selected:
                    table.selectRow(row)
        t = th.current()
        colors = {RUNNING: t.accent, DONE: t.ok, FAILED: t.warn}
        for row, job in enumerate(jobs):
            name, what, status = table.item(row, 0), table.item(row, 1), table.item(row, 2)
            name.setText(job.title)
            name.setData(Qt.UserRole, job.id)
            name.setToolTip(job.book)
            what.setText(job.describe())
            what.setToolTip("\n".join(f"{job.names.get(s, s)}" + (" (abridged)" if m == "abridged" else "")
                                      + ("  ✓" if s in job.done else "") for s, m in job.chapters))
            status.setText(status_text(job))
            status.setToolTip("\n".join([job.message, *job.problems]).strip())
            status.setForeground(QColor(colors.get(job.status, t.text)))
            bar = table.cellWidget(row, 3)
            bar.setValue(round(job.progress * 1000))
            bar.setFormat(f"{job.progress:.0%}")
        running = self.hub.running
        if not running:
            self.current.setText("")
        self.start_btn.setEnabled(not running and any(j.status == QUEUED for j in jobs))
        self.stop_btn.setEnabled(running)
        self._update_buttons()

    def _update_buttons(self):
        jobs = self._selected()
        idle = [j for j in jobs if j.status != RUNNING]
        self.buttons["up"].setEnabled(len(jobs) == 1)
        self.buttons["down"].setEnabled(len(jobs) == 1)
        self.buttons["retry"].setEnabled(any(j.status in (DONE, FAILED) for j in idle))
        self.buttons["remove"].setEnabled(bool(idle))
        self.buttons["clear"].setEnabled(any(j.status in (DONE, FAILED) for j in self.hub.queue.snapshot()))

    def _action(self, action: str):
        jobs = self._selected()
        q = self.hub.queue
        if action == "clear":
            q.clear_finished()
        elif action in ("up", "down") and len(jobs) == 1:
            q.move(jobs[0].id, -1 if action == "up" else 1)
        elif action == "retry":
            for job in jobs:
                if job.status in (DONE, FAILED):
                    q.retry(job.id)
            self.hub.start()
        elif action == "remove":
            for job in jobs:
                q.remove(job.id)
        self.hub.changed.emit()

    def _open_book(self, job: Job | None):
        from .common import main_window
        w = main_window()
        if job is None or w is None or not Path(job.book).is_dir():
            return
        from ..library import Book
        w.open_book(Book.load(Path(job.book)))
        w.raise_()
        w.activateWindow()

    def _context_menu(self, pos):
        job = self._job_at(self.table.indexAt(pos).row())
        if job is None:
            return
        menu = QMenu(self)
        menu.addAction("Open book", lambda: self._open_book(job))
        menu.addAction("Show book folder in Explorer", lambda: show_in_explorer(Path(job.book)))
        menu.addSeparator()
        if job.status in (DONE, FAILED):
            menu.addAction("Retry", lambda: self._action("retry"))
        if job.status != RUNNING:
            menu.addAction("Remove", lambda: self._action("remove"))
        menu.exec(self.table.viewport().mapToGlobal(pos))
