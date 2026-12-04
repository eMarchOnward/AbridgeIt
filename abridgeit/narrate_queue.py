"""The narration queue: books' chapters waiting to be read aloud, saved so the queue survives a restart.

Each job is one book and the chapters to narrate in it, each "full" or "abridged" (as Make audiobook
chooses). One background thread runs the queue (NarrateQueue.run) while the GUI reads it; every access
goes through the lock. A job remembers which chapters it has finished, so a stopped (or interrupted) job
carries on with the rest; within a chapter, the sentences already spoken are reused from the narration
cache anyway, so nothing is spoken (or paid for) twice.

The voice is the one the book has when its job starts (Settings, and the book's own voices), not when it
was queued: changing the narrator before a waiting job starts changes what it's read with.

    NarrateQueue(path)                      load()/save(), snapshot(), get(id)
    add(book, [(stem, mode)])               a new job, or the chapters added to the book's waiting job
    remove/move/retry/clear_finished, pending()
    run(stop_event, log, ...)               narrate waiting jobs, top to bottom
    estimate(book, [(Chapter, mode)], settings)   for a paid voice: (engine, characters) to say a price
"""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"


def queue_path() -> Path:
    from .settings import settings_path
    return settings_path().parent / "narration_queue.json"


@dataclass
class Job:
    book: str                                   # the book's folder
    title: str
    chapters: list = field(default_factory=list)   # [[stem, mode], ...], mode "full" or "abridged"
    names: dict = field(default_factory=dict)      # stem -> chapter title, for the window
    done: list = field(default_factory=list)       # stems narrated
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = QUEUED
    progress: float = 0.0                       # 0..1
    message: str = ""
    problems: list = field(default_factory=list)   # "Chapter: what went wrong"
    added: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    @property
    def todo(self) -> list:
        return [c for c in self.chapters if c[0] not in self.done]

    def describe(self) -> str:
        n = len(self.chapters)
        if n == 1:
            stem, mode = self.chapters[0]
            return f"{self.names.get(stem, stem)}" + (" (abridged)" if mode == "abridged" else "")
        abridged = sum(m == "abridged" for _, m in self.chapters)
        return f"{n} chapters" + (f" ({abridged} abridged)" if abridged else "")

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


