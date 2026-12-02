# 04 — Roadmap

Phased build plan. Each phase has an **exit criterion** that can be checked, not felt. Phases are sequential by default; items marked ∥ can run in parallel with the previous phase's tail.

The ordering principle: **build the window before the brain.** The event model and dashboard come first and are fed synthetic events, so that when the brain arrives, every step is already visible.

---

## Phase 0 — Design — **closed 2026-10-21**

**Goal:** Enough shared architecture that implementation can proceed without re-deciding fundamentals.

Deliverables:
- [x] Layer stack and request lifecycle (`01-system-architecture.md`)
- [x] Per-layer specs L0–L7
- [x] Event & trace model, permissions model, latency budget, data contracts
- [x] ADRs 0001–0004
- [x] `voice-contract.md` v1.0 — persona, 8 hard rules with patterns, 8 soft rules, 30 pairs, system utterances, lint spec.
- [x] Blocking open questions resolved — ADR-0005 (Python core + TS dashboard, NDJSON log) and ADR-0006 (small SPA + DAG layout lib) accepted 2026-10-21.
- [x] `events.schema.json` — machine-readable event registry (first Phase 1 artifact, delivered early).
- [x] `docs/08-phase1-kickoff.md` — repo layout and build order for Phase 1.

**Exit criterion:** Every item in `00-vision-and-principles.md` §"Success criteria for the design phase" is checked, and the three blocking open questions have accepted ADRs.

---

## Phase 1 — Spine and Window — **built 2026-10-21; exit check pending on Ian's PC**

Includes from ADR-0009: `HardwareProbe`, `EgressGuard`, `ModelSupervisor` skeleton (no models loaded yet), and the self-contained folder layout.

**Goal:** The event bus, the event schema registry, the observability backend, and a dashboard that can draw a process-brain trace — all driven by a **synthetic event generator** that fakes a brain.

Build:
- L0: `Host`, `ConfigLoader`, `SecretStore`, `EventBus`, `EventLog` (NDJSON), `IdGen`.
- Event schema registry (`events.schema.json`) with validation at publish.
- L6: ingest from log, trace store (SQLite), artifact store, `/api/status`, `/api/traces`, SSE stream.
- Dashboard: Overview + Process Brain (live) + Trace Explorer, minimal styling.
- `jason-fake-brain`: emits realistic event sequences for fast and deliberate paths, including tool calls, critique loops, escalations, errors, and ask-user suspensions.
- Latency instrumentation: TTFP/TTFT/TTC computed by L6 from events.

**Exit criterion:** With the fake brain running, the dashboard renders a live pipeline for a deliberate request, shows a critique loop and a tool side-branch, lets you click into a node and see its artifacts, and replays a stored trace. No real model call has been made yet.

---

## Phase 2 — A Mind That Talks — **built 2026-10-21; exit check pending on Ian's PC**

Status: built and tested against a stand-in model server (57 tests).
- Done: model runtime + supervisor; L1 text; L2 working + episodic memory; the L3 stage machine with router, escalation, plan/reason/draft/critique loop and bounds; L5 Shaper (streaming); living persona store + gate + `jason.persona.edit`; L4/L7 permission path with hash-chained audit; chat in the dashboard and in a terminal (`python -m jason.chat`); dashboard and sentinel kill switch; installer stage 2; benchmark (ADR-0010).
- Not yet: the global hotkey kill trigger; the dashboard Persona view (persona edits already show in the trace); reflection (after the exit check, per the plan below).

Starts with `tools/install` + `models/manifest.toml` (the only network step, run by Ian) and the local model benchmark (ADR-0010) on this machine.

**Goal:** Real L1 (text), L2 (working + episodic), L3 (fast + deliberate, no tools), L5 (shaper, no TTS), L7 (policy load, bounds, budgets, kill switch). Jason can hold a conversation and you can watch it think.

