"""Plays a list of segments (file, start, end) as one continuous track, skipping the gaps.

The chapter "as played" has its own timeline: abridged mode is shorter than the
book's audio because the segments leave gaps. All positions the UI sees are on
that timeline ("virtual" seconds); the engine maps them to (file, file time).

Skip silences (skipsilence.py) runs in the mpv engine: `set_skip_rule` gives, for each file, the
script's options or None (play it as it is). It changes mpv's speed during pauses; positions are file
times, so nothing else notices.

`pause_after` lists segments followed by bridge text: playback waits `gap` seconds
there (wall-clock time, whatever the speed) so the reader can read the bridge.

Two backends share that logic:
  MpvEngine  libmpv (vendor/mpv/libmpv-2.dll): good time-stretching (scaletempo2) for
             sped-up speech, good resampling, exact seeks. Used when available.
  QtEngine   Qt Multimedia. The fallback; its time-stretching at speeds above 1x is rougher.
"""
from __future__ import annotations

import bisect
import os
import time
import weakref
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, QUrl, Signal
from PySide6.QtWidgets import QApplication

from ..store import Segment

TICK_MS = 40
JOIN_TOLERANCE = 0.06     # segments closer than this in the same file play straight through
LIBMPV_DIR = Path(__file__).resolve().parents[2] / "vendor" / "mpv"


_ENGINES: "weakref.WeakSet[SegmentEngine]" = weakref.WeakSet()


def refresh_skip_everywhere():
    """Skip silences' switches or options changed: every engine applies them to what it's playing."""
    for e in list(_ENGINES):
        try:
            e.refresh_skip()
        except RuntimeError:          # its window is gone
            pass


def create_engine(parent=None) -> "SegmentEngine":
    """The mpv engine if libmpv can be loaded, else the Qt one."""
    try:
        return MpvEngine(parent)
    except Exception as exc:          # libmpv missing or broken: Qt still plays everything
        engine = QtEngine(parent)
        engine.fallback_reason = f"{type(exc).__name__}: {exc}"
        return engine


LOAD_WAIT = 10.0      # seconds a file may take to open (a drive waking up) before it's reported