class NarrateQueue:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else queue_path()
        self.lock = threading.RLock()
        self.jobs: list[Job] = []
        self.load()

    # -------------------------------------------------------------- saving
    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = []
        jobs = []
        for d in data if isinstance(data, list) else []:
            try:
                jobs.append(Job.from_dict(d))
            except TypeError:
                continue
        for job in jobs:
            if job.status == RUNNING:          # AbridgeIt closed while it ran
                job.status, job.message = QUEUED, "Interrupted: carries on with the chapters not narrated yet"
        with self.lock:
            self.jobs = jobs

    def save(self):
        with self.lock:
            data = [asdict(j) for j in self.jobs]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            print(f"Couldn't save the narration queue: {e}")

    # -------------------------------------------------------------- editing
    def snapshot(self) -> list[Job]:
        """Copies of the jobs, safe to read while the queue runs."""
        with self.lock:
            return [Job.from_dict(json.loads(json.dumps(asdict(j)))) for j in self.jobs]

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return next((j for j in self.jobs if j.id == job_id), None)

    def add(self, book, chapters: list) -> tuple[Job, int]:
        """Queue chapters of a book: chapters is [(Chapter or stem, mode)]. They join the book's job that's
        still waiting, if there is one (a chapter already in it takes the new mode). Returns the job and how
        many chapters are new to it."""
        def stem_of(c):
            return c if isinstance(c, str) else c.path.stem
        names = {stem_of(c): (c.title if not isinstance(c, str) else c) for c, _ in chapters}
        folder = str(book.folder)
        with self.lock:
            job = next((j for j in self.jobs if j.book == folder and j.status == QUEUED and not j.done), None)
            if job is None:
                job = Job(folder, book.display_title)
                self.jobs.append(job)
            have = {s: i for i, (s, _) in enumerate(job.chapters)}
            new = 0
            for c, mode in chapters:
                s = stem_of(c)
                if s in have:
                    job.chapters[have[s]] = [s, mode]
                else:
                    have[s] = len(job.chapters)
                    job.chapters.append([s, mode])
                    new += 1
            job.names.update(names)
            order = {c.path.stem: i for i, c in enumerate(_chapters(book))}
            job.chapters.sort(key=lambda c: order.get(c[0], len(order)))
            job.message = ""
        self.save()
        return job, new

    def remove(self, job_id: str) -> bool:
        """Take a job off the queue (not the one running)."""
        with self.lock:
            job = self.get(job_id)
            if job is None or job.status == RUNNING:
                return False
            self.jobs.remove(job)
        self.save()
        return True

    def move(self, job_id: str, delta: int):
        with self.lock:
            job = self.get(job_id)
            if job is None:
                return
            i = self.jobs.index(job)
            j = max(0, min(len(self.jobs) - 1, i + delta))
            self.jobs.insert(j, self.jobs.pop(i))
        self.save()

    def retry(self, job_id: str):
        """Narrate a finished or failed job again (what's cached is reused, so only changes are spoken)."""
        with self.lock:
            job = self.get(job_id)
            if job is None or job.status == RUNNING:
                return
            job.status, job.progress, job.message, job.done, job.problems = QUEUED, 0.0, "", [], []
            job.started = job.finished = None
        self.save()

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j.status not in (DONE, FAILED)]
        self.save()

    def pending(self) -> int:
        with self.lock:
            return sum(j.status == QUEUED for j in self.jobs)

    def waiting_for(self, folder) -> list[str]:
        """The stems of a book's chapters waiting or being narrated."""
        folder = str(folder)
        with self.lock:
            return [s for j in self.jobs if j.book == folder and j.status in (QUEUED, RUNNING)
                    for s, _ in j.todo]

    # -------------------------------------------------------------- running
    def _claim_next(self) -> Job | None:
        with self.lock:
            job = next((j for j in self.jobs if j.status == QUEUED), None)
            if job is not None:
                job.status, job.message = RUNNING, "Starting…"
                job.started, job.finished = time.time(), None
        if job is not None:
            self.save()
        return job

    def _set(self, job: Job, **changes):
        with self.lock:
            for k, v in changes.items():
                setattr(job, k, v)

    def run(self, stop_event: threading.Event | None = None, log: Callable[[str], None] = print,
            on_progress: Callable[[Job, str, float], None] = lambda *_: None,
            on_chapter: Callable[[Job, str], None] = lambda *_: None,
            load_settings: Callable | None = None) -> int:
        """Narrate waiting jobs, top to bottom, until none are left or stop_event is set (jobs added while it
        runs are picked up too). log gets a line at a time; on_chapter(job, stem) after each chapter is
        narrated. Returns how many jobs it ran."""
        from .audiotools import Stopped
        from .library import Book
        if load_settings is None:
            from .settings import Settings
            load_settings = Settings.load
        stop = stop_event or threading.Event()
        count = 0
        while not stop.is_set():
            job = self._claim_next()
            if job is None:
                break
            count += 1
            t0 = time.time()
            log(f"{job.title}: {job.describe()}")
            folder = Path(job.book)
            if not folder.is_dir():
                self._finish(job, FAILED, "The book isn't in the library any more.", log)
                continue
            book = Book.load(folder)
            by_stem = {c.path.stem: c for c in _chapters(book)}
            settings = load_settings()
            total = len(job.chapters) or 1
            stopped = False
            for stem, mode in job.todo:
                if stop.is_set():
                    stopped = True
                    break
                ch = by_stem.get(stem)
                name = ch.title if ch else job.names.get(stem, stem)
                if ch is None:
                    self._problem(job, f"{name}: the chapter isn't in the book any more.", log)
                    continue
                n_done = len(job.done)

                def progress(msg, frac, job=job, n_done=n_done, name=name):
                    p = min(1.0, (n_done + max(0.0, min(1.0, frac))) / total)
                    text = f"{name}: {msg}"
                    self._set(job, progress=p, message=text)
                    on_progress(job, text, p)

                t = time.time()
                try:
                    narrate_one(book, ch, mode, settings, progress, stop.is_set)
                except Stopped:
                    stopped = True
                    break
                except Exception as exc:  # noqa: BLE001 - a chapter's failure is reported, the rest go on
                    self._problem(job, f"{name}: {type(exc).__name__}: {exc}", log)
                    if not isinstance(exc, (ValueError, OSError, RuntimeError)):
                        log(traceback.format_exc().rstrip())
                    continue
                with self.lock:
                    job.done.append(stem)
                    job.progress = len(job.done) / total
                self.save()
                log(f"  {name}: narrated" + (" (abridged)" if mode == "abridged" else "")
                    + f" in {(time.time() - t) / 60:.1f} min")
                on_chapter(job, stem)
            if stopped:
                self._set(job, status=QUEUED, message="Stopped: carries on with the chapters not narrated yet")
                log(f"Stopped. {len(job.done)} of {len(job.chapters)} chapter(s) of {job.title} narrated; "
                    "start the queue again to carry on.")
                self.save()
                break
            minutes = (time.time() - t0) / 60
            if job.problems:
                self._finish(job, FAILED, f"{len(job.done)} of {len(job.chapters)} narrated; "
                             f"{len(job.problems)} failed", log)
            else:
                self._finish(job, DONE, f"Done in {minutes:.1f} min", log)
        return count

    def _problem(self, job: Job, text: str, log):
        with self.lock:
            job.problems.append(text)
        log(f"  [ERROR] {text}")

    def _finish(self, job: Job, status: str, message: str, log):
        self._set(job, status=status, message=message, finished=time.time(),
                  progress=1.0 if status == DONE else job.progress)
        log(f"{job.title}: {message}")
        self.save()


