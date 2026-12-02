# Data Contracts

The types that cross layer boundaries. Principle P5: layers talk through these, not through each other's internals. Notation is a language-neutral pseudo-schema; the Phase 1 deliverable is a real schema set (JSON Schema or typed-language definitions) generated from one source.

`?` marks optional. All timestamps UTC ISO 8601. All IDs are ULIDs.

## L1 → L3: `Percept`

```
Percept
  request_id       id
  thread_id        id
  channel          "text_ui" | "cli" | "voice_in" | "file_watch" | "system" | "scheduler"
  modality         "text" | "audio" | "event"
  text             string                 // canonical text (transcript for audio)
  attachments[]    { kind, name?, path?, mime?, bytes?, artifact_hash? }
  received_at      ts
  hints[]          { name, value }        // "has_question", "mentions_path", "language", ...
  transcript?      { confidence, partials_count, duration_ms }
```

## L2 ↔ L3: `Context`, `ExchangeRecord`

```
Context
  request_id       id
  working[]        Turn                   // recent turns in this thread
  episodic[]       MemoryItem
  semantic[]       MemoryItem
  procedural[]     MemoryItem
  budget_used      { tokens, ms }
  partial          bool                   // true if a store timed out

MemoryItem
  id, store, text, score, created_at
  provenance       { request_id?, event_id?, source: "exchange" | "user_stated" | "extracted" | "manual" }
  confidence?      0..1                   // semantic only

Turn
  role             "user" | "jason" | "system"
  text
  request_id
  at               ts

ExchangeRecord                            // L3 → L2 at COMMIT
  request_id, thread_id
  percept_summary  string
  response_summary string
  response_hash    sha256
  salience         0..1
  facts_hint[]?    string                 // things L3 thinks are worth extracting
  path, request_class
```

## L3 internal (exposed via events/artifacts): `Plan`, `Step`, `Critique`

```
Plan
  request_id
  steps[]          Step
  rationale        string ≤ 280 chars

Step
  id               "s1", "s2", ...
  goal             string
  needs_tool?      { capability, scope_hint }
  done_when        string
  depends_on[]?    step ids              // Phase 3: parallelism
  status           pending | running | done | failed | skipped
  output?          { kind: "content" | "tool_result" | "ask_user", ref: artifact_hash }

Critique
  verdict          "accept" | "revise" | "abort"
  checks[]         { name, pass: bool, note? }     // e.g. "answers_the_question", "facts_supported", "policy_ok", "voice_hard_rules"
  revise_notes?    string
  loop_index       int
```

## L3 → L5: `CommittedResponse`

```
CommittedResponse
  request_id, thread_id
  content          string                 // final content, markdown-ish
  request_class
  channel
  flags[]          "truncated_plan" | "critique_exhausted" | "partial_tool_failure" | "escalated"
  citations[]?     { memory_item_id | artifact_hash, span }
  stream?          async iterator of content chunks   // fast path
```

## L5 → channel: `Utterance`

```
Utterance
  request_id
  text             string                 // shaped
  format           "markdown" | "plain" | "speech"
  segments[]       { seq, text, audio_ref? }
  rules_applied[]  string
```

## L3 ↔ L4: `ToolRequest`, `ToolResult`

```
ToolRequest
  tool_request_id  id
  request_id, step_id
  capability       string                 // "fs.read_file"
  args             object                 // validated against capability.input_schema
  scope            { type, value }        // derived from args by L4 if omitted
  dry_run          bool = false
  reason           string ≤ 140           // the step's goal; shown in confirmation prompts

ToolResult
  tool_request_id
  ok               bool
  output?          object                 // conforms to capability.output_schema
  summary          string ≤ 280           // template-generated
  error?           { class, message, retryable: bool }
  artifacts[]      { kind, hash, bytes }
  usage            { duration_ms, cpu_ms?, bytes_read?, bytes_written? }
  undo_hint?       string                 // reversible side effects
```

## L4 ↔ L7: `PermissionQuery`, `PermissionDecision`

```
PermissionQuery
  tool_request_id
  capability, scope, tier_required, side_effects
  requested_by     { request_id, step_id, reason }

PermissionDecision
  tool_request_id
  decision         "allow" | "deny" | "ask"
  grant_type?      "policy" | "standing" | "session" | "once"
  rule             string                 // which rule fired
  reason           string                 // human-readable
  ask_prompt?      string                 // when decision = ask
```

## L7 → L3: `Policy` (snapshot)

```
Policy
  version, hash
  bounds           { max_steps, max_critique_loops, soft_ms, hard_ms, tool_calls_per_request }
  escalation       { always_deliberate[], always_critique[], always_confirm_capabilities[] }
  budget_remaining { tokens, cost_usd }
```

## L0: `ModelProvider` interface (ADR-0004)

```
ModelProvider
  name
  capabilities     { streaming: bool, tools: bool, cache: bool, max_context }
  complete(req: ModelRequest) -> ModelResponse
  stream(req: ModelRequest)   -> async iterator<ModelChunk>
  embed(texts[])              -> vectors[]            // optional
  health()                    -> { ok, p95_ms, error_rate }

ModelRequest
  model, messages[], params { temperature, max_tokens, stop[] }, prompt_version, cache_hint?
ModelResponse
  text, usage { input_tokens, output_tokens, cached_tokens }, finish_reason, raw_ref?: artifact_hash
```

Also `TranscriberProvider` (L1) and `VoiceEngineProvider` (L5) with the same adapter pattern.

```
VoiceEngineProvider                       // ADR-0008
  name
  capabilities     { streams_text_in, tags, nl_direction, custom_voice, context_turns: int }
  render(note: PerformanceNote) -> engine_markup
  stream(markups: async iterator, voice_id) -> async iterator<AudioChunk>
  health()         -> { ok, p95_first_audio_ms, error_rate }

PerformanceNote
  seq, text
  emotion          neutral | warm | dry | amused | concerned | focused | tired | pleased
  energy           0..1
  pace             slow | normal | brisk
  emphasis[]       word indices
  pause_before_ms? 0..800
  nonverbal?       laugh_short | breath | hm | sigh | none

CommittedResponse.delivery_hints?  { tone?: string, notes?: string }   // from L3 → Director
```

## Versioning

Every contract carries an implicit `schema_version`; breaking changes bump it and require an ADR. Events record the schema version in use so old traces remain readable.

## Open questions

- **[TBD]** Typed language for the canonical schema source (depends on implementation language — see `07-open-questions.md`).
- **[TBD]** Whether `Context` should carry pre-rendered prompt text or stay structured and let L3's `ContextBuilder` render. Lean: structured; rendering is L3's concern and prompt-version-dependent.
