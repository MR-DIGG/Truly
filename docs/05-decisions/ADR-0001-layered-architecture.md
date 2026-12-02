# ADR-0001 — Layered architecture (L0–L7)

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** Ian
- **Affects:** Everything. `01-system-architecture.md`, all of `02-layers/`.

## Context

Jason needs to be fast, succinct, capable of deep reasoning, consistent in voice, able to act on the computer under tight control, and fully inspectable. A monolithic "prompt + model call + tools" design makes those goals fight each other: the same prompt can't be tuned for speed and depth, voice rules get buried in instructions, tool access is whatever the model asks for, and observability is whatever got logged.

## Decision

Jason is built as eight layers with explicit contracts between them:

L0 Runtime Substrate · L1 Perception · L2 Memory · L3 Cognition (Process Brain) · L4 Action & Tools · L5 Expression & Voice · L6 Observability Backend · L7 Governance & Safety.

Each layer has one responsibility, declared inputs/outputs (`data-contracts.md`), its own event vocabulary, and its own failure modes. Layers may be rewritten independently. L3 is a state machine of cognitive stages, not a single model call.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Single agent loop (one prompt, tool-calling model, loop until done) | Fastest to build; well-trodden | Speed/depth tradeoff is global; voice and policy live in one prompt; tracing is ad hoc; tool access is model-initiated | Violates P1, P2, P4, P6 |
| Multi-agent (separate "planner", "critic", "voice" agents with their own prompts and memories) | Clean separation of roles | Agents drift into different personalities; shared memory becomes a coordination problem; latency multiplies | Violates P3 (two speeds, *one* mind) |
| Pipeline of microservices | Strong isolation; independently deployable | Massive overhead for a single-user local system; network hops on the hot path | Violates P8 |
| Layered monolith with event bus (chosen) | Clear contracts; single process for speed; isolation where it matters (L6 sibling, L4 sandbox) | More up-front design; discipline required to keep layers from leaking | — |

## Consequences

- Easier: testing a layer in isolation; swapping a model provider; rendering the brain's state; adding a capability without touching cognition.
- Harder: resisting the urge to shortcut across layers; keeping contracts versioned.
- Must do: write and maintain `data-contracts.md`; enforce that every layer boundary is an event-emitting one.
- Giving up: the simplicity of a 200-line agent loop.

## Revisit when

A layer boundary is being crossed "just this once" more than twice in a phase — that's a sign the boundary is in the wrong place, and the fix is to move it, not to keep crossing it.