class SegmentEngine(QObject):
    tick = Signal(float, float, int, float)   # virtual pos, virtual total, file index, file time
    playing_changed = Signal(bool)
    ended = Signal()
    error = Signal(str)
    gap_started = Signal(float)               # seconds of pause at bridge text
    name = ""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fallback_reason = ""
        _ENGINES.add(self)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self.gap_timer = QTimer(self)
        self.gap_timer.setSingleShot(True)
        self.gap_timer.timeout.connect(self._end_gap)

        self.files: list[Path] = []
        self.segments: list[Segment] = []
        self.offsets: list[float] = []     # virtual start of each segment
        self.total = 0.0
        self.index = 0                     # current segment
        self.loaded_file: int | None = None
        self.open_path: Path | None = None       # the file the backend has open
        self.pending_seek: float | None = None   # file time to apply once media has loaded
        self.want_play = False
        self.rate = 1.0
        self.pause_after: set[int] = set()
        self.gap = 0.0
        self.gap_next: int | None = None   # the segment to play after the current bridge pause
        self.skip_rule = None              # path -> skipsilence options, or None

    # ------------------------------------------------------------ backend hooks
    def _b_open(self, path: Path, file_time: float): ...
    def _b_ready(self) -> bool: ...
    def _b_seek(self, file_time: float): ...
    def _b_time(self) -> float: ...
    def _b_play(self): ...
    def _b_pause(self): ...
    def _b_playing(self) -> bool: ...
    def _b_rate(self, rate: float): ...
    def _b_poll(self): pass
    def _b_close(self): pass
    def _b_opened_at(self) -> float | None:
        """Where the backend opened the file it just loaded, if it opens files at a time (else None)."""
        return None
    def _b_skip(self, opts: dict | None): pass
    def can_skip_silences(self) -> bool:
        return False

    # ------------------------------------------------------------ setup
    def load(self, files: list[Path], segments: list[Segment], start: float = 0.0,
             pause_after: set[int] | None = None, gap: float = 0.0):
        self._b_pause()
        self.files = files
        kept = [i for i, s in enumerate(segments) if s.length > 0]
        self.segments = [segments[i] for i in kept]
        self.pause_after = {n for n, i in enumerate(kept) if i in (pause_after or set())}
        self.gap = gap
        self.offsets, t = [], 0.0
        for s in self.segments:
            self.offsets.append(t)
            t += s.length
        self.total = t
        self.want_play = False
        if self.segments:
            self.seek(start)

    def release(self):
        """Stop, and let go of the open file (so it can be deleted)."""
        self.load([], [])
        self.pending_seek = self.open_path = self.loaded_file = None
        self._b_close()

    def set_skip_rule(self, rule):
        """How each file is played (see the top of this file); applied now to the open file too."""
        self.skip_rule = rule
        self.refresh_skip()

    def refresh_skip(self):
        """Apply the rule again (its options or switches changed) to the open file."""
        if self.open_path is not None:
            self._b_skip(self.skip_rule(self.open_path) if self.skip_rule else None)

    def skip_kind(self) -> str | None:
        """"audiobook" or "kokoro": what the open file is, for the rule."""
        kind = getattr(self.skip_rule, "kind", None)
        return kind(self.open_path) if kind and self.open_path is not None else None

    def set_rate(self, rate: float):
        self.rate = rate
        self._b_rate(rate)

    @property
    def playing(self) -> bool:
        return self._b_playing()

    @property
    def active(self) -> bool:
        """Playing, or waiting at bridge text before playing on."""
        return self.playing or (self.gap_next is not None and self.want_play)

    # ------------------------------------------------------------ transport
    def play(self):
        if not self.segments:
            return
        self.want_play = True
        if self.gap_next is not None:          # paused during a bridge pause: go straight on
            self._end_gap()
            return
        if self.open_path is None:             # its file didn't open (a drive asleep, say): try again
            seg = self.segments[self.index]
            self._go(self.index, seg.start if self.pending_seek is None else self.pending_seek)
            return
        if self.position() >= self.total - 0.05:
            self.seek(0)
        if self.pending_seek is None:
            self._b_play()

    def pause(self):
        self.want_play = False
        self.gap_timer.stop()
        self._b_pause()
        self.playing_changed.emit(self.active)

    def toggle(self):
        self.pause() if (self.playing or self.want_play) else self.play()

    def _load_failed(self):
        """The file didn't open: paused, and Play opens it again (the place it was going to stays)."""
        self.open_path = None
        self.want_play = False
        self.playing_changed.emit(False)

    def position(self) -> float:
        """Current position on the virtual timeline."""
        if not self.segments:
            return 0.0
        seg = self.segments[self.index]
        t = self.pending_seek if self.pending_seek is not None else self._b_time()
        return self.offsets[self.index] + min(max(t - seg.start, 0.0), seg.length)

    def seek(self, virtual: float):
        if not self.segments:
            return
        virtual = min(max(virtual, 0.0), max(self.total - 0.01, 0.0))
        i = max(0, bisect.bisect_right(self.offsets, virtual) - 1)
        self._go(i, self.segments[i].start + (virtual - self.offsets[i]))

    def skip(self, seconds: float):
        self.seek(self.position() + seconds)

    def seek_file_time(self, file: int, t: float) -> bool:
        """Jump to a time in the book's audio, if it falls inside (or just before) a played segment."""
        for i, s in enumerate(self.segments):
            if s.file == file and s.start - 0.5 <= t < s.end:
                self._go(i, max(t, s.start))
                return True
        return False

    # ------------------------------------------------------------ internals
    def _go(self, index: int, file_time: float):
        self.gap_timer.stop()
        self.gap_next = None
        self.index = index
        seg = self.segments[index]
        self.loaded_file = seg.file
        if self.open_path != self.files[seg.file]:
            self.open_path = self.files[seg.file]
            self.pending_seek = file_time
            self._b_skip(self.skip_rule(self.open_path) if self.skip_rule else None)
            self._b_open(self.open_path, file_time)
        elif self._b_ready():
            self.pending_seek = None
            self._b_seek(file_time)
        else:
            self.pending_seek = file_time
        self._emit_tick()

    def _media_loaded(self):
        """The backend finished opening a file: apply the waiting seek and carry on playing."""
        if self.pending_seek is not None:
            # Opened there already (mpv's start=): seeking again would throw away the audio it has begun
            # playing and start over, so the first word after every change of file was heard twice.
            at = self._b_opened_at()
            if at is None or abs(at - self.pending_seek) > 0.01:
                self._b_seek(self.pending_seek)
            self.pending_seek = None
        if self.want_play:
            self._b_play()

    def _advance(self):
        nxt = self.index + 1
        if nxt >= len(self.segments):
            self.pause()
            self.index = len(self.segments) - 1
            self.ended.emit()
            return
        cur, seg = self.segments[self.index], self.segments[nxt]
        if self.index in self.pause_after and self.gap > 0:
            self.gap_next = nxt               # set first: the pause below reports "still active"
            self._b_pause()
            self.gap_timer.start(int(self.gap * 1000))
            self.gap_started.emit(self.gap)
        elif seg.file == cur.file and abs(seg.start - cur.end) < JOIN_TOLERANCE:
            self.index = nxt          # contiguous: keep playing
        else:
            self._go(nxt, seg.start)

    def _end_gap(self):
        nxt = self.gap_next
        if nxt is None:
            return
        self._go(nxt, self.segments[nxt].start)
        if self.want_play and self.pending_seek is None:
            self._b_play()

    def _poll(self):
        self._b_poll()
        if not self.segments or self.pending_seek is not None:
            return
        if self.playing:
            if self._b_time() >= self.segments[self.index].end - 0.01:
                self._advance()
        self._emit_tick()

    def _emit_tick(self):
        if not self.segments:
            return
        seg = self.segments[self.index]
        t = self.pending_seek if self.pending_seek is not None else self._b_time()
        self.tick.emit(self.position(), self.total, seg.file, t)


