"""The English dictionary behind the reader's word lookups: Wiktionary, as extracted by Kaikki.org.

Built once from kaikki.org-dictionary-English.jsonl.gz (about 530 MB) into an SQLite file in
%LOCALAPPDATA%/AbridgeIt/dictionary.sqlite. Every entry is kept whole (senses, examples, synonyms,
etymology, pronunciations, forms…), zlib-compressed JSON, with two indexes:

    entries  word, lc (lowercase), pos, data        one row per word and part of speech
    forms    form_lc -> lc                           "mice" -> "mouse", "running" -> "run"

Lookup finds a word as written, then lowercased, then through its forms ("ran" -> run), then by
stripping common endings, so the words in a book find their dictionary entries.

Wiktionary text is CC BY-SA; the popup credits it.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import sqlite3
import time
import urllib.request
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SOURCE_URL = "https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl.gz"
SCHEMA_VERSION = 1

Progress = Callable[[str, float], None]


def data_dir() -> Path:
    """%LOCALAPPDATA%/AbridgeIt. Found from the home folder when a launcher starts the app without that
    variable set (falling back to the Roaming folder hid the dictionary from the app)."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Local") if os.name == "nt" else str(Path.home() / ".local" / "share")
    return Path(base) / "AbridgeIt"


def db_path() -> Path:
    return data_dir() / "dictionary.sqlite"


def available() -> bool:
    return db_path().exists()


def info() -> dict:
    """What the installed dictionary is (source, when built, how many entries), or {}."""
    if not available():
        return {}
    try:
        with sqlite3.connect(db_path()) as con:
            return dict(con.execute("SELECT key, value FROM meta"))
    except sqlite3.Error:
        return {}


# ---------------------------------------------------------------- building

class Stopped(Exception):
    pass


def _ssl_context():
    """Certificates to check the download against: Windows' own store (what browsers trust), else an
    up-to-date bundle. Python's built-in set can be out of date and reject current certificates."""
    import ssl
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        pass
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def download(dest: Path, progress: Progress = lambda *_: None, should_stop=lambda: False,
             url: str = SOURCE_URL) -> Path:
    """Download (resuming a partial file) to dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "AbridgeIt dictionary download"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=60, context=_ssl_context()) as r:
        if have and r.status != 206:              # the server ignored the resume: start over
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        started, got = time.monotonic(), 0
        with open(part, "ab" if have else "wb") as f:
            while True:
                if should_stop():
                    raise Stopped()
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                done = have + got
                speed = got / max(0.5, time.monotonic() - started)
                left = (total - done) / speed if speed and total else 0
                progress(f"Downloading the dictionary: {done / 1e6:,.0f} of {total / 1e6:,.0f} MB"
                         + (f", about {left / 60:.0f} min left" if left > 60 else "") + "…",
                         done / total if total else 0)
    part.replace(dest)
    return dest


def build(source: Path, progress: Progress = lambda *_: None, should_stop=lambda: False,
          out: Path | None = None) -> dict:
    """Stream the Kaikki JSONL(.gz) into a fresh database, then swap it into place."""
    out = out or db_path()
    tmp = out.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE entries (id INTEGER PRIMARY KEY, word TEXT, lc TEXT, pos TEXT, data BLOB);
        CREATE TABLE forms (form_lc TEXT, lc TEXT, tags TEXT);
    """)
    size = source.stat().st_size
    n = forms_n = 0
    batch, fbatch = [], []
    with open(source, "rb") as raw:
        f = gzip.open(raw, "rt", encoding="utf-8") if source.suffix == ".gz" else io.TextIOWrapper(raw, "utf-8")
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("lang_code", "en") != "en" or not e.get("word"):
                continue
            word = e["word"]
            lc = word.lower()
            batch.append((word, lc, e.get("pos", ""), zlib.compress(line.encode("utf-8"), 6)))
            for fm in e.get("forms") or []:
                form = (fm.get("form") or "").strip()
                if form and form.lower() != lc and not {"table-tags", "inflection-template"} & set(fm.get("tags", [])):
                    fbatch.append((form.lower(), lc, ",".join(fm.get("tags", []))))
            for s in e.get("senses") or []:
                for fo in (s.get("form_of") or []) + (s.get("alt_of") or []):
                    if fo.get("word"):
                        fbatch.append((lc, fo["word"].lower(), "form-of"))
            n += 1
            if len(batch) >= 5000:
                con.executemany("INSERT INTO entries (word, lc, pos, data) VALUES (?,?,?,?)", batch)
                con.executemany("INSERT INTO forms VALUES (?,?,?)", fbatch)
                forms_n += len(fbatch)
                batch, fbatch = [], []
                if should_stop():
                    con.close()
                    tmp.unlink(missing_ok=True)
                    raise Stopped()
                pos = raw.tell()
                progress(f"Building the dictionary: {n:,} entries…", 0.95 * pos / size)
        con.executemany("INSERT INTO entries (word, lc, pos, data) VALUES (?,?,?,?)", batch)
        con.executemany("INSERT INTO forms VALUES (?,?,?)", fbatch)
        forms_n += len(fbatch)
    progress(f"Indexing {n:,} entries…", 0.96)
    con.executescript("""
        CREATE INDEX entries_lc ON entries (lc);
        CREATE INDEX entries_word ON entries (word);
        CREATE INDEX forms_form ON forms (form_lc);
    """)
    meta = {"source": SOURCE_URL, "built": time.strftime("%Y-%m-%d %H:%M"), "entries": str(n),
            "forms": str(forms_n), "schema": str(SCHEMA_VERSION)}
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    con.commit()
    con.execute("VACUUM") if n < 50000 else None
    con.close()
    out.unlink(missing_ok=True)
    tmp.replace(out)
    progress(f"Dictionary ready: {n:,} entries.", 1.0)
    return meta


