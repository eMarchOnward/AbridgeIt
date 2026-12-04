# Bringing NarrateIt into AbridgeIt

Goal: AbridgeIt does everything NarrateIt does and loads nothing from `..\NarrateIt`. After that the
NarrateIt folder can be deleted.

## What's in NarrateIt (about 9,700 lines)

| Part | What it is | Where it goes |
|---|---|---|
| `epub2tts_kokoro/engines/` | Kokoro ONNX and PyTorch, Edge, Google Chirp 3 HD and Gemini, plus the engine registry | `abridgeit/speech/engines/` |
| `epub2tts_kokoro/dictionary.py` | dictionary parsing, IPA→Misaki, respellings, Pronouncer, combine, coverage, tidy | `abridgeit/speech/dictionary.py` |
| `epub2tts_kokoro/textnorm.py`, `sources/text.py` (`clean_text`, `parse_text`) | text clean-up for speech; .txt/.md books split at `#` headings | `abridgeit/speech/textnorm.py`, `abridgeit/speech/textbook.py` |
| `narrateit/prepare.py` | Prepare-for-TTS rules (Roman numerals, units, fractions, symbols) | `abridgeit/speech/prepare.py` |
| `epub2tts_kokoro/settings.py` (`TtsSettings`), `model.py`, `credentials.py` | speech settings, API keys in Credential Manager | `abridgeit/speech/` |
| `epub2tts_kokoro/render.py` | samples, M4B / per-chapter / single-file encoding with cover and chapter marks | samples → `abridgeit/speech/render.py`; encoding → `audiobook_export.py` |
| `epub2tts_kokoro/jobs.py`, `gui/queue_window.py`, `gui/hub.py` | a conversion queue that survives a restart, and the Queue & Log window | `abridgeit/narrate_queue.py`, `gui/queue_window.py` |
| `gui/conversion_window.py` | named conversion settings, with Try it (play, phonemes, save sample) | AbridgeIt **Voices** window (below) |
| `gui/dictionaries_window.py`, `wordlist.py`, `dictpicker.py` | Dictionaries window, word-by-word builder and editor, ordered picker | `abridgeit/gui/` as they are |
| `gui/prepare_dialog.py` | Prepare for TTS review dialog | `abridgeit/gui/` (changed, see phase 4) |
| `gui/settings_dialog.py` | Accounts (Google key and test), model files, dictionaries folder, outputs folder | new tabs in AbridgeIt's Settings |
| `gui/help.py` | F1 guide | merged into AbridgeIt's help |
| `narrateit/library.py`, `library_view.py`, `book_view.py` | NarrateIt's own library (.txt chapters) | **not copied**: AbridgeIt's library takes these books (phase 4), and old books are imported (phase 8) |
| `epub2tts_kokoro/epub2tts_kokoro.py`, `sources/epub.py`, `sources/web.py`, `read.py`, `gen_samples.py`, Docker files | the original command line, EPUB and web extraction, scripts | **left behind**: AbridgeIt has its own EPUB extraction and `cli.py` |

AbridgeIt already has the hardest part, narrating an EPUB-only book (`narration.py`). Sentences are
cached and timed exactly, so follow-along, abridged reading and bridges work. NarrateIt's
renderer isn't needed for that.

## The engine package: fold it in

Recommendation: make it a subpackage, **`abridgeit/speech/`**, not a separate package.

- Only AbridgeIt will use it once NarrateIt is gone. A second package means a second version and a
  path dependency to keep in step, which is the very annoyance being removed.
- Keep it self-contained: `abridgeit/speech` imports nothing from the rest of `abridgeit`. If it's
  ever wanted on its own again, it can be lifted out whole.
- The name `epub2tts_kokoro` goes away. It no longer takes EPUBs, and it isn't only Kokoro.

Attribution and licence:

- `git blame` shows 9,392 of the Python lines are yours. The ~300 lines still from Christopher
  Aedo and other contributors are all in the parts left behind: the CLI file, `read.py` and
  `gen_samples.py`.
- Add a README credit saying the speech engine began as epub2tts-kokoro (Christopher Aedo, GPL-3.0),
  and keep the NarrateIt git history somewhere, for example an archived repo, as the record.
- epub2tts-kokoro is GPL and AbridgeIt is MIT. That only matters if AbridgeIt is ever published. If it
  is, either check that no original code came along, or license AbridgeIt as GPL-3.0. (This isn't
  legal advice.)

## Phases

Each phase leaves the app working and the tests passing.

**0. Baseline.** Commit the current uncommitted work in both repos. Do the merge on a branch.

**1. Move the engine.**
- Copy the engine files into `abridgeit/speech/` and rewrite the imports.
- Point every `epub2tts_kokoro` and `narrateit.api` import in AbridgeIt at it:
  - `bridge_audio`, `narration`, `summary_audio`, `pronounce`, `bridge_words` and `voices`;
  - the tests that use `importorskip("epub2tts_kokoro")`.
- Dependencies:
  - Move NarrateIt's speech dependencies into AbridgeIt's `tts` extra: kokoro, kokoro-onnx,
    edge-tts, keyring, num2words, nltk, soundfile, en-core-web-sm.
  - Drop `[tool.uv.sources] epub2tts-kokoro`.
