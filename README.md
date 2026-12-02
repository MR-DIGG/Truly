# Jason

**Jason** is a layered personal AI system: a conversational agent that answers quickly and succinctly, reasons well when it needs to, speaks in a realistic modern voice, can be granted scoped access to things on your computer, and exposes *everything it is doing* — every step of its process brain — through a backend you can inspect at any moment.

This folder holds the design framework and the Phase 1 build: the event spine, the offline guard, the observability backend, and the dashboard, driven by a fake brain until the real one lands in Phase 2. Everything runs offline on this PC, from this folder.

> Status: **Phase 2 built 2026-10-21**: Jason talks, thinks in visible stages, remembers, and edits his own persona (57 tests passing). Start at `REMAINDER.md`.

## Running Jason

1. **Once:** double-click `install-jason.cmd`. Stage 1 is a portable Python (about 11 MB). Stage 2 is Jason's brain: the llama.cpp runtime and two models, about 11.5 GB, each checked against its published checksum. This is the only time anything touches the internet.
2. **Every time:** double-click `start-jason.cmd`. The dashboard opens at http://127.0.0.1:7341. Type to Jason in the box at the top and watch him think below it. Or use a terminal: `runtime\python\python.exe -m jason.chat`.
3. **Stop:** `stop-jason.cmd`, Ctrl+C in the core window, or the **Stop** button in the dashboard. **Emergency stop:** `kill-jason.cmd`.
4. **Tests:** `run-tests.cmd`. **Measure the brain:** `benchmark-jason.cmd` (stop Jason first).

## The one-paragraph pitch

Most "assistant" projects collapse into a single prompt wrapped around a single model call. That works until you want speed *and* depth, or you want to see *why* it did something, or you want to hand it the keys to your filesystem without a sinking feeling. Jason is designed as a stack of independently testable layers, joined by a single event stream. Every layer emits structured trace events; the observability backend consumes that stream and renders the live state of the whole mind. Fast questions take a fast path. Hard questions take a deliberate path. Tool access is gated by an explicit permission model, not by hope.

## Design goals (in priority order)

1. **Fast by default.** A simple question should get a first token in well under a second and a complete answer in a couple of seconds. See `docs/03-cross-cutting/latency-budget.md`.
2. **Succinct.** Jason answers the question. It does not pad, preface, or recap. Length scales with the question, not with the model's enthusiasm.
3. **Smart when it matters.** Hard requests are routed to a deliberate path with planning, tool use, and self-critique. The router decides; the user doesn't have to.
4. **A real voice that grows.** Spoken aloud as a directed performance in Jason's own designed voice, with natural turn-taking, not a TTS reader (ADR-0008). Consistent persona, modern register, no "As an AI language model." A fixed core plus a living layer Jason edits himself as he learns how you work — every change versioned, visible, and reversible (ADR-0007).
5. **Scoped computer access.** Capabilities are registered, permissioned in tiers, sandboxed where possible, and audited always.
6. **Total transparency.** The backend can show, at any instant, what Jason is doing, what it just did, and what each cognitive step produced. Nothing happens off-trace.
7. **Offline and self-contained.** Runs entirely on this PC with no network, and the whole system lives in this folder (ADR-0009).

## Repository map

```
Jason/
├── README.md                         ← you are here
├── CLAUDE.md                         ← base framework instructions (read first when building)
├── REMAINDER.md                      ← where things stand and what's next
├── install-jason.cmd / start-jason.cmd / stop-jason.cmd / kill-jason.cmd / run-tests.cmd
├── core/jason/                       ← L0 runtime, contracts (generated), fake brain
├── observe/jason_observe/            ← L6: ingest, store, API, SSE, built dashboard in static/
├── dashboard/                        ← dashboard source (TypeScript), built by tools/build_dashboard.py
├── schema/events.schema.json         ← the event registry (canonical)
├── config/                           ← jason.toml (runtime), policy.toml (L7)
├── models/manifest.toml              ← what the installer may download (Phase 2)
├── tools/                            ← gen_types.py, build_dashboard.py, install.ps1
├── tests/                            ← unittest suite
├── data/                             ← created at runtime: event log, traces, artifacts (not source)
├── persona/
│   └── living.md                     ← Jason's self-edited persona (seed v1)
├── CONTRIBUTING.md                   ← doc conventions, how to propose changes
├── CHANGELOG.md                      ← dated log of design changes
└── docs/
    ├── 00-vision-and-principles.md   ← why Jason exists, what it is NOT
    ├── 01-system-architecture.md     ← the layer stack, request lifecycle, diagrams
    ├── 02-layers/                    ← one spec per layer
    │   ├── L0-runtime-substrate.md
    │   ├── L1-perception.md
    │   ├── L2-memory.md
    │   ├── L3-cognition-process-brain.md
    │   ├── L4-action-and-tools.md
    │   ├── L5-expression-and-voice.md
    │   ├── L6-observability-backend.md
    │   ├── L7-governance-and-safety.md
    │   └── voice-contract.md             ← persona, hard/soft rules, test pairs (draft)
    ├── 03-cross-cutting/             ← concerns that span layers
    │   ├── event-and-trace-model.md
    │   ├── permissions-model.md
    │   ├── latency-budget.md
    │   └── data-contracts.md
    ├── 04-roadmap.md                 ← phased build plan with exit criteria
    ├── 05-decisions/                 ← Architecture Decision Records (ADRs)
    │   ├── ADR-template.md
    │   ├── ADR-0001-layered-architecture.md
    │   ├── ADR-0002-event-sourced-trace.md
    │   ├── ADR-0003-two-speed-cognition.md
    │   ├── ADR-0004-model-agnostic-provider-layer.md
    │   ├── ADR-0005-implementation-language-and-log-format.md
    │   ├── ADR-0006-dashboard-stack.md
    │   ├── ADR-0007-self-evolving-persona.md
    │   ├── ADR-0008-voice-synthesis-architecture.md
    │   └── ADR-0009-offline-self-contained.md
    ├── 06-glossary.md                ← shared vocabulary
    ├── 07-open-questions.md          ← things deliberately not decided yet
    └── 08-phase1-kickoff.md          ← repo layout, build order, and Phase 1 status
```

## How to read this

- New here? Read `00-vision-and-principles.md`, then `01-system-architecture.md`. That's enough to understand the shape.
- Want to build a layer? Read its spec in `02-layers/`, then the cross-cutting docs it references.
- Want to know *why* something is the way it is? Check `05-decisions/`.
- Disagree with something? Open an ADR (see `CONTRIBUTING.md`) rather than editing a spec in place.

## Non-goals for Phase 1

- Choosing specific local models. That's the Phase 2 benchmark on this PC (ADR-0009, ADR-0010).
- Choosing a UI framework for the dashboard.
- Writing any runtime code. Pseudocode and schemas only.