# ---------------------------------------------------------------- lookup

@dataclass
class Pronunciation:
    ipa: str                  # without the surrounding /…/ or […]
    tags: list[str] = field(default_factory=list)   # "US", "UK", "General-American"…

    @property
    def label(self) -> str:
        return ", ".join(self.tags)


@dataclass
class Entry:
    word: str
    pos: str
    data: dict

    @property
    def pronunciations(self) -> list[Pronunciation]:
        out, seen = [], set()
        for s in self.data.get("sounds") or []:
            ipa = (s.get("ipa") or "").strip()
            if not ipa:
                continue
            for one in re.split(r",\s*(?=[/\[])", ipa):
                core = one.strip().strip("/[]").strip()
                if core and core not in seen:
                    seen.add(core)
                    out.append(Pronunciation(core, list(s.get("tags") or s.get("raw_tags") or [])))
        return out


@dataclass
class Lookup:
    query: str
    entries: list[Entry]
    via: str = ""             # how the word was found ("mice" -> "mouse")

    @property
    def headword(self) -> str:
        return self.entries[0].word if self.entries else self.query

    @property
    def pronunciations(self) -> list[Pronunciation]:
        out, seen = [], set()
        for e in self.entries:
            for p in e.pronunciations:
                if p.ipa not in seen:
                    seen.add(p.ipa)
                    out.append(p)
        return out


_APOS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def clean(word: str) -> str:
    """A word as clicked in a book, ready to look up: no surrounding punctuation or possessive."""
    w = word.translate(_APOS).strip()
    w = re.sub(r"^[^\w]+|[^\w]+$", "", w)
    w = re.sub(r"'s$", "", w)
    return w


class Dictionary:
    def __init__(self, path: Path | None = None):
        self.con = sqlite3.connect(path or db_path(), check_same_thread=False)

    def _rows(self, sql: str, arg: str) -> list[Entry]:
        out = []
        for word, pos, blob in self.con.execute(sql, (arg,)):
            try:
                out.append(Entry(word, pos, json.loads(zlib.decompress(blob))))
            except (zlib.error, ValueError):
                continue
        return out

    def exact(self, word: str) -> list[Entry]:
        return self._rows("SELECT word, pos, data FROM entries WHERE word = ? ORDER BY id", word)

    def lower(self, lc: str) -> list[Entry]:
        return self._rows("SELECT word, pos, data FROM entries WHERE lc = ? ORDER BY id", lc)

    def lemmas(self, lc: str) -> list[str]:
        return [r[0] for r in self.con.execute("SELECT DISTINCT lc FROM forms WHERE form_lc = ?", (lc,))]

    def lookup(self, word: str) -> Lookup:
        w = clean(word)
        if not w:
            return Lookup(word, [])
        lc = w.lower()
        entries = self.exact(w) or self.lower(lc)
        via = ""
        # A form ("ran", "mice", "running") also brings in the word it's a form of.
        lemmas = [x for x in self.lemmas(lc) if x != lc]
        only_forms = not entries or all(_only_form_of(e) for e in entries)
        # a form also brings its base word ("running" -> run), after the form's own entries
        for lemma in lemmas[: 3 if only_forms else 1]:
            more = sorted(self.lower(lemma), key=lambda e: e.word != lemma)   # "go" before "GO"
            if more:
                entries += more
                if only_forms:
                    via = via or lemma
        if not entries:
            for stem in _stems(lc):
                entries = self.lower(stem)
                if entries:
                    via = stem
                    break
        return Lookup(w, _dedupe(entries), via)


def _only_form_of(e: Entry) -> bool:
    senses = e.data.get("senses") or []
    return bool(senses) and all(s.get("form_of") or s.get("alt_of") for s in senses)


def _dedupe(entries: list[Entry]) -> list[Entry]:
    seen, out = set(), []
    for e in entries:
        key = (e.word, e.pos, json.dumps(e.data.get("senses", [])[:1], sort_keys=True)[:200])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def _stems(lc: str) -> list[str]:
    """Guesses at the base form when the dictionary has no form entry: walked -> walk, carries -> carry."""
    out = []
    for suffix, repl in (("ies", "y"), ("es", ""), ("s", ""), ("ied", "y"), ("ed", ""), ("ed", "e"),
                         ("ing", ""), ("ing", "e"), ("ly", ""), ("er", ""), ("est", "")):
        if lc.endswith(suffix) and len(lc) - len(suffix) >= 3:
            out.append(lc[: -len(suffix)] + repl)
    if re.search(r"(.)\1(ed|ing)$", lc):                       # stopped -> stop
        out.append(re.sub(r"(.)\1(ed|ing)$", r"\1", lc))
    return out
