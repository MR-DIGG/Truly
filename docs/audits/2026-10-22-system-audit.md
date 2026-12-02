# System audit — 2026-10-22

Auditor: Claude (project director), reviewing the whole folder as a new senior developer. Decisions: ADR-0013. Tests: `tests/test_audit_fixes.py`.

**Result:** 14 findings: 1 critical, 3 high, 5 medium, 5 low. 13 are fixed and tested. L5 (version control) is a recommendation only. The suite is at 122 tests, all passing, plus 2 that need the real voice models.

## Findings

| ID | Severity | Finding | Where | Status |
|---|---|---|---|---|
| C1 | Critical | Any website could send commands to the chat API and the dashboard (no Origin, Host or Content-Type check) | `channels.py`, `jason_observe/api.py` | Fixed |
| H1 | High | Sandbox escapes: a racing thread skipped the audit hook; `sqlite3` wrote files anywhere | `l4_action/sandbox_boot.py` | Fixed |
| H2 | High | Whole Documents/Desktop/Downloads could be binned without asking; items too big for the bin were deleted for good, silently | `l7_governance`, `l4_action/tools.py` | Fixed |
| H3 | High | Every message reached the model twice | `l2_memory` recall | Fixed |
| M1 | Medium | A crashing model was re-reported every 5 s forever; the restart count never reset | `l0_runtime/models.py` | Fixed |
| M2 | Medium | Lists and code were flattened into one paragraph | `l5_expression/shaper.py`, dashboard | Fixed |
| M3 | Medium | Two persona edits close together: the second erased the first | `l5_expression/persona.py` | Fixed |
| M4 | Medium | The 10 GB `data/` cap (ADR-0009 §6) wasn't enforced | L6 | Fixed |
| M5 | Medium | `.env::$DATA` got past the deny list; `\\server\share` paths could reach the network; the `app.open` blocklist was incomplete | `l7_governance`, `tools.py` | Fixed |
| L1 | Low | A critique check with no name crashed the request | `l3_brain` | Fixed |
| L2 | Low | Bad query values crashed a handler; bodies had no size cap | `channels.py`, `api.py` | Fixed |
| L3 | Low | The offline guard didn't cover UDP `sendto` | `l0_runtime/egress.py` | Fixed |
| L4 | Low | Model log files were never closed | `l0_runtime/models.py` | Fixed |
| L5 | Low | The folder isn't under version control, though CLAUDE.md asks for one commit per component | project root | Recommendation |

## How the serious ones were found and proved

- **C1.** Reading `do_POST`: it parsed any body as JSON whatever its Content-Type, and CORS was the only check. CORS hides the response from a foreign page, but the request still runs. A `no-cors` `text/plain` POST from any site therefore reached `/v1/say`, `/v1/answer` (answer a pending question "Always"), `/v1/voice/choose` and observe's `/api/control/kill`. No `Host` check also left both servers open to DNS rebinding, which exposes history, audit and traces.
- **H1.** Reproduced by running scripts through `run_sandboxed`. Four threads calling `os.listdir` while a fifth tried `open("…/outside/race.txt", "w")` got a write through, because the hook's re-entrancy flag was one shared list. `sqlite3.connect()` and `ATTACH DATABASE` created two `.db` files outside scratch; sqlite raises no `open` audit event. Scripts are tier 2 and run without asking, so either escape needed no approval.
- **H2.** `~/Documents/**` also matches `~/Documents` itself (by design, for listing). `fs.move_to_trash` is tier 2, and `SHFileOperationW` was called with `FOF_NOCONFIRMATION`, which turns "too big to recycle" into a silent permanent delete.
- **H3.** Captured from a mock-server run: `[user: morning, assistant: …, user: what time is it in tokyo?, user: what time is it in tokyo?]`. The brain adds the user turn to memory before recall, and recall returned it as working memory.

## Fixes

ADR-0013 §1–§10 has the full design. In short:

- **Local guard.** Host must be loopback on the server's port. A browser POST or WebSocket must carry the dashboard's Origin. Chat POSTs must be JSON, and bodies are capped at 1 MB.
- **Sandbox.** The re-entrancy guard is per thread. `sqlite3` and audited `_winapi` calls are blocked. UNC paths are refused before `realpath`.
- **Protected folders.** A `protected` list in `policy.toml` is never binned. Binning a folder asks (tier 3). `FOF_WANTNUKEWARNING` is set.
- **Recall** skips the request being answered.
- **Supervisor.** Gives up once and loudly after 3 restarts, resets after 10 healthy minutes, and closes its logs.
- **Shaper.** Keeps each sentence's preceding whitespace. Deltas carry `sep`; the dashboard uses it and `white-space: pre-wrap`.
- **PersonaGate** runs one edit at a time.
- **Retention.** An L6 job measures `data/`, warns at 80%, and prunes oldest-first above the cap: event logs, stored events, artifacts, then backups older than 30 days. Memory, audit, grants and persona are never pruned.
- **L7 step 2** refuses network and device paths and NTFS streams. The `app.open` blocklist is larger.
- **Small guards:** `sendto` guard, `.get()` on critique checks, clamped query values.

## Verification

- `python -m unittest discover -s tests`: 122 tests pass (93 before, 29 new) and 2 are skipped (they need the real voice models). Run on Python 3.12 on Linux. Windows-only paths (Job Objects, the Recycle Bin call, `os.startfile`) aren't exercised there, so run `run-tests.cmd` on the PC as well.
- `tools/gen_types.py --check` is clean after adding the two new event types.
- `tools/build_dashboard.py`: the compiled JS was first checked to be byte-identical to a fresh build of the old source. Only the intended lines changed.
- Re-ran the H1 and H3 reproductions after the fixes: no file outside scratch, and the message appears once.

## Not done, and why

- **L5, version control.** Recommended: `git init` with a `.gitignore` for `models/`, `runtime/`, `data/`, `_to_delete/`. This session's access to the folder can't delete files, and git needs to delete its own lock files, so it's left for Ian or a session with delete access.
- **An OS-level sandbox** (restricted token or AppContainer). The audit-hook sandbox, now fixed, matches the Phase 3 design. ADR-0013 "Revisit when" says when to move.
- **Artifact dedup.** Every stored prompt ends with the clock line, so identical prompts never dedupe. Retention now bounds the growth. Dropping the clock from stored prompts is the follow-up if the cap is hit often.
