# 06 — Glossary

Shared vocabulary. If a term is used in a spec and isn't here, add it.

| Term | Meaning |
|---|---|
| **Artifact** | A content-addressed blob (prompt, model output, draft, tool output, audio) referenced from events by hash rather than embedded. See `event-and-trace-model.md`. |
| **Audit log** | L7's hash-chained, append-only record of permission decisions, grants, policy changes, and kill events. Separate from the event log. |
| **Capability** | A named, declared thing Jason can do via L4 (`fs.read_file`). Has a tier, scope type, side-effect class, and schemas. |
| **Channel** | An input or output path in L1/L5: `text_ui`, `cli`, `voice_in`, `file_watch`, etc. |
| **Context** | The bundle L2 returns from `recall`: working turns + relevant episodic/semantic/procedural items, with provenance. |
| **Critique** | The L3 stage that checks a draft against the goal, facts, policy, and voice hard rules. Verdict: accept / revise / abort. |
| **Deliberate path** | The full L3 stage machine: ROUTE → PLAN → REASON/ACT → DRAFT → CRITIQUE → COMMIT. |
| **Escalate** | A fast-path REASON output signaling "this needs the deliberate path." Reserved token in the output contract. |
| **Director** | L5 component that writes a per-sentence performance note (emotion, pace, emphasis, pauses, nonverbals) so the voice engine performs a line instead of reading it (ADR-0008). |
| **Duplex** | L5 component for live conversation: barge-in, backchannels, thinking acknowledgments. |
| **Event** | An immutable, typed, schema-validated record emitted by a layer onto the bus. Has an envelope (`id`, `ts`, `type`, `layer`, `request_id`, `span_id`, …) and a payload. |
| **Event bus** | L0's in-process pub/sub. Publishers never block on subscribers. |
| **Event log** | L0's durable append-only NDJSON file of every event. L6 tails it. |
| **Fast path** | ROUTE → REASON (streamed) → COMMIT. No plan, no critique. |
| **Grant** | A permission for (capability, scope) with lifetime `once`, `session`, or `standing`. |
| **Kill switch** | L7's emergency stop: hotkey, dashboard button, or sentinel file. Halts L3 and L4 immediately. |
| **Layer** | One of L0–L7. Single responsibility, declared contracts, own event namespace. |
| **Living persona** | `persona/living.md` — the part of Jason's personality he edits himself, versioned and gated (ADR-0007). |
| **Core persona** | `voice-contract.md` §1a — the fixed part of the personality. Ian-only. |
| **Hardware profile** | `cpu` / `gpu-8` / `gpu-12` / `gpu-16` / `gpu-24` — chosen by `HardwareProbe`; decides which local models load (ADR-0009). |
| **Egress guard** | L0 boot hook that blocks every non-loopback network connection (ADR-0009). |
| **Percept** | L1's normalized input structure. The only input type L3 accepts. |
| **Plan** | L3's PLAN output: a short list of `Step`s with goals and completion conditions. |
| **Policy** | L7's effective rules: tiers, scopes, bounds, budgets, escalation requirements. Snapshotted per request. |
| **Process brain** | L3 as a whole — the explicit state machine of cognitive stages, each of which emits events. |
| **Provenance** | For a memory item: where it came from (which exchange/event, or "user stated"). Always stored. |
| **Reflection** | A background L3 run that reads recent traces and proposes living-persona edits. |
| **Request class** | The Router's label for a percept: `chit_chat`, `factual_q`, `follow_up`, `task_simple`, `task_tool`, `task_multi`, `ambiguous`. Drives path choice and L5 length ceilings. |
| **Router** | The cheap classifier at the top of L3 that picks the path. Never the main model. |
| **Salience** | 0–1 score L3 assigns to an exchange at COMMIT, used by L2 for retention and extraction priority. |
| **Scope** | The resource boundary a capability acts within: path glob, app, host, or none. |
| **Shaper** | L5's deterministic rule engine for hard voice rules (preamble/sign-off stripping, length ceilings, format). |
| **Side-effect class** | `none` / `reversible` / `irreversible`, declared per capability. Drives confirmation behavior. |
| **Span** | A unit of work with start/end, nested via `parent_span_id`. A trace is a tree of spans. |
| **Stage** | One state in the L3 machine: ROUTE, PLAN, REASON, ACT, DRAFT, CRITIQUE, COMMIT. |
| **Standing grant** | A persistent permission that survives restarts. Not available for tier 4. |
| **Thread** | A conversation. Working memory is keyed by `thread_id`. |
| **Tier** | 0–4 trust level required by a capability. 0 inert, 1 observe, 2 act-reversible, 3 act-irreversible, 4 unrestricted. |
| **Trace** | All events sharing a `request_id`, organized into a span tree by L6. |
| **TTFP / TTFT / TTC** | Time to first progress (dashboard) / first token (user) / completion. See `latency-budget.md`. |
| **VoiceEngine** | L5 adapter to an expressive streaming TTS that takes direction, using Jason's designed voice. |
| **Voice contract** | The written persona + style guide for L5, with hard rules, soft rules, and positive/negative example pairs. |
| **Working memory** | L2's per-thread store of recent turns, active plan, pending tool results, and scratch. |
