# ADR-0027: One mind, one path — every message gets her tools, one honest check, no trimming

**Status:** Accepted (2026-12-06). Supersedes the two-speed part of ADR-0003 (fast path vs deliberate path) and the planner/critique loop of L3. Keeps ADR-0024, ADR-0025 and ADR-0026. Changes two voice-contract §2 hard rules (`length_ceiling`, `no_repeat` shaper backstop), which are Ian-only: Ian approved this in the thread on 2026-12-06 ("yes what would that do", answering the audit's recommendation).

## Context
Ian, after more failed runs: "whatever quick chat mode is is something that you designed… what other random structures are in place that might fuck something up". The audit found the hidden structures that kept tripping her:
- a **router** (a second small model plus regexes) that decided whether a message got tools at all; anything it sent to the fast path could only talk, so it claimed actions;
- an **escalate tag** and a **planner** step between her and her tools;
- a **model critique** that could ship a draft that failed its own fact check, and whose revise notes pushed toward claiming success;
- the **shaper's length ceilings** and **no_repeat** rule, which cut her replies after she wrote them;
- a small per-step tool cap.

Qwen3-14B picks tools well (tool-selection F1 0.971); the structure around it was the problem, so the model stays.

## Decision
1. **One path.** Every message runs one loop (`Brain._turn`, prompt `turn.md` v1): each turn is JSON `{thought, tool, args, reply}`. She calls tools as many times as the job's budgets allow (ADR-0025) and finishes with `tool: "done"` and her reply. Small talk is just a turn with no tools.
2. **No router model call, no planner, no critique, no escalate tag.** `router.route` still labels the request class with cheap regexes, for events and memory only; it decides nothing. The router model is no longer loaded (`models.load_installed` loads only the brain).
3. **One honest check, in code.** Before sending, the reply goes through `unbacked_claims` (ADR-0024). If it claims something no tool did, she gets one nudge to fix it; if it still does, the reply becomes `what_happened` (a plain account of what her tools did and didn't do).
4. **No trimming.** `shaper.CEILINGS` is empty and the no_repeat backstop is gone. The shaper still applies the other hard rules (no corporate filler, no emoji unless Ian uses them, etc.).
5. **She remembers what she found.** The last hour's tool results (up to 20) go into every turn's prompt.
6. Kept as they were: permissions and asks, the undo journal, budgets, voice and persona tags (now read from the finished reply), and the persona gate.

## Consequences
- Replies appear once she's finished, not word by word: small talk starts about 1–2 seconds later. Accepted for honesty.
- One fewer model in memory (the router used ~2 GB of RAM on the CPU).
- Long replies are possible again; if she rambles, that's fixed in the prompt or persona, not by cutting.
- The Phase 2 benchmark now checks one-path replies; its character check must be re-run on Ian's PC after this change.
