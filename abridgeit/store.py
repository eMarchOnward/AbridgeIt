"""Timing data and abridgment versions, kept in <book>/audio/abridgeit/.

    audio/abridgeit/
        state.json                      chapter targets, which version each chapter plays, positions
        book_map.json                   Claude's whole-book pass: chosen overall %, per-chapter notes
        usage.jsonl                     one line per Claude call (tokens, cost, what it was for)
        transcripts/                    Whisper output per audio file (cache)
        chapters/<chapter>/
            alignment.json              every sentence of the chapter with its audio time
            keep70.json, keep40.json    abridgment versions: kept sentences, bridges, segments
            keep70.md, ...              the same versions as readable Markdown

Nothing here touches the audio files. Playing an abridged chapter means playing
its segments in order and skipping the gaps. Each chapter can have several
versions (one per "% kept"); state.json says which one is active, so changing
your mind is just picking another version or making a new one.

Times are seconds within an audio file; `file` indexes the book's audio file list
(as relative paths stored in each alignment, so a moved book folder still works).
"""
from __future__ import annotations

import copy
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .library import Book, Chapter

DATA_DIR = "abridgeit"


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- data

@dataclass
class Sentence:
    id: int
    para: int
    text: str
    kind: str = "text"            # "text", "heading" or "note" (a footnote)
    file: int | None = None       # None = not found in the audio
    start: float | None = None
    end: float | None = None
    note: str = ""                # a note's sentences: the note's id
    refs: list = field(default_factory=list)   # the notes this sentence cites
    moved: bool = False           # read aloud somewhere else than printed (a box read at the chapter's end)


@dataclass
class Segment:
    file: int
    start: float
    end: float

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class Alignment:
    files: list[str]                      # audio paths relative to the book folder
    span: list[Segment]                   # the chapter's whole audio (usually one segment)
    sentences: list[Sentence]
    method: str = ""
    created: float = field(default_factory=time.time)
    located: str = ""                     # how the chapter was found: title, within (part of the audio so titled), words, votes or neighbours

    @classmethod
    def from_json(cls, d: dict) -> "Alignment":
        return cls(d["files"], [Segment(**s) for s in d["span"]],
                   [Sentence(**s) for s in d["sentences"]], d.get("method", ""), d.get("created", 0), d.get("located", ""))

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class Bridge:
    after: int            # last kept sentence id before the cut; -1 = before the first
    text: str


@dataclass
class Version:
    keep_percent: int
    keep: list[list[int]]                 # inclusive sentence-id ranges
    bridges: list[Bridge]
    segments: list[Segment]               # what the player plays, in order
    words_kept: int = 0
    words_total: int = 0
    model: str = ""
    created: float = field(default_factory=time.time)
    style: str = ""
    issues: list[str] = field(default_factory=list)    # style rules the final plan still breaks
    genre: str = ""
    instructions: str = ""                # the reader's instructions in force when it was made
    kind: str = ""                        # the kind of nonfiction it was abridged as (styles.NONFICTION_TYPES)

    @classmethod
    def from_json(cls, d: dict) -> "Version":
        return cls(d["keep_percent"], d["keep"], [Bridge(**b) for b in d.get("bridges", [])],
                   [Segment(**s) for s in d["segments"]], d.get("words_kept", 0), d.get("words_total", 0),
                   d.get("model", ""), d.get("created", 0), d.get("style", ""), d.get("issues", []),
                   d.get("genre", ""), d.get("instructions", ""), d.get("kind", ""))

    def to_json(self) -> dict:
        return asdict(self)

    def kept_ids(self) -> set[int]:
        ids = set()
        for a, b in self.keep:
            ids.update(range(a, b + 1))
        return ids

    @property
    def seconds(self) -> float:
        return sum(s.length for s in self.segments)


# ---------------------------------------------------------------- store

