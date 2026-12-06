# AbridgeIt

Abridges an EPUB and its matching audiobook chapter by chapter. Kept text stays word-for-word, short *bridge* summaries fill the gaps, and the audio is cut to match the text.

## Run

```powershell
uv sync --extra align --extra tts   # faster-whisper, wav2vec2, num2words; Kokoro, Edge and Google voices
.\abridgeit_gui.ps1        # or: uv run python -m abridgeit
uv run pytest              # tests (need ffmpeg on PATH)
```

The `tts` extra (spoken bridges and narration) needs Kokoro's model files in `models\`: `kokoro-v1.0.onnx` and `voices-v1.0.bin`, from github.com/thewh1teagle/kokoro-onnx/releases (model-files-v1.0). Settings can point elsewhere instead.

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
  - `notes.json`: your notes on the book (see Notes)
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
5. **Instructions…** (book page): your own notes to Claude for this book, such as "Emphasize every passage about Alexander the Great." Both the book pass and every chapter plan follow them, ahead of the general guidance but not ahead of the rules (whole sentences, target length). Instructions for every book go in **Settings → AI** ("Keep all dialogue", or a nudge for the model you use); a book's own come after them and win where the two disagree. Each version records the instructions it was made with, which the "Abridged" preview shows.

The genre, style and instructions are saved in the book's `book.json`. From the command line, `--genre fiction` and `--instructions "..."` override them for one run.

These rules are both given to Claude and checked by code:
- Short one-sentence cuts are put back.
- Stray kept sentences are dropped.
- If a plan still breaks a rule, or misses its target by more than 6 points, Claude gets one retry with the specific problems listed.

Anything still wrong is shown at the top of the "Abridged" preview. Claude is also told to check that the first sentence after every cut makes sense on its own.

**Claude usage.** The book page shows the running total. Calls go through `claude -p` with a minimal setup, which skips settings, plugins and tools, so each call carries about 600 tokens of overhead instead of 20–50k. For The Collision (about 66,000 words), the book pass used 135k tokens. Each chapter plan uses roughly its length again, plus a retry when needed. Chapter plans default to Opus; the book pass defaults to Sonnet. You can change both in Settings.

