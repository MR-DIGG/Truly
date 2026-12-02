# Contributing to the Jason design docs

Phase 0 is documentation-only. These conventions keep the docs coherent as they grow.

## Document conventions

- **One concern per file.** If a doc starts covering two things, split it.
- **Specs describe; ADRs decide.** A layer spec says what the layer does. If you want to change *why* it does it that way, write an ADR, get it accepted, then update the spec and link the ADR.
- **Every layer spec has the same sections**, in this order:
  1. Purpose
  2. Responsibilities / Non-responsibilities
  3. Inputs and outputs (link to `data-contracts.md`)
  4. Internal components
  5. Events emitted (link to `event-and-trace-model.md`)
  6. Failure modes and degradation
  7. Latency allocation (link to `latency-budget.md`)
  8. Open questions
- **Numbers over adjectives.** "Fast" is not a requirement; "p95 first token < 600 ms" is.
- **Mark uncertainty.** Use `[TBD]` for undecided, `[ASSUMPTION]` for things we're proceeding on without evidence, `[RISK]` for known hazards.
- **Dates in ISO 8601.** `2026-10-19`, never `10/19/26`.

## Decision authority

Claude is the project director (`CLAUDE.md`): it writes ADRs and accepts them, and Ian can veto or overrule any of them. Ian-only areas: the Core persona, hard voice rules, the offline rule, and tier 4 permissions.

## Architecture Decision Records

Copy `docs/05-decisions/ADR-template.md`, number it sequentially, fill it in. Status moves `Proposed → Accepted | Rejected | Superseded`. Never delete an ADR; supersede it.

## Changelog

Append a dated line to `CHANGELOG.md` for any change that alters a contract, a decision, or a roadmap phase. Typo fixes don't need an entry.

## Naming

- Layers: `L0`–`L7`, always with the number.
- Events: `dot.separated.lowercase`, namespace first (`brain.step.completed`).
- Types in contracts: `PascalCase` (`Percept`, `ToolRequest`).
- Fields: `snake_case`.