class BookStore:
    def __init__(self, book: Book):
        self.book = book
        self.root = book.folder / "audio" / DATA_DIR
        self.state_path = self.root / "state.json"

    # state
    def _peek(self) -> dict:
        """The state, to read only (it's shared): read over and over (each chapter's active version, its
        no-audio mark...), so it's kept until the file changes."""
        from .filecache import memo
        return memo(self.state_path, lambda: _read(self.state_path, {}) or {})

    def _state(self) -> dict:
        """A copy of the state, to change and save."""
        return copy.deepcopy(self._peek())

    def _save_state(self, state: dict) -> None:
        _write(self.state_path, state)

    def chapter_dir(self, ch: Chapter) -> Path:
        return self.root / "chapters" / ch.path.stem

    # alignment
    def alignment(self, ch: Chapter) -> Alignment | None:
        if self.no_audio(ch):
            return None                                  # kept on disk, so unmarking brings it back
        d = _read(self.chapter_dir(ch) / "alignment.json")
        return Alignment.from_json(d) if d else None

    def save_alignment(self, ch: Chapter, al: Alignment) -> None:
        _write(self.chapter_dir(ch) / "alignment.json", al.to_json())

    def audio_paths(self, al: Alignment) -> list[Path]:
        return self.book.resolve_audio(al.files)

    # versions
    def versions(self, ch: Chapter) -> list[int]:
        d = self.chapter_dir(ch)
        found = [int(m.group(1)) for p in d.glob("keep*.json") if (m := re.fullmatch(r"keep(\d+)", p.stem))]
        return sorted(found, reverse=True)

    def version(self, ch: Chapter, keep: int) -> Version | None:
        d = _read(self.chapter_dir(ch) / f"keep{keep}.json")
        return Version.from_json(d) if d else None

    def save_version(self, ch: Chapter, v: Version, markdown: str) -> None:
        d = self.chapter_dir(ch)
        _write(d / f"keep{v.keep_percent}.json", v.to_json())
        (d / f"keep{v.keep_percent}.md").write_text(markdown, encoding="utf-8")
        self.set_active(ch, v.keep_percent)

    def prompts_path(self, ch: Chapter, keep: int) -> Path:
        """Where the prompts a version was made with are kept (prompt_record)."""
        return self.chapter_dir(ch) / f"keep{keep}.prompts.json"

    def save_version_data(self, ch: Chapter, v: Version) -> None:
        """Rewrite a version's data (e.g. new segments) without touching its text or the active choice."""
        _write(self.chapter_dir(ch) / f"keep{v.keep_percent}.json", v.to_json())

    def delete_version(self, ch: Chapter, keep: int) -> None:
        for ext in (".json", ".md", "_bridges.json", ".prompts.json"):
            (self.chapter_dir(ch) / f"keep{keep}{ext}").unlink(missing_ok=True)
        for clip in (self.chapter_dir(ch) / "bridges").glob(f"keep{keep}_b*.wav"):   # spoken bridges
            clip.unlink(missing_ok=True)
        if self.active(ch) == keep:
            rest = self.versions(ch)
            self.set_active(ch, rest[0] if rest else None)

    def active(self, ch: Chapter) -> int | None:
        keep = self._peek().get("active", {}).get(ch.path.stem)
        return keep if isinstance(keep, int) and (self.chapter_dir(ch) / f"keep{keep}.json").is_file() else None

    def set_active(self, ch: Chapter, keep: int | None) -> None:
        state = self._state()
        active = state.setdefault("active", {})
        if keep is None:
            active.pop(ch.path.stem, None)
        else:
            active[ch.path.stem] = keep
        self._save_state(state)

    def active_markdown(self, ch: Chapter) -> Path | None:
        keep = self.active(ch)
        return self.chapter_dir(ch) / f"keep{keep}.md" if keep is not None else None

    # targets: {"keep": 80, "source": "manual" | "ai", "reason": "..."}
    def targets(self) -> dict[str, dict]:
        return self._state().get("targets", {})

    def target(self, ch: Chapter) -> dict | None:
        return self.targets().get(ch.path.stem)

    def set_targets(self, values: dict[str, dict | None]) -> None:
        """Set (or, with None, clear) targets by chapter file stem."""
        state = self._state()
        targets = state.setdefault("targets", {})
        for stem, t in values.items():
            if t is None:
                targets.pop(stem, None)
            else:
                targets[stem] = t
        self._save_state(state)

    # book map from the whole-book pass
    def book_map(self) -> dict | None:
        return _read(self.root / "book_map.json")

    def save_book_map(self, data: dict) -> None:
        _write(self.root / "book_map.json", data)

    # usage
    def log_usage(self, record: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "usage.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def usage(self) -> list[dict]:
        try:
            lines = (self.root / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    def usage_summary(self) -> str:
        rows = self.usage()
        if not rows:
            return ""
        tokens_in = sum(r.get("input_tokens", 0) for r in rows)
        tokens_out = sum(r.get("output_tokens", 0) for r in rows)
        sub = [r for r in rows if not r.get("provider")]           # Claude Code: what it would cost
        api = [r for r in rows if r.get("provider")]                # your key: what it did cost
        price = []
        if sub:
            price.append(f"≈${sum(r.get('cost_usd') or 0 for r in sub):.2f} at API prices")
        if api:
            known = [r for r in api if r.get("cost_usd") is not None]
            price.append(f"${sum(r['cost_usd'] for r in known):.2f} on your API key"
                         + (" so far as reported" if len(known) < len(api) else ""))
        return (f"AI: {len(rows)} call{'s' * (len(rows) != 1)}, {tokens_in / 1000:,.0f}k tokens in, "
                f"{tokens_out / 1000:,.1f}k out ({'; '.join(price)})")

    # chapters marked as not narrated: never looked for in the audio, read and abridged as text
    def no_audio(self, ch: Chapter) -> bool:
        return ch.path.stem in self._peek().get("no_audio", [])

    def set_no_audio(self, chapters: list[Chapter], value: bool) -> None:
        state = self._state()
        stems = set(state.get("no_audio", []))
        for c in chapters:
            (stems.add if value else stems.discard)(c.path.stem)
        state["no_audio"] = sorted(stems)
        self._save_state(state)

    # stretches of audio without text, when last looked for (None: never)
    def gap_count(self) -> int | None:
        return self._state().get("audio_gaps")

    def set_gap_count(self, n: int) -> None:
        state = self._state()
        state["audio_gaps"] = n
        self._save_state(state)

    # stretches of audio the reader said to ignore (credits, an intro): [{"parts": [[file name, start, end]…],
    # "reason": …}], by file name so they survive the audio being moved or matched again
    def ignored_gaps(self) -> list[dict]:
        return self._peek().get("ignored_gaps", [])

    def set_ignored_gaps(self, gaps: list[dict]) -> None:
        state = self._state()
        state["ignored_gaps"] = gaps
        self._save_state(state)

    def forget_text(self) -> None:
        """Forget everything about the book's chapters (its EPUB was removed or replaced)."""
        state = self._state()
        for k in ("active", "positions", "chapter_modes", "last_chapter", "last_mode", "last_fraction", "finished",
                  "targets", "no_audio", "audio_gaps", "matched_all", "export_choices", "recap_through",
                  "recap_finished", "reading"):
            state.pop(k, None)
        self._save_state(state)

    # playback positions: seconds into the chapter as played, per chapter and mode ("full" or "keep60")
    def position(self, ch: Chapter, mode: str) -> float | None:
        return self._peek().get("positions", {}).get(f"{ch.path.stem}|{mode}")

    def save_position(self, ch: Chapter, mode: str, virtual_seconds: float,
                      fraction: float | None = None, finished: bool = False) -> None:
        """Also remembers this as where the book was left off, the chapter's last mode, and how far
        through the chapter that is (for the library's progress). `finished`: the book's last chapter
        just ended."""
        kind = "full" if mode == "full" else "abridged"
        state = self._state()
        state.setdefault("positions", {})[f"{ch.path.stem}|{mode}"] = round(virtual_seconds, 2)
        state.setdefault("chapter_modes", {})[ch.path.stem] = kind
        state["last_chapter"] = ch.path.stem
        state["last_mode"] = kind
        if fraction is not None:
            state["last_fraction"] = round(min(1.0, max(0.0, fraction)), 4)
        if finished:
            state["finished"] = True
        elif virtual_seconds > 0:
            state.pop("finished", None)          # listening again
        self._save_state(state)

    # places in books read without audio: the sentence at the top of the page, per chapter (the same sentence
    # in the full and the abridged text)
    def reading_place(self, ch: Chapter) -> int | None:
        return self._peek().get("reading", {}).get(ch.path.stem)

    def save_reading_place(self, ch: Chapter, mode: str, sid: int, fraction: float) -> None:
        """The same as save_position, for text."""
        state = self._state()
        state.setdefault("reading", {})[ch.path.stem] = sid
        state.setdefault("chapter_modes", {})[ch.path.stem] = mode
        state["last_chapter"], state["last_mode"] = ch.path.stem, mode
        state["last_fraction"] = round(min(1.0, max(0.0, fraction)), 4)
        state["last_played"] = round(time.time())
        if fraction < 1:
            state.pop("finished", None)
        self._save_state(state)

    # an archived book: kept, with its summary and everything else, but out of the library's way
    def is_archived(self) -> bool:
        state = self._peek()
        return bool(state.get("archived_on") or state.get("read_on"))       # read_on: its first name

    def set_archived(self, value: bool) -> None:
        state = self._state()
        if value:
            state["archived_on"] = round(time.time())
        else:
            state.pop("archived_on", None)
        state.pop("read_on", None)
        self._save_state(state)

    def has_audio(self, chapters: list[Chapter]) -> bool:
        """Whether any chapter can be listened to: matched to the audiobook, or narrated."""
        return any((self.chapter_dir(c) / "alignment.json").exists() and not self.no_audio(c) for c in chapters)

    def progress(self, chapters: list[Chapter]) -> float | None:
        """How much of the book has been listened to or read, 0..1 (None: never opened). Chapters before
        the one you're on count as done; each chapter weighs by its words."""
        state = self._peek()
        last = state.get("last_chapter")
        if not last:
            return None
        if state.get("finished"):
            return 1.0
        stems = [c.path.stem for c in chapters]
        if last not in stems:
            return None
        words = [max(1, c.words()) for c in chapters]
        i = stems.index(last)
        done = sum(words[:i]) + words[i] * float(state.get("last_fraction") or 0.0)
        return done / sum(words)

    def speed(self) -> float | None:
        """This book's playback speed, if one was set while listening to it."""
        v = self._peek().get("speed")
        return float(v) if v else None

    def set_speed(self, rate: float) -> None:
        state = self._state()
        state["speed"] = round(rate, 2)
        self._save_state(state)

    def mark_played(self) -> None:
        """Note that the book is being listened to now (for sorting the library by last played)."""
        state = self._state()
        state["last_played"] = round(time.time())
        self._save_state(state)

    def last_played(self) -> float:
        return float(self._peek().get("last_played") or 0)

    def clear_positions(self, ch: Chapter) -> None:
        """Start the chapter over: forget its positions in every mode."""
        state = self._state()
        prefix = f"{ch.path.stem}|"
        state["positions"] = {k: v for k, v in state.get("positions", {}).items() if not k.startswith(prefix)}
        state.get("reading", {}).pop(ch.path.stem, None)
        self._save_state(state)

    def matched_all(self) -> bool:
        """Every chapter has been looked for in the audio (some may not be narrated)."""
        return bool(self._peek().get("matched_all"))

    def set_matched_all(self, value: bool = True) -> None:
        state = self._state()
        state["matched_all"] = value
        self._save_state(state)

    def needs_matching(self) -> bool:
        """The book has its EPUB and audiobook, but its chapters haven't been found in the audio yet."""
        b = self.book
        if not (b.epub and b.audio_files) or self.matched_all():
            return False
        chapters = b.chapters()
        return bool(chapters) and any(
            not (self.chapter_dir(c) / "alignment.json").exists() and not self.no_audio(c) for c in chapters)

    def last_chapter(self) -> str | None:
        return self._peek().get("last_chapter")

    def last_mode(self) -> str:
        """"abridged" or "full": the mode the book was last played in."""
        return self._peek().get("last_mode", "")

    def chapter_mode(self, ch: Chapter) -> str:
        """"abridged" or "full": the mode this chapter was last played in ("" if never)."""
        return self._peek().get("chapter_modes", {}).get(ch.path.stem, "")


# ---------------------------------------------------------------- abridged markdown

def version_markdown(al: Alignment, v: Version) -> str:
    """Kept sentences in their paragraphs, with bridges as italic block quotes."""
    ids = v.kept_ids()
    bridges = {b.after: b.text for b in v.bridges}
    blocks: list[str] = []
    buf: list[str] = []
    para, kind = None, "text"

    def flush():
        if buf:
            text = " ".join(buf)
            blocks.append(f"## {text}" if kind == "heading" else text)
            buf.clear()

    if -1 in bridges:
        blocks.append(f"> *{bridges[-1]}*")
    for s in al.sentences:
        if s.id in ids:
            if s.para != para:
                flush()
                para, kind = s.para, s.kind
            buf.append(s.text.strip())
        if s.id in bridges and s.id >= 0:
            flush()
            blocks.append(f"> *{bridges[s.id]}*")
            para = None
    flush()
    return "\n\n".join(blocks) + "\n"
