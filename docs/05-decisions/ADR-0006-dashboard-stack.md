# ADR-0006 — Dashboard stack

- **Status:** Accepted (2026-10-21 — Ian delegated the decision; accepted as proposed)
- **Date:** 2026-10-19
- **Deciders:** Ian (delegated to Claude)
- **Affects:** L6. Resolves Q3 in `07-open-questions.md`.

## Context

The dashboard's defining view is a **live pipeline** of the process brain: nodes that light up as `brain.*` events arrive, side-branches for tool calls, loop arrows for critique revisions, and — in Phase 5 — a DAG for parallel steps. It also needs tables (traces, audit), a firehose, and a memory inspector. It runs locally, served by L6, and should rebuild in seconds. Requirements: SSE-friendly state, a graph renderer that tolerates per-event updates, no build friction.

## Decision

**A small single-page app: TypeScript + a lightweight component framework + a graph layout library, built with a fast bundler, served as static files by L6.**

Specifics (to be confirmed at Phase 1 kickoff by a one-day spike, not an ADR):
- Component layer: a minimal reactive framework — the live view is a function of an event-derived store, so pick whatever makes "store updates → DOM" cheapest to reason about. Candidates: Svelte, SolidJS, Preact + signals.
- Graph: a layout library that does hierarchical/DAG layout (ELK or dagre) with rendering in plain SVG controlled by the component layer. Avoid full "diagram editor" libraries; the graph is read-only.
- State: one in-memory store fed by the SSE firehose, filtered by `request_id`; the Process Brain view is a pure projection of it. This is also the acceptance test for ADR-0002.
- Styling: minimal. Dark-first (it's a monitoring surface). One accent per layer, consistent across every view.
- No server-side rendering, no router heavier than hash routing, no state library beyond the framework's own.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| React + a full charting/graph suite | Ecosystem | Heavier than the problem; per-event re-render cost needs care | Not wrong, just more than needed |
| Terminal UI (TUI) | Zero web stack; fits an engineer's workflow | Live pipeline graph and artifact inspection are painful in a terminal; no shareable views later | Could be a *second* client later |
| Grafana / existing observability tool | No UI to write | Spans are cognitive, not HTTP; custom pipeline view would be a plugin fight | Wrong semantic fit |
| Server-rendered HTML with htmx | Simple | Live graph updates are awkward; DAG rendering client-side anyway | Half the app ends up in JS regardless |
| Small SPA (chosen) | Matches the live, graph-centric requirement with the least machinery | Must build it | — |

## Consequences

- Easier: live view as a pure projection of events; swapping graph layout engines; adding views.
- Harder: two toolchains (see ADR-0005); keeping the SPA small as views accumulate.
- Must do: a one-day spike rendering a synthetic 8-node trace with a loop and a side-branch, updating live from a fake SSE feed. If the spike is miserable, revisit before building Overview.
- Giving up: off-the-shelf dashboards.

## Revisit when

The Phase 5 DAG view needs interaction (drag, collapse) beyond what plain SVG + layout gives comfortably, or a second client (TUI, mobile) makes a shared view-model layer worth extracting.

## Spike result (2026-10-21)

The one-day spike chose **no framework**: plain TypeScript with a small hand-written render layer, and our own SVG layout for the process-brain "thread" (stations on a line, tool tags hanging below, revise loops as arcs). The pipeline is mostly linear with branches, so a general DAG layout library wasn't needed yet. This keeps the dashboard at zero third-party runtime code, which fits ADR-0009 (offline, self-contained) with nothing to vendor or update. The shape of this ADR (small SPA, store-fed projection, SVG) is unchanged.
