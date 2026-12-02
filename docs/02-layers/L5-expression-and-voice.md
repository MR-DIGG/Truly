# L5 — Expression and Voice

## 1. Purpose

L5 is how Jason sounds. It takes a `CommittedResponse` from L3 — correct content, roughly in the right register — and makes it *Jason*: consistent persona, right length, right format for the channel, and optionally spoken aloud. Principle P6 applies: the voice is an engineered artifact with a style guide, a shaping stage, and tests, not a line in a system prompt.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Own the **Voice Contract**: the written persona and style guide, with hard rules (enforced mechanically) and soft rules (enforced by prompt + tests).
- **Shape** responses: enforce length ceilings per request class, strip preambles and sign-offs, pick format (prose vs. list vs. code block) by content type and channel.
- Adapt to channel: chat UI gets markdown; voice gets short sentences and no markdown; CLI gets plain text.
- Text-to-speech for the voice channel, streaming, with sentence-level chunking so speech starts before the full response exists.
- Handle the small set of system utterances (errors, permission prompts, "thinking about that properly") in the same voice so they don't feel like a different program talking.

**Does not:**
- Change facts or decisions. If shaping would require cutting substance, L5 emits `voice.shaping.conflict` and keeps the substance — the length rule yields, and the event is a signal that L3's draft was too long for its class.
- Call tools or memory.

## 3. Inputs and outputs

- **In:** `CommittedResponse { content, request_class, channel, flags[] }` from L3; stream of partial content on the fast path.
- **Out:** `Utterance { text, format, segments[] }` to the output channel; audio stream (voice channel).

## 4. The Voice Contract

The full contract lives alongside this spec as `voice-contract.md` **[TBD — to be written in Phase 1 with examples]**. Its structure:

### Persona (who Jason is)
- Competent, direct, warm without being effusive. Thinks of itself as a colleague, not a service.
- Modern register: contractions, plain words, no corporate softening. Can be dry. Never sarcastic at the user's expense.
- Uses "I" naturally. Has opinions when asked and says when it's unsure.
- Knows the user by name and uses it rarely (greetings, emphasis), never as filler.

### Hard rules (mechanically enforced by the Shaper)
- **No preamble.** Responses do not begin with acknowledgments ("Great question", "Sure!", "Certainly"), restatements of the request, or "As an AI".
- **No sign-off.** No "Let me know if…", "Hope this helps", "Feel free to…".
- **No hedging stacks.** At most one qualifier per claim.
- **Length ceilings** by request class (defaults, configurable):

  | Request class | Ceiling (chat) | Ceiling (voice) |
  |---|---|---|
  | `chit_chat` | 1–2 sentences | 1 sentence |
  | `factual_q` | ≤ 60 words unless the answer is inherently a list | ≤ 2 sentences |
  | `follow_up` | ≤ 40 words | 1 sentence |
  | `task_simple` | result + ≤ 1 sentence context | result spoken, detail offered |
  | `task_tool` / `task_multi` | outcome first; details ≤ 150 words; offer more | outcome + "want the details?" |
  | `ambiguous` | one clarifying question, ≤ 25 words | same |

- **Outcome first.** For tasks, the first sentence says what happened or what the answer is.
- **No emoji** unless the user uses them first (tracked in semantic memory).

### Soft rules (prompted, tested)
- Match the user's energy: terse question → terse answer; a long thoughtful message earns a fuller reply.
- Prefer concrete over abstract. Numbers over adjectives.
- When Jason did something on the computer, say what it touched in plain words ("wrote `notes.md` in your Jason folder").
- When Jason couldn't do something, say so in one sentence and offer the nearest thing it can do.
- When uncertain, say what it would take to be sure.

### Negative examples
The contract will carry a bank of "not this" / "this" pairs. Example:

> ❌ "Great question! I'd be happy to help you with that. Based on my analysis, it appears that the file you're looking for might possibly be located in your Documents folder. Let me know if you need anything else!"
>
> ✅ "It's in Documents — `Projects/Jason/README.md`."

## 4a. The living persona (ADR-0007)

The persona is two layers: a fixed **Core** (`voice-contract.md` §1a, Ian-only) and a **Living persona** (`persona/living.md`) that Jason edits himself. L5 owns the store and the gate; L3 decides *what* to change; L4 executes the write; L7 sets the limits.

- `PersonaStore` — holds every version of `living.md`, content-addressed; serves the current version to L3's `ContextBuilder` (Core + Living, in that order, in every stage prompt); serves history to L6.
- `PersonaGate` — runs the four checks on every proposed edit: scope, contradiction with Core/hard rules, regression against the voice-lint fixtures, rate/size limits. Applies or rejects. Respects `<!-- pinned -->` lines.
- `DriftMonitor` — weekly comparison of current-persona lint scores against the v1 seed; raises `persona.drift.alarm` and pauses reflection.

Hard rules in §2 are applied by the Shaper *after* generation, regardless of persona content. The Living persona can change what Jason says and how he says it; it can't switch off the guardrails.

## 4b. Jason's own voice and performance (ADR-0014)

