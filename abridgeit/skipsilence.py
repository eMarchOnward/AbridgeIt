"""Skip silences: pauses in the narration play faster, using mpv's skipsilence script.

The script (vendor/skipsilence/skipsilence.lua, from https://codeberg.org/ferreum/mpv-skipsilence) is
GPL-2.0, so it isn't part of AbridgeIt's repository: it's copied in beside libmpv (see README). It runs
inside the mpv engine; AbridgeIt turns it on and off for each file and hands it its options.

Options are mpv `script-opts` lines (key=value), as in mpv's own script-opts/skipsilence.conf:
  the app's:   %APPDATA%/AbridgeIt/skipsilence.conf (first made from mpv's, if there is one)
  a book's:    <book>/audio/<data>/skipsilence.conf, only the lines that differ from the app's
Whether it's on is AbridgeIt's to say (not the file's `enabled`), separately for the audiobook and for
Kokoro narration (spoken bridges, summaries and recaps, chapters AbridgeIt narrated).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .settings import settings_path

SCRIPT = Path(__file__).resolve().parents[1] / "vendor" / "skipsilence" / "skipsilence.lua"
NAME = "skipsilence"
KINDS = ("audiobook", "kokoro")

# Used when there's no mpv configuration to start from: lookahead lets it slow down before speech starts.
DEFAULT_TEXT = """\
# AbridgeIt's options for skipsilence (mpv script-opts format: key=value, # starts a comment).
# Every option is described at the top of vendor/skipsilence/skipsilence.lua.
# Whether it's on is set in AbridgeIt (Settings -> Skip silences, and each book's settings).
threshold_db=-38
minduration=0.22
lookahead=1
speed_max=2.5
ramp_constant=1.5
ramp_factor=1.5
slowdown_ramp_constant=1.5
slowdown_ramp_factor=2.5
margin_start=0.05
margin_end=0.05
"""
HEADER = """\
# This book's skipsilence options: only lines that differ from AbridgeIt's own
# (Settings -> Skip silences -> Edit all options). Delete a line to use the app's value.
"""
# The options the Settings sliders change
THRESHOLD, SPEED_MAX = "threshold_db", "speed_max"


def available() -> bool:
    return SCRIPT.is_file()


def app_conf() -> Path:
    """The app's options file, made on first use from mpv's own (if mpv is set up) or the defaults."""
    path = settings_path().parent / "skipsilence.conf"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        mpv = Path(os.environ.get("APPDATA", "")) / "mpv" / "script-opts" / "skipsilence.conf"
        text = DEFAULT_TEXT
        try:
            if os.environ.get("APPDATA") and mpv.is_file():
                text = ("# AbridgeIt's options for skipsilence, first copied from mpv's own. Changing them here\n"
                        "# doesn't change mpv. Whether it's on is set in AbridgeIt, so `enabled` is ignored.\n"
                        + mpv.read_text(encoding="utf-8"))
        except OSError:
            pass
        path.write_text(text, encoding="utf-8")
    return path


def book_conf(store) -> Path:
    return store.root / "skipsilence.conf"


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith(NAME + "-"):            # the command-line spelling
            k = k[len(NAME) + 1:]
        if k and k != "enabled":
            out[k] = v.strip()
    return out


def read(path: Path) -> dict[str, str]:
    try:
        return parse(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def write_values(path: Path, values: dict[str, str | None], header: str = "") -> None:
    """Change these options in a file, keeping its other lines and comments; None removes one."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = header.splitlines()
    todo = dict(values)
    out = []
    for line in lines:
        m = re.match(r"\s*([\w-]+)\s*=", line)
        key = m and m.group(1).removeprefix(NAME + "-")
        if key in todo:
            v = todo.pop(key)
            if v is not None:
                out.append(f"{key}={v}")
            continue
        out.append(line)
    out += [f"{k}={v}" for k, v in todo.items() if v is not None]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def ensure_book_conf(store) -> Path:
    path = book_conf(store)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(HEADER, encoding="utf-8")
    return path