# ---------------------------------------------------------------- mpv

class _ClosedMpv:
    """Stands in for mpv after shutdown: accepts settings, ignores commands, reports nothing playing."""
    pause, time_pos, seeking, path, idle_active, eof_reached, speed = True, None, False, None, True, False, 1.0

    def __setitem__(self, key, value):
        pass

    def seek(self, *_, **__):
        pass

    def loadfile(self, *_, **__):
        pass

    def terminate(self):
        pass

    def stop(self, *_):
        pass

    def command(self, *_):
        pass


class MpvEngine(SegmentEngine):
    name = "mpv"
    SEEK_SETTLE = 1.0          # seconds to trust a seek target over a time-pos that hasn't caught up

    def __init__(self, parent=None):
        if LIBMPV_DIR.is_dir():
            os.environ["PATH"] = str(LIBMPV_DIR) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(LIBMPV_DIR))
        import mpv                                          # raises if libmpv can't be loaded
        from .. import skipsilence
        super().__init__(parent)
        self._script = skipsilence.available()
        extra = {"scripts": str(skipsilence.SCRIPT)} if self._script else {}
        self.m = mpv.MPV(video=False, keep_open="yes", pause=True, hr_seek="yes",
                         input_default_bindings=False, input_vo_keyboard=False, ytdl=False,
                         audio_display="no", audio_pitch_correction=True, msg_level="all=error", **extra)
        self._skip: dict | None = None          # the options skipping runs with; None: off
        self._tempo_added = False
        self._watcher = QFileSystemWatcher(self)  # option files edited elsewhere (Notepad) apply at once
        self._watcher.fileChanged.connect(lambda _p: QTimer.singleShot(300, self._options_edited))
        self._loading: str | None = None
        self._opened_at: float | None = None      # the start= the file being loaded was opened with
        self._load_started = 0.0
        self._seek_target: float | None = None
        self._seek_started = 0.0
        self._play_started = 0.0
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self.shutdown)

    def shutdown(self):
        try:
            self.timer.stop()
            self.gap_timer.stop()
            self.m.terminate()
        except Exception:
            pass
        self.m = _ClosedMpv()            # late calls (a window closing after the app quits) do nothing

    def _b_open(self, path: Path, file_time: float):
        self._loading = str(path)
        self._load_started = time.monotonic()
        self._seek_target = None
        self._opened_at = file_time
        try:
            self.m.loadfile(str(path), "replace", start=f"{file_time:.3f}")
        except Exception as exc:
            self._loading = None
            self._load_failed()
            self.error.emit(f"Can't play {path.name}: {exc}")

    def _b_close(self):
        self._loading = self._seek_target = None
        self.m.stop()

    def _b_opened_at(self) -> float | None:
        return self._opened_at

    def _b_ready(self) -> bool:
        return self._loading is None

    def _b_seek(self, file_time: float):
        self._seek_target, self._seek_started = file_time, time.monotonic()
        try:
            self.m.seek(file_time, "absolute+exact")
        except Exception:
            pass                                  # e.g. not seekable yet; the target still shows

    def _b_time(self) -> float:
        """mpv's time-pos, except just after a seek: while paused there, mpv reports about 0.2 s
        early (it counts audio already buffered), and while it's still seeking it reports the old
        place. The seek target is shown until playback has really reached it."""
        tp = self.m.time_pos
        if self._seek_target is not None:
            if self.m.pause:
                return self._seek_target
            caught_up = tp is not None and not self.m.seeking and tp >= self._seek_target - 0.05
            if caught_up or time.monotonic() - max(self._seek_started, self._play_started) > self.SEEK_SETTLE:
                self._seek_target = None
            else:
                return self._seek_target
        return tp or 0.0

    def _b_play(self):
        self._play_started = time.monotonic()
        self.m.pause = False
        self.playing_changed.emit(self.active)

    def _b_pause(self):
        self.m.pause = True
        self.playing_changed.emit(self.active)

    def _b_playing(self) -> bool:
        return self._loading is None and not self.m.pause

    def _b_rate(self, rate: float):
        self.m.speed = rate                       # pitch kept by scaletempo2
        if self._script:                          # skipping speeds up from this, not from mpv's speed now
            try:
                self.m.command("script-message-to", "skipsilence", "adjust-speed", "set", f"{rate}")
            except Exception:
                pass

    def can_skip_silences(self) -> bool:
        return self._script

    def _b_skip(self, opts: dict | None):
        if not self._script:
            return
        self._watch()
        try:
            if opts is None:
                if self._skip is not None:
                    self.m.command("script-message-to", "skipsilence", "disable", "no-osd")
                self._skip = None
                return
            if not self._tempo_added:             # kept in place at 1x too, so speed changes don't click
                self.m.command("af", "add", "@abridgeit-tempo:scaletempo2=max-speed=16")
                self._tempo_added = True
            if opts != self._skip:
                self.m["script-opts"] = {f"skipsilence-{k}": str(v) for k, v in {**opts, "enabled": "yes"}.items()}
            self.m.command("script-message-to", "skipsilence", "enable", "no-osd")
            self._skip = dict(opts)
        except Exception as exc:
            self._skip = None
            self.error.emit(f"Skip silences didn't start: {exc}")

    def _watch(self):
        files = [str(p) for p in getattr(self.skip_rule, "watch", []) if p.exists()]
        old = self._watcher.files()
        if sorted(old) != sorted(files):
            if old:
                self._watcher.removePaths(old)
            if files:
                self._watcher.addPaths(files)

    def _options_edited(self):
        self._watcher.removePaths(self._watcher.files())       # an editor may have replaced the file
        self.refresh_skip()

    def _b_poll(self):
        if self._loading is not None:
            path, tp = self.m.path, self.m.time_pos
            if path == self._loading and tp is not None:
                self._loading = None
                self._media_loaded()
            elif self.m.idle_active and time.monotonic() - self._load_started > LOAD_WAIT:
                name = Path(self._loading).name
                self._loading = None
                self._load_failed()
                self.error.emit(f"Can't play {name}: press Play to try again")
            return
        # With keep-open, mpv pauses itself at the end of a file instead of moving on.
        if self.want_play and self.gap_next is None and self.segments and self.m.eof_reached:
            self._advance()


