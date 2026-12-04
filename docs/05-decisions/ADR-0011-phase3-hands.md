# ADR-0011 — Phase 3 hands: tool calling, scopes, sandbox, reminders

- **Status:** Accepted; §2, §3, §4 and §6 superseded by ADR-0017 (2026-12-04)
- **Date:** 2026-10-21
- **Deciders:** Claude as project director (Ian can veto any line)
- **Affects:** L3 (ACT loop), L4 (catalog, executors), L7 (grants, scopes), channel API, dashboard. Resolves the L4 sandbox open question for Phase 3.

## Context

Phase 3 gives Jason hands: files, apps, reminders and scripts on Ian's PC, behind the permission model (`permissions-model.md`). The brain is a local 14B model with no native tool-calling server mode enabled. Ian asked specifically for a clock ("I'd love to be able to give him things like a clock").

## Decisions

### 1. How the brain calls tools: a JSON ACT loop

Each deliberate step is an ACT loop. The model returns grammar-constrained JSON:

```json
{"thought": "...", "tool": "fs.list_dir" | ... | "done", "args": {...}, "notes": "..."}
```

L4 runs the tool, and the result goes back as the next message. The loop stops when the model says `done`, or after 6 calls per step, or when the request hits 20 calls (`budgets.tool_calls_per_request`).

- **Why JSON and not llama-server's native tool calls:** the native path depends on chat-template support per model and per build. The challenger model (ADR-0010) must work too, and the benchmark already measures JSON validity at 5/5.
- **Shorter path for plain tool requests:** a `task_tool` request skips PLAN and runs one ACT step, "do what Ian asked". A `task_multi` request plans first, and any of its steps can use tools.
- **Fast path:** it never calls tools. When a message needs one, it escalates with `<escalate reason="needs tools">`, and the router sends obvious tool requests (files, reminders, timers, "open …") straight to deliberate. The `task_tool` exemption in the always-deliberate rule is removed.

### 2. What Jason can touch

Path scopes in `config/policy.toml` accept `~` (Ian's home folder) and `{jason}` (the project folder).

**Allowed (tier ≤ 2 runs without asking):**
- the Jason folder
- `~/Documents`, `~/Desktop`, `~/Downloads`, `~/Pictures`, `~/Videos`, `~/Music`

Anything else asks.

**Denied, even for reading:**
- `.ssh`, `.gnupg`, `.aws`
- `AppData`
- key and wallet files (`*.pem`, `*.key`, `id_rsa*`, `*.kdbx`)
- `.env`

**The Jason folder is read-only to his tools,** except `{jason}/workspace/`. Otherwise he could edit his own code, his policy or his persona around the gate. That's the self-modification hole ADR-0007 closes; this closes it for files.

Paths are resolved to their real absolute form before matching, so a link can't escape a scope. Relative paths are relative to Ian's home folder.

### 3. The catalog

The catalog is a subset of L4 §4.

| Capability | Tier | Effects | Notes |
|---|---|---|---|
| `clock.now` | 0 | none | Also in every prompt ("RIGHT NOW: …"). |
| `fs.list_dir`, `fs.read_file`, `fs.search` | 1 | none | Text files only. Reads are capped at 12,000 characters. |
| `fs.write_file` | 2 | reversible | New files only; refuses to overwrite. |
| `fs.move_to_trash` | 2 | reversible | The Windows Recycle Bin. |
| `clock.set_reminder`, `clock.list_reminders`, `clock.cancel_reminder` | 2 / 1 / 2 | reversible | See §5. |
| `app.open` | 2 | reversible | A file or folder in scope, or an app on `[scopes.apps]`. Executables, scripts and shortcuts are refused. |
| `proc.run_script` | 2 | reversible | Python, sandboxed (§4). |
| `fs.overwrite_file` | 3 | reversible | Asks, unless Ian granted it. The old version goes to `data/backups/` first, so it's undoable. |

Left out for now:
- **`app.screenshot`:** the brain can't see images. It comes back with a vision model.
- **`fs.delete_permanent` and `proc.run_shell`:** the Recycle Bin and the sandbox cover the need.
- **`app.send_keys` and `app.click`:** Phase 5.

### 4. The script sandbox

Scripts run in Jason's portable Python with these layers:
- **Isolation:** `-I`, a fresh scratch folder (`{jason}/workspace/scripts/<id>/`), and a time limit (20 s by default, 120 s at most). Output is capped at 20,000 characters.
- **An audit hook installed before the script runs.** Python's audit hooks can't be removed once added. The hook:
  - refuses any write outside the scratch folder;
  - refuses any read outside the allowed scopes, the scratch folder and Python's own library;
  - blocks sockets, process creation, `ctypes`, and the registry.
- **On Windows, a Job Object** caps memory at 1 GB, allows exactly one process (so no child processes even if the hook were bypassed), and kills everything when the run ends.

**Threat model:** Jason's own mistakes, and a confused model, not a determined attacker writing native exploits. This is the "restricted subprocess" option from the L4 open question. Windows Sandbox and WSL need system-wide installs that break ADR-0009's self-containment.

**Revisit if** a script ever gets past the hook, or Jason needs third-party packages.

### 5. Reminders

- Reminders are stored in `data/reminders.json` and checked every second by the core.
- When one is due, Jason:
  - posts it to the chat and the dashboard (with a browser notification);
  - on Windows, also shows a topmost message box, so it reaches Ian with the dashboard closed.
- Reminders that came due while Jason was off fire at startup, marked as missed.
- Times are local: `"at": "YYYY-MM-DD HH:MM"` or `"HH:MM"` (the next one), or `"in_minutes"`.

### 6. Asking, and remembering the answer

When L7 says `ask`:
- the step suspends (`brain.waiting_for_user`), and the question appears in the chat and as a card on the dashboard;
- Ian answers with buttons (once, this session, always, no), or by typing "yes", "no" or "always" in the chat;
- after 120 s with no answer, it's a no.

Grants live in L7:
- **Standing grants** are saved in `data/grants.json` and listed, revocable, in the dashboard's Tools view. They match the exact capability and scope, and are never offered for tier 4.
- **Session grants** last until Jason restarts.
- **"Once" grants** are consumed on use.

Every decision, answer and grant change is written to the hash-chained audit log.

### 7. Model servers die with the core

The same Job Object mechanism (`l0_runtime/winjob.py`) now holds the llama-server processes with "kill on close". If the core exits in any way, including the console window being closed, Windows stops the model servers too, so they never keep the GPU or their port. At startup the supervisor also stops a model server left over from an older run: it checks a pid file, and confirms the pid is still a llama-server before touching it. Found while testing this phase.

## Consequences

- Phase 3's exit criteria can be checked end to end with the mock model; the dashboard's Tools view shows the catalog, grants, reminders and recent actions.
- Jason's own folder can't be modified by Jason except his workspace.
- `docs/02-layers/L4-action-and-tools.md` §4 stays the catalog source; this ADR records what's built.

## Deferred

- The semantic memory store (L2) moves to Phase 3b, after Ian has used the tools for a while.
- Reading `.docx` and `.pdf` files.
