"""Speech: text to spoken audio, with Kokoro (on this computer), Microsoft Edge, and Google Chirp 3 HD and
Gemini voices, pronunciation dictionaries, and text made ready to be read aloud.

This package imports nothing from the rest of AbridgeIt, so it could stand on its own again.

    engines         make_speaker(TtsSettings) -> a Speaker: speak(text) -> 24 kHz mono float32
    settings        TtsSettings, everything that shapes the audio
    dictionary      'word = /IPA/ | respelling' pronunciation dictionaries
    textnorm, text  clean-up for reading aloud (symbols, abbreviations, numbers), .txt/.md books
    prepare         Prepare for TTS: Roman numerals, units, fractions and symbols said in words
    render          samples, and M4B / per-chapter / single-file audiobooks
    credentials     API keys for online voices, kept in Windows Credential Manager

It began as epub2tts-kokoro by Christopher Aedo (https://github.com/aedocw/epub2tts-kokoro), was
rewritten as the engine behind NarrateIt, and then moved here when NarrateIt became part of AbridgeIt.
"""
from __future__ import annotations

from .settings import TEXT_VERSION as _ENGINE_TEXT

# Bump when prepare.py's rules change what speakable() returns
_PREPARE_VERSION = 1
TEXT_VERSION = f"{_ENGINE_TEXT}.{_PREPARE_VERSION}"


def speakable(text: str, forms: dict[str, str] | None = None) -> str:
    """The text as the voices say it: Prepare for TTS's suggestions, all of them accepted unless forms says
    otherwise (a book's spoken forms, prepare.prepared_line), then the clean-up every book gets when it's read
    aloud (markdown, symbols, abbreviations)."""
    from .prepare import prepared_line
    from .text import clean_text
    return clean_text(prepared_line(text, forms))