# ---------------------------------------------------------------- Qt

class QtEngine(SegmentEngine):
    name = "Qt"

    def __init__(self, parent=None):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        super().__init__(parent)
        self._QMP = QMediaPlayer
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(lambda _e, msg: self.error.emit(msg))
        self.player.playbackStateChanged.connect(lambda _s: self.playing_changed.emit(self.active))

    def _b_open(self, path: Path, file_time: float):
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.setPlaybackRate(self.rate)

    def _b_close(self):
        self.player.setSource(QUrl())

    def _b_ready(self) -> bool:
        S = self._QMP.MediaStatus
        return self.player.mediaStatus() in (S.LoadedMedia, S.BufferedMedia, S.BufferingMedia, S.EndOfMedia)

    def _b_seek(self, file_time: float):
        self.player.setPosition(int(file_time * 1000))

    def _b_time(self) -> float:
        return self.player.position() / 1000

    def _b_play(self):
        self.player.play()

    def _b_pause(self):
        self.player.pause()

    def _b_playing(self) -> bool:
        return self.player.playbackState() == self._QMP.PlaybackState.PlayingState

    def _b_rate(self, rate: float):
        self.player.setPlaybackRate(rate)
        self.player.setPitchCompensation(True)

    def _on_status(self, status):
        S = self._QMP.MediaStatus
        if status in (S.LoadedMedia, S.BufferedMedia) and self.pending_seek is not None:
            self.player.setPitchCompensation(True)
            self._media_loaded()
        elif status == S.EndOfMedia and self.want_play:
            self._advance()
        elif status == S.InvalidMedia and self.loaded_file is not None:
            self._load_failed()
            self.error.emit(f"Can't play {self.files[self.loaded_file].name}")


PlaybackEngine = create_engine      # older name
