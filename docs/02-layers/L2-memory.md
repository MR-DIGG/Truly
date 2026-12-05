# L2 — Memory

## 1. Purpose

L2 gives Jason continuity. It holds what's happening right now, what has happened before, what is known to be true, and how to do things. It is read before the brain thinks and written after it speaks. The four stores have different lifetimes and retrieval mechanics on purpose; collapsing them into "a vector DB" is the mistake this layer exists to avoid.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Maintain four stores (below) with explicit retention policies.
- Serve a single `recall(Percept, budget) -> Context` call to L3 that assembles the most relevant material within a token/time budget.
- Accept `remember(ExchangeRecord)` after each request; synchronously write the episodic record, asynchronously extract semantic facts.
- Expose memory contents to L6 for inspection ("what does Jason think it knows about X?").
- Support forget/correct operations that are auditable.

**Does not:**
- Decide what is important (L3 does, by marking salience in the `ExchangeRecord`).
- Embed or call models directly — it uses the L0 adapter registry for embeddings and for the extraction model.

## 3. Inputs and outputs

- `recall(percept, budget) -> Context` — returns `{ working[], episodic[], semantic[], procedural[], provenance[] }`.
  - `working[]` holds the current conversation (session, ADR-0022) only: its last ≤ 12 turns. A session ends at a pause of 2 hours or more (`SESSION_GAP_S`) or when Ian presses New conversation. Older turns of a long session come back as `rolling` (a running summary); earlier sessions come back as summaries (`conversations[]`) and through `episodic[]` search, never as replayed turns.
  - `facts[]` (semantic) are always included within `FACTS_BUDGET_CHARS`. `note` says what was just remembered or forgotten on Ian's word.
- `remember(record: ExchangeRecord)` — fire-and-forget from L3's COMMIT stage.
- `forget(query | id)`, `correct(id, new_value)` — administrative, always emit audit events.
- `inspect(store, query)` — read-only, for L6.

## 4. The four stores

| Store | Holds | Lifetime | Retrieval | Backing (Phase 1 assumption) |
|---|---|---|---|---|
| **Working** | The current thread: last N turns, active plan, pending tool results, scratch notes from L3. | Thread session; evicted by recency/size. | Direct load by `thread_id`. | In-memory, checkpointed to SQLite so a restart doesn't lose the thread. |
| **Episodic** | Every exchange as a record: percept, final response, trace reference, salience score, timestamp. | Long-lived; compacted/summarized past a horizon. | Hybrid: recency window + embedding similarity + keyword. | SQLite + embedding index (sqlite-vec or equivalent). |
| **Semantic** | Durable facts and preferences, each with provenance (which exchange produced it) and confidence. "User's project folder is X." "User prefers terse answers in the morning." | Until corrected or forgotten. | Structured query by subject/predicate + embedding fallback. | SQLite, structured table + optional embedding. |
| **Procedural** | How to do things: tool usage patterns that worked, multi-step recipes, user-specific conventions ("when I say 'the deck' I mean file Z"). | Until superseded. | Keyed by task signature + embedding. | SQLite; initially hand-curated, later learned from successful traces. |

### Recall assembly

`recall` runs stores **in parallel**, each with its own sub-budget, then merges by a relevance score and trims to the total budget. Working memory is always included first. The assembled `Context` carries **provenance** per item so L3 can cite why it believes something and L6 can display it.

### Salience and extraction

After COMMIT, L3 hands L2 an `ExchangeRecord` with a `salience` (0–1) and optional `facts_hint[]`. Episodic write is immediate. Semantic extraction runs in a background task: a small model reads the exchange and proposes `(subject, predicate, object, confidence)` triples; those above a threshold are written with provenance; those below are queued for later confirmation. Extraction must never block the user's next turn.

### As built (ADR-0022)

Working, episodic and semantic are built; conversation summaries are a fifth store (`sessions`). Semantic extraction and summaries are done by the keeper (`l2_memory/keeper.py`) per finished conversation, idle-only, rather than per exchange. Procedural memory is not built yet.

## 5. Events emitted

```
memory.recall.started      { request_id, budget_tokens }
memory.recall.completed    { request_id, counts{working,episodic,semantic,procedural}, duration_ms, provenance_ids[] }
memory.store.hit           { request_id, store, item_id, score }
memory.store.miss          { request_id, store }
memory.write.episodic      { request_id, record_id, salience }
memory.extract.started     { record_id }
memory.extract.completed   { record_id, facts_written, facts_queued }
memory.forget              { target, reason, actor }           (audit)
memory.correct             { item_id, old_hash, new_hash, actor } (audit)
memory.session.started     { session_id, reason }
memory.session.ended       { session_id, reason: pause|new_conversation, turns, actor }
memory.fact.saved          { fact_id, source: ian|truly, updated, replaces, preview }
memory.fact.restored       { fact_id, actor }
```

## 6. Failure modes and degradation

| Failure | Behavior |
|---|---|
| Embedding provider down | Recall falls back to recency + keyword; `memory.store.miss {reason: embed_unavailable}` and dashboard warning. |
| Store corrupted | Working memory rebuilds from the event log (it's event-sourced); episodic/semantic flagged read-only until repaired. |
| Recall exceeds time budget | Return what's assembled so far; emit `memory.recall.completed {partial: true}`. |
| Extraction produces contradictory facts | Both kept with provenance; a `contradiction` flag surfaces in L6 for human resolution. Jason prefers the more recent one when forced to choose, and says so. |

## 7. Latency allocation

- Working memory load: **< 5 ms**.
- Full `recall` (all four stores, parallel): **< 80 ms** p95 on the fast path, **< 250 ms** on deliberate (larger budget).
- Episodic write: **< 10 ms** (append).
- Extraction: off the request path entirely.

## 8. Open questions

- **[TBD]** Vector store: sqlite-vec / LanceDB / a plain in-memory index rebuilt at boot. Lean: whatever keeps the Phase 1 footprint to one SQLite file.
- **[TBD]** Episodic compaction strategy: rolling summaries per day/week vs. keeping everything and relying on retrieval. Lean: keep everything in Phase 1; measure.
- **[TBD]** Whether procedural memory is written automatically from successful traces (risk: learning bad habits) or only when the user confirms "remember how you did that."
- **[RISK]** Semantic extraction can confidently store wrong facts. Mitigation: provenance on everything, confidence shown in L6, easy `correct`/`forget`.
