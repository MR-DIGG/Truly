# L6 — Observability Backend

## 1. Purpose

L6 is the window into Jason. It consumes every event from every layer, stores them as traces, and serves two things: a **status API** (what is the system doing right now, what is its health) and a **trace API** (for any request, every step the process brain took, with inputs, outputs, timings, and artifacts). A **dashboard** renders both live. If L3 is the brain, L6 is the fMRI.

L6 is a sibling process to the core (see deployment shape in `01-system-architecture.md`) so the window stays open even if the brain crashes.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Tail the L0 event log (and/or subscribe to the bus) and ingest every event.
- Build and persist **traces**: all events sharing a `request_id`, organized into a tree by `span_id`/`parent_span_id`.
- Maintain **live state**: per-layer health, active requests and their current stage, queue depths, tool invocations in flight, model-provider status, budget consumption.
- Store and serve **artifacts** (prompts, model outputs, drafts, large tool outputs) referenced by hash from events.
- Serve the HTTP API and an SSE stream for live updates.
- Serve the dashboard.
- Provide **controls** back to the core: pause/resume a request, cancel, approve/deny a pending permission prompt, replay a trace (re-run with the same inputs for comparison).
- Redact at display time according to policy (secrets always; PII optionally).

**Does not:**
- Alter behavior of other layers except through the explicit control channel.
- Compute anything the brain needs. L6 is read-only with respect to cognition.

## 3. Inputs and outputs

- **In:** event stream (L0 log / bus), artifact blobs, health polls, control requests from the dashboard.
- **Out:** HTTP/SSE API; dashboard UI; control messages to the core.

## 4. Data model

```
Trace
  request_id        ULID
  thread_id
  started_at, ended_at
  path              fast | deliberate
  request_class
  outcome           committed | cancelled | error | waiting_for_user
  spans[]           tree
  metrics           { total_ms, first_token_ms, tokens_in, tokens_out, tool_calls, model_calls, cost_estimate }

Span
  span_id, parent_span_id
  layer             L1..L7
  name              e.g. "brain.step" / "tool.fs.read_file"
  started_at, ended_at, status
  events[]          the raw events in this span
  artifacts[]       { kind: prompt|output|draft|tool_output, hash, bytes, redacted }

LiveState  (in-memory, rebuilt from recent events on restart)
  layers{ L0..L7: { health, last_event_at, details } }
  active_requests[ { request_id, stage, since_ms, path } ]
  pending_confirmations[ { tool_request_id, prompt, since_ms } ]
  providers{ name: { status, p95_latency_ms, error_rate } }
  budgets{ tokens_today, cost_today, limits }
```

Storage (Phase 1 assumption): SQLite for traces/spans/events, content-addressed files on disk for artifacts. Retention policy configurable (default: keep everything, warn at a size threshold).

*As built (ADR-0013 §9):* `data/` is capped at `runtime.data_cap_gb` (10 GB, ADR-0009 §6). Every 10 minutes `observe.data.usage` reports the size, at `warn` level from 80%. Over the cap, the oldest event logs, stored events, artifacts and old backups are pruned down to 90% (`observe.retention.pruned`). Memory, the audit log, grants and persona history are never pruned.

## 5. API surface (draft)

```
GET  /api/status                       → LiveState
GET  /api/traces?limit&since&class     → Trace summaries
GET  /api/traces/{request_id}          → full Trace (spans, events)
GET  /api/traces/{request_id}/events   → raw events (NDJSON)
GET  /api/artifacts/{hash}             → artifact body (redacted per policy)
GET  /api/memory/{store}?q=            → L2 inspection passthrough
GET  /api/capabilities                 → L4 catalog + current grants
GET  /api/policy                       → L7 effective policy snapshot
GET  /api/persona                      → current living persona + version list
GET  /api/persona/versions/{v}         → version detail (diff, evidence, checks)
POST /api/persona/revert   {version}
POST /api/persona/pin      {line_hash}
GET  /api/events/stream  (SSE)         → live firehose, filterable by layer/request
POST /api/control/pause   {request_id}
POST /api/control/resume  {request_id}
POST /api/control/cancel  {request_id}
POST /api/control/confirm {tool_request_id, decision: allow|deny, grant: once|session|standing}
POST /api/control/replay  {request_id}  → new request_id
POST /api/control/kill                 → emergency stop (L7 ceremony)
```

