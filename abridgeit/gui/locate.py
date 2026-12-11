"""Finding a book's linked files after they moved: the user picks one, the rest are looked for beside it, and
if a whole folder moved (or the library is on another computer with the files elsewhere), every other book's
missing files in that folder are looked for in the new place too."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from ..audio import AUDIO_EXTS
from ..library import Book, moved_folder

FILTER = f"Book files (*.epub *.txt *.md {' '.join(f'*{e}' for e in sorted(AUDIO_EXTS))});;All files (*)"


def locate_missing(parent: QWidget, book: Book, library: list[Book]) -> bool:
    """Ask where one of the book's missing files is now and re-link what can be found. False if cancelled."""
    first = Path(book.missing[0])
    start = next((str(p) for p in first.parents if p.exists()), "")
    f, _ = QFileDialog.getOpenFileName(parent, f"Where is {first.name} now?", start, FILTER)
    if not f:
        return False
    found = Path(f)
    old = next((m for m in book.missing if Path(m).name.lower() == found.name.lower()), None)
    book.relink(found)
    move = moved_folder(old, found.resolve()) if old else None
    if move:
        book.repoint(*move)
    report = []
    if book.missing:
        report.append(f"Still missing for {book.display_title}:\n" + "\n".join(f"  {m}" for m in book.missing[:12]))
    others = [b for b in library if b.folder != book.folder and move and b.missing_under(move[0])]
    if others:
        n = len(others)
        ask = (f"{n} other book{'s' * (n != 1)} {'have' if n != 1 else 'has'} missing files that were in\n"
               f"  {move[0]}\n\nLook for them in\n  {move[1]}?")
        if QMessageBox.question(parent, "Find moved files", ask) == QMessageBox.Yes:
            files = sum(b.repoint(*move) for b in others)
            still = [b for b in others if b.missing]
            done = n - len(still)
            line = f"Found {files} file{'s' * (files != 1)}: {done} of {n} book{'s' * (n != 1)} complete again."
            if still:
                line += "\n\nStill missing files:\n" + "\n".join(f"  {b.display_title}" for b in still[:12])
                line += "\n\n(Right-click one → Locate missing files… to find them elsewhere.)"
            report.append(line)
    if report:
        QMessageBox.information(parent, "Find moved files", "\n\n".join(report))
    return True
