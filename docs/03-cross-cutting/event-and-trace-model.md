# Event and Trace Model

This is the contract that makes "see every step of the process brain" possible. Every layer publishes events in this shape; L6 turns them into traces. Get this right first — the dashboard can be built against synthetic events before any other layer exists (ADR-0002).

## 1. Event envelope

Every event, regardless of layer, has this envelope. Payload fields are per event type.

```json
{
  "id":            "01J9ZK3Q8W2M5N7P9R1T3V5X7Y",   // ULID: time-sortable, unique
  "ts":            "2026-10-19T21:30:12.345678Z",  // UTC, microsecond precision
  "type":          "brain.step.completed",         // dot-namespaced, see vocabulary
  "layer":         "L3",
  "request_id":    "01J9ZK3P...",                   // null for system-level events
  "thread_id":     "01J9ZJ...",                     // conversation thread, if any
  "span_id":       "01J9ZK3Q...",                   // this unit of work
  "parent_span_id":"01J9ZK3N...",                   // null at root
  "seq":           1842,                            // monotonic per process; detects gaps
  "payload":       { ... },                         // type-specific, schema-validated
  "artifacts":     [ { "kind": "output", "hash": "sha256:...", "bytes": 4120 } ],
  "level":         "info"                           // debug | info | warn | error
}
```

### Rules

1. **Events are immutable and append-only.** Correcting a mistake means a new event, never an edit.
2. **Payloads are small.** Anything over ~2 KB (prompts, model outputs, file contents) goes in an **artifact** stored by content hash; the event carries the reference. Keeps the stream fast and the log greppable.
3. **No secrets in events, ever.** L0's `SecretStore` values are denylisted at the bus; a payload containing one is rejected and a `runtime.event.rejected` is emitted instead.
4. **Every event is schema-validated at publish.** Unknown type or bad payload → rejected, loudly, in development; logged and passed in production (so a schema bug never silences the trace).
5. **`seq` gaps are a bug.** L6 flags them.

## 2. Spans and traces

A **span** is a unit of work with a start and end: a request, a stage, a tool call, a model call. Spans nest via `parent_span_id`. A **trace** is the full span tree for one `request_id`.

Standard span tree for a deliberate-path request:

```
request (L3)
├── perceive (L1)
├── recall (L2)
│   ├── store.working
│   ├── store.episodic
│   ├── store.semantic
│   └── store.procedural
├── route (L3)
├── plan (L3)
│   └── model_call
├── step[1] (L3)
│   ├── model_call
│   └── tool: fs.read_file (L4)
│       ├── permission (L7)
│       └── execute
├── step[2] (L3)
│   └── model_call
├── draft (L3)
│   └── model_call
├── critique (L3)
│   └── model_call
├── commit (L3)
├── express (L5)
│   ├── shape
│   └── tts
└── remember (L2)
```

Every span emits at least `<name>.started` and `<name>.completed` (or `.failed`). Duration is derived by L6, not reported by the layer (so layers can't lie about timing).

## 3. Event vocabulary (index)

Each layer spec lists its events in full. Namespace → layer:

| Namespace | Layer | Spec |
|---|---|---|
| `runtime.*` | L0 | `L0-runtime-substrate.md` |
| `percept.*` | L1 | `L1-perception.md` |
| `memory.*` | L2 | `L2-memory.md` |
| `brain.*` | L3 | `L3-cognition-process-brain.md` |
| `tool.*` | L4 | `L4-action-and-tools.md` |
| `voice.*` | L5 | `L5-expression-and-voice.md` |
| `observe.*` | L6 | `L6-observability-backend.md` |
| `policy.*` | L7 | `L7-governance-and-safety.md` |
| `persona.*` | L5 (+L3 reflection) | `ADR-0007-self-evolving-persona.md` |

A machine-readable registry (`events.schema.json`, one JSON Schema per type) is a Phase 1 deliverable and becomes the single source of truth; the markdown lists then become generated documentation.

## 4. Artifacts

```
Artifact
  hash      sha256 of content
  kind      prompt | model_output | draft | tool_output | tool_input | transcript | audio | other
  mime      text/plain, application/json, audio/ogg, ...
  bytes
  created_by_event  event id
  redaction { applied: bool, rules[] }
```

Stored content-addressed by L6 (and by L0 locally as a write-through cache so the core never blocks on L6). Identical prompts across requests dedupe automatically — useful, since the stage prompts are mostly static.

## 5. What the dashboard needs from this

The Process Brain view can be rendered from `brain.*` and `tool.*` events alone:

- Pipeline nodes = spans named `route`, `plan`, `step[i]`, `draft`, `critique`, `commit`.
- Node state = `started` without `completed` → active; `completed` → done; `failed` → error.
- Node summary = a designated `summary` field in each `.completed` payload (every `.completed` event **must** carry a `summary: string ≤ 140 chars`).
- Node detail = artifacts attached to events in that span.
- Side branches = `tool.*` spans whose parent is a `step[i]` span.
- Loops = a second `critique` span after a `revise` verdict; rendered as a loop arrow.

This is the acceptance test for the event model: **if the dashboard can draw the brain from events alone, the model is complete.**

## 6. Reproducibility

A trace is reproducible if, from its events and artifacts, you can reconstruct every model call's exact input. That requires each `model_call` event to carry: `provider`, `model`, `prompt_version`, `params` (temperature etc.), and the artifact hashes of the full input and output. `POST /api/control/replay` depends on this.

## 7. Open questions

- **[TBD]** Sampling: at scale, `debug`-level events could be sampled. Phase 1: no sampling, everything stored.
- **[TBD]** Clock source for `ts` across the two processes (core, observe). Monotonic within a process; wall clock for cross-process ordering, with `seq` as the tiebreaker. Good enough locally.
- **[TBD]** Whether to adopt OpenTelemetry's span conventions outright (gains tooling; costs some fit). Lean: borrow the shape, keep our own envelope, make an OTel exporter later if wanted.
