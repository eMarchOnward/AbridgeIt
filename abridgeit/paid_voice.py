"""Paid voices (Google Chirp 3 HD, Gemini TTS): what a job will send them, and the question asked first.

The month's tally is kept by speech.usage (every request that succeeded); the estimates here are of what's
new, since clips already made with the same voice and settings are reused, not paid for again.
"""
from __future__ import annotations

from .library import Book, Chapter
from .speech import usage

BRIDGE_SHARE = 0.10     # bridges not written yet: about this share of the chapter's text (8.5% typically)
CHARS_PER_WORD = 6      # summary words not written yet: characters each, with the space


def engine(book: Book, settings, role: str):
    """The Engine of the book's voice for role ("narrator", "bridge") if it charges, else None."""
    from . import voices
    from .speech.engines import engine_info
    try:
        info = engine_info(voices.tts_settings(voices.profile(book, settings, role), settings).engine)
    except Exception:  # noqa: BLE001 - no price is better than no speaking
        return None
    return info if info.paid else None


def bridge_chars(book: Book, ch: Chapter, keep: int | None, settings) -> int:
    """Characters the bridge voice would be sent for this version's bridges: those without a clip made with
    the current voice settings. keep None: a version not written yet, guessed from the chapter's length."""
    from . import bridge_audio as ba, narrate_queue as nq, voices
    if keep is None:
        return int(nq.narrated_chars(book, ch, "full") * BRIDGE_SHARE)
    v = book.store.version(ch, keep)
    if v is None:
        return 0
    from .spoken_forms import load as spoken_forms
    forms = spoken_forms(book)
    key = ba.settings_key(settings, voices.profile(book, settings, "bridge"))
    folder = book.store.chapter_dir(ch) / "bridges"
    return sum(len(ba.speakable(ba._plain(b.text), forms)) for i, b in enumerate(v.bridges)
               if not (folder / ba._clip_name(keep, i, key, b.text, forms=forms)).exists())


def summary_chars(book: Book, its, settings) -> int:
    """Characters the narrator would be sent for these summary items: those not already spoken in its voice."""
    from . import summary_audio as sa, voices
    made = sa.clips(book) if sa.voice(book) == voices.describe(voices.profile(book, settings, "narrator")) else {}
    there = {f.name for f in sa.folder(book).glob("*.flac")} if made and sa.folder(book).is_dir() else set()
    return sum(len(sa._spoken(it)) for it in sa._to_speak(book, its)
               if not ((c := made.get(sa.text_id(it))) and c["file"] in there))


def message(info, chars: int, what: str) -> str:
    """The question before a job: this month so far, this job, and what it would cost."""
    name = info.short or info.label
    so_far = usage.used(info.id)
    month = usage.month_name()
    lines = [f"{what} uses {name}, which Google charges for by the character.", "",
             f"This job: about {chars:,} characters.",
             f"Sent in {month} so far: {so_far:,} (AbridgeIt's count)."]
    after = so_far + chars
    if info.free_per_month:
        left = max(0, info.free_per_month - so_far)
        lines.append(f"Free each month: {info.free_per_month:,}, so {left:,} are left.")
        over = max(0, after - max(so_far, info.free_per_month))
        lines += ["", f"After it: {after:,} — still free." if not over else
                  f"After it: {after:,}. The {over:,} beyond the free ones cost about "
                  f"${over / 1e6 * info.price_per_million:,.2f} ({info.price_note})."]
    else:
        lines += ["", f"It costs about ${chars / 1e6 * info.price_per_million:,.2f} ({info.price_note})."]
    lines += ["", "Anything already spoken with this voice isn't paid for again. Google's billing page has the "
              "true figures: if AbridgeIt's count is off (the key used elsewhere, say), correct it here or in "
              "Settings → Accounts."]
    return "\n".join(lines)
