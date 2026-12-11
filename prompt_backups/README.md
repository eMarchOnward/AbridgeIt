# Prompt backups

Copies of the source files that hold AbridgeIt's prompts to Claude, kept before the prompts change, so an older
prompt can be fished out and compared or put back. Each folder is named for the date and what came next.

| File | Prompts |
|---|---|
| `planner.py` | `PROMPT`: one chapter's abridgment (which sentences to keep, the bridges) |
| `styles.py` | The style rules (Faithful, Balanced, Condensed) and the book-type sections the abridgment prompts are filled with |
| `bookpass.py` | `PROMPT`: the whole-book pass (Propose targets) |
| `summary.py` | `NOTES_PROMPT`, `OUTLINE_PROMPT`, `CONCEPT_PROMPT`, `BRIEF_PROMPT`: a nonfiction summary |
| `glossary.py` | `PROMPT`, `MERGE_PROMPT`: the summary's people, places and terms |
| `summary_style.py` | `GUIDE_PROMPT`: the summary's style guide |
| `recap.py` | `PART_PROMPT`, `RECAP_PROMPT`: a novel's recap |
| `bridge_words.py` | `PROMPT`: pronunciations for the bridge voice |

- `2026-12-06 last commit 2f7314b`: as last committed (before the glossary, so it has no `glossary.py`).
- `2026-12-08 before book types`: the glossary and the name rules for summaries and bridges, before the
  nonfiction book types (General, Ideas and argument, Narrative history and biography, Memoir and essays,
  Practical and self-help) were added.

Each book also keeps the prompts its own abridgments and summary were made with (see the README's
"Prompts used").
