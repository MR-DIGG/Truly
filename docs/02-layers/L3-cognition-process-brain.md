# L3 — Cognition (the Process Brain)

> **Since ADR-0027 (2026-12-06):** the stage machine below is historical. Every message now runs one TURN loop (`Brain._turn`, `prompts/turn.md`): tools as needed, then `done` with the reply; one honest check in code (`unbacked_claims` → one nudge → `what_happened`); no router model, planner, critique, escalate tag, or length trimming. Read ADR-0027 first.

## 1. Purpose

L3 is where Jason thinks. It takes a `Percept` and a `Context`, decides how hard to think, thinks that hard, uses tools if needed, drafts an answer, checks it, and commits. Every stage is a named step that emits events, so the whole chain of thought is visible in L6 as it happens.

The phrase **process brain** means exactly this: not a single model call, but a small, explicit state machine whose states are cognitive stages. The model is called *inside* stages; it does not *replace* them.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Route each request to the fast or deliberate path (ADR-0003).
- Execute the stage machine: ROUTE → [PLAN] → REASON → [ACT]* → DRAFT → [CRITIQUE] → COMMIT.
- Request tools from L4 via `ToolRequest`; never execute anything itself.
- Produce a `CommittedResponse` for L5 and an `ExchangeRecord` for L2.
- Emit a step-level trace with the inputs, outputs, model usage, and timing of every stage.
- Honor L7 controls: pause, cancel, budget exhaustion, escalation requirements.

**Does not:**
- Apply persona or format (L5). L3's output is content, not prose polish. (It is still written in Jason's voice because the model is prompted that way, but L5 has the final say on shape and length.)
- Execute tools (L4), check permissions (L4/L7), store memory (L2).

## 3. Inputs and outputs

- **In:** `Percept` (L1), `Context` (L2), `Policy` snapshot (L7), `ToolResult` (L4, during ACT).
- **Out:** `CommittedResponse` (→ L5), `ExchangeRecord` (→ L2), `ToolRequest` (→ L4), trace events (→ bus).

## 4. The stage machine

```
                 ┌──────────┐
   Percept ────► │  ROUTE   │  cheap classifier; picks path + request class
   Context ────► └────┬─────┘
                      │
        ┌─────────────┴──────────────┐
        │ fast                       │ deliberate
        ▼                            ▼
   ┌──────────┐                 ┌──────────┐
   │  REASON  │ (single call,   │   PLAN   │  decompose into steps[]
   │  stream) │  may emit       └────┬─────┘  each: goal, needs_tool?, done_when
   └────┬─────┘  <escalate>          │
        │                            ▼
        │                       ┌──────────┐     ┌──────────┐
        │                       │  REASON  │ ◄──►│   ACT    │ ToolRequest → L4
        │                       │ (step i) │     │ (await)  │ ToolResult  ← L4
        │                       └────┬─────┘     └──────────┘
        │                            │  next step / replan (bounded)
        │                            ▼
        │                       ┌──────────┐
        │                       │  DRAFT   │  assemble answer from step outputs
        │                       └────┬─────┘
        │                            ▼
        │                       ┌──────────┐
        │                       │ CRITIQUE │  self-check vs. goal, facts, policy
        │                       └────┬─────┘  verdict: accept | revise(→REASON) | abort
        │                            │
        └──────────────┬─────────────┘
                       ▼
                  ┌──────────┐
                  │  COMMIT  │  → CommittedResponse, ExchangeRecord
                  └──────────┘
```

### Stage definitions

