# ADR-0004 — Model-agnostic provider adapters

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** Ian
- **Affects:** L0 (`ModelProviderRegistry`), L1 (STT), L3 (all model calls), L5 (TTS, restyler), `data-contracts.md`.

## Context

The model landscape changes quarterly. Latency, cost, and quality differ by provider and by task. Jason's fast path cares about TTFT; its PLAN stage cares about reasoning quality; its ROUTE and CRITIQUE stages care about cost. Hardwiring one provider's SDK into L3 would make every one of those a rewrite.

## Decision

All model access goes through a `ModelProvider` interface owned by L0 (`complete`, `stream`, `embed`, `health`), with concrete adapters per provider registered by name. L3 stages and L5's restyler are configured with a provider+model *name*, not an SDK. The same pattern applies to `TranscriberProvider` (L1) and `VoiceEngineProvider` (L5, see ADR-0008).

Every model-call event records `provider`, `model`, `prompt_version`, `params`, and artifact hashes for full input/output, so traces are comparable across providers and replay is possible.

Phase 0 deliberately does **not** choose providers. Phase 2 benchmarks do.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Pick one provider SDK and use it directly | Fastest start; full feature access | Lock-in; every stage pays the same latency profile; switching is a rewrite | Violates P7 |
| Use an existing abstraction library (LiteLLM-style) | Many providers out of the box | Another dependency with its own abstraction choices; may not expose streaming/caching semantics the way L3 wants | May be used *inside* an adapter, but the interface is ours |
| Our own thin interface + adapters (chosen) | Exactly the surface Jason needs; per-stage choice; traces normalized | We maintain adapters | — |

## Consequences

- Easier: per-stage model choice; A/B by replaying traces on a different provider; local models for cheap stages.
- Harder: provider-specific features (prompt caching, tool-calling formats) must be mapped into the interface via `capabilities` flags.
- Must do: keep the interface small; one adapter in Phase 2, a second before Phase 5 to prove the abstraction holds.
- Giving up: some provider-specific conveniences until they're mapped.

## Revisit when

An adapter needs a feature that can't be expressed without leaking provider specifics into L3 — then either extend the interface deliberately (ADR) or accept that feature as unsupported.