Build:
- Model adapter(s) for at least one provider; `PromptLibrary` with versioning from day one.
- L3 stage machine end-to-end; Router v0 (heuristics + tiny classifier); fast-path escalation.
- L2 working + episodic (SQLite); recall with recency + keyword (embeddings optional).
- L5 Shaper with hard rules; voice lint test suite against `voice-contract.md`.
- Living persona (ADR-0007): `PersonaStore`, `PersonaGate`, `jason.persona.edit` for in-request feedback, Persona dashboard view. Reflection comes after the exit criteria below are met, so there's a stable baseline.
- L7 policy file, `Decider` (no tools yet, so it's mostly bounds/budgets), kill switch (hotkey + dashboard + sentinel).
- Text UI channel (simple chat window or CLI).

**Exit criterion:**
- p95 fast-path TTFT ≤ 600 ms over 100 varied prompts (measured by L6).
- Deliberate path visibly steps through PLAN → REASON → DRAFT → CRITIQUE → COMMIT in the dashboard.
- Voice lint passes on 100 % of a 50-prompt test set (no preambles, no sign-offs, length ceilings respected).
- Kill switch halts an in-flight deliberate request within 500 ms from all three triggers.
- Saying "stop doing X" produces a living-persona version visible in the dashboard, and the next 10 replies reflect it; reverting it from the dashboard restores the previous behavior.

---

## Phase 3 — Hands *(built 2026-10-21; semantic memory moved to Phase 3b, see ADR-0011)*

**Goal:** L4 with the tier 0–2 capability catalog, full L7 permission flow, sandboxed script execution.

Build:
- `CapabilityRegistry`, `Validator`, `PermissionGate`, `InProcessExecutor`, `SubprocessExecutor`.
- Sandbox spike → `SandboxExecutor` (see L4 open questions).
- `fs.*` tier 1–2, `proc.run_script`, `app.open_app`, `app.screenshot`, `clock.*`. (No `net.*`: offline, ADR-0009.)
- Confirmation flow (`ask`) in both dashboard and conversation; grants (once/session/standing).
- Hash-chained audit log; Tools & Permissions dashboard view.
- L2 semantic store + background extraction with provenance; Memory dashboard view.

**Exit criterion:**
- Jason can, from a single request, list a folder, read a file, write a new summary file beside it, and report what it touched — with every tool call visible as a side-branch in the trace and an audit record for each.
- A request to overwrite a file produces an `ask`; "allow always" produces a standing grant visible and revocable in the dashboard.
- A script that tries to write outside its scope fails inside the sandbox and the failure is reported, not hidden.
- Audit log hash chain verifies after 1,000 entries.

---

## Phase 4 — Voice *(4a built 2026-10-22: local CPU voice loop, push-to-talk and hands-free, barge-in, designed voice; see ADR-0012. 4b in progress 2026-10-22, ADR-0014: Jason changes his own voice from casting notes, performance markup (<tone>, <laugh>), Supertonic on the CPU, Qwen3-TTS VoiceDesign on the GPU via installer stage 4. Still to come: backchannels, thinking acknowledgments, blind test)*

**Goal:** Jason sounds like a person: directed, expressive, in his own voice, with natural turn-taking (ADR-0008).

Build:
- Design Jason's voice locally: generate candidate reference voices with the local engines, pick one in a listening session, save `models/voices/jason-reference.wav` and `persona/voice.md`. Original, not cloned from anyone.
- Blind listening test: shortlist engines read the 30 voice-contract pairs; pick primary + local fallback.
- L1 `voice_in` with streaming STT and `TurnDetector` (semantic end-of-turn, barge-in); push-to-talk first, then open-mic.
- L5 `Director`, `VoiceEngine` (local GPU primary, CPU fallback; ADR-0009), `Duplex` (barge-in, backchannels, thinking acknowledgments); speech-format channel adapter.
- Living persona gains a *delivery* section the Director reads.
- Voice-specific length ceilings; "want the details?" pattern.
- Voice dashboard view.

**Exit criterion:** p95 voice TTFT ≤ 1.4 s from end of speech on fast path (`gpu-12` profile; 1.2 s stretch); barge-in stops audio within 150 ms; a deliberate-path request gets an in-voice acknowledgment within 2 s; the voice never reads markdown aloud; in a blind test, Ian rates Jason's delivery of the 30 pairs as natural on at least 25.

---

## Phase 5 — Judgment

**Goal:** Jason gets better at knowing how hard to think and how to act.

Build:
- Router v1 trained/distilled from Phase 2–4 traces (escalation rate as the key label).
- Procedural memory written from confirmed successful traces.
- Tier-3 capabilities (overwrite, computer-use `send_keys`/`click` via an L4 UI sub-loop) behind the full `ask` flow.
- Parallel steps in PLAN (DAG) with the dashboard rendering a DAG instead of a list.
- Replay with memory snapshot; trace diffing.
- Policy profiles ("focused" / "locked down").

**Exit criterion:** Escalation rate between 3–10 % on a representative prompt mix (not near 0, not above 10); a computer-use task (open an app, type into it) completes with every click visible in the trace; replaying a trace produces a diff view.

---

## Later / unscheduled

- Per-stage model swaps chosen by L6-measured latency and quality on this machine.
- Always-listening voice with wake word (its own permission tier).
- Dashboard reachable from another device on the home network. Needs auth and redaction ADRs, and Ian's sign-off since it loosens the offline rule (tier 4).
- Self-review beyond the persona: L3 proposes changes to stage prompts and policy from its own traces — proposes, never applies. (The living persona is the exception: Jason applies those himself, per ADR-0007.)

---

## What would change this plan

- If Phase 1 shows the event volume is unmanageable → revisit artifact/sampling decisions before Phase 2.
- If Phase 2 can't hit 600 ms TTFT on this machine → drop the fast-path brain one size (e.g. ~14B → ~8B) and keep the larger model for the deliberate path.
- If `HardwareProbe` finds no usable GPU → the `cpu` profile ships first, voice uses the CPU engine, and latency targets become report-only until a GPU is added.
- If the Phase 3 sandbox spike finds nothing workable on Windows → tier-2 `run_script` becomes tier-3 (ask every time) until it does.