| Stage | What it does | Model call? | Bounded by |
|---|---|---|---|
| **ROUTE** | Classifies the percept into a `request_class` (e.g. `chit_chat`, `factual_q`, `follow_up`, `task_simple`, `task_tool`, `task_multi`, `ambiguous`) and picks `path ∈ {fast, deliberate}` with a confidence and a one-line reason. | Tiny model or classifier only. Never the main model. | < 60 ms |
| **PLAN** | Produces `steps[]`, each with `goal`, `needs_tool` (and which), `done_when`, and an estimated cost. Plans are short — a plan with > 8 steps is a smell and triggers a "decompose or ask" check. | Main model (deliberate) | 1 call |
| **REASON** | Thinks about one step (or the whole request on fast path). Output contract: either `content` or a `ToolRequest` or `<escalate>` (fast path only) or `<ask_user>`. | Main model | 1 call per step; max N steps per request (policy) |
| **ACT** | Hands `ToolRequest` to L4; awaits `ToolResult`; writes it into working memory. Pure orchestration, no model. | No | Tool timeout (per capability) |
| **DRAFT** | Assembles the step outputs into one candidate answer. On deliberate path this is a model call with all step outputs in context; on fast path it is the REASON output verbatim. | Main model (deliberate) | 1 call |
| **CRITIQUE** | Reads the draft against: the original goal, the facts retrieved/obtained, L7 policy, and the voice contract's hard rules. Returns `accept`, `revise` (with specific notes → bounded loop back to REASON), or `abort` (with reason → L5 explains to user). | Main or secondary model | Max 2 revise loops (policy) |
| **COMMIT** | Freezes the response, computes `salience` for L2, emits the final events. | No | — |

### Fast-path escalation

On the fast path, REASON's output contract includes a reserved `<escalate reason="...">` token. If the model emits it, L3 discards the partial output, emits `brain.route.escalated`, and re-enters at PLAN. The user sees a brief "let me think about that properly" via L5 only if the fast path had already started streaming. Escalation rate is a key metric: too high means the router is under-routing; too low (near zero) may mean the fast path is answering things it shouldn't.

### Asking the user

Any stage may return `<ask_user question="...">`. L3 suspends the request (working memory holds the plan), emits `brain.waiting_for_user`, and L5 delivers the question. The next percept with the same `thread_id` resumes the stage machine. This is how ambiguity is handled instead of guessing on anything expensive or irreversible (mirrors the principle in `permissions-model.md`).

### Delivery hints (ADR-0008)

COMMIT may attach `delivery_hints` to the `CommittedResponse`, such as `{tone: "good news"}` after a fix works or `{tone: "careful"}` before a permission prompt. L5's Director uses them; the text itself is unchanged. They're cheap: on the deliberate path they come from the CRITIQUE call, and on the fast path they're omitted unless REASON emits one inline.

### Persona feedback and reflection (ADR-0007)

Two ways the brain changes Jason's living persona:

- **In-request.** When ROUTE or REASON recognizes persona feedback ("stop doing X", "I like it when you Y"), the step emits a `ToolRequest` for `jason.persona.edit` with the proposed line and the current `request_id` as evidence. The reply says it in one line (voice-contract pair 030).
- **Reflection.** A background run of the stage machine, not tied to any user request (`request_class: reflect`, path: deliberate), triggered every ~25 exchanges or daily. Its PLAN reads recent traces, corrections, and `voice.shaping.conflict` events; its REASON proposes ≤ 3 edits with evidence; CRITIQUE checks they're specific and grounded in evidence; COMMIT submits them through `jason.persona.edit`. Reflection runs inside its own L7 budget and shows up in the dashboard like any other trace.

## 5. Internal components

| Component | Role |
|---|---|
| `Router` | Request classification. Starts as heuristics + a tiny classifier; may be replaced by a distilled model later. Must expose its reason string. |
| `Planner` | PLAN stage prompt + schema validation of `steps[]`. |
| `Reasoner` | REASON stage; manages the per-step prompt, the output contract parser (content / ToolRequest / escalate / ask_user), and streaming. |
| `Orchestrator` | Drives the state machine, enforces bounds (max steps, max revise loops, token/time budget from L7), handles pause/cancel. |
| `Critic` | CRITIQUE stage prompt and verdict parser. Prompted to be specific and short: a critique that says "looks good" with no checks listed is itself rejected. |
| `PromptLibrary` | Versioned prompt templates per stage. Every prompt has a version; the version is in every event so a trace can be reproduced. |
| `ContextBuilder` | Assembles the model context per stage from `Context` + working memory + step outputs, within the stage's token budget, with explicit ordering (instructions → policy → memory → conversation → task). |

