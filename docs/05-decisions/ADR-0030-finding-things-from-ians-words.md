# ADR-0030: Finding things from Ian's own words — every reading, checked against what's really there

**Status:** Accepted (2026-12-06). Approved by Ian ("build it") from the plan doc https://claude.ai/artifact/5bV8LhGheAfcsvTVmNhodX. Supersedes ADR-0028 §2 (name tiers) and the never-merged ADR-0029 patch.

## Context
Truly 1.0.35, "can you locate the manifest studio backups folder": she decided the words were one exact name, `manifest_studio_backups`, found two parent folders that held part of it, asked Ian to pick, then browsed the same folders over and over. Ian: "take any string of words and find the files even if they are out of order spelled wrong all spaces etc" and "her thinking those words were a folder name exactly with no second guessing or alternative possibilities is fundamental". Case-by-case patches were rejected ("way too specific").

## Decision
1. **Her words are never a name.** Tools take Ian's words; the code works out what they can mean. `fs.find(name=<his words>)`; any file/folder arg that doesn't exist is treated as words, not a path (`locate.py`).
2. **Scoring, not matching** (`l4_action/findwords.py`). Words are split from names (spaces, `_`, `-`, camelCase, letters/digits); filler ("the", "my", "find"…) dropped; "folder"/"file" and types (pdf, song, video…) are soft hints. Each real path is scored on how well *all* the words are covered along it: any order; typos (1–2 letters by length), plurals, shortened words; words said joined or split; words in the folders above (own name 1.0, parent 0.85, then 0.72, 0.6, 0.5). The item's own name must match (a parent never wins by holding part of the words); words in its name Ian didn't say cost a little. Every reading ("one name", "folder inside folder", reordered) is thereby tried at once, and only things that exist can score.
3. **Clear-winner rule** (`decide`): top ≥ 0.72 and ≥ 0.06 ahead → use it; a close rival inside the leader wins (never one step short); a near-tie → she may look inside, else asks Ian naming them; nothing ≥ 0.45 → say where she looked. For changes, removals and app args, a winner below 0.72 is offered, never used.
4. **The map of names** (`l4_action/namemap.py`, `data/namemap.sqlite`): every file/folder name, path, size and date in the places she may look (never contents; off-limits/hidden skipped), built in the background, rebuilt every 30 min (`[find] refresh_s`), touched at once after her own changes, every result re-checked on disk. Lookups use a word index (typos via the vocabulary). Places not yet mapped are walked live with the same scoring. Events `fs.map.built`, `fs.map.failed`.
5. **Goal check** (L3 `_goal_check`): before she finishes a file/folder job, if Ian's own words clearly fit one real thing that neither her reply nor her results reached, she's sent on to it once. Runs only from the map and only where she may already look (never asks, never walks the drive).
6. **No circles**: an identical look isn't re-run in one job (she's shown the first result); after 3 repeats she's told to finish, after 5 the loop ends. A folder Windows can't open gives a plain message.
7. Prompt `turn.md` v3: never turn his words into a name; give fs.find his words.

## Consequences
- Test set `tests/test_find_words.py`: a made-up PC (no real names of Ian's) and 310 messy requests (reordered, misspelled, joined, partial, "X in Y", filler): 310/310 right, none confidently wrong, < 0.02 s each from the map (live walk < 0.3 s on that tree).
- Disk: tens of MB for the map on a big Home folder; measured on Ian's PC after install.
- Searching by meaning (a small embedding model) is deferred until a test shows it's needed, with Ian's OK.
