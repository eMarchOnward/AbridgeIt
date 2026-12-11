"""Asking Claude which sentences to keep, then checking and repairing the plan.

Claude only chooses sentence IDs and writes bridges; kept text is never rewritten. Calls go
through the Claude Code CLI ('claude -p', the user's subscription) with a minimal setup so each
call carries ~600 tokens of overhead instead of Claude Code's usual ~20-50k; or, with the user's own
API key, to OpenRouter or another OpenAI-compatible endpoint (ai.py), as Settings → AI says.

After each reply, code applies the style's rules (styles.py):
  * repair  - fill in tiny one-sentence cuts; drop stray short kept stretches; re-anchor bridges
  * check   - length vs target, paragraphs picked apart, big cuts without a bridge
If the result still breaks the rules, Claude gets one more try with the specific problems.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import styles as _styles
from .styles import Style
from .textprep import Sent, plain, word_count

TOLERANCE = 0.06            # accept a kept share within ±6 points of the target
TINY_CUT_WORDS = 25         # a lone cut sentence shorter than this is put back
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SYSTEM = ("You help abridge books for readers who want a shorter version that keeps the author's own words. "
          "Follow the instructions exactly and reply only in the requested format.")

UsageLog = Callable[[dict], None]


# ------------------------------------------------------------------ Claude

def _claude_exe() -> str:
    exe = shutil.which("claude")
    if exe:
        return exe
    fallback = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    if fallback.is_file():
        return str(fallback)
    raise RuntimeError("Claude Code ('claude') was not found. Install it, then run 'claude auth login'.")


def ask_claude(prompt: str, model: str = "", purpose: str = "", chapter: str = "",
               log: UsageLog | None = None, timeout: int = 1200, json_reply: bool = True) -> str:
    """The AI's reply, from the provider chosen in Settings → AI. model: that provider's model name
    (Settings.chapter_model() / pass_model()); "" = its default. json_reply: the prompt asks for JSON
    (with an API key, JSON mode is asked for where the model has it; Claude Code is left as it is)."""
    from . import ai, prompt_record
    from .settings import Settings
    prompt_record.note(purpose, chapter, prompt)
    s = Settings.load()
    if not ai.is_api(s):
        return _claude_code(prompt, model, purpose, chapter, log, timeout)
    t0 = time.time()
    text, usage = ai.chat(ai.endpoint(s), SYSTEM, prompt, model or s.api_model, timeout, json_mode=json_reply,
                          max_tokens=s.api_max_tokens,
                          temperature=s.api_temperature if s.api_temperature >= 0 else None)
    if log:
        log({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "purpose": purpose, "chapter": chapter,
             "provider": s.ai_provider, **usage, "seconds": round(time.time() - t0, 1)})
    return text


def _claude_code(prompt: str, model: str, purpose: str, chapter: str, log: UsageLog | None,
                 timeout: int) -> str:
    cmd = [_claude_exe(), "-p", "--output-format", "json", "--no-session-persistence",
           "--tools", "", "--system-prompt", SYSTEM,
           # Skip settings, plugins, MCP servers and commands: none are needed, and loading them
           # costs tens of thousands of tokens per call.
           "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
    if model:
        cmd += ["--model", model]
    # No ANTHROPIC_* (an API key would bill the API, not the subscription) and no CLAUDE* (set
    # inside a Claude Code session, which would make the child borrow that session's auth).
    env = {k: v for k, v in os.environ.items() if not (k.startswith("ANTHROPIC_") or k.startswith("CLAUDE"))}
    t0 = time.time()
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, cwd=tempfile.gettempdir(), creationflags=_NO_WINDOW, timeout=timeout)
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"'claude -p' failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[:500]}")
    if log:
        u = data.get("usage") or {}
        log({
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "purpose": purpose, "chapter": chapter,
            "model": ",".join(data.get("modelUsage", {}) or [model or "default"]),
            "input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
            + u.get("cache_read_input_tokens", 0),
            "output_tokens": u.get("output_tokens", 0),
            "cost_usd": data.get("total_cost_usd"),
            "seconds": round(time.time() - t0, 1),
        })
    if data.get("is_error"):
        msg = str(data.get("result"))
        if "limit" in msg.lower():
            raise RuntimeError(f"Claude usage limit reached: {msg}")
        raise RuntimeError(f"Claude: {msg}")
    return data.get("result", "")


def parse_json(reply: str) -> dict:
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        raise ValueError("no JSON in Claude's reply")
    return json.loads(m.group())


# ------------------------------------------------------------------ plans

@dataclass
class Plan:
    keep: list[list[int]]
    bridges: list[dict]
    kept_words: int
    total_words: int
    issues: list[str] = field(default_factory=list)

    @property
    def share(self) -> float:
        return self.kept_words / max(1, self.total_words)


def _words(s: Sent) -> int:
    return word_count(plain(s.text))


def ranges(ids) -> list[list[int]]:
    out: list[list[int]] = []
    for i in sorted(ids):
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def _cuts(n: int, ids: set[int]) -> list[tuple[int, int]]:
    """Maximal stretches of cut sentence ids (inclusive)."""
    return [(a, b) for a, b in ranges(set(range(n)) - ids)]


def _empty_headings(sents: list[Sent], ids: set[int], levels: dict[int, int]) -> set[int]:
    """Headings whose whole section (up to the next heading of the same or a higher level) is cut. The
    chapter's opening headings stay. levels: a heading paragraph's level (all alike if not known)."""
    out = set()
    first_text = next((s.id for s in sents if s.kind != "heading"), len(sents))
    for s in sents:
        if s.kind != "heading" or s.id < first_text:
            continue
        level = levels.get(s.para, 9)
        kept = False
        for t in sents[s.id + 1:]:
            if t.kind == "heading" and levels.get(t.para, 9) <= level:
                # headings in a row at an unknown level: a title and its subtitle share what follows
                if t.id == s.id + 1 and not levels:
                    continue
                break
            if t.kind != "heading" and t.id in ids:
                kept = True
                break
        if not kept:
            out.add(s.id)
    return out


def repair(sents: list[Sent], ids: set[int], bridges: list[dict], style: Style,
           levels: dict[int, int] | None = None) -> tuple[set[int], list[dict]]:
    n = len(sents)
    ids = set(ids) | {s.id for s in sents if s.kind == "heading"}
    paras: dict[int, list[int]] = {}
    for s in sents:
        paras.setdefault(s.para, []).append(s.id)

    # 1. Put back lone short cut sentences inside a kept passage (they only make it choppy).
    for a, b in _cuts(n, ids):
        if a == b and 0 < a < n - 1 and a - 1 in ids and a + 1 in ids and _words(sents[a]) < TINY_CUT_WORDS \
                and sents[a - 1].para == sents[a].para == sents[a + 1].para:
            ids.add(a)

    # 2. Drop stray kept stretches shorter than min_run that aren't whole paragraphs or headings.
    for a, b in ranges(ids):
        run = list(range(a, b + 1))
        if len(run) >= style.min_run or all(sents[i].kind == "heading" for i in run):
            continue
        whole = all(set(paras[sents[i].para]) <= set(run) for i in run if sents[i].kind != "heading")
        if not whole:
            ids -= {i for i in run if sents[i].kind != "heading"}

    # A heading left with nothing under it goes too, so a run of cut sections is one cut.
    ids -= _empty_headings(sents, ids, levels or {})

    # 3. Re-anchor bridges to the last kept sentence before their cut; merge bridges that collide.
    merged: dict[int, str] = {}
    for br in sorted(bridges, key=lambda b: b["after"]):
        after = br["after"]
        while after >= 0 and after not in ids:
            after -= 1
        # a kept heading right after the bridge's place: the cut may start below it
        while after + 1 < n and after + 1 in ids and sents[after + 1].kind == "heading":
            after += 1
        if after + 1 >= n or after + 1 in ids:
            continue                      # the cut this bridge described no longer exists
        merged[after] = " ".join(x for x in (merged.get(after, ""), br["text"]) if x)
    return ids, [{"after": a, "text": t} for a, t in sorted(merged.items())]


def check(sents: list[Sent], ids: set[int], bridges: list[dict], style: Style, keep_percent: int) -> list[str]:
    issues = []
    n = len(sents)
    total = sum(_words(s) for s in sents)
    kept = sum(_words(sents[i]) for i in ids)
    share = kept / max(1, total)
    if abs(share - keep_percent / 100) > TOLERANCE:
        issues.append(f"It keeps {kept} words ({share:.0%}); the target is {round(total * keep_percent / 100)} "
                      f"({keep_percent}%). {'Keep more.' if share < keep_percent / 100 else 'Cut more.'}")
    paras: dict[int, list[int]] = {}
    for s in sents:
        if s.kind != "heading":
            paras.setdefault(s.para, []).append(s.id)
    for p, members in paras.items():
        k = sum(i in ids for i in members)
        if len(members) >= 3 and 0 < k < len(members) and k / len(members) < style.summarize_below:
            issues.append(f"Paragraph P{p} keeps only {k} of {len(members)} sentences. Keep more of it, "
                          "or cut it entirely and summarize it in a bridge.")
    anchored = {b["after"] for b in bridges}          # a bridge without text: the cut needs none
    sections = {a - 1: sum(sents[i].kind == "heading" for i in range(a, b + 1)) for a, b in _cuts(n, ids)}
    for a, b in _cuts(n, ids):
        w = sum(_words(sents[i]) for i in range(a, b + 1))
        if w > style.bridge_min_words and (a - 1) not in anchored:
            issues.append(f"The cut of S{a}–S{b} ({w} words) has no bridge; add one with \"after\": {a - 1}.")
    for br in bridges:
        most = style.bridge_max + sections.get(br["after"], 0)       # room for each section it covers
        if len(re.findall(r"[.!?](\s|$)", br["text"])) > most:
            issues.append(f"The bridge after S{br['after']} is longer than {most} sentences.")
    return issues


PROMPT = """Abridge one chapter of the {genre} book "{book}" by {author} to about {pct}% of its length.

