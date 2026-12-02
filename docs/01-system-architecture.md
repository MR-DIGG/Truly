# 01 — System Architecture

This is the shape of Jason. Each layer is specified in detail under `02-layers/`; this document shows how they fit together and what happens to a single request as it moves through them.

## The layer stack

Layers are numbered L0–L7. Lower numbers are closer to the machine; higher numbers are closer to the human. Not every request touches every layer, and layers are not strictly sequential — L2 (Memory) and L6 (Observability) are consulted and fed throughout.

```
┌─────────────────────────────────────────────────────────────────────┐
│  L7  GOVERNANCE & SAFETY     policy, audit, kill switch, rate limits  │
├─────────────────────────────────────────────────────────────────────┤
│  L6  OBSERVABILITY BACKEND   event store, trace API, live dashboard   │  ◄── consumes events
├─────────────────────────────────────────────────────────────────────┤      from every layer
│  L5  EXPRESSION & VOICE      persona, response shaping, TTS           │
├─────────────────────────────────────────────────────────────────────┤
│  L4  ACTION & TOOLS          capability registry, executors, sandbox  │
├─────────────────────────────────────────────────────────────────────┤
│  L3  COGNITION               the process brain: route → plan →        │
│      (PROCESS BRAIN)         reason → act → draft → critique → commit │
├─────────────────────────────────────────────────────────────────────┤
│  L2  MEMORY                  working, episodic, semantic, procedural  │  ◄── read/written
├─────────────────────────────────────────────────────────────────────┤      by L1, L3, L5
│  L1  PERCEPTION              input normalization: text, voice, events │
├─────────────────────────────────────────────────────────────────────┤
│  L0  RUNTIME SUBSTRATE       process host, config, secrets, event bus │
└─────────────────────────────────────────────────────────────────────┘
```

### One-line summaries

| Layer | Name | Responsibility | Spec |
|---|---|---|---|
| L0 | Runtime Substrate | Hosts everything. Config, secrets, the event bus, lifecycle. | `L0-runtime-substrate.md` |
| L1 | Perception | Turns raw input (typed text, speech, system events, file changes) into a normalized **Percept**. | `L1-perception.md` |
| L2 | Memory | Four memory stores with distinct retention and retrieval semantics. | `L2-memory.md` |
| L3 | Cognition / Process Brain | The thinking loop. Routes to fast or deliberate path, plans, reasons, requests tools, drafts, critiques, commits. | `L3-cognition-process-brain.md` |
| L4 | Action & Tools | Registry of capabilities, permission checks, sandboxed execution, result normalization. | `L4-action-and-tools.md` |
| L5 | Expression & Voice | Applies persona, enforces succinctness, shapes format, optionally synthesizes speech. | `L5-expression-and-voice.md` |
| L6 | Observability Backend | Ingests every event, stores traces, serves a status/trace API and the live dashboard. | `L6-observability-backend.md` |
| L7 | Governance & Safety | Policies that constrain L3/L4, audit log, emergency stop, budgets. | `L7-governance-and-safety.md` |

## The spine: the event bus

The single most important architectural choice (ADR-0002) is that **every layer communicates its state through typed events on a shared bus**, and L6 is simply a subscriber to that bus. This means:

- The dashboard never asks a layer "what are you doing?" — it already knows, because the layer told the bus.
- A trace is just the ordered set of events sharing a `request_id`.
- Replaying a trace is replaying events.
- Testing a layer means asserting on the events it emits.

Event schema and the full vocabulary are in `03-cross-cutting/event-and-trace-model.md`.

## Lifecycle of a request

Below is the deliberate path in full. The fast path is the same skeleton with most stages short-circuited (see "Two-speed cognition").

