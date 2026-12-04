"""Dictionaries: the pronunciation dictionaries in the dictionaries folder, and tools to build them.
Ported from NarrateIt's Dictionaries window.

The app's narrator and bridge voices each use an ordered list of dictionaries (Settings → Voices), marked
N1, N2… and B1, B2… here; a book's own voices can have their own lists.

open_window(settings) shows it (one window for the app). `signals.lists_changed` carries a change to
dictionary lists, change(where, role, dictionaries) -> dictionaries, with where "app" or a book's folder:
open voice editors make it to their own lists, so a dialog that's open doesn't save its old lists over it.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFormLayout, QGroupBox, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QVBoxLayout, QWidget)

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
        wordlist_btn = button("New from Word List…", tip="Make a dictionary by going through a list of words: "
                              "listen to each, respell the ones that sound wrong")
        wordlist_btn.clicked.connect(lambda: self._word_list(new=True))
        add_words_btn = button("Add Words…", tip="Go through a list of words and add the ones you respell to the "
                               "selected dictionary")
        add_words_btn.clicked.connect(lambda: self._word_list(new=False))
        edit_btn = button("Edit", accent=True, tip="Go through the selected dictionary's entries one at a time: "
                          "listen, change them, Accept or Skip")
        edit_btn.clicked.connect(lambda: self._walk_dictionary(self._selected()))
        combine_btn = button("Combine…", tip="Make one dictionary from several, keeping just the entries that are "
                             "used when they're used together (a word's entry in the higher one wins)")
        combine_btn.clicked.connect(self._combine)
        folder_btn = button("Folder…", tip="Choose the folder your dictionaries are kept in")
        folder_btn.clicked.connect(self._choose_folder)
        open_btn = button("Open Folder")
        open_btn.clicked.connect(lambda: df.folder(self.settings) and os.startfile(df.folder(self.settings)))

        self.folder_label = note("")
        self.list = QListWidget()
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda item: self._open(item.data(Qt.UserRole)))
        self.list.currentItemChanged.connect(self._update_entry_status)

        # build an entry
        box = QGroupBox("Build an entry")
        form = QFormLayout(box)
        self.entry_word = QLineEdit()
        self.entry_word.setPlaceholderText("the word as written, e.g. Smolin")
        self.entry_sounds = QLineEdit()
        self.entry_sounds.setPlaceholderText("spell it how it sounds, e.g. smoh lin")
        self.entry_sounds.setToolTip("A sounds-like spelling; put the stressed part in CAPITALS, e.g. "
                                     "'fanner uh ZOH ik'. Leave it empty and click Get Phonemes to start "
                                     "from how the word is said now.")
        for f in (self.entry_word, self.entry_sounds):
            f.textEdited.connect(self._on_entry_parts_edited)
        self.entry_line = QLineEdit()
        self.entry_line.setPlaceholderText("word = respelling   or   word = /phonemes/")
        self.entry_line.setToolTip("The line that goes in the dictionary. You can edit it, e.g. to move a "
                                   "stress mark ˈ in the phonemes.")
        self.phonemes_btn = button("Get Phonemes", tip="Turn the sounds-like spelling (or the word itself) into "
                                   "exact phonemes, which you can then fine-tune")
        self.phonemes_btn.clicked.connect(self._entry_get_phonemes)
        self.entry_sentence = QLineEdit()
        self.entry_sentence.setPlaceholderText("(optional) a sentence using the word, to hear it in context")
        self.voice = QComboBox()
        self.voice.setToolTip("The voice used to try words, here and in the word list (without its dictionaries)")
        self._voice_key = "role:narrator"
        self.voice.currentIndexChanged.connect(lambda *_: setattr(self, "_voice_key", self.voice.currentData()))
        form.addRow("Word", self.entry_word)
        form.addRow("Sounds like", self.entry_sounds)
        form.addRow("Entry", hbox(self.entry_line, self.phonemes_btn))
        form.addRow("Test with", self.entry_sentence)
        form.addRow("Voice", hbox(self.voice, None))
        self.before_btn = button("▶ Before", tip="How it's said now, without any dictionary")
        self.before_btn.clicked.connect(lambda: self._entry_play(with_entry=False))
        self.after_btn = button("▶ After", tip="How it's said with this entry")
        self.after_btn.clicked.connect(lambda: self._entry_play(with_entry=True))
        copy_btn = button("Copy", tip="Copy the entry, to paste into a dictionary yourself")
        copy_btn.clicked.connect(self._entry_copy)
        self.add_btn = button("Add to Dictionary", accent=True, tip="Add the entry to the selected dictionary "
                              "(replacing the word's old entry, if it has one)")
        self.add_btn.clicked.connect(self._entry_add)
        form.addRow(hbox(self.before_btn, self.after_btn, None, copy_btn, self.add_btn))
        self.entry_status = note("")
        form.addRow(self.entry_status)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        title = QLabel("Dictionaries")
        title.setObjectName("DetailTitle")
        lay.addWidget(title)
        lay.addWidget(self.folder_label)
        lay.addWidget(hbox(new_btn, wordlist_btn, add_words_btn, edit_btn, combine_btn, None, folder_btn, open_btn))
        lay.addWidget(self.list, 1)
        self.coverage = note("")
        lay.addWidget(self.coverage)
        lay.addWidget(note("Double-click to open in your text editor. N1, N2… the narrator's dictionaries and "
                           "B1, B2… the bridges', in order of priority (Settings → Voices); right-click to "
                           "change them. A book's own voices can choose their own in its settings."))
        lay.addWidget(box)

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
                                  "No dictionaries folder yet: click Folder… (or New…) to choose one.")
        files = df.files(self.settings)
        for lst in lists.values():
            files += [p for p in lst if not any(df.same(p, f) for f in files)]
        self.list.blockSignals(True)
        self.list.clear()
        for path in files:
            marks = [f"{ROLE_MARK[role]}{i}" for role, lst in lists.items()
                     for i, p in enumerate(lst, 1) if df.same(p, path)]
            missing = "" if os.path.isfile(path) else "  (not found)"
            item = QListWidgetItem(f"{' '.join(marks):<8}  {Path(path).name}{missing}")
            item.setData(Qt.UserRole, path)
            item.setToolTip(str(Path(path)))
            if marks:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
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

    def _users(self, path: str) -> list[str]:
        out = [f"the {voices.ROLES[r].rstrip('s').lower()}" for r, lst in df.app_lists(self.settings).items()
               if any(df.same(p, path) for p in lst)]
        n = sum(1 for b in self._books() if any(df.same(p, path) for lst in df.book_lists(b).values() for p in lst))
        return out + ([f"{n} book{'s' if n != 1 else ''}' own voices"] if n else [])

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

    def _choose_folder(self) -> str:
        chosen = QFileDialog.getExistingDirectory(self, "Choose a Folder for Your Dictionaries",
                                                  df.folder(self.settings))
        if chosen:
            self.settings.dictionaries_folder = chosen
            self.settings.save()
            self.refresh()
            signals.files_changed.emit()
        return chosen

    def _need_folder(self) -> str:
        return df.folder(self.settings) or self._choose_folder()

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

    # ── Building an entry ────────────────────────────────────────────────────

    def _on_entry_parts_edited(self, *_):
        word, sounds = self.entry_word.text().strip(), self.entry_sounds.text().strip()
        # lowercased: CAPITALS only mark stress for Get Phonemes, and "ZOH" might be read as letters
        self.entry_line.setText(f"{word} = {sounds.lower()}" if word and sounds else "")
        self._update_entry_status()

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
            text += (f"; {c['both']} of the phoneme entries also have a respelling for Edge and Gemini"
                     if c["both"] else "; none of the phoneme entries has a respelling, so Edge and Gemini skip them")
        if c["misaki"]:
            text += f". {c['misaki']} are in Misaki's notation: right-click → Convert Phonemes to Standard IPA"
        return text + "."

    def _update_entry_status(self, *_):
        from ..speech.dictionary import entry_line
        target = self._selected()
        self.coverage.setText(self.coverage_text(target) if target and os.path.isfile(target) else "")
        word = self.entry_word.text().strip()
        if not target:
            text = "Select a dictionary in the list (or click New…) to add entries to it."
        else:
            text = f"Adds to {Path(target).name}."
            try:
                old = entry_line(target, word) if word and os.path.isfile(target) else None
            except (OSError, UnicodeDecodeError):
                old = None
            if old is not None:
                text += f" It already has: {old.strip()}"
        self.entry_status.setText(text)

    def _parsed_entry(self) -> str | None:
        line = self.entry_line.text().strip()
        word, _, value = line.partition("=")
        if not word.strip() or not value.strip():
            _warn(self, "No Entry", "Type a word and how it sounds (or click Get Phonemes) to make an entry "
                  "like 'Smolin = smoh lin'.")
            return None
        return line

    def _entry_get_phonemes(self):
        word = self.entry_word.text().strip()
        if not word:
            _warn(self, "No Word", "Type the word first.")
            return
        sounds = self.entry_sounds.text().strip()
        backup = f" | {sounds.lower()}" if sounds else ""   # for voices that can't take phonemes
        self.respelling_to_phonemes(sounds or word, lambda ps: self.entry_line.setText(f"{word} = /{ps}/{backup}"))

    def _entry_play(self, with_entry: bool):
        text = self.entry_sentence.text().strip() or self.entry_word.text().strip()
        if not text:
            _warn(self, "No Word", "Type the word (or a test sentence) first.")
            return
        word = self.entry_word.text().strip()
        if word and not re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE):
            self._note(f"(The test sentence doesn't contain '{word}', so the entry won't change it.)")
        line = None
        if with_entry:
            line = self._parsed_entry()
            if line is None:
                return
        self.speak_entry(text, line)

    def _entry_copy(self):
        line = self._parsed_entry()
        if line is not None:
            QApplication.clipboard().setText(line)
            self._note(f"Copied: {line}")

    def _entry_add(self):
        from ..speech.dictionary import entry_line, set_entry
        line = self._parsed_entry()
        if line is None:
            return
        target = self._selected()
        if not target:
            _warn(self, "No Dictionary", "Select a dictionary in the list (or click New…) to add the entry to.")
            return
        word = line.partition("=")[0].strip()
        try:
            old = entry_line(target, word) if os.path.isfile(target) else None
            if old is not None and old.strip() == line:
                self._note(f"{Path(target).name} already has: {line}")
                return
            if old is not None and not _ask(self, "Replace Entry", f"{Path(target).name} already has:\n\n"
                                            f"{old.strip()}\n\nReplace it with:\n\n{line}"):
                return
            set_entry(target, line)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            _warn(self, "Couldn't Add", f"{Path(target).name}: {e}")
            return
        self._note(f"{'Replaced' if old is not None else 'Added'} in {Path(target).name}: {line}")
        self._update_entry_status()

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
        for b in (self.phonemes_btn, self.before_btn, self.after_btn):
            b.setEnabled(not busy)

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
