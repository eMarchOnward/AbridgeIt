"""The question before a job that sends text to a paid voice: the month so far, this job, Continue or Cancel."""
from __future__ import annotations

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget

from .. import paid_voice
from ..speech import usage


def correct_count(parent: QWidget | None, info) -> bool:
    """Ask for this month's count (Google's figure). True if it was changed."""
    name = info.short or info.label
    n, ok = QInputDialog.getInt(parent, f"{name} this month",
                                f"Characters sent to {name} in {usage.month_name()}\n"
                                "(Google Cloud console → Billing, or the API's metrics):",
                                usage.used(info.id), 0, 2_000_000_000, 1000)
    if ok:
        usage.set_used(info.id, n)
    return ok


def confirm(parent: QWidget | None, info, chars: int, what: str) -> bool:
    """True to go ahead. info: the paid Engine (None = a free voice: nothing to ask)."""
    if info is None or chars <= 0:
        return True
    while True:
        box = QMessageBox(QMessageBox.Question, "Paid voice", paid_voice.message(info, chars, what),
                          parent=parent)
        go = box.addButton("Continue", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        fix = box.addButton("Correct the count…", QMessageBox.ActionRole)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is fix:
            correct_count(parent, info)
            continue
        return box.clickedButton() is go
