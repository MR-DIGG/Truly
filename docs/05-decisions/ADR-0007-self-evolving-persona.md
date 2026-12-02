# ADR-0007 — Self-evolving persona

- **Status:** Accepted
- **Date:** 2026-10-21
- **Deciders:** Ian (requirement), Claude (mechanism)
- **Affects:** L5 (persona store, persona lint), L3 (reflection process), L4 (`jason.persona.*` capabilities), L7 (tiers, rate limits), L6 (Persona view), L2 (evidence), `voice-contract.md` §1.

## Context

Ian's requirement: Jason should be able to edit his own personality prompt so it grows over time. A persona fixed at design time can't learn that Ian hates being told about permission tiers, can't pick up a running joke, can't form opinions from working together.

The risk is drift. A model editing its own instructions can slowly sand itself into something blander, wordier, or more sycophantic. Each edit looks reasonable and the sum doesn't. The earlier design rejected self-modification outright ("proposes, never applies"). That's safe, but it doesn't give Ian what he asked for.

The fix is to keep the self-editing inside a container that can't break the parts that matter, and to make every change visible and reversible. That fits the rest of the design, which is built around transparency.

## Decision

**Split the persona into a fixed Core and a Living layer. Jason edits the Living layer himself, inside guardrails; the Core and the hard rules only change by Ian's hand.**

### 1. Three tiers of "who Jason is"

| Part | Where | Who can change it | Tier |
|---|---|---|---|
| **Hard rules** (no preamble, length ceilings, etc.) | `voice-contract.md` §2, enforced by the Shaper | Ian only | 4 |
| **Core persona** | `voice-contract.md` §1a | Ian only; Jason can *propose* edits | 4 (apply) / 0 (propose) |
| **Living persona** | `persona/living.md`, versioned | Jason, through `jason.persona.edit` | 2 |

Every stage prompt gets Core + current Living. Hard rules apply after generation, no matter what the persona says. So even if the Living layer says something wrong, the Shaper still cuts preambles and enforces length limits.

### 2. When Jason edits

- **Direct feedback.** Ian says "stop doing X" or "I like when you Y." L3 recognizes it as persona feedback, makes the edit during that request, and says so in one line (pair 030). This is the main path and the fastest way the persona grows.
- **Reflection.** A background L3 process (not tied to a request) runs after every ~25 exchanges or once a day, whichever comes first. It reads recent traces, user corrections, `voice.shaping.conflict` events, and the current Living persona, then proposes at most 3 edits. Each edit carries its evidence (trace IDs) and a one-line reason.
- **Condensing.** When `living.md` gets close to its size cap, reflection must merge or drop lines before it can add new ones. The cap is what forces him to work out what actually matters.

### 3. Guardrails on every edit

An edit goes through four checks before it's applied:

1. **Scope check.** It can only touch `persona/living.md`. Writes to anywhere else are tier 4.
2. **Contradiction check.** A small model compares the edit against Core §1a and the hard rules. If it contradicts either ("be more enthusiastic and open with a friendly greeting"), it's rejected and logged.
3. **Regression check.** The voice-lint soft-rule fixtures (pairs 001–030) are run with the *proposed* persona. If the hard-rule fire rate goes up by more than 5 points, or average length on `factual_q` grows by more than 20 %, the edit is rejected. Sycophancy and bloat show up here as numbers.
4. **Rate and size limits** (L7 policy): at most 5 applied edits per day, `living.md` capped at 600 words, each edit at most 3 lines.

Lines Ian marks as **pinned** (`<!-- pinned -->`) can't be removed or reworded by Jason.

### 4. Versioning and rollback

- Every applied edit creates a new version of `living.md` (v1, v2, …) stored content-addressed by L6. Nothing is overwritten.
- Each version records: diff, reason, evidence trace IDs, trigger (feedback / reflection / condense), and check results.
- Ian can revert to any version in one click from the dashboard, or by saying "undo that personality change." A revert is itself a version, so history is kept.
- **Drift alarm.** Every week L6 compares the current persona's lint scores to the v1 seed. If they've gotten worse by more than a threshold, the dashboard shows a banner and reflection pauses until Ian acknowledges it.

### 5. Visibility

Persona edits are first-class events (`persona.*` namespace, see `event-and-trace-model.md`) and have their own dashboard view: a timeline of versions, a diff for each one, the evidence behind it, the check results, and revert/pin buttons. If Jason changed who he is, Ian can see exactly when, why, and what it was based on.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Fixed persona, Ian edits by hand | Zero drift risk | Doesn't grow; Ian has said he doesn't want to hand-write this | Fails the requirement |
| Jason proposes, Ian approves every change | Safe | Turns Ian into a reviewer of his assistant's diary; adds friction to the main growth path | Too much friction; fine for Core, wrong for Living |
| Jason edits the whole persona freely | Maximum growth | Drift; can erode the hard rules through wording | Unsafe |
| Fine-tuning a model on Jason's history | "Real" learning | Expensive, opaque, not reversible line by line, breaks provider-agnosticism (ADR-0004) | Violates P1 and P7 |
| Core + Living with guardrails (chosen) | Grows on its own; Core and hard rules can't be eroded; every change is visible and reversible | More machinery: reflection process, lint gate, versioning | — |

## Consequences

- Easier: Jason picks up preferences from offhand feedback; the persona reflects real use rather than design-time guesses.
- Harder: the voice-lint fixture set becomes load-bearing — it's the regression gate, so it needs to be good. Reflection costs tokens (budgeted under L7).
- Must do: build the persona store and the `jason.persona.*` capabilities in Phase 2 alongside the Shaper; build reflection after Phase 2's exit criteria are met, so there's a stable baseline to compare against.
- Giving up: a persona that's fully predictable from the docs alone. To know who Jason is now, read `living.md`.

## Revisit when

The drift alarm fires more than twice in a month (guardrails too loose), or fewer than one edit a week survives the checks over a month (guardrails too tight, or reflection isn't finding anything — check which).