def _chapters(book) -> list:
    try:
        return book.chapters()
    except (OSError, ValueError):
        return []


def narrate_one(book, ch, mode: str, settings, progress, should_stop) -> None:
    """Narrate a chapter, and speak the bridges of its abridged version (as Make audiobook does)."""
    from . import bridge_audio, narration
    narration.narrate_chapter(book, ch, mode, settings, progress, should_stop)
    keep = book.store.active(ch)
    if mode == "abridged" or keep is not None:
        v = book.store.version(ch, keep) if keep is not None else None
        if v is not None and v.bridges:
            progress("Speaking the bridges…", 0.98)
            bridge_audio.generate(book, ch, keep, settings, lambda *_: None, should_stop)


# ------------------------------------------------------------------ price
def narrated_chars(book, ch, mode: str) -> int:
    """About how many characters narrating the chapter sends to the voice (the sentences it reads)."""
    from .textprep import chapter_sentences
    try:
        sents = chapter_sentences(ch.path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return 0
    v = None
    if mode == "abridged":
        keep = book.store.active(ch)
        v = book.store.version(ch, keep) if keep is not None else None
    need = v.kept_ids() if v else {s.id for s in sents if s.kind != "note"}
    chars = sum(len(s.text) + 1 for s in sents if s.id in need)
    if v is not None:
        chars += sum(len(b.text) + 1 for b in v.bridges)
    return chars


def estimate(book, chapters: list, settings):
    """For a narrator voice that charges: (its Engine, characters). None for a free voice."""
    from . import voices
    from .speech.engines import engine_info
    try:
        engine = voices.tts_settings(voices.profile(book, settings, "narrator"), settings).engine
    except Exception:  # noqa: BLE001 - no price is better than no narration
        return None
    info = engine_info(engine)
    if not info.paid:
        return None
    return info, sum(narrated_chars(book, ch, mode) for ch, mode in chapters)


def price_text(info, chars: int) -> str:
    cost = chars / 1e6 * info.price_per_million
    text = (f"{info.short or info.label} charges for what it reads. This is about {chars:,} characters, so at "
            f"most roughly ${cost:,.2f} ({info.price_note}).")
    if info.free_per_month:
        text += (f"\n\nThe first {info.free_per_month:,} characters each month are free, so it costs less (or "
                 "nothing) if you haven't used them up this month.")
    text += ("\n\nSentences already narrated with this voice aren't paid for again, so narrating again, or "
             "carrying on after stopping, costs only what's new. Google's billing page has the true figures.")
    return text