{context}The chapter is below as paragraphs [P#] of numbered sentences (S#).

WHAT TO KEEP
- Choose whole sentences by ID. You never rewrite or shorten a kept sentence.
- Keep about {target} words of the chapter's {total} (±5%).
{genre_keep}
{instructions}
STYLE: {style_name}. {guidance}
- Every kept stretch should be at least {min_run} consecutive sentences, unless it is a whole paragraph.
- Never pick a few sentences out of a paragraph and splice them together: if less than {summarize_pct}% of a
  paragraph would survive, cut the whole paragraph and summarize it in a bridge instead.
- Read the first kept sentence after every cut: it must make sense without what was cut. Watch for
  {dangling} pointing at removed text. If it doesn't stand on
  its own, keep the sentence(s) it depends on, or cut it too.
- Watch for names too: if the kept text uses a person, place, group or unusual term whose explanation would be
  cut, prefer keeping the sentence that explains it when that fits the rules above. Otherwise the bridge before
  it introduces it (see below).

BRIDGES
- A bridge is your own short summary (at most {bridge_max} sentences) of what a cut removed, shown in italics.
- Every cut longer than about {bridge_min} words needs a bridge. Small cuts don't.
- Exception: a cut that only repeats what the kept text or an earlier bridge already says (an end-of-chapter
  recap, a preview, a second example of the same point) needs none: give its bridge an empty "text".
- When whole sections in a row are cut, their headings go too: write one bridge for all of them, before the
  first heading. It may have one extra sentence per section.
- {voice}
- Present tense. Don't evaluate or praise; just say what was skipped.
- Introduce names the reader hasn't met: when a bridge names a person, place, group or unusual term for the
  first time, or a cut removes where the author first explains one that the kept text or a later bridge uses,
  say in a few words who or what it is ("Kumarajiva, a monk who translated Buddhist texts into Chinese, ...").
  Only what is new and not obvious: never what every reader knows, and not when the kept text right after the
  bridge explains it anyway. Fit the introduction into a sentence rather than adding one, so the bridge stays
  short.
{listening}{genre_bridges}{who}

Reply with JSON only:
{{"keep": [[first_id, last_id], ...], "bridges": [{{"after": sentence_id, "text": "..."}}]}}
"keep" ranges are inclusive. "after" is the last kept sentence before the cut (-1 if the chapter starts with a cut).
{feedback}
{chapter}
"""


def _listing(sents: list[Sent]) -> str:
    lines, para = [], None
    for s in sents:
        if s.para != para:
            lines.append(f"\n[P{s.para}]{' (heading)' if s.kind == 'heading' else ''}")
            para = s.para
        lines.append(f"(S{s.id}) {plain(s.text)}")
    return "\n".join(lines)


def _parse(reply: str, sents: list[Sent]) -> tuple[set[int], list[dict]]:
    data = parse_json(reply)
    n = len(sents)
    ids: set[int] = set()
    for rng in data.get("keep", []):
        a, b = int(rng[0]), int(rng[-1])
        ids.update(range(max(0, a), min(n - 1, b) + 1))
    bridges = [{"after": int(b["after"]), "text": str(b["text"]).strip()}
               for b in data.get("bridges", []) if "text" in b]
    return ids, bridges


def listening_rule(what: str) -> str:
    """The rule for text a text-to-speech voice will read aloud (what: "Bridges", "Your explanations", ...)."""
    """Symbols and abbreviations are left to the voice, which says them in words (bridge_audio.speakable)."""
    return (f"- {what} will also be read aloud by a text-to-speech voice, so write them to be heard: no asides in\n"
            "  parentheses or brackets, and no slashes between words such as and/or.\n")


def reader_instructions(book_text: str, general: str = "") -> str:
    """The reader's instructions in force: those for every book (Settings), then this book's own."""
    book_text, general = (book_text or "").strip(), (general or "").strip()
    if general and book_text:
        return f"For every book:\n{general}\n\nFor this book (these come first where the two disagree):\n{book_text}"
    return general or book_text


def instructions_block(text: str, general: str = "") -> str:
    """The reader's own instructions (for this book, and for every book), as a prompt section ('' if none)."""
    text = reader_instructions(text, general)
    if not text:
        return ""
    return ("\nTHE READER'S OWN INSTRUCTIONS. Follow them when choosing what to keep and in the\n"
            "bridges. They take priority over the general guidance above, but not over the rules below\n"
            "(whole sentences only, the target length, the JSON format):\n" + text + "\n")


def make_plan(sents: list[Sent], keep_percent: int, style: Style, voice: str = "author", *,
              genre: str = "nonfiction", instructions: str = "", general_instructions: str = "",
              book: str = "", author: str = "", context: str = "", model: str = "",
              chapter: str = "", attempts: int = 2, log: UsageLog | None = None,
              levels: dict[int, int] | None = None, listening: bool = True, who: str = "",
              kind: str = "") -> Plan:
    """listening: the bridges will be spoken, so they're written to be heard. who: the names this chapter is
    the first to mention, from the book's glossary (glossary.for_chapter), to introduce them by."""
    total = sum(_words(s) for s in sents)
    if keep_percent >= 100:
        return Plan([[0, len(sents) - 1]], [], total, total)
    target = round(total * keep_percent / 100)
    feedback, best, best_score = "", None, None
    g_name = genre if genre in _styles.GENRES else _styles.DEFAULT_GENRE
    g = _styles.genre(g_name, kind)
    for attempt in range(attempts):
        prompt = PROMPT.format(
            book=book or "unknown", author=author or "unknown author", pct=keep_percent, target=target,
            total=total, context=context, style_name=style.name, guidance=style.guidance,
            min_run=style.min_run, summarize_pct=round(style.summarize_below * 100),
            bridge_max=style.bridge_max, bridge_min=style.bridge_min_words,
            voice=_styles.voice(genre, voice, kind), feedback=feedback, genre=g_name,
            genre_keep=g.keep, dangling=g.dangling, genre_bridges=g.bridges,
            instructions=instructions_block(instructions, general_instructions),
            listening=listening_rule("Bridges") if listening else "", chapter=_listing(sents),
            who=who)
        ids, bridges = _parse(ask_claude(prompt, model, "chapter plan" + (" (retry)" if attempt else ""),
                                         chapter, log), sents)
        ids, bridges = repair(sents, ids, bridges, style, levels)
        issues = check(sents, ids, bridges, style, keep_percent)
        kept = sum(_words(sents[i]) for i in ids)
        score = abs(kept / max(1, total) - keep_percent / 100) * 100 + 3 * len(issues)
        if best is None or score < best_score:
            best, best_score = Plan(ranges(ids), [b for b in bridges if b["text"]], kept, total, issues), score
        if not issues:
            break
        feedback = ("\nYOUR PREVIOUS ATTEMPT HAD THESE PROBLEMS. Fix them in this answer:\n- "
                    + "\n- ".join(issues[:12]) + "\n")
    return best
