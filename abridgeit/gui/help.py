"""The guide to narrating and voices, from NarrateIt's Help, for AbridgeIt's Help window (F1, the second tab)."""
from __future__ import annotations

from . import theme as th


def css(theme_name: str) -> str:
    t = th.get(theme_name)
    return f"""
h2 {{ font-size: 13pt; margin-top: 18px; color: {t.accent}; }}
h3 {{ font-size: 11pt; margin-top: 12px; }}
code, pre {{ font-family: Consolas, monospace; }}
pre {{ background: {t.surface}; padding: 6px; }}
td, th {{ padding: 2px 8px 2px 0; vertical-align: top; }}
th {{ text-align: left; white-space: nowrap; }}
.tip {{ color: {t.muted}; }}
a {{ color: {t.accent}; }}
"""


GUIDE_HTML = """
<p>AbridgeIt reads books aloud itself: a book that's only an EPUB or text gets an audiobook of its own, and
the bridges of abridged chapters are spoken. This is how, and how to make the voices say things right.</p>

<p><b>Contents:</b>
<a href="#narrating">Narrating a book</a> ·
<a href="#queue">The queue</a> ·
<a href="#voices">Voices</a> ·
<a href="#settings">Settings for speech</a> ·
<a href="#dictionary">Pronunciation dictionaries</a> ·
<a href="#cleanup">Text made ready for speaking</a> ·
<a href="#prepare">Prepare for TTS</a> ·
<a href="#tips">Tips and troubleshooting</a> ·
<a href="#tech">How it works</a></p>

<h2 id="narrating"><a name="narrating"></a>Narrating a book</h2>
<p><b>Make audiobook…</b> on the page of a book with no audiobook chooses, chapter by chapter:
<b>Abridged</b> narrates the kept sentences and speaks the bridges, <b>Full</b> narrates every sentence (so
the full and the abridged chapter can both be heard), <b>Skip</b> leaves it out. Contents, notes, indexes and
other front and back matter are skipped unless you choose otherwise. Right-click chapters on the book page for
<b>Narrate this chapter</b>, <b>Narrate… abridged</b> and <b>Don't narrate</b>.</p>
<ul>
<li>The <b>narrator</b> voice reads the book, the <b>bridge</b> voice the bridges (Settings → Voices, or a
book's own in Book settings → Voices).</li>
<li>A narrator speaks <b>a paragraph at a time</b> unless that's turned off: better flow, with each sentence's
time found in the pauses. Off, each sentence is spoken on its own and timed exactly.</li>
<li>Every sentence (or paragraph) spoken is kept, so narrating again only speaks what changed: new text, a
new voice, or a dictionary entry for a word in it.</li>
<li><b>Export audiobook…</b> makes files of it: one per chapter, one file, or an M4B with chapter marks.</li>
</ul>

<h2 id="queue"><a name="queue"></a>The queue</h2>
<p>Narrating goes through a queue, so you can keep using AbridgeIt, queue other books, or close it.
<b>Queue &amp; Log</b> in the library header shows it, with the log underneath.</p>
<ul>
<li>Each book is one job; chapters queued for a book that's still waiting join its job. Waiting chapters show
as <i>queued</i> on the book page, which fills in as each is narrated.</li>
<li>Jobs run top to bottom. ▲/▼ reorder, <b>Remove</b> (or Del) takes waiting ones off, <b>Retry</b> runs a
finished or failed one again, <b>Clear finished</b> tidies up. Hover over a failed one's status for the
reason. Double-click a job to open its book.</li>
<li><b>Stop</b> stops after the sentence or paragraph being spoken. The queue is kept when AbridgeIt closes;
<b>Start</b> carries on with the chapters not narrated yet. It doesn't start by itself.</li>
<li>A job reads its book with the narrator voice the book has when the job starts.</li>
<li>A voice that charges (Google) says roughly what it will cost before queueing; what's already spoken is
never paid for again.</li>
</ul>

<h2 id="voices"><a name="voices"></a>Voices</h2>
<p>In Settings → Voices (and Book settings → Voices), <b>Voice from</b> is a <b>named voice</b> or
<b>Set here</b>. Named voices (NarrateIt's conversion settings) hold every option and can be shared: change
one and every voice that uses it changes. <b>Named voices…</b> makes, renames, deletes and changes them.</p>
<table>
<tr><th>Engine</th><td><b>Kokoro (ONNX Runtime)</b>: runs on this computer, the default.<br>
<b>Kokoro (PyTorch)</b>: the same voices through PyTorch; slower on a CPU, but can use a GPU.<br>
<b>Microsoft Edge (online)</b>: 300+ neural voices in over 70 languages, free and fast, but sent over the
internet. <b>Pitch</b> raises or lowers it; blending and the sentence and clause pauses don't apply, and it
takes respellings, not phonemes (see <a href="#dictionary">dictionaries</a>).<br>
<b>Google Chirp 3 HD (online, paid)</b>: Google's most natural studio voices. The first million characters
each month are free, then about $30 per million (a long book is 1–2 million). Needs a Google API key
(Settings → Accounts). Speed 0.25× to 2×; no pitch or blending. Dictionaries work in full: phoneme entries
are sent as IPA.<br>
<b>Google Gemini 2.5 Flash TTS (online, paid)</b>: the same voice names read by Gemini, which takes a
<b>Style</b> in plain words ("a calm, warm documentary narrator"). No speed, and it varies a little from
paragraph to paragraph. Billed by audio length, very roughly $20–40 per million characters.</td></tr>
<tr><th>Phonemizer</th><td>How English becomes sounds before Kokoro reads it. <i>Misaki</i> (the default) is
what Kokoro was trained with: it knows words with two pronunciations (read/read, lead/lead) and says numbers
well. <i>espeak</i> is the older one. Other languages always use espeak.</td></tr>
<tr><th>Voice</th><td>Kokoro names start with a language and a gender letter: <code>a</code> American,
<code>b</code> British, <code>e</code> Spanish, <code>f</code> French, <code>h</code> Hindi, <code>i</code>
Italian, <code>j</code> Japanese, <code>p</code> Brazilian Portuguese, <code>z</code> Mandarin; then
<code>f</code> female, <code>m</code> male. English voices are by far the best; <code>af_heart</code> and
<code>af_bella</code> are good starting points.</td></tr>
<tr><th>Blend with</th><td>Mixes a second voice into the first, by the percentage given.</td></tr>
<tr><th>Speed</th><td>0.5× to 2.0×; 1.0 is natural.</td></tr>
<tr><th>Pauses</th><td><b>Sentence</b> and <b>clause</b>: extra silence after <code>. ! ?</code> and after
<code>, ; :</code> (ONNX engine only). <b>Paragraph</b>: silence after each paragraph.</td></tr>
<tr><th>Trim silence</th><td>Trims the model's own silence where long sentences are split. Best left on.</td></tr>
</table>
<h3>Try it</h3>
<p>In Named voices, type text under <b>Try it</b> and click <b>Play</b> (or Ctrl+Enter). Playing the same
text again is instant. <b>Show phonemes</b> shows the sounds Kokoro would be given, to copy into a dictionary.
<b>Save sample…</b> saves it as <code>wav</code>, <code>mp3</code> or <code>m4a</code> (by default in the
outputs folder's <code>samples</code>), named after the settings: <code>us_adam_spd95_sp25s_cp10s.wav</code>
is American Adam at 0.95× with 0.25 s sentence and 0.10 s clause pauses.</p>

<h2 id="settings"><a name="settings"></a>Settings for speech</h2>
<table>
<tr><th>General</th><td>The <b>outputs folder</b>: where exported audiobooks go by default, and samples in its
<code>samples</code> folder.</td></tr>
<tr><th>Voices → Kokoro &amp; dictionaries</th><td>The Kokoro model and voices files (by default
<code>kokoro-v1.0.onnx</code> and <code>voices-v1.0.bin</code> in AbridgeIt's <code>models</code> folder),
the ONNX Runtime <b>Provider</b> (<i>Default</i> is the CPU; GPU providers appear only with a GPU build of
ONNX Runtime, such as <code>onnxruntime-directml</code>). Dictionaries are kept in the library's
<code>_dictionaries</code> folder, so they move with the library.</td></tr>
<tr><th>Accounts</th><td>The Google API key, kept in Windows Credential Manager, with <b>Test</b>.</td></tr>
</table>
<p>AbridgeIt keeps <code>settings.json</code>, <code>voices.json</code> (named voices) and
<code>narration_queue.json</code> in <code>%APPDATA%\\AbridgeIt</code>.</p>

<h2 id="dictionary"><a name="dictionary"></a>Pronunciation dictionaries</h2>
<p>For names, scientific and foreign words a voice gets wrong, a dictionary says how to say them. It's a
plain text file (UTF-8), one entry per line:</p>
<pre>
# Anything after a # is a comment
Archaeopteryx = /ˌɑɹkiˈɑptəɹɪks/    # exact phonemes
Nguyen = win                        # sounds-like respelling
Ashoka = /əˈʃoʊkə/ | uh SHOH kuh    # phonemes; Edge and Gemini say it their own way
Kimeu = /kɪˈmeɪu/ |! ki MAY oo      # phonemes, and Edge and Gemini say the respelling
</pre>
<ul>
<li><b><code>word = /phonemes/</code></b> gives the exact sounds, between slashes.</li>
<li><b><code>word = respelling</code></b> replaces the word with text that sounds right: often easiest, and
it works with every voice.</li>
<li><b><code>word = /phonemes/ | respelling</code></b> has both: voices that take phonemes use them. Edge
and Gemini can't, and they say the word their own way, which for names they know is usually better than a
respelling. With <b><code>|!</code></b> before it (ticked in <b>Review…</b> and <b>Pronunciations…</b>) they say
the respelling instead: for the words they get wrong.</li>
<li>Matching ignores case and is whole-word only (<code>cat</code> doesn't change <i>category</i>). Entries
can be phrases, and longer ones win over shorter ones.</li>
</ul>
<h3>Engines and dictionaries</h3>
<table>
<tr><th>Kokoro</th><td>Phoneme entries and respellings.</td></tr>
<tr><th>Google Chirp 3 HD</th><td>Phoneme entries (sent as IPA) and respellings.</td></tr>
<tr><th>Microsoft Edge, Gemini TTS</th><td>Respellings only: a phoneme entry is used only if its
respelling is marked (<code>|!</code>); otherwise the voice says the word its own way.</td></tr>
</table>
<p>Phonemes are kept in standard IPA. Entries copied from Kokoro's <b>Show phonemes</b> use Misaki's
shorthand (<code>A</code> for the "ay" in say, <code>I</code> for "eye", <code>O</code> for "oh"…); they
still work everywhere, but right-click a dictionary → <b>Convert Phonemes to Standard IPA</b> rewrites them
(keeping a copy in a <i>backups</i> folder).</p>
<h3>Which dictionaries are used</h3>
<p>The narrator and the bridges each have a list of dictionaries, in order of priority (Settings → Voices),
and a book can have its own (Book settings → Voices). A word's entry in the dictionary nearest the top wins.
A book's own dictionaries (Book settings → Voices → <b>This book's dictionaries</b>) come first in both its
voices. They're in the dictionaries folder like the rest, so any book can use them. <b>Pronunciations…</b> on the
book page saves the words you keep to one: a new dictionary named for the book (“Title - Author”) or one you
have, which becomes the book's first. The <b>Dictionaries</b> window lists what uses each one.</p>
<h3>Making a dictionary</h3>
<p>In the <b>Dictionaries</b> window (Settings → Voices → Kokoro &amp; dictionaries, or <b>Dictionaries…</b>
by a voice's dictionaries):</p>
<ol>
<li><b>New…</b> makes a dictionary in the dictionaries folder. Double-click one to open it in your text
editor.</li>
<li><b>Add Words…</b> adds words to the one selected (below).</li>
<li><b>Review…</b> lists the selected dictionary's words, all ticked. Select one and play it <b>With it</b>
(its entry) or <b>Without it</b>, or <b>Play all</b>; <b>Voice</b> plays them with the voice as it's set or any
named voice, to hear which says them best. Edit an entry in the list, untick the words to take out, and
<b>Save</b>.</li>
</ol>
<h3>Checking a word list</h3>
<p><b>Add Words…</b> (to the dictionary selected; make one with <b>New…</b> first): paste words,
one per line or separated by commas, or <b>Load File…</b>, and <b>Start</b>. Each word is played as it comes
up. If it sounds right, <b>Skip</b> (Alt+S). If not, type how it should sound in <b>Sounds like</b> and press
Enter to hear it, then <b>✓ Accept</b> (Alt+A): it's saved straight away. <b>◀ Back</b> returns to the
previous word; <b>Done</b> stops.</p>
<h3>Combining dictionaries</h3>
<p><b>Combine…</b> makes one dictionary from several, ticked and in order of priority. It keeps only the entry
of each word that's actually used, so it sounds exactly like the old ones used together, and offers to use it
in their place (in the voices and books that use the same ones in the same order), then to move the old ones
to the Recycle Bin if nothing uses them any more.</p>
<h3>Editing a dictionary</h3>
<p><b>Edit…</b> goes through a dictionary's entries, each played as it comes up. <b>Find a word</b> (Ctrl+F)
jumps to one. <b>▶ Play Entry</b> plays it as shown, <b>▶ Without Entry</b> without the dictionary.
<b>✓ Accept</b> saves a change, <b>Skip</b> leaves it, <b>Remove</b> takes the word out (◀ Back and Accept
put it back).</p>
<h3>Phoneme symbols</h3>
<table>
<tr><td><code>ˈ</code> main stress</td><td><code>ˌ</code> secondary stress</td>
<td>(before the stressed syllable's vowel)</td></tr>
<tr><td><code>æ</code> c<b>a</b>t</td><td><code>ɑ</code> f<b>a</b>ther</td><td><code>ɛ</code> b<b>e</b>d</td></tr>
<tr><td><code>ɪ</code> s<b>i</b>t</td><td><code>i</code> s<b>ee</b></td><td><code>ʌ</code> c<b>u</b>p</td></tr>
<tr><td><code>ʊ</code> b<b>oo</b>k</td><td><code>u</code> f<b>oo</b>d</td><td><code>ə</code> <b>a</b>bout</td></tr>
<tr><td><code>ɔ</code> th<b>ou</b>ght</td><td><code>ɜ</code> b<b>i</b>rd</td><td><code>ɚ</code> butt<b>er</b> (US)</td></tr>
<tr><td><code>eɪ</code> d<b>ay</b></td><td><code>aɪ</code> m<b>y</b></td><td><code>oʊ</code> g<b>o</b></td></tr>
<tr><td><code>aʊ</code> n<b>ow</b></td><td><code>ɔɪ</code> b<b>oy</b></td><td><code>ɹ</code> <b>r</b>ed</td></tr>
<tr><td><code>θ</code> <b>th</b>in</td><td><code>ð</code> <b>th</b>is</td><td><code>ʃ</code> <b>sh</b>e</td></tr>
<tr><td><code>ʒ</code> vi<b>s</b>ion</td><td><code>tʃ</code> <b>ch</b>ip</td><td><code>dʒ</code> <b>j</b>am</td></tr>
<tr><td><code>ŋ</code> si<b>ng</b></td><td><code>j</code> <b>y</b>es</td><td><code>ɡ</code> <b>g</b>o</td></tr>
</table>
<p class="tip">Copying from Show phonemes is the surest way to get symbols the model knows. A plain
<code>g</code> becomes <code>ɡ</code> and an apostrophe <code>'</code> the stress mark <code>ˈ</code>.
Standard IPA from a dictionary works: stress marks are moved to just before their vowel, an English
<code>r</code> becomes <code>ɹ</code>, and syllable dots and tie bars are dropped.</p>

<h2 id="cleanup"><a name="cleanup"></a>Text made ready for speaking</h2>
<p>Book text is full of things that read badly aloud. As each sentence is spoken it's rewritten for speech;
what you read stays as written. It's designed for English.</p>
<table>
<tr><th>Removed</th><td>footnote markers and numbered citations (<code>[284]</code>), leftover HTML and
Markdown, soft hyphens, the <code>http://</code> and <code>www.</code> of web addresses</td></tr>
<tr><th>Spelled out</th><td><code>π</code> pi, <code>70°C</code> 70 degrees Celsius, <code>10²</code> 10
squared, <code>7 μm</code> 7 micrometres, <code>±</code> <code>≈</code> <code>×</code> <code>½</code> and
others</td></tr>
<tr><th>Abbreviations</th><td>Mr., Mrs., Dr., Prof., St. (before a name), e.g., i.e., etc., et al., vs.,
and p., pp., No., Fig. before a number</td></tr>
<tr><th>Numbers</th><td>ranges (<code>12-15</code> → 12 to 15), Roman numerals after Chapter, Part, Book and
Act; years, decimals, money and times are said properly</td></tr>
</table>
<p class="tip">Sentences with three or more ALL-CAPS words in a row are read in lower case, so they aren't
spelled out letter by letter.</p>

<h2 id="prepare"><a name="prepare"></a>Prepare for TTS</h2>
<p><b>Prepare for TTS…</b> (in Make audiobook, or right-click a chapter) lists what the voice says
differently from how it's written, and what it says instead:</p>
<table>
<tr><th>Roman numerals</th><td><code>Henry VIII</code> → Henry the Eighth, <code>World War II</code> → World
War Two</td></tr>
<tr><th>Units</th><td><code>11.07 mm</code> → 11.07 millimeters, <code>40 km/h</code>, <code>65 Ma</code> →
65 million years ago</td></tr>
<tr><th>Fractions and slashes</th><td><code>3/4</code> → three quarters, <code>1947/48</code> → 1947 to
48</td></tr>
<tr><th>Symbols</th><td><code>=</code> equals, <code>#3</code> number 3, <code>~40</code> about 40</td></tr>
</table>
<p>The same text with the same suggestion is one row. Untick one to have it said as written, or double-click
to change the words. These are the book's <i>spoken forms</i>: unlike NarrateIt, AbridgeIt doesn't rewrite the
chapter files, so the reader and the export show the text as written, and narrating again re-speaks only the
sentences that change.</p>

<h2 id="tips"><a name="tips"></a>Tips and troubleshooting</h2>
<ul>
<li><b>Speed.</b> On a laptop CPU, narrating takes about as long as the audio lasts.</li>
<li><b>No Kokoro model.</b> Download <code>kokoro-v1.0.onnx</code> and <code>voices-v1.0.bin</code> from the
<a href="https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0">kokoro-onnx releases</a>
into the <code>models</code> folder, or choose them in Settings → Voices → Kokoro &amp; dictionaries.</li>
<li><b>A word is mispronounced.</b> Add it to a <a href="#dictionary">dictionary</a>;
<b>Pronunciations…</b> on the book page finds the words the voice guesses at in the bridges, chapters or
summary, and has the AI fix them.</li>
<li><b>An odd pause.</b> Usually stray punctuation, or the sentence and clause pauses.</li>
<li><b>Sound quality.</b> Kokoro makes 24 kHz mono; a higher bitrate won't improve on the model.</li>
<li><b>Errors</b> are in the log (Queue &amp; Log). Fix the problem and <b>Retry</b>: what's spoken is
kept.</li>
<li><b>ffmpeg</b> must be installed and on the PATH.</li>
</ul>

<h2 id="tech"><a name="tech"></a>How it works</h2>
<pre>
chapter text ─ sentences ─ spoken forms ─ clean-up ─ dictionaries ─ Misaki or espeak-ng ─▶ phonemes
phonemes + voice style ─ Kokoro-82M (ONNX Runtime) ─▶ 24 kHz audio, cached per sentence or paragraph
cached audio ─ pauses, loudness ─▶ the chapter's narration.flac, with each sentence's time
</pre>
<table>
<tr><th>Kokoro-82M</th><td>An 82-million-parameter model based on StyleTTS 2 (Apache 2.0). It turns phonemes
plus a voice "style" vector into 24 kHz audio; blending two voices averages their vectors.</td></tr>
<tr><th>kokoro-onnx</th><td>The model run by Microsoft's ONNX Runtime: fast on a CPU, with no PyTorch
needed.</td></tr>
<tr><th>Misaki</th><td>Kokoro's own text-to-phonemes library: it tags each word's part of speech (so "read"
can be present or past) and asks espeak-ng only about words it doesn't know. Dictionary phonemes reach it in
its <code>[word](/phonemes/)</code> markup, so the words around keep their context.</td></tr>
<tr><th>edge-tts, Google</th><td>The online voices. Failed requests are retried a few times, waiting longer
each time. The Google key is read from Windows Credential Manager through <code>keyring</code>.</td></tr>
</table>
"""


def html(theme_name: str) -> str:
    return f"<style>{css(theme_name)}</style>{GUIDE_HTML}"
