# AbridgeIt

Abridges an EPUB and its matching audiobook chapter by chapter. Kept text stays word-for-word, short *bridge* summaries fill the gaps, and the audio is cut to match the text.

## Run

```powershell
uv sync --extra align --extra tts   # faster-whisper, wav2vec2, num2words; Kokoro via ../epub2tts-kokoro
.\abridgeit_gui.ps1        # or: uv run python -m abridgeit
uv run pytest              # tests (need ffmpeg on PATH)
```

The `tts` extra (spoken bridges and narration) expects epub2tts-kokoro beside this folder, from the fork with the changes AbridgeIt uses:

```powershell
git clone https://github.com/eMarchOnward/epub2tts-kokoro ..\epub2tts-kokoro
```

**Shortcut:** `uv run --with pywin32 python make_shortcut.py` creates `AbridgeIt.lnk` beside the project folder. It starts the app with `pythonw.exe` (no console window) and carries the app's taskbar identity (`AbridgeIt.App`, set in `abridgeit/__main__.py`), so the pinned shortcut and the running window share one taskbar button with AbridgeIt's icon (`abridgeit/gui/abridgeit.ico`). It also checks `.venv\Scripts\pythonw.exe`: uv makes it by editing a small launcher, and when that edit is blocked (antivirus: "Failed to update Windows PE resources … Access is denied") it's left as a console program, so starting the app opens a console. The script then replaces it with Python's own windowless venv launcher. Run it again after recreating the `.venv`.

Playback uses **mpv** (`python-mpv`) when `vendor/mpv/libmpv-2.dll` is present. Its scaletempo2 time-stretching keeps sped-up speech clean. The dll comes from the `mpv-dev-x86_64-*.7z` builds at github.com/shinchiro/mpv-winbuild-cmake/releases; extract only `libmpv-2.dll` into `vendor/mpv/`. Without it, the player falls back to Qt Multimedia, which works but sounds rougher above 1×. Hover over the speed in the player to see which one is in use.

## Library layout

Choose a library folder in **Settings**. Each book gets its own folder, `<Title> - <Author>/`.

By default, your EPUB and audiobook are **linked**: they stay where they are, and AbridgeIt only reads them. The book folder then holds only AbridgeIt's own files (and, later, any abridged EPUB or audio it makes). Settings can switch to moving or copying the files in instead, which makes the library self-contained.

Each book folder holds:

- `book.json`: the title, author, genre, style, your instructions to Claude, and the linked files (path, size, modified time)
- the `.epub` file and the audiobook (in `audio/`), only if they were moved or copied in
- `audio/abridgeit/`: all timing data. Audio files are never cut.
  - `state.json`: chapter targets, the version each chapter plays, and playback positions
  - `book_map.json`: the whole-book pass (overall %, and a reason and summary for each chapter)
  - `cover.jpg`: the cover thumbnail on the library card, taken from the audiobook's embedded art, an image next to the audiobook (cover/folder/front.jpg first), or the EPUB's cover
  - `usage.jsonl`: one line per Claude call (tokens, cost at API prices, purpose)
  - `chapters/<chapter>/alignment.json`: every sentence with its audio time
  - `chapters/<chapter>/keep70.json` and `keep70.md`: one abridged version per "% kept"
- `chapters/NN Title.md`: chapters extracted from the EPUB. Delete the extras (front matter, notes).

## Abridging

