"""Downloading and building the English dictionary (dictionary.py), in the background."""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout

from .. import dictionary
from .common import button


class _Worker(QObject):
    progress = Signal(str, float)
    finished = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        src = dictionary.data_dir() / "kaikki-English.jsonl.gz"
        try:
            if not src.exists():
                dictionary.download(src, lambda m, f: self.progress.emit(m, f * 0.5), lambda: self._stop)
            meta = dictionary.build(src, lambda m, f: self.progress.emit(m, 0.5 + f * 0.5), lambda: self._stop)
            src.unlink(missing_ok=True)                 # the database has everything; free the 530 MB
            self.finished.emit(f"Dictionary ready: {int(meta['entries']):,} entries.", True)
        except dictionary.Stopped:
            self.finished.emit("Stopped. Start again to carry on: the download picks up where it left off.", False)
        except Exception as exc:
            self.finished.emit(f"Couldn't make the dictionary: {type(exc).__name__}: {exc}", False)


class DictionaryDialog(QDialog):
    """Stays open on its own while it works, so Settings can be closed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("English dictionary")
        self.setWindowModality(Qt.NonModal)
        meta = dictionary.info()
        about = QLabel(
            "Downloads English Wiktionary as extracted by Kaikki.org (about 530 MB), keeps every entry "
            "(definitions, examples, synonyms, etymology, pronunciations, word forms) in a local database "
            f"({dictionary.db_path()}), then deletes the download. It takes roughly 15–25 minutes."
            + (f"<br><br>Installed now: {int(meta.get('entries', 0)):,} entries, built {meta.get('built', '?')}. "
               "Running it again updates it." if meta else ""))
        about.setWordWrap(True)
        about.setTextFormat(Qt.RichText)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("Meta")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.start_btn = button("Download and build" if not meta else "Update", accent=True)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = button("Stop")
        self.stop_btn.clicked.connect(lambda: self.worker and self.worker.stop())
        self.stop_btn.setEnabled(False)
        close = button("Close")
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.stop_btn)
        row.addWidget(close)
        row.addWidget(self.start_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(about)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)
        lay.addLayout(row)
        self.resize(560, 240)
        self.thread = self.worker = None

    def start(self):
        if self.thread:
            return
        self.worker = _Worker()
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(lambda m, f: (self.status.setText(m), self.bar.setValue(int(f * 1000))))
        self.worker.finished.connect(self._done)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.thread.start()

    def _done(self, msg: str, ok: bool):
        self.thread.quit()
        self.thread.wait()
        self.thread = self.worker = None
        self.status.setText(msg)
        self.start_btn.setEnabled(True)
        self.start_btn.setText("Update")
        self.stop_btn.setEnabled(False)
        if ok:
            self.bar.setValue(1000)

    def closeEvent(self, e):
        if self.thread:                     # keep working in the background; just hide
            self.hide()
            e.ignore()
            return
        super().closeEvent(e)