## 6. Events emitted

This is the richest event namespace in the system. Every stage emits `started`/`completed`; the dashboard's "process brain" view is literally a rendering of these.

```
brain.request.accepted       { request_id, thread_id, percept_summary }
brain.route.decided          { request_id, request_class, path, confidence, reason, duration_ms }
brain.route.escalated        { request_id, from: fast, reason }
brain.plan.created           { request_id, steps[{id, goal, needs_tool, done_when}], model, prompt_version, tokens }
brain.plan.revised           { request_id, reason, steps[] }
brain.step.started           { request_id, step_id, goal }
brain.step.model_call        { request_id, step_id, model, prompt_version, input_tokens, output_tokens, duration_ms, cached }
brain.step.tool_requested    { request_id, step_id, tool_request_id, capability, scope }
brain.step.tool_result       { request_id, step_id, tool_request_id, ok, summary }
brain.step.completed         { request_id, step_id, outcome: content|tool|ask_user|escalate, duration_ms }
brain.draft.created          { request_id, draft_hash, length_chars, model, prompt_version }
brain.critique.completed     { request_id, verdict: accept|revise|abort, checks[{name, pass, note}], loop_index }
brain.waiting_for_user       { request_id, question }
brain.resumed                { request_id, after_ms }
brain.commit                 { request_id, response_hash, salience, total_duration_ms, total_tokens, path }
brain.cancelled              { request_id, by: user|policy|timeout, at_stage }
brain.error                  { request_id, stage, error_class, message }
```

Full-text payloads (prompts, model outputs, drafts) are **not** in the event envelope; they are stored as **artifacts** referenced by hash, so the event stream stays light and the dashboard can fetch detail on demand. See `event-and-trace-model.md`.

## 7. Failure modes and degradation

| Failure | Behavior |
|---|---|
| Main model provider down | Router forces `fast` on a fallback provider if configured; otherwise `brain.error` and L5 tells the user plainly. |
| Step loop exceeds bound | Orchestrator aborts the loop, DRAFT assembles what exists, CRITIQUE is told the plan was truncated, response says what was and wasn't done. |
| Tool returns error | REASON for that step gets the error and decides: retry (bounded), alternate, or ask the user. Never silently skip. |
| Critique loop never accepts | After max loops, COMMIT the last draft with a flag; L5 adds a one-line caveat. |
| Model output violates output contract (unparseable) | One reparse attempt with a stricter prompt; then treat as plain content. Event records the parse failure. |

## 8. Latency allocation

See `latency-budget.md` for the full table. Headline numbers (p95):

- Fast path: ROUTE 60 ms → REASON first token 400 ms → streaming. **First token ≤ 600 ms** end-to-end including L1/L2/L5.
- Deliberate path: ROUTE 60 ms → PLAN 1.5 s → first `brain.step.started` visible in dashboard **< 2 s**; total bounded by policy (default 60 s soft, 180 s hard).

## 9. Open questions

- **[TBD]** Which model(s) per stage. The design allows a different adapter per stage (cheap for ROUTE/CRITIQUE, strong for PLAN/REASON). Decide after Phase 1 benchmarks.
- **[TBD]** Whether CRITIQUE runs on the fast path for certain request classes (e.g. anything touching facts about the user). Lean: no, keep fast fast; rely on escalation.
- **[TBD]** Parallel steps: PLAN could mark independent steps and REASON/ACT could run them concurrently. Adds complexity to the trace view (need a DAG, not a list). Defer to Phase 3.
- **[TBD]** Reflection: should L3 periodically review its own traces and write to procedural memory? Powerful but risky. Defer; see L2 open questions.
- **[RISK]** Prompt drift: stage prompts will be edited often. Versioning every prompt and stamping the version into events is the mitigation; it must be in place before the first prompt is written.
