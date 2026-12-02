# ADR-0002 — Event-sourced tracing as the observability backbone

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** Ian
- **Affects:** L0 (bus/log), L6 (entire layer), every layer's event vocabulary, `event-and-trace-model.md`.

## Context

The requirement is a backend that shows "the status of them at any given time including each step of their process brain." Two ways to get there: layers expose state on request (pull), or layers announce state changes as they happen (push) and the backend reconstructs state from the stream.

## Decision

**Push.** Every layer emits typed, immutable, schema-validated events to a shared bus; L0 appends them to a durable log; L6 is a subscriber that builds traces and live state from the stream and never queries other layers for cognitive state. Large payloads are content-addressed artifacts referenced from events. A trace *is* the set of events for a `request_id`.

The acceptance test: the dashboard must be able to draw the process brain from events alone, with no other API.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Pull: L6 polls each layer's `/state` | Simple to start | Misses transitions between polls; couples L6 to every layer's internals; "what happened" needs a separate log anyway | Can't show *each step* reliably |
| Conventional logging + log search | Zero design cost | Unstructured; no spans; no replay; dashboard becomes a grep UI | Violates P1 |
| OpenTelemetry end-to-end | Mature tooling, exporters, viewers | Span model is generic — the dashboard wants cognitive semantics (plan, critique, escalate), not HTTP semantics; adds dependency weight for a local app | Borrow the shape, keep our envelope; add an OTel exporter later if wanted |
| Event sourcing (chosen) | Complete history; replay; L6 decoupled; testing = asserting on events; dashboard can be built against synthetic events before the brain exists | Must design events up front; volume management | — |

## Consequences

- Easier: live dashboard; trace explorer; replay; testing; building L6 in Phase 1 before L3 exists.
- Harder: every new behavior needs an event designed first; artifact storage and retention need attention.
- Must do: `events.schema.json` registry with publish-time validation; `summary` field on every `.completed` event; secrets denylist at the bus.
- Giving up: the option to add observability "later."

## Revisit when

Event volume or artifact storage becomes a measurable problem (Phase 1 will tell), or a second consumer of the stream (e.g. a remote L6) forces a protocol decision.
