"""The reader's word popup: Wiktionary definitions and pronunciations, and fixing how the book's voice
says the word (pronounce.py)."""
from __future__ import annotations

import tempfile
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, QThread, QUrl, Signal
from PySide6.QtWidgets import QApplication, QFrame, QTextBrowser, QVBoxLayout

from ..glossary import LABEL
from .. import bridge_audio, dictionary, pronounce
from ..library import Book
from . import theme as th

SENSES_SHOWN = 4               # per part of speech before "more"


class _Say(QObject):
    """Speaks the word (on its own or following an IPA guide) and works out both sets of sounds."""
    done = Signal(str, str, str, str)          # wav path, own phonemes, guided phonemes, error

    def __init__(self, book, settings, word, ipa):
        super().__init__()
        self.args = (book, settings, word, ipa)

    def run(self):
        book, settings, word, ipa = self.args
        try:
            import soundfile as sf
            audio = pronounce.speak_word(book, settings, word, ipa)
            path = Path(tempfile.gettempdir()) / "abridgeit_word.wav"
            sf.write(path, audio, bridge_audio.SR, subtype="PCM_16")
            own = pronounce.phonemes(book, settings, word)
            guided = pronounce.phonemes(book, settings, word, ipa) if ipa else own
            self.done.emit(str(path), own, guided, "")
        except Exception as exc:
            self.done.emit("", "", "", f"{type(exc).__name__}: {exc}")


