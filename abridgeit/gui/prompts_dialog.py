"""Prompts used…: the prompts a book's abridgments or summary were made with (prompt_record), to read or copy."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QLabel, QMessageBox, QPlainTextEdit,
                               QVBoxLayout)

from .. import prompt_record


def show_prompts(parent, title: str, files: list[tuple[str, Path]]) -> None:
    """files: (heading, the prompts file) in the order shown; those that don't exist are left out."""
    text = prompt_record.text([(h, p) for h, p in files if p.is_file()])
    if not text:
        QMessageBox.information(parent, title, "No prompts are kept for this yet: they're kept for what's made "
                                               "from now on (abridging, Propose targets, a summary).")
        return
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(980, 760)
    note = QLabel("What Claude was asked, as first asked for each kind of request (a retry adds what went wrong). "
                  "The book's own text is shown as one line. Older versions of the app's prompts are kept in "
                  "the prompt_backups folder.")
    note.setWordWrap(True)
    note.setObjectName("DropHint")
    page = QPlainTextEdit(text)
    page.setReadOnly(True)
    page.setLineWrapMode(QPlainTextEdit.WidgetWidth)
    page.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    copy = buttons.addButton("Copy all", QDialogButtonBox.ActionRole)
    copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
    buttons.rejected.connect(dlg.reject)
    lay = QVBoxLayout(dlg)
    lay.addWidget(note)
    lay.addWidget(page, 1)
    lay.addWidget(buttons)
    dlg.exec()