**Your own API key instead.** Without a Claude subscription, choose **OpenRouter** or **OpenAI-compatible endpoint** in Settings → AI, and paste your key. The key is kept in Windows Credential Manager, not in the settings file; if none is saved, `OPENROUTER_API_KEY` or `OPENAI_API_KEY` from the environment is used. The OpenAI-compatible choice takes any endpoint URL that speaks OpenAI's chat completions: OpenAI, DeepSeek, Groq, Mistral, Together or Gemini's compatible endpoint. **Load models** lists the endpoint's models (OpenRouter's with context size and prices), and **Test** sends a one-word request. Pick a model for chapter plans and summaries, and optionally another for the book pass. The book pass sends the whole book at once, so its model needs a large context window. The book page shows what the calls cost when the endpoint reports it, as OpenRouter does. The prompts were written for Claude, so other models may need more retries. Replies are asked for in JSON mode wherever the model has it (OpenRouter says which models do; another endpoint is simply tried, and a model that refuses it isn't asked again). **Tuning** has **Max output** tokens and **Temperature**, both sent only when you set them: some models refuse any temperature, and each has its own output limit. **Reset to defaults** goes back to the endpoint's own. Claude Code gets none of this and works as before. Claude Code stays available, and is the default.

"Match text to audio only" (in the right-click menu) prepares a chapter for read-along without abridging it.

**When a chapter can't be found** by its name or its opening and closing words (or the stretch found holds too little of its text), the audio between the nearest chapters before and after it that are found is tried: the chapter is looked for again by its words inside that gap, or the whole gap is used if its length fits the chapter's word count. Either way enough of its text must be heard there, so chapters that aren't narrated are still reported as such.

**Audiobooks not split by chapter** (e.g. MP3s named "Part 01", "Part 02"…): nothing says where a chapter is until the audio is transcribed, so the Audio column shows an estimate (≈, from each chapter's share of the words) until then. Right-click → **Match every chapter to the audio** (also on the book's card) transcribes the whole audiobook once (roughly 4–5 minutes per hour of audio on a laptop CPU) and finds each chapter by its opening and closing words; every chapter then shows its real length and can be read and listened to. Chapters it can't find, like a contents page or index, are listed as probably not narrated. The transcript is saved, so abridging later doesn't transcribe again.

A chapter can have several versions, such as 70% and 40%. The player's version menu picks the one it plays.

## Book page

One table per book: chapter, words, target, the chapter's full audio length, and the abridged version that plays (its length and share kept; "+1" means one more version; ⚠ means a style rule is still broken; hover for details). A grey audio length was found by chapter title and isn't matched to the text yet.

- **Propose targets…**, **Abridge selected** and **Read & listen** (choose Abridged or Full) are on the toolbar.
- **Book settings…** has three tabs: **Abridging** (type: nonfiction/fiction, style, default target, your instructions for Claude, and **Write the bridges to be heard**: off by default; it asks for bridges without asides in parentheses or slashes between words such as and/or), **Voices** (this book's own narrator or bridge voice, if it shouldn't use the app's) and **Files** (the EPUB and audiobook, replacing or removing the EPUB, re-extracting chapters, removing extra audio files).
- Right-click chapters for targets, read & listen, matching text to audio, marking them **No audio**, and deleting.
- An M4B that splits a long chapter into "… Part One" and "… Part Two" has all its parts matched to that chapter; **Match every chapter to the audio** offers to match again any chapter matched to less of the audio than its parts give it (not ones abridged since). **Unmatched audio…** lists stretches of narration over a minute long (3 minutes at the start and end of the book, where the credits are) that no text is matched to, between or inside chapters, and plays them. It also says which chapter prints the words, if one does: narrators sometimes read a box somewhere else than the book prints it. Matching looks for that itself: a run of paragraphs (80 words or more) left without audio is looked for in the narration left without text, in the chapter's audio or up to 15 minutes after it, and placed there if nearly all its words are heard together. A box read at the end of its chapter is then marked as it's read, plays in Full, and plays at its own place in an abridged version. A chapter that matches cleanly is left exactly as it was. **Match every chapter to the audio** runs the same check when it finishes, and the book page then links to what was found.
- **No audio** marks chapters the narrator doesn't read (an index, notes). They aren't looked for in the audiobook, playback goes past them, and they can still be read and abridged as text. Choose it again to unmark them: any timing they had comes back. After **Match every chapter to the audio**, AbridgeIt offers to mark the ones it couldn't find.

## Player

The player opens in its own window, which remembers its size; it can be as narrow as about 420 px. Double-click a chapter: on the Audio column for the full chapter, on Abridged for the abridged one. The text is on top and the controls are at the bottom; Alt+click a sentence to jump there.

**Summary.** **✦ Summary** (book page, or right-click a book in the library) makes a guide to a nonfiction book's ideas, separate from its abridged versions: an overview with the thesis, main takeaways and key concepts, then each concept explained, with excerpts. Claude names the sentences to quote and AbridgeIt inserts the author's exact text, so excerpts are never retyped. If the chapter is matched to the audio, **Listen** plays the excerpt in the narrator's voice; **Open in book** shows it in its chapter without moving your place. Making one reads the whole book (The Coming Wave, 94,000 words: about 20 minutes and $5.40 of Claude use at API prices). It can be stopped and carried on, and the ⋯ menu makes it again, exports it as Markdown, or deletes it. The explanations are Claude's own words: check anything that matters in the book.

**Part of the book** (nonfiction). **Chapters** in the creating window is **Whole book** by default; **Through chapter…** summarizes the book up to a chapter (the half you read a year ago, to catch up before carrying on), and **Choose chapters…** ticks any set. Only those chapters are read, the estimate is for them, and Claude is told the summary covers part of the book. The window says what it covers ("Chapters 1–14 of 30"), and so do the EPUB and audiobook exports; **Continue with “…”** opens the book at the next chapter, played as usual. A book has one summary: making one of other chapters replaces it, and each chapter's notes are kept, so summarizing the rest later reads only the new chapters. A novel has no chapter choice: its recap already goes only as far as your place.

**Full and brief.** **Full | Brief** in the window switches between the summary and a brief version: the argument, the takeaways, 50–80 words on each concept (its title opens the full section), one excerpt, and what to do, for practical books. **Make** in the creating window chooses both (the default), full, or brief alone; a brief alone still reads the whole book, but can be expanded later without reading it again. A missing brief can be added from the window (The Coming Wave: 1,300 words, 21 seconds, $0.32). Making the full summary again replaces the brief. For a recap the brief is free: where things stand, a line for each part, the main people and the open threads, up to your place. Narrate speaks whichever is shown.

**Key terms** (nonfiction) explains the words the author coined or uses in a particular sense, and the technical ones the argument depends on; books without such words have no list. The full summary has them all, each with links to the concept that explains it and to where the book defines or first uses it; the brief has the essential ones. They're made with every new summary and aren't read aloud.

**Style** of a nonfiction summary: **Plain**; **Match the book** (Claude first writes a short style guide from passages of the book, then follows it: the book's level, tone and way of explaining, always in the third person; wording borrowed from the book is listed in the summary's warnings, shown by pointing at the line under its title); or **Simpler than the book**. A summary made again in another style keeps its chapter notes but replaces the old version. Fiction recaps are always plain.

**Narrating a summary (optional).** **Write it to be heard** (off by default) asks Claude to leave out asides in parentheses and slashes such as and/or in its own writing; the excerpts stay as the author wrote them. Changing it never rewrites anything by itself: what's already written is kept, and **⋯ → Make it again…** rewrites it with the new setting (for a novel's recap, tick **Read the book again** to have the story so far rewritten too). Tick **Also narrate it** when making the summary, or click **Narrate…** in its window at any time. The book's narrator voice (Book settings → Voices) speaks all of it, quotes too, so the whole summary plays straight through. **Aa → Quotes from the audiobook** (on by default) plays the quotes from chapters matched to the audiobook in its narrator's voice instead; turn it off to hear the summary's voice throughout. It can be switched while playing. When chapters aren't matched yet, the Summary dialog says so: their quotes can only be read by the summary's voice until they are. A summary narrated before quotes were spoken offers **Narrate the quotes…** when the option is off; until then they play from the audiobook. The margin bar (or underline) follows each sentence: an Edge voice says when it speaks each word, and for any other voice (Kokoro, Chirp, Gemini) Whisper listens to the narration once it's made, as when matching an audiobook, and finds where each sentence starts (about 4 minutes per hour of speech; a paragraph it can't place is timed by its pauses). It costs nothing, can be stopped and carried on, and takes about three-quarters as long as the speech lasts on a laptop CPU. The sentence being spoken is marked, Alt+click plays from a sentence, and the place is remembered. **Aa** has the player's options (text size, font, line height, theme, how the spoken sentence is marked and the accent colour, scrolling along); both windows share them. Each quote has a thin line down its left, darker while it's spoken. ⋯ → **Narrate again…** uses a newly chosen voice and speaks only what changed; **Delete narration…** keeps the summary. Clips are in `summary/speech/`. ⋯ → **Export as audiobook…** saves what the window shows (the summary or the brief; a novel's story so far or whole-book recap) as one M4B with a chapter for each section and the book's cover, to play in any audiobook app: the narration and the quotes, as they play here (from the audiobook or in the summary's voice) (mono AAC at 64 kbit/s, encoded with fdkaac when it's in `vendor/fdkaac`, which is much faster). Skip silences and the speed aren't applied; use the audiobook app's. If it isn't narrated yet, it offers to narrate it first. The Coming Wave's 96-minute summary takes about 1½ minutes to export. ⋯ → **Export as EPUB…** saves it as an EPUB, with a page for each section and the excerpts set off as quotes.

**Export summaries** (library screen) puts several books' summaries together, in the order you choose: tick the books, order them with ▲ ▼, and pick each one's version (summary or brief; a novel's recap or its short version). It makes one EPUB (each book a part, with its cover and its sections in the contents) and/or one M4B (a chapter for each section, titled "Book: section"), both in a folder of the name you give. Books not narrated yet can be narrated first, or left out of the audiobook. A novel's recap tells the ending, so it can be included only once you've finished the book. The summary's player has the player's jumps, speed steps and keys, and previous/next concept (previous/next excerpt without narration).

**Recap (fiction).** For a book set to fiction the button is **✦ Recap**: the story so far, people, open threads, places and terms, all as of the place you've read to. Claude reads the book in order, a chapter at a time (chapters over 7,500 words in parts of about 5,000 and never more than 7,500, cut at scene breaks where possible; neighbouring chapters of up to 3,000 words in all are read together), seeing only that part and the record of the parts before it, never the title or author. Names that haven't occurred in the text so far are taken out. **Read: N%** sets your place by a few words from your page or a slider; nothing later is shown. The whole-book recap, with the ending, stays locked until you say you've finished. Claude may know a famous novel, so spoilers are unlikely rather than impossible. The Player of Games (117,000 words) took 24 calls and $7.83 at API prices. Narrate speaks what's shown.

**Where you left off.** **Read & listen** (book page, or right-click a book in the library) carries on where you last were in the book: the chapter (marked ▸ in the table), the mode (abridged or full), and the position. Each chapter also keeps its own position in each mode, and the mode it was last played in. Double-click a chapter, or right-click it and choose **Resume playback**, to carry on in that chapter; **Start chapter over** goes back to its beginning. Positions are saved every few seconds while playing.

**Keyboard & mouse** (also in the app: **F1** anywhere, or **?** in the library header and the player, opens Help: this sheet, and **Narrating & voices**, the guide that came from NarrateIt: narrating, the queue, voices and engines, pronunciation dictionaries, Prepare for TTS, tips):

| Where | Key or click | Does |
|---|---|---|
| Anywhere | F1 | Help: Keyboard & mouse, and Narrating & voices |
| Player | Space | Play / pause |
| Player | ← / → | Jump back / forward (10 s; Settings → Playback, where **Scale with playback speed** makes it 20 s at 2×) |
| Player | ↑ / ↓ | Faster / slower (0.05× steps; Settings → Playback) |
| Player, summary | F2 | Skip silences on / off for this book (the audiobook, or Kokoro narration if that's playing) |
| Player, summary | Alt+click a sentence or bridge | Jump there and play |
| Player, summary | Double-click a word | Its dictionary entry and pronunciation |
| Player, summary | Select words, right-click | Search Google for them, or **Add to notes** (Ctrl+Shift+N); right-click a noted passage to open or delete its note |
| Player, summary | Ctrl+drag | Move the page up or down with the mouse (it stops when you stop); a plain drag still selects text |
| Player, summary | Ctrl++ / Ctrl+- | Larger / smaller text |
| Player | Esc | Close the word's entry |
| Player, summary | Ctrl+F, then Enter or F3 / Shift+F3; Esc | Find on the page: next / previous match; close. Ignores case and accents; the page doesn't scroll with the audio while it's open. In a recap, a person's own entry comes first and only what's shown is searched; in an abridged chapter it says how many more matches the full text has |
| Player, pinned (Windows) | Ctrl+Space, Ctrl+←/→, Ctrl+↑/↓ | The same, from any program (Ctrl, Alt or Ctrl+Alt; optional media keys) |
| Library | Ctrl+F / Esc | Search / clear the search |
| Book page | Double-click a chapter (its Audio / Abridged) | Resume it (full / abridged) |
| Book page | Delete | Remove the selected chapters |
| Export EPUB, Export audiobook | A / F / L | Selected chapters Abridged / Full / Leave out |
| Make audiobook | A / F / S | Selected chapters Abridged / Full / Skip |

- **Abridged** plays the active version and skips the cut parts. **Full** plays the whole chapter.
- The **Aa** menu sets text size, font (Georgia, Palatino Linotype, Cambria, Sitka Text, Segoe UI, Calibri, Verdana or Candara, where installed), line height and theme (Sand is the default; also Paper, the reading themes Warm Alabaster, E-Ink Mist, Warm Stone and Oatmeal, and the dark Navy and Night).
- **Spoken sentence:** marked by a **margin bar** (the default): a thin rounded bar in the left margin, as tall as the sentence (from its first line's capitals to its last line's baseline), that glides to the next one. Or it's underlined, highlighted, or not marked. While an accented bridge is spoken the bar steps aside and the bridge's own line darkens a little; in a summary, the same for a quote. **Aa → Accent colour** colours all of it (bar, underline, the lines beside bridges and quotes; a highlight is a pale wash of it): **Theme accent, softened** (the default), a colour from the palette, or any colour ("Other colour…"). Also in Settings → Playback.
- **Pin** (the pin beside Aa) keeps the player on top of other windows; it's remembered. While pinned, on Windows, the player's keys work from any program with **Ctrl** held: Ctrl+Space play/pause, Ctrl+←/→ jump, Ctrl+↑/↓ speed. Settings → Playback switches this off, picks **Ctrl**, **Alt** or **Ctrl+Alt**, and can add the keyboard's media keys (Play/Pause, Previous, Next). The keys are registered with Windows only while pinned and released when you unpin or close the player; if another program already holds one, the player says which and the rest still work. On other systems pinning works (best effort on Wayland) and the global keys are off.
- **Speed** is kept per book: each book reopens at the speed you last used for it. A book you haven't listened to yet starts at the last speed you used anywhere.
- **Reading only:** a chapter with no audio yet (not matched to the audiobook, or a book without one that hasn't been narrated) still opens, to read, from the library's ▶ too; the playback controls are off. **Abridged** works too if the chapter has an abridged version; otherwise it's off and the full text shows. In a book with no audio at all, your place (the sentence at the top of the page) is remembered, with the book's progress; if it's matched or narrated later, a chapter you've read part of starts playing from there. In a book that has audio, reading a chapter without it leaves your listening place alone.
- **Summary text** (Aa menu, under Theme): how bridges look. **Italic** sets them in indented italics; **Accented** sets them apart as editorial notes rather than the author's words: a plain sans-serif in slightly softer ink, with a thin accent line down the left and no box. **Summary font** (next to **Main font**) picks the bridges' font from the same list; **Automatic** is sans-serif when accented and the main font when italic. Either way bridges stay slightly softer than the book's text. Exported EPUBs follow the same choice, using only the reading app's own colours (the line in the text colour, softened), so they suit its light, sepia and dark modes.
- **Pictures and section breaks** from the EPUB show in the text: photos, maps and figures at their own size (shrunk to the column; click one to see it full size), and the book's dividers (ornament images, rules, "* * *") centred in the page's colour. A picture the book uses again and again, or a thin strip, counts as a divider; one used once is a picture. In an abridged chapter a divider always stays, since the text after it starts a new section even when the text next to it was cut, but never two in a row, none before the first or after the last kept text, and none beside a heading; a picture stays only if the paragraph before or after it is kept. They're found by reading the EPUB again the first time a book's chapter opens (a second or two), and only for chapters whose text comes out as their chapter file has it, so sentence numbers, timing and abridgments are never affected.
- **Scroll along with the audio** (Aa menu, or Settings → Playback): on by default, the text keeps the spoken sentence in view. Turned off, the page stays where you put it; opening a chapter, jumping and clicking still bring you to the right place.
- **Spoken bridges:** once a chapter's bridges have been spoken (see below), abridged playback plays each one in the bridge voice right after the cut it summarizes, and marks the bridge text while it plays. Click a bridge to hear it again.
- **Pause at bridge text:** when bridges aren't spoken (not made yet, or Settings → Playback → At bridge text: Pause), playback waits at each bridge instead (2 s by default; off, 1–8 s in Aa, or any length up to 15 s in Settings, such as 1.5 s). Press Space during the pause to stay there; press it again to go on.

**Finding books:** the search box at the top of the library (Ctrl+F; Esc clears) shows only books whose title or author contain every word typed. **Sort** orders them by **Recently played** (when you last played or read the book, or opened, scrolled or played its summary; a book moves to the top as soon as its summary opens; books never played go last), **Recently added** (when the book was imported; kept in `book.json`, and for older books taken from their folder's creation date), **Title A–Z** (ignoring "The", "A", "An") or **Author A–Z**. The choice is remembered.

**Archiving books:** right-click a book → **Archive** takes it out of the library list without deleting anything: its summary or recap, abridged versions, place and settings all stay. Use it for books you've finished, or ones you've put aside. Its card says **Archived**. **Show archived** (beside the count, once a book is archived) lists them again, and is remembered; a search finds them either way. **Unarchive** puts a book back. The mark is kept in the book's `state.json`.

**Adding books:**

- Drop EPUBs, M4Bs, MP3s, `.txt`/`.md` text or folders anywhere in the library. Each file is matched to an existing book by title and author, or gets a new book folder. Dropped files are linked by default (left where they are); Settings can switch this to moving or copying.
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
- **The Skip silences checkbox** at the left of the player's controls appears only for a book with its own choice (not **App setting**) for the audiobook, Kokoro narration or both. It switches that choice on and off; whatever follows the app's setting is left alone. When the book's two choices differ, the box is partly checked, and a click turns both on. A book that follows the app's setting for both has no checkbox. F2 keeps a book's own choice too, switching it rather than handing it back to the app's setting.

Word highlighting and saved places follow the audio's own time, so they aren't affected; the time left shown in the player doesn't count the time saved.

## Books without an audiobook

A book can be just an EPUB, or text: a `.txt`/`.md` file, or a folder of them (`textbook.py`). Text is split into chapters at `#` headings as NarrateIt split it (a `# Part` straight before a `## Chapter` makes one chapter; a file with no heading is one chapter named after the file; `Title:` and `Author:` lines at the top name the book, else a folder's name, as "Author - Title"). Its chapters are kept as Markdown, like an EPUB's; Book settings → Files can read them again, or replace or remove the text. It's abridged the same way (Claude picks the sentences and writes the bridges; there's no audio to match), and the player shows its text to read. **Make audiobook…** on the book page has AbridgeIt read it aloud:

- Choose, per chapter (multi-select as in the export): **Abridged** narrates only the kept sentences and speaks the bridges; **Full** narrates every sentence, so both the full and the abridged chapter can be heard; **Skip**.
- Contents, notes, bibliographies, indexes and other front and back matter are skipped unless you choose otherwise ("Skip (suggested)", and "not narrated" on the book page). Right-click chapters on the book page for **Narrate this chapter** (or several), **Narrate… abridged**, and **Don't narrate**.
- The **narrator** voice reads the book (Settings → Voices → Narrate / Summary, or this book's own in Book settings → Voices), the bridge voice the bridges.
- **Prepare for TTS…** (in Make audiobook, or right-click a chapter) lists what the voice says differently from how it's written: Roman numerals (Henry VIII → Henry the Eighth, World War II → World War Two), units (11 mm → 11 millimeters), fractions and symbols. Untick one to have it said as written, or double-click to change the words. Those are the book's *spoken forms* (`spoken_forms.py`, in its `state.json`): unlike NarrateIt, which rewrote the chapter files, the text stays as written in the reader and the export, the sentence timing stays exact, and narrating (or speaking the bridges) again re-speaks only the sentences that change.
- Each sentence is spoken on its own and cached, then joined with a reader's pauses into `chapters/<chapter>/narration/narration.flac`, brought to an audiobook's loudness. AbridgeIt knows every sentence's time exactly, so follow-along, clicking a sentence, abridged playback and spoken bridges all work as with a real audiobook.
- Narrating runs through a **queue** (`narrate_queue.py`): Make audiobook and Narrate this chapter add the chapters to it and start it, so you can carry on using AbridgeIt, queue other books, or close it. Waiting chapters show as "queued" on the book page, and the page fills in as each is done. **Queue & Log** in the library header lists the jobs (one per book: chapters queued for a book that's still waiting join its job) with Start, Stop, move up and down, Retry, Remove and Clear finished, and the log below. The queue is kept in `%APPDATA%\AbridgeIt\narration_queue.json`: after a restart, or Stop, **Start** carries on with the chapters not narrated yet. It doesn't start by itself when AbridgeIt opens. Quitting while it narrates asks first. A job reads its book with the narrator voice the book has when the job starts.
- A narrator voice that charges (Google Chirp or Gemini) says roughly what queueing costs first, from the characters it would read; sentences already spoken with that voice are cached, so they're never paid for twice.
- It takes about as long as the audio lasts on a laptop CPU (the Preface of Decoding Your Cat: 4.7 min of audio in 5.4 min). Stopping and starting again carries on, since spoken sentences are kept; re-narrating unchanged text takes seconds. Changing a chapter's voice re-speaks it.
- After abridging a narrated chapter again, its new version plays exact stretches of the narration; narrate it again if it was narrated "Abridged" (the newly kept sentences need speaking).

## Spoken bridges

Each bridge can be spoken by a text-to-speech voice, so an abridged chapter plays straight through: narrator, then a short summary in the bridge voice, then the narrator again.

- Speech comes from `abridgeit/speech` (the `tts` extra installs its libraries): **Kokoro** with the model files in `models\`, voice blending, Misaki pronunciation and dictionaries, plus Microsoft Edge and Google Chirp and Gemini voices online. **Settings → Voices → Abridge** picks the voice, dictionaries and the silence around each bridge (a book can have its own: Book settings → Voices). **Voice from** is either a **named voice**, with every option and engine (Kokoro, Edge, Google Chirp and Gemini), or **Set here**: engine, voice, a second voice to blend in, speed and pauses. Named voices (once NarrateIt's conversion settings) are kept in `%APPDATA%\AbridgeIt\voices.json`. **Named voices…** opens a window to make, rename, delete and change them, with **Try it** (play some text, show its phonemes, save a sample). **Preview** speaks a sample. A narrator voice speaks **a paragraph at a time** unless that's turned off (Narrating): each paragraph, or piece of one up to the longest piece (1,000 characters), is spoken in one go for better flow, short paragraphs are joined to the next, and each sentence's time is found in the pauses of the audio (`pieces.py`), close rather than exact. An Edge voice says when it speaks each word, so its sentences are cut and timed from that instead (kept beside each piece as `<id>.json`; pieces Edge made before this are spoken again once); the summary's sentences are timed the same way. Off, every sentence is spoken on its own and timed exactly. Before speaking, the text is prepared for speaking (`abridgeit.speech.speakable`: symbols, abbreviations, Roman numerals, units and fractions in words), while what's shown stays as written; only the sentences that preparation changes are spoken again, the next time bridges or narration are made.
- **Settings → Voices → Kokoro & dictionaries**: the Kokoro model and voices files (empty: those in `models` in the program folder), the ONNX Runtime **Provider** (Default is the CPU; GPU providers appear with a GPU build of ONNX Runtime, such as onnxruntime-directml), and buttons for the Named voices and Dictionaries windows. **Settings → Accounts**: the Google API key for the Chirp 3 HD and Gemini voices, kept in Windows Credential Manager (one NarrateIt kept is used, and brought over), with **Test**, which asks Google for its voice list (free); `GOOGLE_API_KEY` in the environment wins over it. **Settings → General → Outputs folder**: where exported audiobooks go by default (empty: where the last one went), and voice samples in its `samples` folder.
- Bridges are spoken right after a chapter is abridged (unless that's turned off), or on demand: select chapters, right-click, **Create TTS bridges**. A chapter takes roughly as long as its bridges last (Chapter 2 of The Collision: 9 bridges, about 3 minutes on a laptop CPU; the voice takes up to a minute to load the first time).
- **Pronunciation dictionaries** are `.txt` files of `word = /IPA/ | respelling` lines, kept in the library's own `_dictionaries` folder (made when it's first needed; it's not a book, so the library leaves it out). Settings and each book's `book.json` save a dictionary there by its file name alone, so moving the library moves its dictionaries with it; one picked from anywhere else keeps its full path. The narrator and the bridges each use their own list, in order of priority: **Choose…** in a voice's Dictionaries row ticks and orders them, **Add…** takes one from any folder. A book has its own dictionaries too (Book settings → Voices), first in both its voices; they live in the same folder, so any book can use any of them. **Pronunciations…** saves the words you keep to a new dictionary named "Title - Author" or one you have. **Dictionaries…** opens a window listing them, each with what uses it ("used by global narrator, The Golden Road"; right-click to change which of the app's voices use it), with tools: **New…**; **Add Words…** goes through a list of words, letting you hear each and respell the ones that sound wrong; **Review…** lists a dictionary's words to play one by one or all, with the voice as it's set or any named voice, edit, or untick to take out; **Edit…** goes through a dictionary's entries one at a time; **Combine…** makes one dictionary of several, keeping just the entries in use, and can put it in their place. Right-click → **Convert Phonemes to Standard IPA** rewrites Misaki's notation so Google Chirp can use it too (a backup is kept).
- **Pronunciations…** (on the book page, between Propose targets and Abridge selected; or right-click chapters → **Fix pronunciations…** for just those) finds the words the voice would guess at: the ones Kokoro's Misaki word list doesn't have (names, places, species, invented words) and no dictionary the voice uses has. **Words from** picks where to look: **Bridges** (the bridge voice; for a book with an audiobook), **Chapter text** (the narrator; tick the chapters) or the **Summary** (the narrator). The AI (Settings → AI) is asked how to say the ones a listener would hear said wrong, with a sentence each is in; with Kokoro it's also told how the voice says each now. Many words go in requests of 250, and with more than that it asks first: all of them, or the 250 most frequent now and the rest another time. You check them: **▶ As it's said now** and **▶ With the fix** (Kokoro and Chirp follow the IPA; Edge and Gemini say the word their own way, or the respelling if it's ticked: they know most names better than a respelling says them), **Play all**, with the book's voice or any named voice (**Voice**); untick or edit any, and **Save to** puts the ones you keep (`word = /IPA/ | respelling`, `|!` when ticked) in a new dictionary named for the book or one you have, which becomes the book's first: the narrator, the bridges and the summary all use it ahead of their others (its words aren't asked about). Then it offers to speak the bridges or narrate the chapters again: only the sentences with a fixed word are spoken again.
- Each clip is brought to the narrator's loudness (measured once per book, EBU R128) with a limiter, and gets a little silence before and after.
- Clips are stored as `chapters/<chapter>/bridges/keepNN_bNN_<hash>.wav`, listed in `keepNN_bridges.json`. The hash covers the bridge text and every voice setting: changing the voice remakes all clips, re-abridging remakes only the bridges whose text changed, and a clip never plays for text it wasn't made from. Deleting a version deletes its clips.
- The Abridged column shows 🔊 when a chapter's bridges are spoken. The player keeps a separate position for the spoken timeline, since the bridges make it longer.

## Footnotes

Notes on the same page as the text that cites them (footnotes, or a chapter's own notes list) are recognised when chapters are extracted from the EPUB, by the publisher's note markup or by a short number/symbol link (1, i, *, †) to something further down the page. In the chapter file the reference becomes `[^id]` and the note moves to the chapter's end as `[^id]: text`.

- Abridging, the book pass, word counts and AbridgeIt's narration leave notes out.
- Matching finds each note in the audio just after the sentence citing it (narrators often read footnotes there). While a note is read, a **note panel** above the controls shows it, and the text keeps its place. Notes the narrator skips just aren't shown. Full mode lists a chapter's notes at its end.
- References to a Notes section at the back (endnotes, rarely narrated) lose their stray numbers; that section stays its own chapter. Citations of a reference list ("Descartes (1641)") stay in the text. Contents and index pages are left as they are, and invisible elements (hidden page lists, hidden markers) are dropped.
- Re-extracting a book's chapters (Book settings → Files) applies this to books imported earlier. It also clears those chapters' timing and abridged versions, since the text changes; transcripts are kept, so matching again is quick.

## Notes

Select words in the player or a summary, right-click and choose **Add to notes** (Ctrl+Shift+N); **Search Google for "…"** is on the same menu. While words are selected the page doesn't scroll with the audio. A noted passage gets a faint one-pixel line under it; hover for its comment, right-click to open or delete the note.

The **Notes** window (the notes button on a library card, which appears once a book has notes, the button in the player's and the summary's header bar, or right-click the book → Notes) lists the book's notes down the left by chapter, then those from the summary's own writing, then any that can't be found any more. Each shows the passage round the words picked out, your comment, and the AI's explanation, with **Open in book** / **Open in summary**, **Comment**, **Explain** and **Delete**. **Explain with AI** explains every note not explained yet (eight to a request, each sent with a few sentences either side and your comment, which it answers if it's a question; it uses the chapter model in Settings → AI). **Copy as Markdown** and **Export as Markdown…** write them out, grouped the same way. The summary's ⋯ menu has **Copy as Markdown** and **Export as Markdown…** for the summary itself.

Notes live in the book's `audio/abridgeit/notes.json`. Each keeps the words, about 40 characters either side and its paragraph, and where it was taken: the book's own sentences (a quote in the summary counts as the book's words), a bridge of one abridged version, or the summary's writing. A note on the book's text survives any abridging, and is found again even if its words move to another chapter. Making a summary or an abridgement again warns first when notes are on what it rewrites; the notes are kept either way, linked again if their words are in the new version, otherwise listed as unlinked.

## Looking up words

Double-click a word in the reader or a summary for its dictionary entry: pronunciations (US/UK IPA), every sense by part of speech with examples and synonyms, word forms and etymology. Forms are found too ("mice" → mouse, "running" → run, "Cats’" → cat). If the word is one of the book's key terms (from its summary), or part of one written there ("Heaven" in "the Mandate of Heaven"), the term and its meaning in this book come first, above the dictionary's senses. Playback pauses while it's open (Settings → General).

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

## Exporting an abridged audiobook

**Export audiobook…** (book page, or right-click a book) saves the audiobook, or the chapters AbridgeIt narrated, as **Make**:

- **One file per chapter**, numbered in book order, in a folder of its own named "<title> (Abridged)";
- **One file**: the chapters joined, still without re-encoding (`.mp3` or `.m4a`, as the book is);
- **M4B with chapter marks**: one `.m4b` with a mark named after each chapter, plus the title, author and cover. An AAC book's audio is copied into it; an MP3 book is encoded as AAC (its own bitrate, or the one chosen).

It's saved by default in the folder that holds the library (not inside the library, where it would show up as a book). Each chapter becomes **Abridged** (its active version), **Full**, or **Leave out**, chosen as in the EPUB export (buttons, A/F/L, right-click, double-click to cycle); the choices are remembered per book. Chapters not matched to the audio, or marked No audio, can't be included.

- **Include spoken bridges** puts each bridge's speech where it sits; without it, an abridged chapter's kept parts play straight on. If some abridged chapters' bridges aren't spoken yet, a warning names them, with **Speak them now** (the bridge voice from Settings, as **Create TTS bridges** on the book page). **Export** asks too: **Speak them, then export**, or **Export without them**, which leaves those chapters without bridges.
- The audiobook's audio isn't re-encoded: each kept stretch is cut out by copying the compressed audio, and the stretches are joined the same way. An MP3 book gives MP3 chapters; an M4B gives M4A chapters with the same AAC audio. Cuts fall on the codec's own frames (about 1/40 s) in the pauses between sentences, so the joins aren't heard.
- Only what isn't in the book's format already is encoded to match it (same codec, sample rate, channels and bitrate): spoken bridges, and chapters AbridgeIt narrated. A book in another format (FLAC, Opus, or files in mixed formats) is exported as AAC in M4A files.
- A book with no audiobook of its own, narrated by AbridgeIt, is exported as AAC at **Bitrate** (automatic: 64 kbit/s, plenty for one voice). Chapters that weren't narrated show as No audio. The bitrate, the kind of file and the folder are remembered.
- Each file is tagged with the chapter title, track number, the album "<title> (Abridged)", the author, and the cover (the audiobook's own picture, or the EPUB's).
- Skip silences and the playback speed aren't applied: they happen only while listening. Audio before the first matched chapter and between chapters (opening credits, unmatched stretches) isn't included.
- HE-AAC audiobooks (common from Audible) need the FDK AAC encoder, which ffmpeg builds leave out (standard AAC joined into an HE-AAC stream doesn't play). With **fdkaac** set up (below), bridges are encoded as HE-AAC (v1 or v2, mono or stereo, as the book is) and joined only if their stream settings match the book's exactly, so an HE-AAC book keeps its audio untouched too. Without fdkaac, or for a book it can't match, an abridged chapter with bridges is re-encoded whole as standard AAC (96k or the book's bitrate, whichever is higher); other chapters, and every chapter when bridges are left out, keep their audio as it is. The dialog says which applies before you export.

**Setting up fdkaac (optional, for HE-AAC books).** FDK AAC's licence isn't compatible with AbridgeIt's, so it isn't in the repo: build it once and put `fdkaac.exe` in `vendor\fdkaac\` (git ignores that folder), or anywhere on the PATH. With a MinGW gcc and CMake (Strawberry Perl ships both):

1. Download the sources of [fdk-aac](https://github.com/mstorsjo/fdk-aac) (v3.0.0) and [fdkaac](https://github.com/nu774/fdkaac) (v1.0.9).
2. Build the library: `cmake -S fdk-aac-3.0.0 -B build-lib -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DBUILD_PROGRAMS=OFF -DCMAKE_INSTALL_PREFIX=prefix`, then `cmake --build build-lib` and `cmake --install build-lib`.
3. fdkaac's CMakeLists finds the library with pkg-config; without it, change `find_package(PkgConfig REQUIRED)` / `pkg_check_modules(...)` / `set(FDK_AAC_LINK_TARGET PkgConfig::FDK_AAC)` to `find_package(fdk-aac CONFIG REQUIRED)` and `set(FDK_AAC_LINK_TARGET FDK-AAC::fdk-aac stdc++)`.
4. Build it as one self-contained program: `cmake -S fdkaac-1.0.9 -B build-cli -G "MinGW Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=<full path to prefix> -DCMAKE_EXE_LINKER_FLAGS=-static`, `cmake --build build-cli`, and copy `build-cli\fdkaac.exe` to `vendor\fdkaac\`.

## Settings

Five tabs: **General** (library folder, how dropped files are handled, theme), **Playback** (jumps, and whether they scale with playback speed; speed step, text width, how the spoken sentence is marked, spoken bridges or a pause), **AI** (the AI used: Claude Code on your subscription, or your own API key with OpenRouter or another OpenAI-compatible endpoint; models for chapter plans and the book pass; abridgment style; bridge wording; default share; instructions for every book), **Skip silences** (see above) and **Voices** (**Narrate / Summary**: the narrator, who reads books without an audiobook and every book's summary; **Abridge**: the bridge voice).

## Coming from NarrateIt

AbridgeIt now does everything NarrateIt did, and doesn't need its program folder: nothing imports or reads it (checked by narrating with every access to that folder blocked).

NarrateIt's library, named voices and settings have been brought over (the one-time import has since been removed), and AbridgeIt no longer reads `%APPDATA%\NarrateIt`. A Google key NarrateIt kept in Credential Manager is still used, and copied under AbridgeIt's name the first time it's needed.

1. Rename the NarrateIt folder for a few days and use AbridgeIt only.
2. Then delete it, keeping its git repository archived if you want the history.

What's different: narrating speaks a paragraph at a time by default (turn it off on a voice for exact sentence timing); Prepare for TTS keeps its choices as the book's spoken forms instead of changing chapter files; NarrateIt's command line is gone (narrate from the book page, which queues it).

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
| `abridgeit/summary_collection.py` | several books' summaries, in order, for Export summaries |
| `abridgeit/summary_epub.py` | summaries as an EPUB 3 |
| `abridgeit/summary_export.py` | a narrated summary as one M4B audiobook with chapters |
| `abridgeit/textprep.py` | chapter Markdown → paragraphs, sentences, spoken words |
| `abridgeit/figures.py` | pictures and section breaks for the reader: found in the EPUB, classed as dividers or pictures, placed between paragraphs |
| `abridgeit/audiotools.py` | decoding, Whisper tiny.en transcripts (cached), finding pauses |
| `abridgeit/summary.py`, `gui/summary_view.py` | the summary of a book's ideas, and its window |
| `abridgeit/audio_gaps.py` | finding long stretches of narration without text, between and inside chapters |
| `abridgeit/locate.py` | finding a chapter's audio: by chapter title, by its opening and closing words, or by votes from all its words |
| `abridgeit/align.py` | rough sentence times from the transcript; precise wav2vec2 alignment at the cuts |
| `abridgeit/planner.py` | the AI (Claude Code via `claude -p`, or your API key through `ai.py`) picks the sentences to keep |
| `abridgeit/ai.py` | your own API key: OpenRouter or any OpenAI-compatible endpoint, the key in Windows Credential Manager |
| `abridgeit/epub_export.py` | abridged EPUB export: a copy of the original with chapters abridged or left out |
| `abridgeit/media_overlay.py` | synced audio in the export: sentence spans, SMIL timing files, embedded audio |
| `abridgeit/audiobook_export.py` | abridged audiobook export: one file per chapter, cut and joined without re-encoding, bridges encoded to match |
| `abridgeit/narration.py` | AbridgeIt's own audiobook: narrating chapters sentence by sentence, with exact times |
| `abridgeit/narrate_queue.py` | the narration queue: jobs saved across restarts, run on one background thread; the price of a paid voice |
| `abridgeit/gui/queue_window.py` | Queue & Log: the queue's window, and the app's one runner of it (`hub()`) |
| `abridgeit/voices.py` | voice profiles (narrator, bridges), app-wide and per book |
| `abridgeit/dictionary.py` | the Wiktionary (Kaikki) dictionary: download, build, lookup |
| `abridgeit/bridge_words.py` | the words in a book's bridges that Kokoro guesses at, and the AI's fixes for them |
| `abridgeit/pronounce.py` | saying a word with or without an IPA guide; each book's pronunciation dictionary |
| `abridgeit/textbook.py` | books from `.txt`/`.md` text: split at headings, chapter files, front and back matter |
| `abridgeit/spoken_forms.py` | a book's spoken forms: Prepare for TTS's choices of how the voice says what it would read wrong |
| `abridgeit/dictionary_files.py` | the pronunciation dictionaries folder, and which voices use which dictionaries |
| `abridgeit/dict_paths.py` | the library's `_dictionaries` folder; dictionaries saved by file name there, full paths in memory |
| `abridgeit/gui/dictionaries_window.py` | the Dictionaries window (with `wordlist.py` and `dictpicker.py`), ported from NarrateIt |
| `abridgeit/notes.py` | footnotes: found in EPUB pages, kept apart from the chapter's text |
| `abridgeit/booknotes.py`, `gui/notes_window.py`, `gui/note_marks.py` | your notes on a book: saved with where they came from, found again by their words, marked on the page, listed, explained by the AI, written as Markdown |
| `abridgeit/bridge_audio.py` | spoken bridges: Kokoro speech, loudness matching, clip files |
| `abridgeit/cli.py` | command line: `uv run python -m abridgeit.cli abridge "<book>" 5 60`; `speak "<book>" 5` speaks a chapter's bridges |
| `abridgeit/gui/hotkeys.py` | Windows global hotkeys for the pinned player |
| `abridgeit/gui/settings_dialog.py` | the tabbed Settings dialog |
| `abridgeit/gui/help.py` | Help's Narrating & voices guide (F1), from NarrateIt's Help |
| `abridgeit/gui/` | the PySide6 GUI: library cards, book view, settings |

## License

MIT (see `LICENSE`). `abridgeit/_epub2md.py` is vendored from SPACESODA/epub2txt, also MIT. The speech engine in `abridgeit/speech` began as epub2tts-kokoro by Christopher Aedo (github.com/aedocw/epub2tts-kokoro, GPL-3.0) and was rewritten as NarrateIt's engine before moving here; the original's command line and EPUB extraction weren't brought over. mpv's skipsilence script, used to skip silences, is GPL-2.0 and isn't part of this repository.
