# Alignment test: The Collision (Introduction + Chapter 1)

Machine: i7-8550U, no GPU. Audio: 12.3 min (Introduction) and 30.3 min (Chapter 1).

The main measure is **boundaries in a pause**: of all the cut points between two sentences, the share that land inside the narrator's real pause, found from the audio's loudness. This matters most for clean joins.

| Method | Speed (× realtime) | Intro: in pause | Ch 1: in pause | Ch 1: sentences untimed |
|---|---|---|---|---|
| Whisper base.en + word matching | 5.8–6.7 | 93.7% | 94.5% | 2 |
| Whisper tiny.en + word matching | 12.5–18.5 | 97.9% | 96.0% | 4 |
| easyaligner (wav2vec2-base-960h) | 2.2–2.8 | 99.3% | 99.5% | 0 |

- **Agreement:** tiny.en and easyaligner chose the same pause at 139 of 142 boundaries in the Introduction and 362 of 386 in Chapter 1. Where they differ, easyaligner is in a pause and Whisper isn't, apart from sentence-splitter mistakes ("No. 1", "John A. Van de Walle"), where no pause exists.
- **Smaller Whisper times better:** tiny.en beats base.en on timing. Its transcript is less accurate, but the matching makes up for it.
- **Untimed sentences:** Whisper leaves one-word sentences it heard differently ("ChatGPT." → "chat GPT") without timing. The fix: take their timing from the neighbouring sentences.

## easyaligner problems found

1. **Windows encoding bug:** it reads its own JSON with the Windows default encoding, so it needs `PYTHONUTF8=1`.
2. **Silent stop:** it stops without an error at the first segment that starts with punctuation (`—sam altman`) or contains no words (`. . .`). Fixed by trimming each sentence span to start at its first letter or digit.
3. **Deprecated dependency:** it uses torchaudio's `forced_align`, which is deprecated and removed in torch 2.9, so torch is pinned below 2.9.
4. **Speed:** 2.2× realtime on this CPU, about 3 h for a whole 6¾-hour book.

## Recommendation: a hybrid

1. Whisper **tiny.en** over the chapter (about 1.5 min per 30 min of audio) to locate sentences and catch mismatches.
2. AI abridgment plan; only the **cut points** need precise timing, usually 10–20 per chapter.
3. Forced alignment (wav2vec2 CTC) on a ~20 s window around each cut, using the known text. Precise, and only a few minutes per chapter.
4. Snap each cut into the pause, keeping ≤0.3 s of it on each side, with 15 ms fades.

Step 3 can call torchaudio/wav2vec2 directly rather than through easyaligner, which would avoid problems 1–2.

## Text prep lessons

- **Footnotes:** remove footnote numbers stuck to words (`altman1`, `mind.”2`) before aligning.
- **Splitter:** give it abbreviations it misses ("No.", initials like "John A.") and fold `. . .` fragments into the sentence before.
- **Headings:** are their own paragraph and are read aloud.
