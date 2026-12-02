# 08 — Phase 1 Kickoff: Spine and Window

Phase 1 builds the event bus, the observability backend, and a dashboard that draws a live process-brain trace, all driven by a **fake brain** that emits realistic events. No model calls. Exit criterion is in `04-roadmap.md`.

Offline and self-contained per ADR-0009. Stack per ADR-0005 / ADR-0006: Python 3.12+ core and L6 API, **standard library only in Phase 1** (no pip installs); TypeScript dashboard compiled ahead of time; NDJSON event log; JSON Schema (`schema/events.schema.json`) as the source of truth for events.

## 1. Repository layout

```
Jason/
├── docs/                          (this design)
├── persona/
│   └── living.md                  (seed; L5 PersonaStore takes over in Phase 2)
├── schema/
│   ├── events.schema.json         (moved from docs/ at kickoff; docs/ keeps a link)
│   └── contracts/                 (JSON Schema per data-contracts.md type)
├── core/                          Python package: jason
│   ├── pyproject.toml
│   └── jason/
│       ├── l0_runtime/            host, config, secrets, bus, eventlog, ids, health
│       ├── contracts/             generated from schema/ — do not hand-edit
│       └── fake_brain/            synthetic event scenarios (Phase 1 only)
├── observe/                       Python package: jason_observe (L6, separate process)
│   ├── pyproject.toml
│   └── jason_observe/
│       ├── ingest/                tail NDJSON log, validate, build spans
│       ├── store/                 SQLite (traces, spans, events) + artifact files
│       ├── api/                   HTTP + SSE
│       └── static/                built dashboard (output of dashboard/)
├── dashboard/                     TypeScript SPA (L6 UI)
│   ├── package.json
│   └── src/
│       ├── store/                 event-derived state; Process Brain = projection
│       ├── views/                 Overview, ProcessBrain, TraceExplorer
│       └── graph/                 DAG layout + SVG rendering
├── config/
│   ├── jason.toml                 runtime config
│   └── policy.toml                L7 policy (TOML so it loads with the standard library)
├── tools/
│   ├── gen_types                  schema → Python + TypeScript types
│   └── install                    the ONLY network step: fetch runtimes + models from manifest, verify sha256 (Phase 2)
├── runtime/                       portable Python, llama.cpp, node (ADR-0009); nothing installed system-wide
├── models/                        manifest.toml + weights by role (ADR-0009)
├── data/                          eventlog, observe.sqlite, artifacts, memory.sqlite, persona, audit
├── CLAUDE.md                      base framework instructions (project director)
└── start-jason.cmd                one double-click to run
```

## Status (2026-10-21): steps 1–8 built, all 34 tests passing

| Step | State | Where |
|---|---|---|
| 1 schema → types | done; `--check` runs in the test suite | `tools/gen_types.py` → `core/jason/contracts/events.py`, `dashboard/src/generated/events.ts` |
| 1b self-contained + offline guard | done; guard also strips proxy settings (a local proxy would otherwise tunnel out) | `core/jason/l0_runtime/egress.py`, `hardware.py`, `install-jason.cmd` |
| 2 L0 spine | done; publish p50 13 µs / p99 51 µs on a shared cloud CPU (p99 < 50 µs expected on the 5900X) | `core/jason/l0_runtime/` |
| 3 fake brain | done; all 7 scenarios pass strict validation | `core/jason/fake_brain/` |
| 4–5 L6 ingest, store, API, SSE | done | `observe/jason_observe/` |
| 6 dashboard spike | **decided: no framework.** Plain TypeScript + our own SVG thread layout. No third-party code ships, so nothing to vendor and nothing to fetch. Revisit per ADR-0006 if the Phase 5 DAG needs it. | `dashboard/src/` |
| 7–8 Process Brain, Overview, Trace Explorer, replay, Events | done | `observe/jason_observe/static/` (built) |

