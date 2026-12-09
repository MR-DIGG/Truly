# ADR-0032 — Long jobs keep going

- **Status:** Accepted
- **Date:** 2026-12-08
- **Deciders:** Ian (what: "I want her to keep going"), Claude (how)
- **Affects:** L3 (`Brain._turn`, `JobContext`, `prompts/turn.md` v4), L4 (`clock.wait`, `inbox.py`, budgets),
  connections (notices, `pending`, idle close), policy.toml v5, contract 1.2, event `connection.notified` (`shown`).
  Changes ADR-0025 §budgets and the 10-minute bound; keeps ADR-0024 (window notes stay off per app).

## Context

Ian: "truly got stuck on a task that took longer than she could handle, I want her to keep going."

Her event log on his PC (2026-12-08) showed the job: transcribe every raw recording in a project (225 files) with a
connected transcriber app. What happened, five times over:
- **She ended the job while the app was still working.** A longer recording comes back "Started transcribing …";
  she replied "I'll wait for it to notify when it's done" and the job ended. Nothing ever brought her back.
- **The app's "done" notice was dropped.** Notes from that app were off in Ian's window (ADR-0024), and off meant
  Truly herself never heard it either.
- **Every "keep going" started over** from the first file, re-did the three short ones, and stopped at the same long one.
- **Her context was nearly full before she started.** The prompt (rules, tools, connected apps, memory) was ~11,000 of
  the brain's 16,384 tokens, and each step added ~270 more. A real 225-file job would have hit the wall after about 15
  steps; llama-server refuses that request and she said "I can't reach my model".
- **Hidden caps waiting further on:** 10 minutes of work per job, 40 app actions, 150 actions in all, 150 steps.
- **The idle closer asked the app to quit 15 s after she started it** (its idle clock started at 0 while it was
  still starting up).

## Decision

1. **Waiting is part of the job.** New built-in `clock.wait` (look, no target): wait up to 60 minutes for an app to
   finish; wakes early on that app's notice, or when Ian writes or presses stop. Waiting doesn't count as her working
   time. The tool says what arrived.
2. **Truly always hears back.** App notices go to an inbox for her jobs whenever the connection is on. Ian's "Let it
   send notes" switch now only decides whether the note also shows in his window. `connection.notified` is always
   published, with `shown`.
3. **She doesn't stop while an app works for her.** An app action that answers `"pending": true` (contract 1.2), or
   whose summary reads like started / queued / N% done, marks that app as working. If she says "done" while one is
   working, the code sends her back once per bit of progress: wait for it, check, carry on.
4. **No cut-offs for work that's getting somewhere.**
   - No step cap and no time limit by default (`hard_request_ms = 0`; Ian can set one).
   - Budgets count only actions that **didn't work** (failed or refused), per kind as before. Actions that work never
     use them up.
   - What still ends a job: she says she's done (after the checks), Ian presses stop, or she's stuck: 12 steps in a
     row that got nowhere (failed, refused or repeated), 6 repeated looks, or a budget of failures used up. Each ends
     with the honest what-happened reply.
5. **The job fits in her context, however long it runs** (`JobContext`). The newest steps go in full; older ones fold
   into a one-line-each log ("SO FAR IN THIS JOB") added to Ian's message; when even that is too long, the oldest
   lines are counted, not shown. Room is worked out from the model's own context size and token counts, folded in
   chunks so the prompt cache keeps working. If llama-server still says it's too long, she folds tighter and retries.
6. **Repeats.** A connected app's answers (and the clock) change on their own, so asking an app's status again is
   never blocked as a repeat; after a wait, earlier looks count as out of date.
7. **Idle close.** An app's idle clock starts before Truly starts it, and an app doing work she started isn't asked to
   close (until its notice, or 6 hours).

## Consequences

- One long job holds her until it's done. Ian's new messages wake her from a wait (she sees what he said) and are
  answered when the job ends; the stop button still stops it at once.
- `turn.md` v4 drops the "about 60 looks, 40 app actions" line. The benchmark's character check must be re-run on
  Ian's PC.
- `policy.toml` v5: Truly.exe moves the old one to `old-source/config-backups/` (Ian's v4 was the shipped file).
- Apps that don't send notices still work: she waits, then checks the app's status herself.

## Alternatives considered

- **Bigger context window (32k).** Helps but doesn't end the problem (a 225-file job still overflows) and costs about
  2.5 GB more VRAM next to the GPU voice. Not without a measurement on his PC.
- **Raising the caps.** Moves the wall instead of removing it; Ian dislikes small limits and hidden cut-offs.
- **A background "job runner" separate from her conversation.** More structure Ian distrusts (ADR-0027); the one loop
  can do it once it can wait and keep its context small.
