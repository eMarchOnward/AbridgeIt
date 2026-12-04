"""The narration queue: saved jobs, merging, running, stopping and carrying on, failures, and the price."""
from __future__ import annotations

import json
import threading

import pytest

from abridgeit import narrate_queue as nq
from abridgeit.audiotools import Stopped
from abridgeit.library import Book, import_paths
from abridgeit.settings import Settings

from test_library import make_epub


@pytest.fixture
def book(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    import_paths(root, [make_epub(tmp_path / "book.epub")], "copy")
    return Book.load(next(root.iterdir()))


@pytest.fixture
def queue(tmp_path):
    return nq.NarrateQueue(tmp_path / "queue.json")


def test_add_merges_into_the_books_waiting_job_and_is_saved(book, queue, tmp_path):
    chs = book.chapters()
    job, new = queue.add(book, [(chs[2], "full")])
    assert new == 1 and job.title == book.display_title
    job2, new = queue.add(book, [(chs[1], "abridged"), (chs[2], "abridged")])
    assert job2.id == job.id and new == 1
    assert job.chapters == [[chs[1].path.stem, "abridged"], [chs[2].path.stem, "abridged"]]   # book order
    assert job.describe() == "2 chapters (2 abridged)"
    assert queue.waiting_for(book.folder) == [chs[1].path.stem, chs[2].path.stem]

    data = json.loads((tmp_path / "queue.json").read_text(encoding="utf-8"))
    assert data[0]["book"] == str(book.folder) and len(data[0]["chapters"]) == 2

    # a job left running when AbridgeIt closed waits again, keeping what it finished
    job.status, job.done = nq.RUNNING, [chs[1].path.stem]
    queue.save()
    again = nq.NarrateQueue(tmp_path / "queue.json").jobs[0]
    assert again.status == nq.QUEUED and "Interrupted" in again.message
    assert again.todo == [[chs[2].path.stem, "abridged"]]


def test_run_stop_and_carry_on(book, queue, monkeypatch):
    chs = book.chapters()
    calls = []
    stop = threading.Event()

    def fake(b, ch, mode, settings, progress, should_stop):
        progress("Narrating…", 0.5)
        if ch.path.stem == chs[1].path.stem and not calls.count(ch.path.stem):
            calls.append(ch.path.stem)
            stop.set()                      # Stop pressed while this chapter is being read
            if should_stop():
                raise Stopped()
        calls.append(ch.path.stem)

    monkeypatch.setattr(nq, "narrate_one", fake)
    queue.add(book, [(chs[0], "full"), (chs[1], "full"), (chs[2], "full")])
    log, done, seen = [], [], []
    queue.run(stop, log.append, on_progress=lambda j, m, p: seen.append(p),
              on_chapter=lambda j, s: done.append(s), load_settings=Settings)
    job = queue.jobs[0]
    assert job.status == nq.QUEUED and job.done == [chs[0].path.stem] and "Stopped" in job.message
    assert done == [chs[0].path.stem]
    assert seen and all(0 <= p <= 1 for p in seen)

    assert queue.run(threading.Event(), log.append, load_settings=Settings) == 1      # Start again
    assert job.status == nq.DONE and job.progress == 1.0
    assert job.done == [c.path.stem for c in chs[0:3]]
    assert calls.count(chs[0].path.stem) == 1                     # not narrated twice
    assert any("Done in" in line for line in log)


def test_failures_are_reported_and_the_rest_go_on(book, queue, monkeypatch):
    chs = book.chapters()

    def fake(b, ch, mode, settings, progress, should_stop):
        if ch.path.stem == chs[0].path.stem:
            raise RuntimeError("the voice isn't set up")

    monkeypatch.setattr(nq, "narrate_one", fake)
    queue.add(book, [(chs[0], "full"), (chs[1], "full")])
    queue.add(book, [(chs[2], "full")])                       # joins the same waiting job
    log = []
    queue.run(None, log.append, load_settings=Settings)
    job = queue.jobs[0]
    assert job.status == nq.FAILED and job.done == [chs[1].path.stem, chs[2].path.stem]
    assert "the voice isn't set up" in job.problems[0] and any("[ERROR]" in x for x in log)

    queue.retry(job.id)
    assert job.status == nq.QUEUED and job.done == [] and job.problems == []
    monkeypatch.setattr(nq, "narrate_one", lambda *a: None)
    queue.run(None, log.append, load_settings=Settings)
    assert job.status == nq.DONE
    queue.clear_finished()
    assert queue.jobs == []


def test_a_book_gone_from_the_library_fails(book, queue, tmp_path):
    other = Book.load(tmp_path / "nowhere")
    queue.add(other, [("01 Gone", "full")])
    queue.add(book, [(book.chapters()[1], "full")])
    assert len(queue.jobs) == 2
    queue.move(queue.jobs[1].id, -1)
    assert queue.jobs[0].book == str(book.folder)
    assert queue.remove(queue.jobs[1].id) and len(queue.jobs) == 1


def test_price_for_a_paid_voice(book, monkeypatch):
    from abridgeit import voices
    from abridgeit.speech.engines import engine_info
    ch = book.chapters()[1]
    chars = nq.narrated_chars(book, ch, "full")
    assert chars > 100

    s = Settings()
    monkeypatch.setattr(voices, "tts_settings", lambda p, settings: type("T", (), {"engine": "onnx"})())
    assert nq.estimate(book, [(ch, "full")], s) is None            # Kokoro is free
    paid = next(e for e in __import__("abridgeit.speech.engines", fromlist=["REGISTRY"]).REGISTRY.values()
                if e.paid and e.free_per_month)
    monkeypatch.setattr(voices, "tts_settings", lambda p, settings: type("T", (), {"engine": paid.id})())
    info, n = nq.estimate(book, [(ch, "full"), (ch, "full")], s)
    assert info is engine_info(paid.id) and n == 2 * chars
    text = nq.price_text(info, 2_000_000)
    assert f"${2 * paid.price_per_million:,.2f}" in text and "free" in text