- Model files: move the Kokoro model files (338 MB) to `AbridgeIt\models\` (gitignored), and default
  `tts_model_path` there.
- Keep the stored Google key working: keep the keyring service name "NarrateIt", or copy the key to
  "AbridgeIt" on first run.
- Rename the caches from `epub2tts-kokoro` to `AbridgeIt`, for example in `%LOCALAPPDATA%`.
- Test: AbridgeIt runs and speaks with the NarrateIt folder temporarily renamed.

**2. Voices: NarrateIt's conversion settings move to AbridgeIt.**
- A **Voices** window holds named voices, which are NarrateIt's conversion settings:
  - engine (Kokoro, Edge, Chirp, Gemini and their options), voice and blend, language, speed;
  - pauses, trim and reading titles;
  - **Try it**: play, show phonemes, save a sample.
- **Speak a paragraph at a time** is an option on each voice, for narration only; bridges are too
  short for it to matter.
  - Default: **on for every engine**, because audio quality and flow come before reader timing.
    Kokoro gains less, but kokoro-onnx still speaks several sentences in one batch. Turn it off for
    exact sentence timing.
  - Pieces follow paragraph boundaries, with two adjustments:
    - A paragraph over **~1,000 characters** (about 5–8 sentences) is split between sentences into
      even pieces, for example 4 + 4 rather than 5 + 3.
    - Short paragraphs under ~200 characters, mostly dialogue lines, are joined to the next one, up
      to the same limit.
    - Pieces never cross a heading or a scene break.
  - The limit is adjustable on the voice. The APIs' own limits are much higher (Chirp 5,000 bytes,
    Gemini 4,000), and the existing `split_text` still enforces them.
  - Sentence times come back three ways:
    - Edge reports word timings itself.
    - For the others, each sentence boundary snaps to the nearest pause near where its character
      count puts it.
    - If the align extra is installed, the aligner can refine them.
  - The cache is per piece, so changing one sentence re-speaks its piece.
- Narrator and Bridges each pick a named voice or set their own, as they do now.
- `%APPDATA%\NarrateIt\conversion_settings.json` is imported once.
- The "Voice from NarrateIt" option, `voices.narrateit()`, `from_narrateit` and "Open NarrateIt" are removed.

**3. Dictionaries.**
- Bring over the Dictionaries window as it is:
  - the list and default dictionaries in priority order, and new and delete;
  - the word-by-word builder and editor, with Find;
  - combine, convert to standard IPA, coverage;
  - the entry builder that turns respellings into phonemes.
- Add a dictionaries folder setting, imported from NarrateIt's
  (`Z:\books\00 Books in txt format\tts_dictionaries`).
- Book settings use the ordered picker. The book's own `pronunciation.txt` still comes first.

**4. Books without an audiobook get NarrateIt's book page.**
- Import .txt/.md files and folders of them, as well as EPUBs. Split them at `#` headings, as NarrateIt does.
- Change wording where a book has no audio, for example "Make audiobook…" in place of "Match every
  chapter to the audio", and hide what needs audio.
- Chapter menu:
  - Don't narrate / Narrate. Suggest notes, bibliography and index (`apparatus_reason`).
  - Narrate the selected chapters.
  - Delete chapters. (Renumbering was left out: a chapter's file name keys its targets, places, versions,
    summary notes and export choices, so renaming it would risk losing them; gaps in the numbers do no harm.)
- **Prepare for TTS…** uses the same scan and review dialog. One change: the replacements you accept
  become the book's *spoken forms*, applied when the voice speaks, rather than edits to the chapter
  files. That way:
  - the reader still shows "Henry VIII" while the voice says "Henry the Eighth";
  - the sentence timing stays exact;
  - nothing needs an `_originals` folder.

  (NarrateIt edits the files because it has no reader.)

**5. Output.**
- Export audiobook gains NarrateIt's output kinds:
  - **M4B with chapter marks** (cover, title, author);
  - **one file per chapter**, as now;
  - **a single file**;
  - a bitrate setting and an outputs folder.
- It works for narrated books, and for real audiobooks too: their M4B is re-encoded.

**6. Queue.**
- Narrating runs through a queue that survives a restart, and can hold several books or chapters.
- A **Queue & Log** window shows it.
- Paid engines show a rough price before queueing. Sentence caching already means nothing is paid for twice.

**7. Settings and help.**
- An **Accounts** tab: the Google Cloud key, kept in Credential Manager, with Test.
- Model files and the ONNX provider, the dictionaries folder and the outputs folder.
- Help (F1): NarrateIt's guide sections merged in.

**8. Bring the NarrateIt library over.**
- One-time **Import NarrateIt library…** reads each book folder in `Z:\books\00 Books in txt format\tts`:
  - title and author, linked EPUB, cover;
  - its conversion set, which becomes the book's narrator voice;
  - its dictionaries, left-out chapters and output folder.
- It copies the `.txt` chapters as the book's chapters, so edits made in NarrateIt are kept.
- Books already in AbridgeIt (`same_book`) are skipped. Finished audiobooks are left where they are.
- Done differently: the EPUB a NarrateIt book came from isn't linked (AbridgeIt reads an EPUB in preference to text, which would lose NarrateIt's edits); the report names it. NarrateIt's app settings come too (outputs and dictionaries folders, default dictionaries, named voices as AbridgeIt's own voices.json), where AbridgeIt has none.

**9. Cut over.** Done in AbridgeIt: no `epub2tts_kokoro` or `narrateit` imports, and NarrateIt's book pipeline
(render_book, its text loader, Prepare's file rewriting) is removed from `abridgeit/speech`. Narrating a chapter and
saving a sample with every file access to the NarrateIt folder blocked: none attempted. What's left is yours:
- `grep` finds no `epub2tts_kokoro` or `narrateit` imports.
- Rename the NarrateIt folder for a few days and use AbridgeIt only.
- Then delete it, keeping its git repo archived if you want the history.

## Things that will behave a little differently

- "Speak a paragraph at a time" is on by default, so narration flows as NarrateIt's did. Sentence
  times are then recovered from the audio (phase 2): close, but not exact by construction.
- Turn it off on a voice for exact sentence timing.
- Prepare for TTS no longer changes chapter files (phase 4).
- NarrateIt's command line goes away.
