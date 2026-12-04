"""Import NarrateIt library…: NarrateIt's books and settings, brought into AbridgeIt once (narrateit_import.py)."""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .. import narrateit_import as ni
from .common import button


def worth_offering(settings) -> bool:
    """Whether NarrateIt has books or settings AbridgeIt hasn't taken yet."""
    folder = ni.library_folder()
    if not ni.narrateit_settings():
        return False
    if folder and any(f.existing is None for f in ni.find(Path(folder), settings.root)):
        return True
    return bool(ni.import_settings(copy.deepcopy(settings), dry=True))


class NarrateItDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.imported = False
        self.setWindowTitle("Import NarrateIt library")
        self.resize(720, 560)
        intro = QLabel("NarrateIt's books become AbridgeIt books made from their chapter text (edits made in "
                       "NarrateIt are kept), with their cover, narrator voice, dictionaries, chapters left out "
                       "and output folder. Books AbridgeIt has already are skipped; finished audiobooks are left "
                       "where they are, and NarrateIt's own files aren't changed. Its settings come too, where "
                       "AbridgeIt has none of its own.")
        intro.setWordWrap(True)
        self.folder = QLineEdit(ni.library_folder())
        self.folder.setPlaceholderText("NarrateIt's library folder")
        browse = button("Browse…")
        browse.clicked.connect(self._browse)
        self.folder.editingFinished.connect(self.refresh)
        row = QHBoxLayout()
        row.addWidget(QLabel("NarrateIt library"))
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Book", "Chapters", ""])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 380)
        self.tree.setColumnWidth(1, 70)
        self.settings_note = QLabel()
        self.settings_note.setWordWrap(True)
        self.settings_note.setObjectName("Meta")
        self.box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = self.box.addButton("Import", QDialogButtonBox.AcceptRole)
        self.box.accepted.connect(self._import)
        self.box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(row)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.settings_note)
        lay.addWidget(self.box)
        self.refresh()

    def _browse(self):
        f = QFileDialog.getExistingDirectory(self, "NarrateIt's library folder", self.folder.text())
        if f:
            self.folder.setText(str(Path(f)))
            self.refresh()

    def refresh(self):
        self.found = ni.find(Path(self.folder.text().strip()), self.settings.root) \
            if self.folder.text().strip() else []
        self.tree.clear()
        for f in self.found:
            left_out = len(f.meta.get("not_narrated") or [])
            item = QTreeWidgetItem([f.display, str(len(f.files)),
                                    f"already in AbridgeIt" if f.existing else
                                    "new" + (f", {left_out} left out" if left_out else "")])
            item.setToolTip(0, str(f.folder))
            if f.existing:
                item.setToolTip(2, str(f.existing.folder))
                for c in range(3):
                    item.setForeground(c, self.palette().placeholderText())
            self.tree.addTopLevelItem(item)
        new = [f for f in self.found if f.existing is None]
        self.pending_settings = ni.import_settings(copy.deepcopy(self.settings), dry=True)
        lines = (["Settings that come too: " + "; ".join(self.pending_settings) + "."] if self.pending_settings
                 else ["AbridgeIt has its own settings for everything NarrateIt's would set."])
        if not self.found:
            lines.insert(0, "No NarrateIt books in that folder.")
        self.settings_note.setText("\n".join(lines))
        self.go.setText(f"Import {len(new)} book{'s' if len(new) != 1 else ''}" +
                        (" and settings" if self.pending_settings else "") if new else
                        "Import settings" if self.pending_settings else "Import")
        self.go.setEnabled(bool(new or self.pending_settings))

    def _import(self):
        root = self.settings.root
        new = [f for f in self.found if f.existing is None]
        if new and not (root and root.is_dir()):
            QMessageBox.information(self, "Import NarrateIt library", "Choose AbridgeIt's library folder first "
                                    "(Settings → General).")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            brought = ni.import_settings(self.settings)
            report = ["Settings: " + "; ".join(brought) + "."] if brought else []
            if new:
                report += ni.import_books(self.found, root, self.settings)
            self.settings.save()
        finally:
            QApplication.restoreOverrideCursor()
        self.imported = True
        dlg = QDialog(self)
        dlg.setWindowTitle("Imported")
        text = QPlainTextEdit("\n".join(report) or "Nothing to import.")
        text.setReadOnly(True)
        ok = QDialogButtonBox(QDialogButtonBox.Ok)
        ok.accepted.connect(dlg.accept)
        lay = QVBoxLayout(dlg)
        lay.addWidget(text)
        lay.addWidget(ok)
        dlg.resize(640, 360)
        dlg.exec()
        self.accept()