class WordPopup(QFrame):
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("WordPopup")
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._link)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.addWidget(self.view)
        self.resize(500, 460)
        self._dict: dictionary.Dictionary | None = None
        self._thread: QThread | None = None
        self._player = None
        self.book = self.settings = None
        self.lookup = None
        self.word = ""
        self.term: dict | None = None             # the summary's key term clicked on, if it's one
        self.expanded = False
        self.status = ""
        self.differs: dict[str, bool] = {}       # ipa -> the guide changes the voice's sounds

    # ------------------------------------------------------------ showing
    def show_word(self, book: Book, settings, word: str, at: QPoint, context: tuple[str, int, int] | None = None):
        """context: the paragraph the word was clicked in, and where in it (start, end): a key term of the book's
        summary written there comes first, with its meaning in this book."""
        self.book, self.settings, self.word = book, settings, word
        self.expanded, self.status, self.differs = False, "", {}
        self.lookup = None
        self.term = None
        if book is not None:
            from .. import summary as sm
            try:
                text, a, b = context or (word, 0, len(word))
                self.term = sm.term_at(sm.lookup_entries(book), text, a, b)
            except Exception:  # noqa: BLE001 - no summary (or an unreadable one): the dictionary alone
                self.term = None
        if dictionary.available():
            try:
                if self._dict is None:
                    self._dict = dictionary.Dictionary()
                self.lookup = self._dict.lookup(word)
            except Exception as exc:
                self.status = f"The dictionary couldn't be read: {exc}"
        self._render()
        screen = QApplication.screenAt(at) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(area.left(), at.x() - 20), area.right() - self.width())
        y = at.y() + 6 if at.y() + 6 + self.height() < area.bottom() else at.y() - self.height() - 30
        self.move(x, max(area.top(), y))
        self.show()

    def _render(self):
        t = th.current()
        L = self.lookup
        word = L.headword if L and L.entries else dictionary.clean(self.word) or self.word
        can_speak = not bridge_audio.unavailable()
        html = [f"<style>a {{ color: {t.accent}; text-decoration: none; }} .m {{ color: {t.muted}; }} "
                f"li {{ margin-bottom: 4px; }}</style>",
                f"<div style='font-family: Georgia; font-size: 17pt; font-weight: bold'>{escape(word)}</div>"]
        if L and L.via and L.via.lower() != dictionary.clean(self.word).lower():
            html.append(f"<div class='m'>“{escape(dictionary.clean(self.word))}” is a form of "
                        f"<b>{escape(L.via)}</b></div>")
        # pronunciation
        say = []
        if can_speak:
            say.append("<a href='say:'>▶ the voice</a>")
        for p in (L.pronunciations if L else [])[:6]:
            label = f" <span class='m'>{escape(p.label)}</span>" if p.label else ""
            link = f"<a href='say:{escape(p.ipa)}'>▶ /{escape(p.ipa)}/</a>" if can_speak else f"/{escape(p.ipa)}/"
            if self.differs.get(p.ipa):
                link += f" · <a href='save:{escape(p.ipa)}'>save to this book's dictionary</a>"
            say.append(link + label)
        own = pronounce.entries(self.book).get(dictionary.clean(self.word).lower()) if self.book and can_speak else None
        if own:
            say.append(f"<span class='m'>This book says it {escape(own)}</span> · "
                       f"<a href='remove:'>remove</a>")
        if say:
            html.append("<p>" + "<br>".join(say) + "</p>")
        if self.status:
            html.append(f"<p class='m'>{escape(self.status)}</p>")
        if self.term:                                  # the book's own sense first
            html.append(f"<div style='background: {t.selection}; border-radius: 6px; padding: 6px 8px; margin: 4px 0 10px 0'>"
                        f"<span class='m' style='font-size: 8pt'>{LABEL.get(self.term.get('kind', 'term'), 'KEY TERM')} IN THIS BOOK</span><br>"
                        f"<b>{escape(self.term.get('name', ''))}</b>: {escape(self.term.get('def', ''))}"
                        + (" <span class='m'>(Not from the book.)</span>" if self.term.get("outside") else "")
                        + "</div>")
        # definitions
        if not dictionary.available():
            html.append("<p>No dictionary yet. <b>Settings → General → Dictionary</b> downloads English "
                        "Wiktionary (about 530 MB) to look words up.</p>")
        elif L is not None and not L.entries:
            html.append(f"<p class='m'>“{escape(self.word)}” isn't in the dictionary.</p>")
        elif L is not None:
            html += [self._entry(e, i) for i, e in enumerate(L.entries)]
            ety = next((e.data.get("etymology_text") for e in L.entries if e.data.get("etymology_text")), "")
            if ety:
                html.append(f"<p><b>Etymology</b><br><span class='m'>{escape(ety).replace(chr(10), '<br>')}</span></p>")
            html.append("<p class='m' style='font-size: 8pt'>From Wiktionary (CC BY-SA), via Kaikki.org.</p>")
        self.view.setHtml("".join(html))

    def _entry(self, e, index: int) -> str:
        d = e.data
        senses = [s for s in d.get("senses") or [] if s.get("glosses") or s.get("raw_glosses")]
        shown = senses if self.expanded else senses[:SENSES_SHOWN]
        items = []
        for s in shown:
            gloss = "; ".join(s.get("glosses") or s.get("raw_glosses") or [])
            tags = ", ".join(s.get("tags") or [])
            bits = [f"<span class='m'>({escape(tags)})</span> " if tags and tags not in ("form-of",) else "",
                    escape(gloss)]
            for ex in (s.get("examples") or [])[:2 if not self.expanded else 6]:
                if ex.get("text"):
                    bits.append(f"<br><i class='m'>{escape(ex['text'])}</i>")
            syn = [x.get("word") for x in s.get("synonyms") or [] if x.get("word")]
            if syn:
                bits.append(f"<br><span class='m'>Synonyms: {escape(', '.join(syn[:8]))}</span>")
            items.append("<li>" + "".join(bits) + "</li>")
        more = ""
        if len(senses) > len(shown):
            more = f"<a href='more:'>{len(senses) - len(shown)} more…</a>"
        forms = [f.get("form") for f in d.get("forms") or []
                 if f.get("form") and not {"table-tags", "inflection-template", "class"} & set(f.get("tags", []))]
        form_line = (f"<div class='m'>Forms: {escape(', '.join(dict.fromkeys(forms[:10])))}</div>"
                     if forms and index < 3 else "")
        return (f"<p style='margin-bottom: 0'><b>{escape(e.word)}</b> <i>{escape(d.get('pos', ''))}</i></p>"
                f"{form_line}<ol style='margin-top: 2px'>{''.join(items)}</ol>{more}")

    # ------------------------------------------------------------ links
    def _link(self, url: QUrl):
        kind, _, arg = url.toString().partition(":")
        word = dictionary.clean(self.word)
        if kind == "more":
            self.expanded = True
            self._render()
        elif kind == "say":
            self._say(word, arg or None)
        elif kind == "save":
            target = pronounce.book_dictionary(self.book, self.settings)
            pronounce.save(self.book, word, arg, path=str(target))
            self.status = (f"Saved to {target.name}: this book's voices now say “{word}” as /{arg}/. Chapters narrated "
                           "before re-speak just the sentences with it next time they're narrated.")
            self._render()
        elif kind == "remove":
            pronounce.remove(self.book, word)
            self.status = f"Removed “{word}” from this book's dictionary."
            self._render()

    def _say(self, word: str, ipa: str | None):
        if self._thread:
            return
        self.status = "Speaking… (the first time takes up to a minute while the voice loads)"
        self._render()
        self._worker = _Say(self.book, self.settings, word, ipa)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.done.connect(lambda path, own, guided, err, ipa=ipa: self._said(path, own, guided, err, ipa))
        self._thread.start()

    def _said(self, path: str, own: str, guided: str, error: str, ipa: str | None):
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        if error:
            self.status = f"Couldn't speak: {error}"
        else:
            if ipa:
                self.differs[ipa] = own != guided
                self.status = (f"The voice on its own: {own} · following /{ipa}/: {guided}"
                               + ("" if own != guided else " (the same)"))
            else:
                self.status = f"The voice says: {own}"
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            if self._player is None:
                self._player = QMediaPlayer(self)
                self._out = QAudioOutput(self)
                self._player.setAudioOutput(self._out)
            self._player.stop()
            self._player.setSource(QUrl())
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        self._render()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.closed.emit()