```
 user input
     │
     ▼
 [L1] PERCEIVE ─────────────── emits: percept.received, percept.normalized
     │  normalize → Percept{ modality, text, attachments, context_hints }
     ▼
 [L2] RECALL ───────────────── emits: memory.query, memory.hit / memory.miss
     │  working memory + relevant episodic/semantic retrieval → Context
     ▼
 [L3] ROUTE ────────────────── emits: brain.route.decided {path: fast|deliberate, confidence, reason}
     │
     ├──── fast ────────────────────────────────────────────────────────┐
     │                                                                  │
     ▼  deliberate                                                      │
 [L3] PLAN ─────────────────── emits: brain.plan.created {steps[]}      │
     ▼                                                                  │
 [L3] REASON (per step) ────── emits: brain.step.started/.completed     │
     │   may request a tool ───► [L4] ACT                               │
     │                              │  permission check ──► [L7]        │
     │                              │  emits: tool.requested,           │
     │                              │         tool.permitted/denied,    │
     │                              │         tool.started/.completed   │
     │   ◄──────────────────────────┘                                   │
     ▼                                                                  │
 [L3] DRAFT ────────────────── emits: brain.draft.created               │
     ▼                                                                  │
 [L3] CRITIQUE ─────────────── emits: brain.critique.completed {verdict}│
     │   (may loop back to REASON, bounded)                             │
     ▼                                                                  │
 [L3] COMMIT ◄──────────────────────────────────────────────────────────┘
     │  emits: brain.commit {final_content}
     ▼
 [L5] EXPRESS ──────────────── emits: voice.shaped, voice.tts.started/.completed
     │  persona + shaping + optional TTS
     ▼
 [L2] REMEMBER ─────────────── emits: memory.write
     │  episodic record of the exchange; semantic extraction (async)
     ▼
 output to user          (all events → [L6] throughout)
```

### Two-speed cognition (ADR-0003)

The router at the top of L3 classifies each percept into a **request class** and picks a path:

- **Fast path** — greetings, simple factual questions, follow-ups that don't need tools, formatting tweaks. Skips PLAN and CRITIQUE; REASON is a single model call with streaming straight into EXPRESS. Target: first token < 600 ms.
- **Deliberate path** — anything requiring tools, multi-step reasoning, file access, or where the router's confidence is low. Full loop. Target: first *visible progress* < 1 s (the dashboard and a "thinking" indicator light up immediately even if the answer takes 30 s).

The router itself must be cheap: a small classifier, a tiny model, or heuristics — never the big model. Mis-routing is recoverable: a fast-path answer can escalate to deliberate if the model signals it needs more (a reserved "escalate" token in its output contract).

## Cross-cutting concerns

| Concern | Doc | Touches |
|---|---|---|
| Event & trace model | `03-cross-cutting/event-and-trace-model.md` | All layers |
| Permissions | `03-cross-cutting/permissions-model.md` | L3, L4, L7, L6 (display) |
| Latency budget | `03-cross-cutting/latency-budget.md` | L1, L2, L3, L5 |
| Data contracts | `03-cross-cutting/data-contracts.md` | All layer boundaries |

## Deployment shape (Phase 1 target)

Single machine (your computer). One long-running process hosting L0–L5 and L7; L6 as a sibling process (so a brain crash doesn't take the dashboard down, and vice versa). Communication over a local event bus (in-process pub/sub plus a durable append-only log). Dashboard served locally over HTTP with Server-Sent Events for live updates.

```
┌──────────────────────────────┐     append-only      ┌──────────────────────────┐
│  jason-core (one process)    │ ───── event log ────►│  jason-observe           │
│  L0 L1 L2 L3 L4 L5 L7        │                      │  L6: store, API, SSE     │
│  model adapters, tool sandbox│ ◄──── control ───────│  dashboard (browser)     │
└──────────────────────────────┘   (pause/kill/replay)└──────────────────────────┘
```

Later phases may split L4 executors into isolated worker processes for stronger sandboxing. That is an evolution, not a Phase 1 requirement.

## What's intentionally undecided

See `07-open-questions.md`. The big ones: concrete model(s) per path, voice I/O stack, dashboard frontend, and whether memory vectors live in SQLite or a dedicated store.