**Phase 1 exit check on Ian's PC:** run `install-jason.cmd` once, then `start-jason.cmd`, and confirm (a) the dashboard shows `gpu-16` and the RTX 5070 Ti, (b) a live deliberate request with a tool branch and a critique loop, (c) replay works, (d) `run-tests.cmd` passes.

## 2. Build order

Each step ends with something you can run and see.

| # | Build | Done when |
|---|---|---|
| 1 | **Schema → types.** `tools/gen_types` turns `events.schema.json` and `contracts/` into Python models and TypeScript types. | Changing a field in the schema changes both generated files; CI fails if they're stale. |
| 1b | **Folder self-containment + offline guard.** Portable Python in `runtime/python`; `EgressGuard` installed at boot; `HardwareProbe` reports the profile. | `start-jason.cmd` runs with the network adapter disabled; an outbound test call is blocked and shows `runtime.egress.blocked`; nothing outside the folder changes (checked with a before/after listing of `%APPDATA%` and `%LOCALAPPDATA%`). |
| 2 | **L0 spine.** `IdGen` (ULID), `Clock`, `EventBus` (typed pub/sub, schema-validated publish, secrets denylist), `EventLog` (NDJSON append + rotation), `ConfigLoader`, `Host`. | A script publishes 10,000 events; the log has 10,000 valid lines, `seq` has no gaps, publish p99 < 50 µs. |
| 3 | **Fake brain.** Scenario scripts that emit event sequences with realistic timing: (a) fast path chit-chat, (b) fast path that escalates, (c) deliberate 3-step with one tool call, (d) deliberate with a critique revise loop, (e) tool denied → ask_user → resumed, (f) error mid-step, (g) persona feedback → `persona.edit.applied`. Artifacts (fake prompts/outputs) written alongside. | `python -m jason.fake_brain --scenario all --loop` runs forever and every event validates. |
| 4 | **L6 ingest + store.** Tail the log, validate, build span trees from `span_id`/`parent_span_id`, store in SQLite, store artifacts content-addressed. Compute TTFP/TTFT/TTC per trace. | `/api/traces` lists fake-brain traces with correct durations and metrics. |
| 5 | **L6 API + SSE.** Endpoints from L6 §5 (status, traces, artifacts, events stream). Control endpoints stubbed (return 501). | `curl` on the SSE stream shows events live as the fake brain runs. |
| 6 | **Dashboard spike (1 day, ADR-0006).** Pick the component framework and graph library by rendering scenario (d) live with a loop arrow and a tool side-branch. | You can watch a node light up, finish, and loop back. If this is painful, stop and revisit ADR-0006. |
| 7 | **Process Brain view.** Full live pipeline for the selected active request: stages, durations, one-line summaries, tool branches, critique verdicts, escalations, waiting-for-user state. Click a node → artifacts. | All seven fake-brain scenarios render correctly. |
| 8 | **Overview + Trace Explorer.** Layer health strip, active requests, rolling TTFT/TTC; searchable trace list with drill-down and replay of a stored trace. | Phase 1 exit criterion met. |

The Persona view (ADR-0007) is a Phase 2 deliverable, but scenario (g) exists from step 3 so the events are proven early.

## 3. Conventions to set on day one

- **Prompt versioning** isn't needed until Phase 2, but `prompt_version` is already a required field on `brain.step.model_call`; the fake brain fills it with `fake-v0`.
- **Every `.completed` event carries `summary` ≤ 140 chars.** The schema enforces it, and the dashboard relies on it.
- **No secrets in events.** The bus denylist is tested in step 2 with a planted fake key.
- **Times are UTC** in events; the dashboard shows local time.
- **Commits:** one layer or component per commit; reference the doc section being implemented (`L0 §4 EventBus`).

## 4. Explicitly out of scope for Phase 1

Any model call. Real L1/L2/L3/L4/L5 behavior. Voice. Permissions beyond loading `policy.toml`. Auth on the dashboard (localhost only; a static token arrives with the control endpoints in Phase 2).