1. **Targets (optional).** **Propose targets…** (book page, or right-click a book) asks for a range for the whole book, such as 30–50%. Claude reads the book once and picks an overall share within the range: lower for a padded book, higher for a dense one. It then proposes a share (✦) for each chapter, and code rescales those so the book really comes out at that overall share. To set your own share (✎), select chapters, right-click and choose **Set target %…**; 100% keeps everything. A new proposal leaves your own targets alone and plans around them. Chapters marked **No audio** (notes, an index…) are left out: Claude doesn't read them, their targets stay as they are, and the range is of what you'll hear. Chapters without a target use the "default %" box.
2. **Abridge.** Select chapters and click **Abridge selected**. Each chapter is cut to its own target. A 35-minute chapter takes about 7 minutes on a laptop CPU the first time: about 3½ to transcribe, under 1 for Claude, and about 2½ to place the cuts. A second version of the same chapter skips the transcription.
3. **Style** (Settings, or the book page's "Style" box for one book):

| Style | Shortest kept stretch | Paragraph picked apart below | Cuts needing a bridge |
|---|---|---|---|
| Faithful | 3 sentences | 20% kept | over 300 words |
| Balanced | 2 sentences | 35% kept | over 150 words |
| Condensed | 3 sentences | 50% kept | over 80 words |

4. **Nonfiction or fiction** (book page; new books default to nonfiction). Each gets its own guidance in the prompt.
   - **Nonfiction:** keep the main claim, the evidence, frameworks and the best example of each point; cut extra examples, restatements, previews and recaps. Bridges report what a study or example found and call the author "the author".
   - **Fiction:** keep plot-moving and character scenes; cut between scenes, not inside them; never keep half of a conversation. Bridges say what happens without spoiling anything ahead.
5. **Instructions…** (book page): your own notes to Claude for this book, such as "Emphasize every passage about Alexander the Great." Both the book pass and every chapter plan follow them, ahead of the general guidance but not ahead of the rules (whole sentences, target length). Each version records the instructions it was made with, which the "Abridged" preview shows.

The genre, style and instructions are saved in the book's `book.json`. From the command line, `--genre fiction` and `--instructions "..."` override them for one run.

These rules are both given to Claude and checked by code:
- Short one-sentence cuts are put back.
- Stray kept sentences are dropped.
- If a plan still breaks a rule, or misses its target by more than 6 points, Claude gets one retry with the specific problems listed.

Anything still wrong is shown at the top of the "Abridged" preview. Claude is also told to check that the first sentence after every cut makes sense on its own.

**Claude usage.** The book page shows the running total. Calls go through `claude -p` with a minimal setup, which skips settings, plugins and tools, so each call carries about 600 tokens of overhead instead of 20–50k. For The Collision (about 66,000 words), the book pass used 135k tokens. Each chapter plan uses roughly its length again, plus a retry when needed. Chapter plans default to Opus; the book pass defaults to Sonnet. You can change both in Settings.

"Match text to audio only" (in the right-click menu) prepares a chapter for read-along without abridging it.

**When a chapter can't be found** by its name or its opening and closing words (or the stretch found holds too little of its text), the audio between the nearest chapters before and after it that are found is tried: the chapter is looked for again by its words inside that gap, or the whole gap is used if its length fits the chapter's word count. Either way enough of its text must be heard there, so chapters that aren't narrated are still reported as such.

**Audiobooks not split by chapter** (e.g. MP3s named "Part 01", "Part 02"…): nothing says where a chapter is until the audio is transcribed, so the Audio column shows an estimate (≈, from each chapter's share of the words) until then. Right-click → **Match every chapter to the audio** (also on the book's card) transcribes the whole audiobook once (roughly 4–5 minutes per hour of audio on a laptop CPU) and finds each chapter by its opening and closing words; every chapter then shows its real length and can be read and listened to. Chapters it can't find, like a contents page or index, are listed as probably not narrated. The transcript is saved, so abridging later doesn't transcribe again.

A chapter can have several versions, such as 70% and 40%. The player's version menu picks the one it plays.

## Book page

One table per book: chapter, words, target, the chapter's full audio length, and the abridged version that plays (its length and share kept; "+1" means one more version; ⚠ means a style rule is still broken; hover for details). A grey audio length was found by chapter title and isn't matched to the text yet.

- **Propose targets…**, **Abridge selected** and **Read & listen** (choose Abridged or Full) are on the toolbar.
- **Book settings…** has three tabs: **Abridging** (type: nonfiction/fiction, style, default target, your instructions for Claude), **Voices** (this book's own narrator or bridge voice, if it shouldn't use the app's) and **Files** (the EPUB and audiobook, replacing or removing the EPUB, re-extracting chapters, removing extra audio files).
- Right-click chapters for targets, read & listen, matching text to audio, marking them **No audio**, and deleting.
- **Unmatched audio…** lists stretches of narration over a minute long (3 minutes at the start and end of the book, where the credits are) that no text is matched to, between or inside chapters, and plays them. It also says which chapter prints the words, if one does: narrators sometimes read a box somewhere else than the book prints it. Matching looks for that itself: a run of paragraphs (80 words or more) left without audio is looked for in the narration left without text, in the chapter's audio or up to 15 minutes after it, and placed there if nearly all its words are heard together. A box read at the end of its chapter is then marked as it's read, plays in Full, and plays at its own place in an abridged version. A chapter that matches cleanly is left exactly as it was. **Match every chapter to the audio** runs the same check when it finishes, and the book page then links to what was found.
- **No audio** marks chapters the narrator doesn't read (an index, notes). They aren't looked for in the audiobook, playback goes past them, and they can still be read and abridged as text. Choose it again to unmark them: any timing they had comes back. After **Match every chapter to the audio**, AbridgeIt offers to mark the ones it couldn't find.

## Player

The player opens in its own window, which remembers its size; it can be as narrow as about 420 px. Double-click a chapter: on the Audio column for the full chapter, on Abridged for the abridged one. The text is on top and the controls are at the bottom; Alt+click a sentence to jump there.

**Summary.** **✦ Summary** (book page, or right-click a book in the library) makes a guide to a nonfiction book's ideas, separate from its abridged versions: an overview with the thesis, main takeaways and key concepts, then each concept explained, with excerpts. Claude names the sentences to quote and AbridgeIt inserts the author's exact text, so excerpts are never retyped. If the chapter is matched to the audio, **Listen** plays the excerpt in the narrator's voice; **Open in book** shows it in its chapter without moving your place. Making one reads the whole book (The Coming Wave, 94,000 words: about 20 minutes and $5.40 of Claude use at API prices). It can be stopped and carried on, and the ⋯ menu makes it again, exports it as Markdown, or deletes it. The explanations are Claude's own words: check anything that matters in the book.

**Full and brief.** **Full | Brief** in the window switches between the summary and a brief version: the argument, the takeaways, 50–80 words on each concept (its title opens the full section), one excerpt, and what to do, for practical books. **Make** in the creating window chooses both (the default), full, or brief alone; a brief alone still reads the whole book, but can be expanded later without reading it again. A missing brief can be added from the window (The Coming Wave: 1,300 words, 21 seconds, $0.32). Making the full summary again replaces the brief. For a recap the brief is free: where things stand, a line for each part, the main people and the open threads, up to your place. Narrate speaks whichever is shown.

**Key terms** (nonfiction) explains the words the author coined or uses in a particular sense, and the technical ones the argument depends on; books without such words have no list. The full summary has them all, each with links to the concept that explains it and to where the book defines or first uses it; the brief has the essential ones. They're made with every new summary and aren't read aloud.

**Style** of a nonfiction summary: **Plain**; **Match the book** (Claude first writes a short style guide from passages of the book, then follows it: the book's level, tone and way of explaining, always in the third person; wording borrowed from the book is listed in the summary's warnings, shown by pointing at the line under its title); or **Simpler than the book**. A summary made again in another style keeps its chapter notes but replaces the old version. Fiction recaps are always plain.

**Narrating a summary (optional).** Tick **Also narrate it** when making the summary, or click **Narrate…** in its window at any time. The book's narrator voice (Book settings → Voices) speaks everything that isn't the audiobook itself; excerpts still play from the audiobook, so the whole summary plays straight through. It costs nothing, can be stopped and carried on, and takes about three-quarters as long as the speech lasts on a laptop CPU. The sentence being spoken is marked, Alt+click plays from a sentence, and the place is remembered. **Aa** has the player's options (text size, font, line height, theme, underline or highlight and its colour, scrolling along); both windows share them. ⋯ → **Narrate again…** uses a newly chosen voice and speaks only what changed; **Delete narration…** keeps the summary. Clips are in `summary/speech/`. The summary's player has the player's jumps, speed steps and keys, and previous/next concept (previous/next excerpt without narration).

**Recap (fiction).** For a book set to fiction the button is **✦ Recap**: the story so far, people, open threads, places and terms, all as of the place you've read to. Claude reads the book in order, a chapter at a time (chapters over 7,500 words in parts of about 5,000 and never more than 7,500, cut at scene breaks where possible; neighbouring chapters of up to 3,000 words in all are read together), seeing only that part and the record of the parts before it, never the title or author. Names that haven't occurred in the text so far are taken out. **Read: N%** sets your place by a few words from your page or a slider; nothing later is shown. The whole-book recap, with the ending, stays locked until you say you've finished. Claude may know a famous novel, so spoilers are unlikely rather than impossible. The Player of Games (117,000 words) took 24 calls and $7.83 at API prices. Narrate speaks what's shown.

**Where you left off.** **Read & listen** (book page, or right-click a book in the library) carries on where you last were in the book: the chapter (marked ▸ in the table), the mode (abridged or full), and the position. Each chapter also keeps its own position in each mode, and the mode it was last played in. Double-click a chapter, or right-click it and choose **Resume playback**, to carry on in that chapter; **Start chapter over** goes back to its beginning. Positions are saved every few seconds while playing.

**Keyboard & mouse** (also in the app: **F1** anywhere, or **?** in the library header and the player):

| Where | Key or click | Does |
|---|---|---|
| Anywhere | F1 | The Keyboard & mouse sheet |
| Player | Space | Play / pause |
| Player | ← / → | Jump back / forward (10 s; Settings → Playback) |
| Player | ↑ / ↓ | Faster / slower (0.05× steps; Settings → Playback) |
| Player, summary | F2 | Skip silences on / off for this book (the audiobook, or Kokoro narration if that's playing) |
| Player, summary | Alt+click a sentence or bridge | Jump there and play |
| Player | Double-click a word | Its dictionary entry and pronunciation |
| Player, summary | Ctrl+drag | Move the page up or down with the mouse (it stops when you stop); a plain drag still selects text |
| Player, summary | Ctrl++ / Ctrl+- | Larger / smaller text |
| Player | Esc | Close the word's entry |
| Player, summary | Ctrl+F, then Enter or F3 / Shift+F3; Esc | Find on the page: next / previous match; close. Ignores case and accents; the page doesn't scroll with the audio while it's open. In a recap, a person's own entry comes first and only what's shown is searched; in an abridged chapter it says how many more matches the full text has |
| Player, pinned (Windows) | Ctrl+Space, Ctrl+←/→, Ctrl+↑/↓ | The same, from any program (Ctrl, Alt or Ctrl+Alt; optional media keys) |
| Library | Ctrl+F / Esc | Search / clear the search |
| Book page | Double-click a chapter (its Audio / Abridged) | Resume it (full / abridged) |
| Book page | Delete | Remove the selected chapters |
| Export EPUB | A / F / L | Selected chapters Abridged / Full / Leave out |
| Make audiobook | A / F / S | Selected chapters Abridged / Full / Skip |

- **Abridged** plays the active version and skips the cut parts. **Full** plays the whole chapter.
- The **Aa** menu sets text size, font (Georgia, Palatino Linotype, Cambria, Sitka Text, Segoe UI, Calibri, Verdana or Candara, where installed), line height and theme (Sand is the default; also Paper, the reading themes Warm Alabaster, E-Ink Mist, Warm Stone and Oatmeal, and the dark Navy and Night).
- **Spoken sentence:** underlined (the default) or highlighted, in the theme's colour, a colour from the palette, or any colour ("Other colour…"). Also in Aa.
- **Pin** (the pin beside Aa) keeps the player on top of other windows; it's remembered. While pinned, on Windows, the player's keys work from any program with **Ctrl** held: Ctrl+Space play/pause, Ctrl+←/→ jump, Ctrl+↑/↓ speed. Settings → Playback switches this off, picks **Ctrl**, **Alt** or **Ctrl+Alt**, and can add the keyboard's media keys (Play/Pause, Previous, Next). The keys are registered with Windows only while pinned and released when you unpin or close the player; if another program already holds one, the player says which and the rest still work. On other systems pinning works (best effort on Wayland) and the global keys are off.
- **Speed** is kept per book: each book reopens at the speed you last used for it. A book you haven't listened to yet starts at the last speed you used anywhere.
- **Reading only:** a chapter with no audio yet (not matched to the audiobook, or a book without one that hasn't been narrated) still opens, to read, from the library's ▶ too; the playback controls are off. **Abridged** works too if the chapter has an abridged version; otherwise it's off and the full text shows. In a book with no audio at all, your place (the sentence at the top of the page) is remembered, with the book's progress; if it's matched or narrated later, a chapter you've read part of starts playing from there. In a book that has audio, reading a chapter without it leaves your listening place alone.
- **Scroll along with the audio** (Aa menu, or Settings → Playback): on by default, the text keeps the spoken sentence in view. Turned off, the page stays where you put it; opening a chapter, jumping and clicking still bring you to the right place.
- **Spoken bridges:** once a chapter's bridges have been spoken (see below), abridged playback plays each one in the bridge voice right after the cut it summarizes, and marks the bridge text while it plays. Click a bridge to hear it again.
- **Pause at bridge text:** when bridges aren't spoken (not made yet, or Settings → Playback → At bridge text: Pause), playback waits at each bridge instead (2 s by default; off, 1–8 s in Aa, or any length up to 15 s in Settings, such as 1.5 s). Press Space during the pause to stay there; press it again to go on.

**Finding books:** the search box at the top of the library (Ctrl+F; Esc clears) shows only books whose title or author contain every word typed. **Sort** orders them by **Recently played** (when you last pressed play; books never played go last), **Recently added** (when the book was imported; kept in `book.json`, and for older books taken from their folder's creation date), **Title A–Z** (ignoring "The", "A", "An") or **Author A–Z**. The choice is remembered.

**Archiving books:** right-click a book → **Archive** takes it out of the library list without deleting anything: its summary or recap, abridged versions, place and settings all stay. Use it for books you've finished, or ones you've put aside. Its card says **Archived**. **Show archived** (beside the count, once a book is archived) lists them again, and is remembered; a search finds them either way. **Unarchive** puts a book back. The mark is kept in the book's `state.json`.

**Adding books:**

- Drop EPUBs, M4Bs, MP3s or folders anywhere in the library. Each file is matched to an existing book by title and author, or gets a new book folder. Dropped files are linked by default (left where they are); Settings can switch this to moving or copying.
- Drop a file on one book's card (or right-click the card) to add it to that book, the same way.
- A book holds at most one EPUB and one audiobook.

**Books without usable chapters.** Chapters come from the EPUB's table of contents. When a book is imported and a chapter comes out over 40,000 words, or most of the book is in chapters over 25,000, the far too long ones are divided by the first of these that works: deeper table-of-contents entries or the printed contents page, headings, lines like "Chapter 7" or "XII", the EPUB's files, then scene breaks about every 5,000 words (else paragraph or sentence ends; never over 7,500). Ordinary long chapters, and notes, indexes and bibliographies, stay whole. Books already in the library are left as they are: **Book settings → Divide long chapters…** shows the new chapters first.

**Linked files that move.** If a linked file is moved, renamed, deleted, or on a drive that isn't connected, the book's card shows "⚠ linked file(s) not found". Right-click the card (or open **Book settings**) and choose **Locate missing files…**, then pick one file in its new place. The other files of the audiobook are found next to it by name. If a file's size has changed since it was linked, Book settings warns that timing made earlier may be off.

**Replace EPUB…** and **Remove EPUB…** (Book settings → Files) are for a book whose EPUB turned out to be the wrong one, such as another edition than the audiobook's. The chapter files, timing, abridged versions and summary, all made from the old text, go to the Recycle Bin, and places, targets and No audio marks are cleared; a linked EPUB file is left where it is. The book keeps its title, audiobook, transcript and settings, so matching again is quick. When passages are read aloud in several chapters that the EPUB doesn't print, **Match every chapter to the audio** and **Unmatched audio…** say that the EPUB may be a different edition.

Removing audio files in Book settings only drops linked files from the book; the files stay on disk. Deleting a book deletes only its AbridgeIt folder, never linked originals.

## Skip silences

Pauses in the narration play faster while speech plays at your speed, using mpv's [skipsilence](https://codeberg.org/ferreum/mpv-skipsilence) script. It needs the mpv engine (`vendor/mpv/libmpv-2.dll`) and the script itself, which is GPL-2.0 and so isn't in this repository: put `skipsilence.lua` in `vendor/skipsilence/`. AbridgeIt uses that copy, not mpv's, so it keeps working if mpv is uninstalled.

- **Settings → Skip silences** turns it on for **the audiobook** and, separately, for **Kokoro narration** (spoken bridges, summaries and recaps, and chapters AbridgeIt narrated). It switches as playback moves between them.
- Three sliders set what counts as silence, how fast pauses may play (as a multiple of your speed) and the shortest pause sped up. **Edit all options…** opens the full options file, `%APPDATA%/AbridgeIt/skipsilence.conf`, in your text editor; it's in the same `key=value` format as mpv's `script-opts/skipsilence.conf`, and the first one is copied from mpv's if you have it. Every option is described at the top of the script. Saved changes apply at once, even while playing. `enabled` is ignored: AbridgeIt decides when it's on.
- **Each book** (Book settings → Playback, or right-click a book → **Skip silences…**) can override both switches, and with **Own options for this book** have its own values, kept in `skipsilence.conf` in the book's `audio/abridgeit/` folder (only the lines that differ).
- **F2** in the player turns it on or off for the book you're listening to, for what's playing (the audiobook, or a spoken bridge); in the summary window, for its narration. It's also in the player's Aa menu.

Word highlighting and saved places follow the audio's own time, so they aren't affected; the time left shown in the player doesn't count the time saved.

## Books without an audiobook

A book can be just an EPUB. It's abridged the same way (Claude picks the sentences and writes the bridges; there's no audio to match), and the player shows its text to read. **Make audiobook…** on the book page has AbridgeIt read it aloud:

- Choose, per chapter (multi-select as in the export): **Abridged** narrates only the kept sentences and speaks the bridges; **Full** narrates every sentence, so both the full and the abridged chapter can be heard; **Skip**.
- The **narrator** voice reads the book (Settings → Voices → Narrator, or this book's own in Book settings → Voices), the bridge voice the bridges.
- Each sentence is spoken on its own and cached, then joined with a reader's pauses into `chapters/<chapter>/narration/narration.flac`, brought to an audiobook's loudness. AbridgeIt knows every sentence's time exactly, so follow-along, clicking a sentence, abridged playback and spoken bridges all work as with a real audiobook.
- It takes about as long as the audio lasts on a laptop CPU (the Preface of Decoding Your Cat: 4.7 min of audio in 5.4 min). Stopping and starting again carries on, since spoken sentences are kept; re-narrating unchanged text takes seconds. Changing a chapter's voice re-speaks it.
- After abridging a narrated chapter again, its new version plays exact stretches of the narration; narrate it again if it was narrated "Abridged" (the newly kept sentences need speaking).

## Spoken bridges

Each bridge can be spoken by a text-to-speech voice, so an abridged chapter plays straight through: narrator, then a short summary in the bridge voice, then the narrator again.

- Speech comes from **Kokoro** through your `../epub2tts-kokoro` package (the `tts` extra), using its models, voice blending, Misaki pronunciation and dictionaries. **Settings → Voices → Bridges** picks the engine, voice, a second voice to blend in, speed, pauses, dictionaries and the silence around each bridge (a book can have its own: Book settings → Voices); **Preview** speaks a sample, and **Copy from epub2tts-kokoro** takes the voice settings you use there.
- Bridges are spoken right after a chapter is abridged (unless that's turned off), or on demand: select chapters, right-click, **Create TTS bridges**. A chapter takes roughly as long as its bridges last (Chapter 2 of The Collision: 9 bridges, about 3 minutes on a laptop CPU; the voice takes up to a minute to load the first time).
- Each clip is brought to the narrator's loudness (measured once per book, EBU R128) with a limiter, and gets a little silence before and after.
- Clips are stored as `chapters/<chapter>/bridges/keepNN_bNN_<hash>.wav`, listed in `keepNN_bridges.json`. The hash covers the bridge text and every voice setting: changing the voice remakes all clips, re-abridging remakes only the bridges whose text changed, and a clip never plays for text it wasn't made from. Deleting a version deletes its clips.
- The Abridged column shows 🔊 when a chapter's bridges are spoken. The player keeps a separate position for the spoken timeline, since the bridges make it longer.

## Footnotes

Notes on the same page as the text that cites them (footnotes, or a chapter's own notes list) are recognised when chapters are extracted from the EPUB, by the publisher's note markup or by a short number/symbol link (1, i, *, †) to something further down the page. In the chapter file the reference becomes `[^id]` and the note moves to the chapter's end as `[^id]: text`.

- Abridging, the book pass, word counts and AbridgeIt's narration leave notes out.
- Matching finds each note in the audio just after the sentence citing it (narrators often read footnotes there). While a note is read, a **note panel** above the controls shows it, and the text keeps its place. Notes the narrator skips just aren't shown. Full mode lists a chapter's notes at its end.
- References to a Notes section at the back (endnotes, rarely narrated) lose their stray numbers; that section stays its own chapter. Citations of a reference list ("Descartes (1641)") stay in the text. Contents and index pages are left as they are, and invisible elements (hidden page lists, hidden markers) are dropped.
- Re-extracting a book's chapters (Book settings → Files) applies this to books imported earlier. It also clears those chapters' timing and abridged versions, since the text changes; transcripts are kept, so matching again is quick.

## Looking up words

Double-click a word in the reader for its dictionary entry: pronunciations (US/UK IPA), every sense by part of speech with examples and synonyms, word forms and etymology. Forms are found too ("mice" → mouse, "running" → run, "Cats’" → cat). Playback pauses while it's open (Settings → General).

- The dictionary is English Wiktionary as extracted by Kaikki.org. **Settings → General → Dictionary → Download…** fetches it (about 530 MB), keeps every entry in `%LOCALAPPDATA%\AbridgeIt\dictionary.sqlite`, and deletes the download. Stopping and starting again resumes the download. Wiktionary text is CC BY-SA.
- **▶ the voice** says the word as the book's voice does on its own (the narrator for a book AbridgeIt reads aloud, the bridge voice otherwise). **▶ /IPA/** says it following that pronunciation. If the two differ, **save to this book's dictionary** adds the word to the book's `pronunciation.txt` (epub2tts-kokoro's format: `word = /IPA/`, converted for Kokoro the same way). That file comes first among the book's dictionaries, for its narration and bridges; narration re-speaks only the sentences containing a changed word. The popup shows a word's saved entry, with **remove**.

## Exporting an abridged EPUB

**Export EPUB…** (book page, or right-click a book) saves an EPUB for an e-reader such as a Kobo or Kindle. Each chapter becomes **Abridged** (its active version), **Full**, or **Leave out**: select rows (Shift/Ctrl-click, Ctrl+A) and press a button, A/F/L, or right-click. The choices are remembered per book. Chapters deleted in AbridgeIt are still listed, since they're still in the EPUB.

- The export is a copy of the original EPUB: cover, styles, fonts, pictures, front matter and table of contents are kept as the publisher made them. The original file is never changed.
- In an abridged chapter, kept sentences keep their original markup (italics, links, footnote markers); cut paragraphs are removed, partly kept ones lose only their cut sentences, and each bridge is an italic, indented paragraph.
- A left-out chapter is removed along with its table-of-contents entries; a page holding nothing else is dropped from the reading order. Footnote markers pointing into left-out notes are removed; other links into left-out pages keep their text.
- The title gets "(Abridged)" and the book a new identifier, so an e-reader keeps it apart from the original. Page-number lists are dropped, since the printed pages no longer match.
- Each chapter is found in the EPUB's pages by lining up its words with theirs, so it works whatever the publisher's page layout (several chapters per page, or one chapter over several).

**Include synced audio (EPUB 3 Media Overlays)** puts the audio inside the EPUB with the timing of every sentence, so readers that support Media Overlays (Thorium, Storyteller, Apple Books, …) play it with the text highlighted:

- Each timed sentence is wrapped in a `<span id>`, and each page gets a SMIL file saying which span plays which stretch of which audio file. Short pauses between sentences play on; cuts are skipped.
- Abridged chapters play only the kept sentences, with the spoken bridges (if you made them with **Create TTS bridges**). Footnotes play where the narrator reads them. Chapters without timing stay text only.
- MP3 and M4B/M4A files go in as they are; other formats (FLAC narration, WAV bridges) are converted to MP3. The EPUB gets about as big as the audio.
- Media Overlays need EPUB 3: an EPUB 2 book is raised to 3.0, with a navigation page made from its table of contents.

## Settings

Five tabs: **General** (library folder, how dropped files are handled, theme), **Playback** (jumps, speed step, text width, how the spoken sentence is marked, spoken bridges or a pause), **AI** (the AI used, currently Claude Code; models for chapter plans and the book pass; abridgment style; bridge wording; default share), **Skip silences** (see above) and **Voices** (the **Narrator**, who reads books without an audiobook, and **Bridges**).

## Code

| File | Contents |
|---|---|
| `abridgeit/library.py` | books, scanning, importing, title matching |
| `abridgeit/epub.py` | EPUB metadata and chapter extraction (splits at the first two TOC levels) |
| `abridgeit/_epub2md.py` | vendored copy of `../epub2md/epub2md.py` (MIT) |
| `abridgeit/audio.py` | finding audio files, tags, durations, M4B chapters (ffprobe) |
| `abridgeit/store.py` | timing data and abridgment versions in `audio/abridgeit/` |
| `abridgeit/skipsilence.py`, `gui/skip_silences.py` | skip silences: options files, the per-book switches, and their Settings and Book settings tabs |
| `abridgeit/gui/playback.py` | plays a list of segments as one track, skipping the gaps and pausing at bridges (mpv, or Qt as fallback) |
| `abridgeit/gui/player_view.py`, `reader.py` | player page and the reading view |
| `abridgeit/pipeline.py` | per-chapter abridging: locate → transcribe → align → plan → refine → save |
| `abridgeit/textprep.py` | chapter Markdown → paragraphs, sentences, spoken words |
| `abridgeit/audiotools.py` | decoding, Whisper tiny.en transcripts (cached), finding pauses |
| `abridgeit/summary.py`, `gui/summary_view.py` | the summary of a book's ideas, and its window |
| `abridgeit/audio_gaps.py` | finding long stretches of narration without text, between and inside chapters |
| `abridgeit/locate.py` | finding a chapter's audio: by chapter title, by its opening and closing words, or by votes from all its words |
| `abridgeit/align.py` | rough sentence times from the transcript; precise wav2vec2 alignment at the cuts |
| `abridgeit/planner.py` | Claude (via `claude -p`, on your subscription) picks the sentences to keep |
| `abridgeit/epub_export.py` | abridged EPUB export: a copy of the original with chapters abridged or left out |
| `abridgeit/media_overlay.py` | synced audio in the export: sentence spans, SMIL timing files, embedded audio |
| `abridgeit/narration.py` | AbridgeIt's own audiobook: narrating chapters sentence by sentence, with exact times |
| `abridgeit/voices.py` | voice profiles (narrator, bridges), app-wide and per book |
| `abridgeit/dictionary.py` | the Wiktionary (Kaikki) dictionary: download, build, lookup |
| `abridgeit/pronounce.py` | saying a word with or without an IPA guide; each book's pronunciation dictionary |
| `abridgeit/notes.py` | footnotes: found in EPUB pages, kept apart from the chapter's text |
| `abridgeit/bridge_audio.py` | spoken bridges: Kokoro speech, loudness matching, clip files |
| `abridgeit/cli.py` | command line: `uv run python -m abridgeit.cli abridge "<book>" 5 60`; `speak "<book>" 5` speaks a chapter's bridges |
| `abridgeit/gui/hotkeys.py` | Windows global hotkeys for the pinned player |
| `abridgeit/gui/settings_dialog.py` | the tabbed Settings dialog |
| `abridgeit/gui/` | the PySide6 GUI: library cards, book view, settings |

## License

MIT (see `LICENSE`). `abridgeit/_epub2md.py` is vendored from SPACESODA/epub2txt, also MIT. epub2tts-kokoro, used for speech, is GPL-3.0, and mpv's skipsilence script, used to skip silences, is GPL-2.0; neither is part of this repository.
