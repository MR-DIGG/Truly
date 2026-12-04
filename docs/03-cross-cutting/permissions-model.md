# Permissions Model (v2, ADR-0017)

How Truly gets access to things on Ian's PC, and how that access stays bounded. Owned by L7 (policy and places), enforced by L4 (every action), shown by L6 (the Tools tab). Version 1 (tiers and exact grants, ADR-0011) was replaced on 2026-12-04.

## 1. Vocabulary

- **Capability**: a named thing Truly can do (`fs.move`), declared in L4's catalog, or an action of a connected app (`spark_catcher.capture_idea`, ADR-0018).
- **Effect**: what an action does to its target: `look`, `make` (adds, touches nothing existing), `change` (alters or moves something existing; undoable), `remove` (the Recycle Bin, or an app's delete).
- **Target**: what the permission check looks at: a path, an app name, or a connected-app action. A move has two targets (its source for `change`, its destination for `make`).
- **Place**: a folder or drive with a level: `look`, `change` or `off`. Covers itself and everything inside. The most specific place decides.
- **Decision**: `allow`, `deny` or `ask`.

## 2. What's allowed without asking

| Where | Look | Make / change | Remove |
|---|---|---|---|
| A `change` place (default: Documents, Desktop, Downloads, Pictures, Videos, Music, Truly's workspace) | yes | yes (journaled, undoable) | asks |
| A `look` place (default: Truly's own folder) | yes | asks | asks |
| An `off` place | never | never | never |
| Anywhere else | asks | asks | asks |
| Off limits (`.ssh`, `AppData`, key files, `.env`…) | never | never | never |
| Truly's own folder outside `workspace/` | (by place) | never, whatever place covers it | never |
| Protected folders themselves (home, main folders, drive roots, Truly's folder) | (by place) | can't be moved or renamed | never |
| Apps by name | on the apps list | | |
| A connected app (when Ian has turned it on) | yes | make yes; change asks until "Always" | asks |

## 3. Decision procedure

`Governance.decide(capability, targets)`, every target must pass; the first deny wins, then the first ask:

1. **Kill switch** → deny.
2. **No targets** (the clock, her reminders, her own persona and voice which have their own gates) → allow (`built_in`).
3. **Odd paths** (network, device, NTFS streams) and **off limits** → deny.
4. **Her own folder** for make/change/remove (except `workspace/`), **protected folders** for change/remove → deny.
5. **Place is off** → deny.
6. **Remove** → ask, with no "Always".
7. **Inside a place with enough level** (look needs look or change; make and change need change), **app on the list**, **connected app on and the action allowed** → allow.
8. Otherwise → ask, offering "Always" for the folder (a file's own folder), the app, or the app action.

Budget (`tool_calls_per_request`) is checked before the decision. Every decision is a `policy.decision` event with its rule and reason.

## 4. The ask

The question is a template (L4 §9): what, where, why she needs to ask, whether it's undoable, and the goal of the step. It shows in the chat and on the dashboard. Answers: **Yes, this once**; **Always** (worded for what it adds: "Yes, and let her change things in Taxes from now on"); **No**. Typing "yes", "always" or "no" in the chat works too. No answer in 120 s is a no. The step is suspended while waiting (`brain.waiting_for_user`).

"Always" adds a place to `data/places.json`, an app to the apps list, or an app action to "Just does it", and emits `policy.place.changed`. Ian changes or removes any of them in the Tools tab.

## 5. Undo

Every make and change goes in `data/journal.ndjson` with how to reverse it (ADR-0017 §3). `fs.undo` and the Tools tab's Undo buttons reverse one change at a time, through the same permission check. Nothing in L4 deletes a file: undoing a new file sets it aside in `workspace/undone/`.

## 6. Audit

Every ask, answer, allow, deny, place change and connection switch lands in L7's hash-chained audit log (`data/audit/audit.ndjson`), independent of the event log. No capability executes without an audit pre-record.

## 7. Open questions

- **[TBD]** Places with an expiry ("change things here this week").
- **[TBD]** "Show me everything she touched today": the journal and audit log hold it; the Tools tab shows the latest only.
- **[RISK]** Confirmation fatigue. "Always" now covers a folder, which should cut repeat questions; watch `tool.confirm.needed` frequency.