All control endpoints require a local auth token (L6 is local-only in Phase 1; if it's ever exposed beyond localhost, that's an ADR).

## 6. Dashboard views

| View | Shows | Primary source |
|---|---|---|
| **Overview** | Layer health strip (L0–L7, green/amber/red), active requests with current stage and elapsed time, provider status, today's budget burn, pending confirmations (prominent). | `LiveState` via SSE |
| **Process Brain (live)** | For the selected active request: the stage machine drawn as a pipeline with the current stage lit, each completed stage showing duration and a one-line summary, tool calls as side-branches, critique verdicts, escalations. Updates per event. | `brain.*`, `tool.*` events |
| **Trace Explorer** | Searchable list of past traces; drill into one to get the same pipeline view plus full artifacts (prompt, model output, draft, critique notes) at each node. Diff two traces (e.g. original vs. replay). | Trace store |
| **Tools & Permissions** | Capability catalog, current grants by tier/scope, recent invocations, denied attempts, audit log. Approve/deny pending confirmations here. | L4 events, L7 policy |
| **Memory** | Inspect the four stores; see provenance for any semantic fact; correct/forget (with confirmation). | L2 inspect API |
| **Persona** | Timeline of living-persona versions; diff, reason, evidence traces, and check results per version; one-click revert and pin; drift-alarm status; pending Core proposals for Ian. | `persona.*` events, `PersonaStore` |
| **Voice** | Shaping stats (how often rules fire, conflicts), last N responses before/after shaping, voice lint results. | `voice.*` events |
| **Event Firehose** | Raw filterable stream for debugging. | SSE |

The Process Brain view is the reason L6 exists; it should be built first and against synthetic events (Phase 1), so the dashboard is ready before the brain is.

## 7. Events emitted

L6 mostly consumes, but it does emit its own so that the observer is itself observable:

```
observe.ingest.lag         { lag_ms, backlog }
observe.trace.opened       { request_id }
observe.trace.closed       { request_id, outcome, total_ms }
observe.control.issued     { action, target, actor }
observe.artifact.stored    { hash, bytes, kind }
observe.redaction.applied  { artifact_hash, rule }
```

## 8. Failure modes and degradation

| Failure | Behavior |
|---|---|
| L6 down | Core keeps running; events accumulate in the L0 log; L6 catches up on restart. No cognition depends on L6. |
| Ingest lag | `observe.ingest.lag` shown in dashboard header; live view marks itself stale beyond a threshold. |
| Artifact store full | New artifacts dropped with `observe.artifact.stored {dropped: true}`; events still stored. Banner. |
| Control channel unreachable from L6 | Controls disabled in UI with explanation; the L7 kill switch has an out-of-band path (see L7). |

## 9. Latency allocation

Not on the request path. Targets: ingest-to-dashboard **< 200 ms** for live view; trace query **< 100 ms** for a single trace.

## 10. Open questions

- **[TBD]** Dashboard frontend stack. Requirements: SSE-friendly, good at drawing a live pipeline graph, runs locally with zero build friction. Candidates to evaluate in Phase 1.
- **[TBD]** Replay semantics: re-run with same percept + same memory snapshot (true replay) vs. same percept + current memory (what would it do now). Probably both, labeled.
- **[TBD]** Whether traces should be exportable/shareable (e.g. for debugging with someone else). Needs the redaction story to be solid first.
- **[RISK]** Trace volume with full artifacts could grow fast. Mitigation: content-addressing dedups prompts; retention policy; measure in Phase 1.
