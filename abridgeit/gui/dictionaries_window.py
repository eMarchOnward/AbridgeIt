"""Dictionaries: the pronunciation dictionaries in the dictionaries folder, and tools to build them.
Ported from NarrateIt's Dictionaries window.

The app's narrator and bridge voices each use an ordered list of dictionaries (Settings → Voices), and each book
can have its own (Book.dictionaries, ahead of its voices'); each dictionary is listed with what uses it. Review…
plays a dictionary's words with any voice, to edit them or take them out (pronunciation_dialog.py).

open_window(settings) shows it (one window for the app). `signals.lists_changed` carries a change to
dictionary lists, change(where, role, dictionaries) -> dictionaries, with where "app" or a book's folder:
open voice editors make it to their own lists, so a dialog that's open doesn't save its old lists over it.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QVBoxLayout, QWidget)

from .. import bridge_audio, dictionary_files as df, voice_sets, voices
from .common import WindowMemory, app_settings, button, edit_books, show_in_explorer, show_tool_window
from .dictpicker import DictionaryPickerDialog
from .voices_window import PREVIEW_DIR, _Task, hbox, note
from .voices_window import signals as voice_signals

_IPA_VOWELS = set("aeiouyɑɐɒæɛɜɪʊʌəɚɝɔøœɘɵɤɯᵻAIOQWY")  # capitals: Misaki diphthongs
ROLE_MARK = {"narrator": "N", "bridge": "B"}     # also the order they're listed in


class _Signals(QObject):
    lists_changed = Signal(object)   # change(where, role, dictionaries) -> dictionaries
    files_changed = Signal()         # dictionaries were made, combined or deleted


signals = _Signals()
_window: "DictionariesWindow | None" = None


def open_window(settings, path: str = "") -> "DictionariesWindow":
    """Show the Dictionaries window (one for the app), on the dictionary at path if one is given."""
    global _window
    if _window is None:
        _window = DictionariesWindow(app_settings(settings))
    _window.refresh()
    if path:
        _window._select(path)
    show_tool_window(_window)
    return _window


def respelling_phonemes(speaker, respelling: str) -> str:
    """Phonemes for a respelling like 'fanner uh ZOH ik', joined into one word.

    espeak stresses every word of a respelling, so only one stress is kept: on the part in
    CAPITALS if there is one, else on the first part.
    """
    words = respelling.split()
    stressed = next((i for i, wd in enumerate(words) if len(wd) > 1 and wd.isupper()), None)
    ps = speaker.phonemes(" ".join(words).lower()).strip().strip(".,;:!?").strip()
    parts = ps.split()
    if len(parts) < 2:
        return ps

    def unstressed(p):  # an unstressed "uh" is a schwa
        return p.replace("ˈ", "").replace("ˌ", "").replace("ʌ", "ə")

    if stressed is None or len(parts) != len(words):
        # keep the first part as espeak stressed it, unstress the rest
        return parts[0] + "".join(unstressed(p) for p in parts[1:])
    out = []
    for i, p in enumerate(parts):
        p = p.replace("ˈ", "").replace("ˌ", "") if i == stressed else unstressed(p)
        if i == stressed:
            v = next((j for j, c in enumerate(p) if c in _IPA_VOWELS), 0)
            p = p[:v] + "ˈ" + p[v:]
        out.append(p)
    return "".join(out)


# ── Changes to dictionary lists (pure, so they can be tested) ───────────────

def without(lst: list[str], path: str) -> list[str]:
    return [p for p in lst if not df.same(p, path)]


def uses_all(lst, sources: list[str]) -> bool:
    """lst has every one of sources, in the same order."""
    keys = [os.path.normcase(os.path.abspath(p)) for p in lst or []]
    wanted = [os.path.normcase(os.path.abspath(p)) for p in sources]
    return all(k in keys for k in wanted) and [k for k in keys if k in wanted] == wanted


def combined_in(lst: list[str], sources: list[str], target: str) -> list[str]:
    """lst with target in place of sources (where the first of them was)."""
    wanted = {os.path.normcase(os.path.abspath(p)) for p in sources}
    out: list[str] = []
    for p in lst:
        if os.path.normcase(os.path.abspath(p)) in wanted:
            if not any(df.same(q, target) for q in out):
                out.append(str(target))
        elif not df.same(p, target):
            out.append(p)
    return out


def _ask(parent, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.StandardButton.Yes


def _warn(parent, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


class DictionariesWindow(QWidget):
    def __init__(self, settings):
        super().__init__(None, Qt.Window)
        self.settings = settings
        self._task: _Task | None = None
        self._player = None
        self._book_cache: list | None = None
        self.setWindowTitle("Dictionaries – AbridgeIt")
        self.memory = WindowMemory(self, settings, "dictionaries_geometry", (780, 740))

        new_btn = button("New…", tip="Create an empty dictionary in the dictionaries folder")
        new_btn.clicked.connect(self._new_dictionary)
        review_btn = button("Review…", accent=True, tip="The selected dictionary's words in a list: play them one "
                            "by one or all together with any voice, edit them, untick the ones to take out")
        review_btn.clicked.connect(lambda: self._review(self._selected()))
        add_words_btn = button("Add Words…", tip="Go through a list of words and add the ones you respell to the "
                               "selected dictionary")
        add_words_btn.clicked.connect(lambda: self._word_list(new=False))
        edit_btn = button("Edit…", tip="Go through the selected dictionary's entries one at a time: "
                          "listen, change them, Accept or Skip")
        edit_btn.clicked.connect(lambda: self._walk_dictionary(self._selected()))
        combine_btn = button("Combine…", tip="Make one dictionary from several, keeping just the entries that are "
                             "used when they're used together (a word's entry in the higher one wins)")
        combine_btn.clicked.connect(self._combine)
        open_btn = button("Open Folder", tip="The library's _dictionaries folder, where they're kept")
        open_btn.clicked.connect(lambda: df.folder(self.settings) and os.startfile(df.folder(self.settings)))

        self.folder_label = note("")
        self.list = QListWidget()
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda item: self._open(item.data(Qt.UserRole)))
        self.list.currentItemChanged.connect(self._update_entry_status)
        self.list.setAlternatingRowColors(False)
        # the voice Add Words and Edit try words with (they show it as their own Voice and set it here)
        self.voice = QComboBox(self)
        self.voice.hide()
        self._voice_key = "role:narrator"
        self.voice.currentIndexChanged.connect(lambda *_: setattr(self, "_voice_key", self.voice.currentData()))
        self.entry_status = note("")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        title = QLabel("Dictionaries")
        title.setObjectName("DetailTitle")
        lay.addWidget(title)
        lay.addWidget(self.folder_label)
        lay.addWidget(hbox(new_btn, add_words_btn, review_btn, edit_btn, combine_btn, None, open_btn))
        lay.addWidget(self.list, 1)
        self.coverage = note("")
        lay.addWidget(self.coverage)
        lay.addWidget(self.entry_status)
        lay.addWidget(note("Double-click to open in your text editor; right-click for which of the app's voices "
                           "use it (Settings → Voices has their order). A book chooses its own in its settings "
                           "(Voices), and any book can use any of them."))

        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda *_: self.refresh())
        voice_signals.changed.connect(self._fill_voices)
        self._fill_voices()
        self.refresh()

    def showEvent(self, e):
        self._book_cache = None        # the library may have changed while the window was hidden
        super().showEvent(e)

    # ── The list ─────────────────────────────────────────────────────────────

    def _books(self) -> list:
        if self._book_cache is None:
            from ..library import scan_library
            root = self.settings.root
            try:
                self._book_cache = scan_library(root) if root else []
            except Exception:
                self._book_cache = []
        return self._book_cache

    def _fill_voices(self):
        current = self._voice_key
        self.voice.blockSignals(True)
        self.voice.clear()
        for role, label in ((r, voices.ROLES[r]) for r in ROLE_MARK):
            self.voice.addItem(f"{label.rstrip('s')} voice ({voices.describe(voices.app_profile(self.settings, role))})",
                               f"role:{role}")
        try:
            for name in voice_sets.names():
                self.voice.addItem(f"Named voice: {name}", f"named:{name}")
        except Exception:
            pass
        self.voice.setCurrentIndex(max(0, self.voice.findData(current)))
        self.voice.blockSignals(False)
        self._voice_key = self.voice.currentData()

    def refresh(self):
        """List the dictionaries folder and the ones the app's voices use, keeping the selection."""
        lists = df.app_lists(self.settings)
        selected = self._selected()
        folder = df.folder(self.settings)
        self.folder_label.setText(str(Path(folder)) if folder else
                                  "Choose a library folder in Settings first: the dictionaries are kept in it.")
        files = df.files(self.settings)
        for lst in lists.values():
            files += [p for p in lst if not any(df.same(p, f) for f in files)]
        self.list.blockSignals(True)
        self.list.clear()
        for path in files:
            users = self._users(path, short=True)
            missing = "  (not found)" if not os.path.isfile(path) else ""
            item = QListWidgetItem(f"{Path(path).name}{missing}" + (f"   (used by {', '.join(users)})" if users else ""))
            item.setData(Qt.UserRole, path)
            item.setToolTip(str(Path(path)) + (f"\nUsed by {', '.join(self._users(path))}" if users else ""))
            self.list.addItem(item)
            if selected and df.same(path, selected):
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        watched = self.watcher.directories()
        if watched != ([folder] if folder else []):
            if watched:
                self.watcher.removePaths(watched)
            if folder:
                self.watcher.addPath(folder)
        self._update_entry_status()

    def _selected(self) -> str:
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else ""

    def _select(self, path):
        for i in range(self.list.count()):
            if df.same(self.list.item(i).data(Qt.UserRole), path):
                self.list.setCurrentRow(i)

    # ── Which voices use which ───────────────────────────────────────────────

    def change_lists(self, change, books: bool = False):
        """Make change(where, role, dictionaries) -> dictionaries to the app's voices (and the library's books'
        own voices too, with books), save, and tell open voice editors."""
        for role, lst in df.app_lists(self.settings).items():
            new = change("app", role, lst)
            if new != lst:
                df.set_app_list(self.settings, role, new)
        self.settings.save()
        if books:
            def edit(book):
                done = False
                if book.dictionaries:                            # its own, first in both voices
                    new = change(book.folder, "book", list(book.dictionaries))
                    if new != book.dictionaries:
                        book.dictionaries = new
                        done = True
                for role, p in (book.voices or {}).items():
                    if isinstance(p, dict) and p.get("dictionaries"):
                        new = change(book.folder, role, list(p["dictionaries"]))
                        if new != p["dictionaries"]:
                            p["dictionaries"] = new
                            done = True
                return done
            edit_books(self._books(), edit)
        signals.lists_changed.emit(change)
        self.refresh()
        self._fill_voices()

    def _set_role_list(self, role: str, dictionaries: list[str]):
        self.change_lists(lambda where, r, lst: list(dictionaries) if where == "app" and r == role else lst)

    def _choose_for(self, role: str):
        dialog = DictionaryPickerDialog(self, df.files(self.settings), df.app_lists(self.settings)[role])
        dialog.setWindowTitle(f"The {voices.ROLES[role].rstrip('s').lower()}'s dictionaries")
        if dialog.exec():
            self._set_role_list(role, dialog.chosen())

    def _context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        path = item.data(Qt.UserRole)
        lists = df.app_lists(self.settings)
        menu = QMenu(self)
        menu.addAction("Review…", lambda: self._review(path))
        menu.addAction("Edit…", lambda: self._walk_dictionary(path))
        menu.addAction("Open", lambda: self._open(path))
        menu.addSeparator()
        for role, label in ((r, voices.ROLES[r]) for r in ROLE_MARK):
            who = label.rstrip("s").lower()
            lst = lists[role]
            if any(df.same(p, path) for p in lst):
                menu.addAction(f"Not Used by the {who.capitalize()}",
                               lambda r=role, lst=lst: self._set_role_list(r, without(lst, path)))
            else:
                menu.addAction(f"Use for the {who.capitalize()}",
                               lambda r=role, lst=lst: self._set_role_list(r, lst + [path]))
        for role, label in ((r, voices.ROLES[r]) for r in ROLE_MARK):
            menu.addAction(f"The {label.rstrip('s').capitalize()}'s Dictionaries…", lambda r=role: self._choose_for(r))
        menu.addSeparator()
        menu.addAction("Combine Dictionaries…", self._combine)
        menu.addAction("Convert Phonemes to Standard IPA", lambda: self._tidy(path))
        menu.addAction("Show in Explorer", lambda: show_in_explorer(Path(path)))
        menu.addSeparator()
        menu.addAction("Delete…", lambda: self._delete(path))
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _users(self, path: str, short: bool = False) -> list[str]:
        """What uses a dictionary: the app's voices ("global narrator"), then books (by title; short: a count
        past two)."""
        out = [f"{'global' if short else 'the app’s'} {voices.ROLES[r].rstrip('s').lower()}"
               for r, lst in sorted(df.app_lists(self.settings).items(), key=lambda x: x[0] != "narrator")
               if any(df.same(p, path) for p in lst)]
        books = [b.display_title for b in self._books()
                 if any(df.same(p, path) for lst in df.book_lists(b).values() for p in lst)]
        if short and len(books) > 2:
            return out + [f"{len(books)} books"]
        return out + books

    def _delete(self, path: str):
        users = self._users(path)
        extra = f"\n\nIt's used by {', '.join(users)}; they'll stop using it." if users else ""
        if not _ask(self, "Delete", f"Move {Path(path).name} to the Recycle Bin?{extra}"):
            return
        if os.path.exists(path):
            try:
                from ..library import trash
                trash([Path(path)])
            except Exception as e:
                _warn(self, "Couldn't Delete", f"Couldn't move {Path(path)} to the Recycle Bin: {e}")
                return
        self._note(f"Moved {Path(path).name} to the Recycle Bin")
        self.change_lists(lambda where, role, lst: without(lst, path), books=True)
        signals.files_changed.emit()

    def _open(self, path: str):
        if not path:
            _warn(self, "No Dictionary", "Select a dictionary in the list first.")
        elif not os.path.isfile(path):
            _warn(self, "Dictionary Missing", f"{path} not found.")
        else:
            os.startfile(path)

    def _need_folder(self) -> str:
        folder = df.folder(self.settings)
        if not folder:
            _warn(self, "No Library Folder", "Choose a library folder in Settings first: the dictionaries are kept "
                                             "in its _dictionaries folder.")
        return folder

    def _walk_dictionary(self, path: str):
        """Go through a dictionary's own entries in the word list window."""
        from ..speech.dictionary import read_entries
        from .wordlist import WordListDialog
        if not path:
            _warn(self, "No Dictionary", "Select a dictionary in the list first.")
            return
        try:
            has_entries = bool(read_entries(path))
        except (OSError, UnicodeDecodeError) as e:
            _warn(self, "Couldn't Read", f"{Path(path).name}: {e}")
            return
        if not has_entries:
            _warn(self, "No Entries", f"{Path(path).name} has no entries yet. Use Add Words… to add some.")
            return
        WordListDialog(self, Path(path).parent, Path(path), edit=True).exec()
        self._update_entry_status()

    def _review(self, path: str):
        """The dictionary's words in the Pronunciations window: played by the app's narrator (or any named voice),
        edited, or unticked to take out."""
        from .pronunciation_dialog import PronunciationDialog
        if not path:
            _warn(self, "No Dictionary", "Select a dictionary in the list first.")
            return
        if not os.path.isfile(path):
            _warn(self, "Dictionary Missing", f"{path} not found.")
            return
        dlg = PronunciationDialog(None, self.settings, self, dictionary=path, role="narrator",
                                  profile=voices.app_profile(self.settings, "narrator"), custom=False)
        if dlg.exec() and dlg.changed:
            self._note(f"Changed {dlg.changed} entr{'ies' if dlg.changed != 1 else 'y'} in {Path(path).name}")
        self._update_entry_status()

    def _word_list(self, new: bool):
        from .wordlist import WordListDialog
        folder = self._need_folder()
        if not folder:
            return
        target = None
        if not new:
            if not self._selected():
                _warn(self, "No Dictionary", "Select the dictionary to add words to.")
                return
            target = Path(self._selected())
        dialog = WordListDialog(self, Path(folder), target)
        dialog.exec()
        if dialog.target is not None and dialog.target.exists():
            self.refresh()
            self._select(dialog.target)
            signals.files_changed.emit()

    def _new_dictionary(self):
        from ..speech.dictionary import NEW_DICTIONARY
        from ..speech.model import safe_filename
        folder = self._need_folder()
        if not folder:
            return
        name, ok = QInputDialog.getText(self, "New Dictionary", "Name (e.g. the book or subject):")
        name = safe_filename(name.strip().removesuffix(".txt"), 80) if ok and name.strip() else ""
        if not name:
            return
        path = Path(folder) / f"{name}.txt"
        if path.exists():
            _warn(self, "Already Exists", f"{path.name} already exists.")
            return
        path.write_text(NEW_DICTIONARY, encoding="utf-8")
        self.refresh()
        self._select(path)
        self._note(f"Created {path}")
        signals.files_changed.emit()

    def _tidy(self, path: str):
        """Misaki's notation (A, I, O, W…) -> standard IPA, which every engine that takes phonemes
        understands. Kokoro sounds the same either way. A copy of the file is kept first."""
        from ..speech.dictionary import coverage, tidy_to_ipa
        try:
            n = coverage(path)["misaki"]
        except (OSError, UnicodeDecodeError, ValueError) as e:
            _warn(self, "Couldn't Read", f"{Path(path).name}: {e}")
            return
        if not n:
            self._note(f"{Path(path).name} is already in standard IPA.")
            return
        if not _ask(self, "Convert to Standard IPA",
                    f"{n} phoneme entries in {Path(path).name} use Misaki's notation (A for the 'ay' in say, I "
                    "for 'eye', O for 'oh'…), which only Kokoro understands. Rewrite them in standard IPA, so "
                    "Google Chirp can use them too? Kokoro sounds exactly the same.\n\nA copy of the file is "
                    "kept in the 'backups' folder beside it first."):
            return
        backup_dir = Path(path).parent / "backups"
        backup = backup_dir / f"{Path(path).stem} {datetime.now():%Y-%m-%d %H%M}.txt"
        try:
            backup_dir.mkdir(exist_ok=True)
            backup.write_bytes(Path(path).read_bytes())
            changed = tidy_to_ipa(path)
        except OSError as e:
            _warn(self, "Couldn't Convert", f"{Path(path).name}: {e}")
            return
        self._note(f"Converted {changed} entries in {Path(path).name} to standard IPA (the old file is in {backup})")
        self._update_entry_status()

    def _combine(self):
        """Several dictionaries -> one, with just the entries used when they're used together."""
        from ..speech.dictionary import combine_dictionaries
        from ..speech.model import safe_filename
        folder = self._need_folder()
        if not folder:
            return
        dialog = DictionaryPickerDialog(
            self, df.files(self.settings), df.app_lists(self.settings)["narrator"],
            intro="Tick the dictionaries to combine and put them in order of priority, as you would to use them "
                  "together: where a word is in more than one, the entry in the one nearest the top is kept. "
                  "The narrator's dictionaries are ticked to start with.")
        dialog.setWindowTitle("Combine Dictionaries")
        if not dialog.exec():
            return
        sources = [p for p in dialog.chosen() if os.path.isfile(p)]
        if len(sources) < 2:
            _warn(self, "Combine Dictionaries", "Tick at least two dictionaries (that exist) to combine.")
            return
        name, ok = QInputDialog.getText(self, "Combine Dictionaries", "Name of the combined dictionary:",
                                        text=f"{Path(sources[0]).stem} combined")
        name = safe_filename(name.strip().removesuffix(".txt"), 80) if ok and name.strip() else ""
        if not name:
            return
        target = Path(folder) / f"{name}.txt"
        if target.exists() and not _ask(self, "Already Exists", f"{target.name} already exists. Replace it?"):
            return
        try:
            text, stats = combine_dictionaries(sources)
            target.write_text(text, encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            _warn(self, "Couldn't Combine", str(e))
            return
        self.refresh()
        self._select(target)
        signals.files_changed.emit()

        different = stats["different"]
        report = (f"Wrote {target.name} with {stats['kept']} entries, from {len(sources)} dictionaries.\n\n"
                  f"Left out: {stats['same']} duplicate entries that said the same thing, and "
                  f"{len(different)} that said something different (they weren't being used).")
        if different:
            report += "\n\n" + "\n".join(f"{w} = {dropped}   ({where}; kept: {kept})"
                                          for w, kept, dropped, where in different[:12])
            if len(different) > 12:
                report += f"\n…and {len(different) - 12} more"
        self._note(f"Combined {len(sources)} dictionaries into {target}")

        # where the same dictionaries are used together, in the same order, the combined one can replace them
        roles = [r for r, lst in df.app_lists(self.settings).items() if uses_all(lst, sources)]
        books = [b for b in self._books() if any(uses_all(lst, sources) for lst in df.book_lists(b).values())]
        where = [f"the {voices.ROLES[r].rstrip('s').lower()}'s dictionaries" for r in roles] + \
                ([f"{len(books)} book(s) with their own ({', '.join(b.display_title for b in books[:3])}"
                  f"{'…' if len(books) > 3 else ''})"] if books else [])
        if not where:
            QMessageBox.information(self, "Combined", report)
            return
        if not _ask(self, "Combined", report + f"\n\nUse {target.name} in place of them in "
                    + " and ".join(where) + "? It sounds the same, since it holds the entries that were used."):
            return
        self.change_lists(lambda w, role, lst: combined_in(lst, sources, str(target)) if uses_all(lst, sources)
                          else lst, books=True)

        # the originals, if nothing uses them any more
        def in_use(p):
            lists = list(df.app_lists(self.settings).values()) + \
                [lst for b in self._books() for lst in df.book_lists(b).values()]
            return any(df.same(q, p) for lst in lists for q in lst)
        spare = [p for p in sources if not df.same(p, target) and not in_use(p)]
        if spare and _ask(self, "Combined", "Nothing uses these any more:\n" + "\n".join(Path(p).name for p in spare)
                          + "\n\nMove them to the Recycle Bin? (You can restore them from there.)"):
            try:
                from ..library import trash
                trash([Path(p) for p in spare])
            except Exception as e:
                _warn(self, "Couldn't Delete", f"Some of them couldn't be moved to the Recycle Bin: {e}")
            self.refresh()
            self._select(target)
            signals.files_changed.emit()

    # ── What the selected dictionary has ─────────────────────────────────────

    @staticmethod
    def coverage_text(path: str) -> str:
        """What the dictionary gives each kind of voice, in a line."""
        from ..speech.dictionary import coverage
        try:
            c = coverage(path)
        except (OSError, UnicodeDecodeError, ValueError):
            return ""
        if not c["entries"]:
            return f"{Path(path).name}: no entries yet."
        text = (f"{Path(path).name}: {c['entries']} entries – {c['phonemes']} phonemes "
                f"(Kokoro, Google Chirp), {c['respellings']} respellings (every voice)")
        if c["phonemes"]:
            text += (f"; Edge and Gemini say {c['phonemes'] - c['marked']} of the phoneme entries their own way"
                     + (f" and use the respelling of {c['marked']} (ticked in Review)" if c["marked"] else ""))
        if c["misaki"]:
            text += f". {c['misaki']} are in Misaki's notation: right-click → Convert Phonemes to Standard IPA"
        return text + "."

    def _update_entry_status(self, *_):
        target = self._selected()
        self.coverage.setText(self.coverage_text(target) if target and os.path.isfile(target) else "")

    # ── Speaking (also used by the word list window) ─────────────────────────

    def _note(self, text: str):
        self.entry_status.setText(text)

    def _tts(self):
        """The chosen voice's settings, with no dictionary."""
        kind, _, name = (self._voice_key or "role:narrator").partition(":")
        if kind == "named" and name in voice_sets.names():
            return voice_sets.tts_settings(name, [], self.settings)
        role = name if kind == "role" and name in voices.ROLES else "narrator"
        return voices.tts_settings({**voices.app_profile(self.settings, role), "dictionaries": []}, self.settings)

    def _ready(self, tts) -> bool:
        why = bridge_audio.unavailable()
        if why:
            _warn(self, "Speech Not Installed", why)
            return False
        from ..speech.engines import missing_files
        missing = missing_files(tts)
        if missing:
            _warn(self, "Files Missing", "Not found:\n" + "\n".join(missing) +
                  "\n\nCheck the model files in Settings → Voices.")
        return not missing

    def _busy(self, busy: bool):
        pass                                     # the word list window shows its own state

    def _run(self, func, on_done) -> bool:
        if self._task is not None:
            return False
        self._task = _Task(func)

        def finished(value):
            self._task = None
            self._busy(False)
            on_done(value)

        def failed(message: str):
            self._task = None
            self._busy(False)
            self._note(message)

        self._task.done.connect(finished)
        self._task.failed.connect(failed)
        self._task.start()
        self._busy(True)
        return True

    def respelling_to_phonemes(self, source: str, on_done) -> bool:
        """Turn a respelling (or a word) into one word's phonemes; on_done(phonemes) gets them.

        False if it couldn't start (busy, a voice without phonemes, missing model files).
        """
        from ..speech.engines import engine_info, make_speaker
        if self._task is not None:
            return False
        tts = self._tts()
        info = engine_info(tts.engine)
        if not info.phonemes:
            _warn(self, "No Phonemes", f"{info.short or info.label} voices don't use phonemes: keep the "
                  "sounds-like spelling as the entry instead, or choose a Kokoro voice under Voice.")
            return False
        if not self._ready(tts):
            return False

        def run():
            from ..speech.dictionary import to_ipa
            from ..speech.text import ensure_punkt
            ensure_punkt()
            return to_ipa(respelling_phonemes(make_speaker(tts), source))   # dictionaries keep standard IPA
        return self._run(run, lambda ps: ps and on_done(ps))

    def speak_entry(self, text: str, line: str | None = None) -> bool:
        """Speak text with no dictionary but the one entry line (if given), and play it.

        False if it couldn't start (busy, missing model files).
        """
        from ..speech.engines import engine_info, make_speaker
        if self._task is not None:
            return False
        tts = self._tts()
        if line:
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            test_dict = PREVIEW_DIR / "entry_test.txt"
            test_dict.write_text(line + "\n", encoding="utf-8")
            tts = replace(tts, dictionaries=[str(test_dict)])
        if not self._ready(tts):
            return False
        key = hashlib.sha1(f"{tts.audio_key()}\n{text}".encode("utf-8")).hexdigest()[:16]
        path = PREVIEW_DIR / f"entry_{key}.wav"
        label = "With the entry" if line else "As it is"
        show_phonemes = engine_info(tts.engine).phonemes

        def run():
            import soundfile as sf
            from ..speech.model import SAMPLE_RATE
            from ..speech.text import ensure_punkt
            ensure_punkt()
            speaker = make_speaker(tts)
            said = speaker.phonemes(text) if show_phonemes else ""
            if not path.exists():  # heard before with these settings
                PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
                sf.write(str(path), speaker.speak(text), SAMPLE_RATE, subtype="PCM_16")
            return path, said

        def done(result):
            p, said = result
            if said:
                self._note(f"{label}: /{said.strip()}/")
            self._play(p)
        return self._run(run, done)

    def _play(self, path):
        if self._player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(QAudioOutput(self._player))
        self._player.stop()
        self._player.setSource(QUrl())
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def closeEvent(self, e):
        if self._player:
            self._player.stop()
        super().closeEvent(e)