def options(store=None) -> dict[str, str]:
    """The options in effect: the app's, with the book's on top."""
    opts = read(app_conf())
    if store is not None:
        opts.update(read(book_conf(store)))
    return opts


def min_silence_key(opts: dict[str, str]) -> str:
    """The shortest silence that's sped up is `minduration` with lookahead, `threshold_duration` without."""
    try:
        return "minduration" if float(opts.get("lookahead", "0")) > 0 else "threshold_duration"
    except ValueError:
        return "threshold_duration"


# ---------------------------------------------------------------- on or off

def book_switch(store, kind: str) -> bool | None:
    """This book's own choice for the audiobook or Kokoro narration; None: the app's setting."""
    return (store._state().get("skip_silences") or {}).get(kind)


def set_book_switch(store, kind: str, value: bool | None) -> None:
    state = store._state()
    switches = state.get("skip_silences") or {}
    if value is None:
        switches.pop(kind, None)
    else:
        switches[kind] = bool(value)
    if switches:
        state["skip_silences"] = switches
    else:
        state.pop("skip_silences", None)
    store._save_state(state)


def own_kinds(store) -> list[str]:
    """What this book has its own on/off for (not the app's setting): the player's checkbox switches those."""
    return [k for k in KINDS if book_switch(store, k) is not None]


def own_state(store) -> bool | None:
    """The book's own switches: all on (True), all off (False), or some of each (None)."""
    values = {book_switch(store, k) for k in own_kinds(store)}
    return values.pop() if len(values) == 1 else None


def set_own(store, on: bool) -> None:
    """Turn the book's own switches on or off together; what follows the app's setting stays so."""
    for k in own_kinds(store):
        set_book_switch(store, k, on)


def app_switch(settings, kind: str) -> bool:
    return settings.skip_silences if kind == "audiobook" else settings.skip_silences_kokoro


def enabled(settings, store, kind: str) -> bool:
    if not available():
        return False
    own = book_switch(store, kind) if store is not None else None
    return app_switch(settings, kind) if own is None else own


def rule(settings, store, audiobook_files=()):
    """For the playback engine: the options to play a file with, or None to play it as it is. Files
    that aren't the book's audiobook are Kokoro narration."""
    audiobook = {_key(p) for p in audiobook_files}

    def for_path(path: Path) -> dict[str, str] | None:
        kind = "audiobook" if _key(path) in audiobook else "kokoro"
        return options(store) if enabled(settings, store, kind) else None
    for_path.kind = lambda path: "audiobook" if _key(path) in audiobook else "kokoro"
    for_path.watch = [app_conf()] + ([book_conf(store)] if store is not None else [])
    return for_path


def _key(path) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


def open_in_editor(path: Path) -> None:
    """The default text editor (Notepad unless .conf files are set to open in something else)."""
    import subprocess
    try:
        os.startfile(str(path), "edit")                 # type: ignore[attr-defined]
    except OSError:
        subprocess.Popen(["notepad.exe", str(path)])


def toggle(settings, store, engine, default_kind: str = "audiobook") -> str:
    """F2 in the player or summary: skipping on or off, in this book, for what's playing now. Returns
    what to say about it."""
    if not available():
        return "Skip silences isn't set up: vendor/skipsilence/skipsilence.lua is missing (see README)"
    if not engine.can_skip_silences():
        return "Skip silences needs mpv playback (libmpv couldn't be loaded)"
    kind = engine.skip_kind() or default_kind
    on = not enabled(settings, store, kind)
    # a book with its own choice keeps it (switched); one following the app's gets its own only when it differs
    own = book_switch(store, kind) is not None
    set_book_switch(store, kind, on if own or on != app_switch(settings, kind) else None)
    engine.refresh_skip()
    what = "the audiobook" if kind == "audiobook" else "Kokoro narration"
    return f"Skip silences {'on' if on else 'off'} for {what} in this book (F2)"
