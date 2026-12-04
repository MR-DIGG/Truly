# ADR-0013 — Audit hardening: local request guard, sandbox fixes, protected folders, data retention

- **Status:** Accepted; the sandbox parts superseded by ADR-0017 (the sandbox was removed, 2026-12-04)
- **Date:** 2026-10-22
- **Deciders:** Claude as project director (Ian can veto any line)
- **Affects:** L0 (channel and observe servers, EgressGuard, ModelSupervisor), L2 (recall), L4 (sandbox, Recycle Bin, app.open), L5 (Shaper, PersonaGate), L6 (retention, dashboard), L7 (decide: protected folders, odd paths), `config/policy.toml`, `schema/events.schema.json`. Findings are in `docs/audits/2026-10-22-system-audit.md`.

## Context

A full audit of the code against the docs found one critical, three high, five medium and five low issues. The serious ones:
- Any web page in Ian's browser could send commands to the chat API and the dashboard, because both accepted POSTs from any origin and any `Host`.
- The script sandbox could be escaped with a second thread or with `sqlite3`. Both were reproduced.
- Jason could move Ian's whole Documents folder to the Recycle Bin without asking. Windows would also permanently delete anything too big for the bin, with no prompt.
- Every message reached the model twice.
- ADR-0009 §6 promises a 10 GB cap on `data/` with a warning at 80%, but nothing enforced it.

## Decision

Fix each finding in the layer that owns it, with a regression test (`tests/test_audit_fixes.py`).

1. **Local request guard** (`l0_runtime/localguard.py`), used by the channel (7342) and observe (7341):
   - the `Host` header must be `127.0.0.1`, `localhost` or `[::1]` on the server's own port (stops DNS rebinding);
   - a POST or WebSocket upgrade carrying an `Origin` must come from the dashboard;
   - channel POSTs must be `application/json`, which a foreign page can't send without a preflight that is refused;
   - bodies are capped at 1 MB.
   Clients with no `Origin` (the terminal chat, tests) keep working.
2. **Sandbox:**
   - the audit hook's re-entrancy flag is per thread;
   - `sqlite3` is blocked (import and events), and so is every audited `_winapi.*` call;
   - network paths are refused before `realpath` can touch them.
3. **Protected folders:**
   - `[scopes.paths] protected` in `policy.toml` lists the home folder, the main user folders, the Jason folder, its workspace and drive roots, matched as exact paths. These are never binned, whatever grant exists.
   - Binning any folder is treated as tier 3, so it always asks.
   - The Recycle Bin call adds `FOF_WANTNUKEWARNING`, so Windows asks instead of deleting for good.
4. **Recall** leaves out the request being answered. The brain adds Ian's message itself, so it appears once.
5. **Odd Windows paths** are refused at L7 step 2:
   - network and device paths (`//server/…`, `\\?\…`); `canon()` no longer resolves them, because resolving one would reach the network;
   - NTFS streams (any `:` after the drive letter).
   The `app.open` blocklist grows to cover more types that run, install or mount something.
6. **ModelSupervisor:**
   - the restart count resets after 10 healthy minutes;
   - after 3 restarts in a row the role is reported failed once (`level=error`) and is no longer watched;
   - log handles are closed on restart and stop.
7. **Line breaks survive the Shaper:**
   - each sentence carries the whitespace before it (`""`, `" "`, `"\n"`, `"\n\n"`);
   - hub `delta` messages gain a `sep` field, and the dashboard joins on it and shows the reply with `white-space: pre-wrap`;
   - closing quotes and brackets now stay with their sentence.
8. **PersonaGate** checks and applies one edit at a time.
9. **Retention** (`observe/jason_observe/retention.py`, in the L6 process). Every 10 minutes it publishes `observe.data.usage`, at `warn` level from 80% of `runtime.data_cap_gb`. Above the cap it frees space, oldest first, down to 90%:
   1. event log files already fully read (never the newest);
   2. the oldest 10% of stored events and traces at a time, then VACUUM;
   3. artifacts older than the oldest stored event;
   4. backups older than 30 days.
   It then publishes `observe.retention.pruned`. Memory, the audit log, grants, reminders and persona history are never pruned. The dashboard header shows "Data X of 10 GB".
10. **Small guards:**
    - `EgressGuard` also covers UDP `sendto`;
    - a critique check without a name no longer crashes the request;
    - bad query values are clamped.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| A secret token for the channel, passed to the dashboard | Strong against any web page | The token has to reach the dashboard page, which another page can't read anyway. More moving parts for the CLI | Origin, Host and JSON checks close the same holes with no shared secret |
| Run the sandbox under a restricted Windows token or AppContainer | A real OS boundary, not a Python audit hook | Lots of Win32 code that can't be tested from the build machine | Deferred. The audit-hook sandbox, now fixed, plus the Job Object is the Phase 3 design (ADR-0011 §4). See "Revisit when" |
| Prune `data/` by age instead of by size | Predictable | The real constraint is the nearly full drive, not age | ADR-0009 §6 already sets a size cap |
| Ask before every Recycle Bin move | Simplest | Nags about single files, which can be restored | A folder is the risky case, so only folders ask |

## Consequences

- Another web page can no longer reach Jason. The dashboard and `python -m jason.chat` work as before.
- Binning a folder now always asks. `tests/test_tools.py` was updated to answer that question.
- Scripts can't use `sqlite3`. A script that needs a database can read CSV or JSON instead.
- `data/` stays under its cap without Ian doing anything. Old traces disappear from the dashboard first.
- New events: `observe.data.usage`, `observe.retention.pruned`. The hub `delta` message gains `sep`.

## Revisit when

- The sandbox needs to run code Ian didn't ask for, such as scheduled scripts. Then move to an OS-level boundary (restricted token or AppContainer) rather than the audit hook.
- `data/` hits its cap often. Then add artifact dedup, for example by dropping the clock line from stored prompts, before raising the cap.
