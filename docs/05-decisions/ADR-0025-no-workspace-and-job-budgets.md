# ADR-0025: No workspace; action budgets per kind of work; she waits for Ian's answers

**Status:** Accepted (2026-12-06). Supersedes the workspace part of ADR-0017 §1 and ADR-0021. Its budgets now count only actions that didn't work, per ADR-0032.

## Context
After the 2026-12-06 failures (ADR-0024), Ian: "6 steps FOR EVERYTHING? … It takes her 5 just to open an app. Why did she look in her workspace at all? She doesn't even need a workspace. Also I'm going to need her to not just give up when she asks permission." Then: "Fuck the workspace entirely. … not just up the tries but separate them by task. She should get 50 tries to look for files if she is doing it one folder at a time."

## Decision
1. **No workspace.** Truly's own folder is look-only, with no writable corner. `{jason}/workspace` is gone from the policy's places and protected folders. When Ian doesn't say where to make something, she asks him. Undo's set-aside files go to `data/undone/` (written by the undo handler itself, never by a tool she can aim). On Ian's PC, the old workspace folder is moved to `old-source/workspace-2026-12-06/`, never deleted.
2. **Budgets per kind of work, per job** (`policy.toml [budgets]`, version 4): looking 60 (list, read, search, info), changing 40 (make, edit, copy, move, rename), removing 25 (each still asks), apps 40 (connected app actions and opening apps), other 15 (clock, reminders, listening), and 150 in all as a backstop. Using up one kind doesn't touch the others. The old per-step cap (6) is now only a backstop of 150. When a kind runs out, she's told to do the other parts and say plainly what she didn't get to.
3. **She waits for Ian.** A permission question waits up to an hour (`ask_timeout_s = 3600`) and the job carries on after his answer. Time spent waiting doesn't count against her working time (`hard_request_ms` = 10 minutes of her own work). If he says no, she skips that part and carries on with the rest instead of stopping.

## Consequences
- Long jobs can take minutes; each action is a model call. The 10-minute working-time cap still bounds a runaway job, and Ian can stop her.
- Anything Truly makes now needs a place Ian chose (or his yes when she asks).
- policy.toml v4: Truly.exe moves the old v3 file to old-source/config-backups/ on first start.
