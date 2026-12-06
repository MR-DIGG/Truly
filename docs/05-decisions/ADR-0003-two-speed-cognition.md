# ADR-0003 — Two-speed cognition: fast path and deliberate path, one mind

- **Status:** Superseded by ADR-0027 (2026-12-06) — one path for every message; the "one mind" part stands.
- **Date:** 2026-10-19
- **Deciders:** Ian
- **Affects:** L3 (router, stage machine), L5 (ceilings per class), `latency-budget.md`.

## Context

"Respond quickly" and "respond smartly" pull in opposite directions when every request goes through the same pipeline. A planning + critique loop costs seconds; a greeting shouldn't pay for it. But splitting into two separate agents risks two personalities and two memories.

## Decision

L3 has a cheap **Router** at its entrance that classifies each request and chooses a path:

- **Fast path:** ROUTE → REASON (single streamed model call) → COMMIT. No PLAN, no CRITIQUE. The REASON output contract includes a reserved `<escalate>` token; emitting it aborts the fast path and re-enters at PLAN.
- **Deliberate path:** full ROUTE → PLAN → REASON/ACT* → DRAFT → CRITIQUE → COMMIT.

Both paths share: memory (L2), voice (L5), policy (L7), trace (L6), and the same persona in prompts. The router decides *depth of thought*, never *identity*. The router must never be the main model; it is heuristics, a classifier, or a tiny model, with a hard 60 ms allocation.

Policy (L7) can force certain request classes or capabilities onto the deliberate path regardless of router confidence.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| One path, always deliberate | Simplest; always "smart" | Every greeting costs 3–5 s; violates P2 | Too slow |
| One path, always fast, model decides to call tools | Simple; fast | No planning or self-check for hard tasks; tool use is model-initiated with no plan to display | Not smart enough; weak trace |
| Two separate agents | Clean | Personality and memory drift; doubles prompt maintenance | Violates P3 |
| Model-chosen depth (ask the main model "is this hard?") | Accurate | The question itself costs a main-model round trip | Defeats the purpose |
| Router + shared stage machine (chosen) | Fast where possible, deep where needed, one persona | Router errors; needs an escalation valve | — |

## Consequences

- Easier: hitting the 600 ms TTFT target; keeping hard tasks well-structured.
- Harder: router quality matters; mis-routing is visible to the user as either slowness or shallowness.
- Must do: track escalation rate as a first-class metric in L6; build Router v0 as heuristics so it's debuggable, and only distill a model once there's trace data.
- Giving up: a single uniform pipeline.

## Revisit when

Escalation rate is persistently > 15 % (router under-routing) or the fast path is caught giving shallow answers to things that needed tools (router over-routing — detectable via user follow-ups that immediately escalate).
