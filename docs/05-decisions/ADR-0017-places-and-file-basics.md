# ADR-0017 — Places, file basics and the change journal: Truly's tools rebuilt

- **Status:** Accepted; its default places are superseded by ADR-0021 (only her own folder)
- **Date:** 2026-12-04
- **Deciders:** Claude as project director; Ian asked for the rebuild and chose what stays
- **Affects:** L4 (catalog, executors), L7 (decision procedure, grants → places), L3 (ACT prompt, router), channel API, dashboard Tools tab, events. Supersedes ADR-0011 §2, §3, §4 and §6, and the sandbox parts of ADR-0013 (§2). ADR-0013 §3 (protected folders) and §5 (odd paths) carry over unchanged in meaning.

## Context

Ian: "completely rework the truly system from the start, delete those permissions and tools. Start with file basics." The Phase 3 tools couldn't move, rename, make a folder, tidy empty folders or notice a new drive. The permission system spoke in tiers and exact (capability, path) grants: answering "always" to editing one file covered only that file, and Ian had no way to say "this folder, yes" or "that folder, never".

Ian chose (2026-12-04, decision card and "rebuild opening apps"): rebuild reminders, the clock and opening apps on the new system; drop the script sandbox.

## Decision

Permissions are about **places**, actions declare an **effect**, and every change goes in a **journal** that can undo it.

### 1. Places (L7)

A place is a folder or drive with a level: **look** (list, read, search), **change** (also create, edit, copy, move, rename, tidy empty folders) or **off** (never, not even if she asks). A place covers itself and everything inside it. The most specific place covering a path decides.

- Defaults in `config/policy.toml [places]`: Documents, Desktop, Downloads, Pictures, Videos, Music = change; Truly's own folder = look; `{jason}/workspace` = change.
- Ian's choices are in `data/places.json` and win over defaults for the same folder. He sets them in the Tools tab, or by answering **Always** to a question (which gives the folder the level that action needed; for a file, its folder).
- **Off limits** (secrets, `AppData`, key files, `.env`) and **protected folders** (home, the main user folders, drive roots, Truly's folder and workspace can't themselves be moved, renamed or removed) stay in policy, Ian-only, and no place overrides them.
- **Truly's own folder is look-only to her tools except `workspace/`, whatever place Ian adds.** That's in code, not policy: otherwise she could edit her code, policy, persona or `data/places.json` around the gate (non-negotiable 7).
- Apps she may open by name are a list (`[places].apps` plus Ian's additions).

### 2. Effects and the decision procedure

Each capability, and each target of it, has an effect: `look`, `make`, `change` or `remove`. A move checks its source for `change` and its destination for `make`; a copy checks `look` then `make`. Every target must pass. Procedure (permissions-model.md §3): kill switch → built-in (no targets: the clock, her reminders) → off limits / odd paths → her own folder / protected → place is off → **remove always asks** → inside a place with enough level → allow; otherwise ask.

Answers are **Yes, this once**, **Always** (adds the place, app or app action; never offered for remove) and **No**. Session grants and tiers are gone.

### 3. File basics and the journal (L4)

| Capability | Effect | Notes |
|---|---|---|
| `fs.list_drives` | look | Drives with free space and whether she may use them. |
| `fs.list`, `fs.info`, `fs.read`, `fs.search` | look | Text only; reads capped at 12,000 characters. Search matches part of a name. |
| `fs.create_file`, `fs.new_folder`, `fs.copy` | make | Never replace anything. |
| `fs.edit_file` | change | Full text or add to the end; old version saved to `data/backups/`. |
| `fs.move`, `fs.rename` | change | Never replace anything; rename takes a plain name. |
| `fs.remove_empty_folder` | change | Refuses unless the folder is empty. |
| `fs.recycle` | remove | Windows Recycle Bin; always asks. |
| `fs.recent_changes`, `fs.undo` | look / change | The journal. |

`data/journal.ndjson` records every change with how to take it back: moves and renames move back, edits restore the saved version, new files and copies are **set aside** in `workspace/undone/` (never deleted, and left alone if Ian changed them since), new folders are removed if still empty, removed empty folders come back. Undo goes through the same permission check. Nothing in L4 deletes a file.

### 4. Drives

A watcher checks every 5 s (`[drives].check_every_s`). A new drive raises `fs.drive.added` and Truly says so in the chat: she won't look in it until Ian gives it a level. Network drives are listed but never touched (their real path is a network path, refused by ADR-0009/ADR-0013 §5).

### 5. Kept, rebuilt: clock, reminders, opening things

`clock.*` keep their behaviour (ADR-0011 §5). `app.open` becomes `pc.open`: a file or folder needs `look` on it; an app name needs the apps list or Ian's yes. Programs and scripts are still never opened.

### 6. Removed

`proc.run_script` and its sandbox (`sandbox.py`, `sandbox_boot.py`). App connections (ADR-0018) cover "make another program do it", and the sandbox was the riskiest code to keep safe. Git history keeps it.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep tiers, add move/rename | Doesn't fix "always" covering one file, or let Ian say "never" for a folder. |
| Delete for real, with an undo window | Ian's standing rule is never to delete; the Recycle Bin and setting aside cover it. |
| Ask before every change | Trains reflexive yes (permissions-model.md §8). Undo makes changes inside a chosen place cheap to reverse. |

## Consequences

- Old `data/grants.json` is ignored (not deleted). Ian re-answers once per folder, and the answer now covers the folder.
- `config/policy.toml` is version 2. Truly.exe moves an older policy file to `old-source/config-backups/` and writes the new one.
- Events: `policy.grant.*` replaced by `policy.place.changed`; new `fs.drive.added`, `fs.drive.removed`, `fs.change.undone`; `tool.permission.query`, `policy.decision` and `tool.permitted` carry effects and rules instead of tiers.
- Base prompt v8, plan v3, act v2. The benchmark character check must be run on Ian's PC.

## Revisit when

Ian finds himself answering the same question in different folders (consider a broader "always"), or a move/undo ever loses a file.
