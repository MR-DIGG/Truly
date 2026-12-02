# ADR-0005 — Implementation language and event log format

- **Status:** Accepted (2026-10-21 — Ian delegated the decision; accepted as proposed)
- **Date:** 2026-10-19
- **Deciders:** Ian (delegated to Claude)
- **Affects:** All of Phase 1. Resolves Q1 and Q2 in `07-open-questions.md`.

## Context

Phase 1 can't start without a language for the core (L0–L5, L7) and for L6's API, and a format for the L0 event log. Criteria from Q1: good async story, easy subprocess/sandbox control on Windows, mature model-provider SDKs, fast iteration. The hot path is provider-bound (a 400 ms model TTFT dwarfs any interpreter overhead), so raw language speed is not a criterion.

## Decision

**Python 3.12+ for the core and the L6 API; TypeScript for the dashboard UI only. NDJSON for the event log.**

Specifics:
- Core: a single package with one subpackage per layer (`jason/l0_runtime`, `jason/l3_brain`, …). `asyncio` throughout. Pydantic (or equivalent) models generated from the `data-contracts.md` schemas so the contracts are the code.
- L6 API: same language, separate process, same contract models. HTTP + SSE via a lightweight ASGI framework.
- Dashboard: TypeScript, built as static files served by L6. Stack is ADR-0006.
- Event log: newline-delimited JSON, one envelope per line, UTF-8, rotated at 256 MB. Artifacts stored as separate content-addressed files, not inline.
- Schemas: JSON Schema is the canonical, language-neutral form; Python and TypeScript types are generated from it so both processes agree.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| TypeScript end-to-end | One language; good async; dashboard native | Subprocess/sandbox control on Windows is clumsier; model SDK ecosystem is a half-step behind Python's for embeddings, local models, STT/TTS | Python wins on L1/L2/L4 ecosystem |
| Rust / Go core | Speed; single binary | Iteration speed; hot path doesn't need it; thin AI ecosystems | Violates P8 for this phase |
| Python core + Python dashboard (server-rendered) | One language | Live pipeline graph with SSE is a poor fit for server rendering | Dashboard needs a real frontend |
| Binary event log (msgpack / protobuf) | Compact; faster parse | Not greppable; needs tooling to inspect; premature | NDJSON until volume says otherwise |
| SQLite as the event log itself | Queryable | Couples L0 to a DB; L6 already stores in SQLite; two writers to one file across processes is a bad start | Log is append-only text; L6 indexes it |

## Consequences

- Easier: Phase 1 velocity; using any model/STT/TTS SDK; debugging by reading the log.
- Harder: two languages (Python + TypeScript) means two type systems — mitigated by generating both from JSON Schema.
- Must do: set up schema → type generation before writing the first event; pin Python version; decide the ASGI framework and the schema-model library at Phase 1 kickoff (minor, no ADR).
- Giving up: single-language simplicity.

## Revisit when

L6 measures the event log at > 1 GB/day under normal use (then consider compaction or binary), or a Phase 3 sandbox spike shows Python's Windows process control is inadequate (then consider a small Rust/Go helper for L4 executors only, not a rewrite).
