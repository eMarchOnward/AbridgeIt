"""User settings, stored as JSON in %APPDATA%/AbridgeIt/settings.json."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


def settings_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "AbridgeIt" / "settings.json"


@dataclass
class Settings:
    root_folder: str = ""
    keep_percent: int = 60          # share of each chapter's words to keep
    import_mode: str = "link"       # files dropped on the library: "link" (leave them), "move" or "copy"
    theme: str = "Sand"
    # abridging
    claude_model: str = "opus"      # chapter plans (must be named: the lean CLI call skips user settings)
    book_pass_model: str = "sonnet" # whole-book pass that proposes chapter targets (reads the whole book)
    style: str = "Balanced"         # Faithful / Balanced / Condensed (styles.py)
    bridge_voice: str = "author"    # "author" ("The author describes…") or "plain"
    abridge_instructions: str = ""  # the reader's instructions for every book (chapter plans, book pass)
    book_range_lo: int = 30         # last range used for "Propose targets"
    book_range_hi: int = 50
    # reader
    reader_font: str = "Georgia"
    reader_font_size: int = 15      # points
    reader_line_height: int = 160   # percent of the font's line spacing
    reader_width: int = 760         # max text column width, pixels
    follow_style: str = "margin"    # how the spoken sentence is marked: "margin", "underline", "highlight", "none"
    follow_color: str = ""          # the accent colour (#rrggbb) marking it; "" = the theme's accent, softened
    bridge_style: str = "italic"    # bridge text in the reader and exported EPUBs: "italic" or "accented"
    summary_font: str = ""          # bridge text's font; "" = automatic (sans-serif when accented, else the main font)
    auto_scroll: bool = True        # keep the spoken sentence in view as the audio plays
    # player
    speed: float = 1.0
    speed_step: float = 0.05
    jump_back: int = 10             # seconds
    jump_forward: int = 10
    jump_scale: bool = False        # jumps grow with the playback speed (10 s at 2× jumps 20 s)
    bridge_pause: float = 2.0       # seconds playback waits at bridge text (0 = no pause)
    skip_silences: bool = False     # speed through pauses in the audiobook (skipsilence.py)
    skip_silences_kokoro: bool = False   # and in Kokoro narration: spoken bridges, summaries, narrated chapters
    bridge_mode: str = "voice"      # abridged playback at a bridge: "voice" (spoken, when made) or "pause"
    # AI
    ai_provider: str = "claude"     # "claude" (Claude Code, the subscription), "openrouter" or "openai" (ai.py)
    api_base: str = ""              # the OpenAI-compatible endpoint's URL (OpenRouter's is built in)
    api_model: str = ""             # with an API: the model for chapter plans and summaries
    api_pass_model: str = ""        # and for the book pass ("" = the same)
    api_max_tokens: int = 0         # longest reply asked for; 0 = the endpoint's default
    api_temperature: float = -1.0   # below 0 = the endpoint's default
    # text-to-speech for bridges (abridgeit.speech; see bridge_audio.py)
    tts_conversion: str = ""        # a named voice (voice_sets.py; "" = the tts_* below)
    tts_engine: str = "onnx"        # "onnx" or "torch" (Kokoro), "edge" (Microsoft, online)
    tts_model_path: str = ""        # "" = AbridgeIt's models folder
    tts_voices_path: str = ""
    tts_provider: str = ""          # ONNX Runtime execution provider for Kokoro ("" = default, the CPU)
    tts_voice: str = "af_heart"
    tts_blend_voice: str = ""       # second voice mixed in ("" = none)
    tts_blend_amount: int = 0       # percent of the second voice
    tts_edge_voice: str = "en-US-EmmaMultilingualNeural"
    tts_speed: float = 1.0
    tts_sentence_pause: float = 0.25
    tts_clause_pause: float = 0.1
    tts_phonemizer: str = "misaki"  # "misaki" or "espeak"
    tts_dictionaries: list = field(default_factory=list)   # pronunciation dictionary files
    tts_gap_before: float = 0.4     # silence before and after each spoken bridge, seconds
    tts_gap_after: float = 0.5
    tts_match_loudness: bool = True # bring each bridge to the narrator's loudness
    tts_auto: bool = True           # speak the bridges right after abridging a chapter
    narrator_voice: dict = field(default_factory=dict)   # narrator profile (voices.py); {} = its defaults
    pinned: bool = False            # player window kept on top of other windows
    global_hotkeys: bool = True     # while pinned, the player's keys work from any program (Windows)
    hotkey_modifier: str = "ctrl"   # "ctrl", "alt" or "ctrl+alt" for those global keys
    media_keys: bool = False        # while pinned, also the keyboard's Play/Pause, Previous, Next keys
    dict_pause: bool = True         # pause playback while a word's definition is open
    summary_quotes_from_book: bool = True   # a narrated summary's quotes play from the audiobook (if matched)
    library_show_archived: bool = False   # list archived books too
    library_sort: str = "played"    # library order: "played", "added", "title" or "author"
    export_dir: str = ""            # last folder an abridged EPUB was exported to
    export_audio: bool = False      # export with synced audio (EPUB 3 Media Overlays)
    audiobook_dir: str = ""         # the folder the last exported audiobook's folder was made in
    audiobook_bridges: bool = True  # exported audiobooks include the spoken bridges
    audiobook_kind: str = "chapters"  # export audiobook makes: "chapters" (a file each), "single" or "m4b"
    audiobook_bitrate: int = 0      # kbit/s for what export audiobook encodes (narration, MP3 -> M4B); 0 = automatic
    settings_version: int = 2
    main_geometry: str = ""         # the library window's size and place (Qt geometry, base64)
    summary_geometry: str = ""      # the summary window's
    notes_geometry: str = ""        # the Notes window's
    player_geometry: str = ""       # the player window's size and place (Qt geometry, base64)
    voices_geometry: str = ""       # the Named voices window's
    dictionaries_geometry: str = "" # the Dictionaries window's
    queue_geometry: str = ""        # the Queue & Log window's
    try_text: str = "How shall we know the past, and how date it?"   # Named voices → Try it
    sample_format: str = "wav"      # Named voices → Save sample
    samples_folder: str = ""        # where samples were last saved
    outputs_folder: str = ""        # exported audiobooks go here by default ("" = where the last one went)

    @classmethod
    def load(cls) -> "Settings":
        path = settings_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in data.items() if k in known})
        s.claude_model = s.claude_model or "opus"           # the lean CLI call needs a named model
        s.book_pass_model = s.book_pass_model or "sonnet"
        if data.get("settings_version", 1) < 2:
            s.settings_version = 2
            s.import_mode = "link"          # linking didn't exist before; it's the default now
        if "library_show_read" in data:     # the option's first name
            s.library_show_archived = bool(data["library_show_read"])
        if s.theme == "dark":       # the first scaffolding's only theme; Sand is the default now
            s.theme = "Sand"
        from . import dict_paths as dp                  # dictionaries are saved by name: full paths in memory
        s.tts_dictionaries = dp.full(s.tts_dictionaries, s.root_folder)
        s.narrator_voice = dp.profile(s.narrator_voice, dp.full, s.root_folder) or {}
        return s

    def audiobook_base(self, fallback: Path) -> Path:
        """Where an exported audiobook goes by default: the outputs folder, else where the last one went."""
        for f in (self.outputs_folder, self.audiobook_dir):
            if f and Path(f).is_dir():
                return Path(f)
        return Path(self.audiobook_dir) if self.audiobook_dir else fallback

    def samples_base(self) -> str:
        """Where a voice sample is saved by default: where the last one went, else <outputs>/samples."""
        if self.samples_folder or not self.outputs_folder:
            return self.samples_folder
        return str(Path(self.outputs_folder) / "samples")

    def chapter_model(self) -> str:
        """The model for chapter plans and summaries, with the chosen AI."""
        return self.claude_model if self.ai_provider == "claude" else self.api_model

    def pass_model(self) -> str:
        """The model for the book pass, which reads the whole book."""
        return self.book_pass_model if self.ai_provider == "claude" else (self.api_pass_model or self.api_model)

    def set_pass_model(self, model: str) -> None:
        if self.ai_provider == "claude":
            self.book_pass_model = model or self.book_pass_model
        else:
            self.api_pass_model = model

    def save(self) -> None:
        path = settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        from . import dict_paths as dp
        data = asdict(self)
        data["tts_dictionaries"] = dp.stored(self.tts_dictionaries, self.root_folder)
        data["narrator_voice"] = dp.profile(self.narrator_voice, dp.stored, self.root_folder) or {}
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    @property
    def root(self) -> Path | None:
        return Path(self.root_folder) if self.root_folder else None