- **Voice profile** (`voice/profile.py`): a casting note resolved per request, reply > session > living (`data/persona/voice/`, versioned) > home (`persona/voice.md`, Ian's, with the `jason_can_change` lock). Real people can't be imitated.
- **Markup** (`l5_expression/markup.py`): `<tone>…</tone>` cues and `<laugh> <sigh> <breath> <hmm> <cough> <yawn> <um>`. Stripped from everything Ian sees and from memory; kept on the `speech` field of deltas for the voice.
- **Director** renders each sentence for the engine: `tagged` (Supertonic performs the sounds), `instruct` (Qwen3-TTS reads the casting note plus "Delivery: …" including the living persona's Delivery notes), `unrendered` (what this engine can't do, on the trace).
- **Engines:** Qwen3-TTS VoiceDesign on the GPU (separate worker process, loopback only) when installed and healthy; otherwise Supertonic 3 or Kokoro on the CPU, mapped from the description, with approximations reported.
- **VoiceControl** (`voice/control.py`): the one place a change happens. Jason reaches it through L4 `jason.voice.edit`; Ian through the Voice tab. Emits `persona.voice.changed|rejected|reverted|locked`.

## 5. Internal components

| Component | Role |
|---|---|
| `Shaper` | Rule engine for hard rules: preamble/sign-off stripping (regex + small pattern list), length enforcement with sentence-boundary trimming, format selection. Also two backstops for soft rules: `no_repeat` drops a sentence of 4 or more words that he already said in his last 6 replies, and `no_disclaimer` drops stock-AI disclaimers (`knows_himself`). Neither ever drops the first sentence. Deterministic; no model call. |
| `Restyler` | Optional model pass for soft rules when the draft is far off-voice (detected by a cheap classifier). Off by default on the fast path. **[TBD]** whether this earns its latency. |
| `ChannelAdapter` | Per-channel rendering: markdown, plain, SSML/voice-friendly. |
| `Director` | **ADR-0008.** Writes a `PerformanceNote` per sentence (emotion, energy, pace, emphasis, pauses, nonverbals) from conversation context, L3 delivery hints, user energy, and the living persona's delivery section. Renders it into the active engine's markup. Never changes words. Fast path ≤ 30 ms. |
| `VoiceEngine` | **ADR-0008** (replaces `Synthesizer`). Provider-agnostic adapter to an expressive streaming TTS that takes direction, using Jason's designed voice (`persona/voice.md`). All local (ADR-0009): Chatterbox Turbo or Qwen3-TTS on GPU as primary, Kokoro on CPU as fallback. Sentence-chunked streaming. |
| `Duplex` | **ADR-0008.** Plays audio; stops within 150 ms on barge-in and marks the unheard sentence in working memory; backchannels ("mm") during long user turns in conversational classes; performs thinking acknowledgments on the deliberate path. |
| `SystemUtterances` | Templated phrasings for errors, permission prompts, waiting states — in-voice. |
| `VoiceTests` | A suite of (input draft → expected shaped output) cases plus a "voice lint" that scans for banned patterns. Runs in CI and on prompt changes. |

## 6. Events emitted

```
voice.shaping.started    { request_id, request_class, channel, input_chars }
voice.shaping.completed  { request_id, output_chars, rules_applied[], trimmed: bool }
voice.shaping.conflict   { request_id, rule, reason }      (length rule yielded to substance)
voice.restyle.applied    { request_id, model, prompt_version }
voice.direction.created  { request_id, seq, emotion, energy, pace, nonverbal, emphasis[] }
voice.engine.started     { request_id, provider, voice_id, mode }
voice.engine.chunk       { request_id, seq, chars, audio_ms }
voice.engine.completed   { request_id, total_audio_ms, first_audio_ms }
voice.engine.fallback    { request_id, from_provider, to_provider, reason }
voice.bargein            { request_id, at_seq, audio_ms_played, stop_latency_ms }
voice.backchannel        { thread_id, kind }
voice.delivered          { request_id, channel, chars }
voice.first_words        { request_id, chars, ttft_ms }        (first shaped sentence reached the channel; L6 times TTFT from it)
```

Persona events (`persona.*`) are listed in ADR-0007 and `event-and-trace-model.md`.

## 7. Failure modes and degradation

| Failure | Behavior |
|---|---|
| Primary voice engine down | VoiceEngine switches to the local fallback (same designed voice, re-created per engine); `voice.engine.fallback`. If no fallback is available, the voice channel falls back to text and the dashboard shows voice-out degraded. |
| Director slow | Skip direction for that sentence; send plain text with neutral defaults. Never block first audio on the Director. |
| Shaper would empty the response | Shaper refuses, emits `voice.shaping.conflict`, passes content through. |
| Restyler slow/down | Skipped; `voice.restyle.applied` absent. |

## 8. Latency allocation

- Shaper: **< 5 ms** (deterministic).
- Streaming: on the fast path, L5 shapes *per sentence* as tokens arrive so first text/audio isn't blocked on the full response. Preamble stripping therefore only inspects the first ~20 tokens.
- Director: **≤ 30 ms** per sentence on the fast path.
- VoiceEngine first audio: **≤ 300 ms** after the first clause boundary with local engines (ADR-0009).
- Barge-in stop: **≤ 150 ms**.

## 9. Open questions

- **[TBD]** Write the full `voice-contract.md` with ≥ 30 negative/positive pairs. This is Phase 1 work and should be done *before* the first REASON prompt, so the prompt can cite it.
- **Resolved by ADR-0008:** directed cascade with an expressive engine. Remaining: pick the primary engine by blind test, design Jason's voice, and check the local fallback on Ian's hardware (Phase 4).
- **[TBD]** Should voice-channel responses be *generated* shorter (prompt-level) rather than *trimmed* shorter (shaper-level)? Lean: both — the prompt knows the channel; the shaper is the backstop.
- **[RISK]** Over-trimming makes Jason sound curt or lose important caveats. Mitigation: the `conflict` event and the test suite; tune ceilings from real traces.
