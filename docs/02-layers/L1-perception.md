# L1 — Perception

## 1. Purpose

L1 turns whatever arrives — typed text, spoken audio, a system notification, a file changing on disk, a scheduled trigger — into one normalized structure, the **Percept**, so that everything above it only ever deals with one input type.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Accept input from multiple **channels** (CLI/chat UI, microphone, system hooks, file watchers, timers).
- Normalize into a `Percept`: modality, canonical text, attachments, source, timing, and lightweight **context hints** (e.g. "user is replying to request X", "file Y changed", "this came in via voice").
- Speech-to-text for the voice channel, with partial transcripts streamed so L3 can start early on long utterances.
- Cheap pre-classification signals that help the L3 router: language, length, presence of a question mark, presence of a file path, presence of an imperative verb. These are *hints*, not decisions.
- Debounce and coalesce (e.g. three rapid file-change events become one Percept with three attachments).

**Does not:**
- Decide what to do with the input (L3).
- Retrieve memory (L2) — though it may attach a `thread_id` so L2 knows which working memory to load.
- Judge whether input is allowed (L7).

## 3. Inputs and outputs

- **In:** `RawInput` from any registered channel — bytes/text plus channel metadata.
- **Out:** `Percept` → published as `percept.normalized` and handed to L3's intake.

See `data-contracts.md` for the `Percept` schema.

## 4. Internal components

| Component | Role |
|---|---|
| `ChannelRegistry` | Channels register with a name, modality, and a `start()`/`stop()`. Phase 1 channels: `text_ui`, `cli`. Phase 2: `voice_in`, `file_watch`, `system_events`, `scheduler`. |
| `Normalizer` | Builds the `Percept`. Strips control characters, preserves user whitespace that may be meaningful (code blocks), attaches `received_at` and `channel`. |
| `Transcriber` | Streaming STT adapter (provider-agnostic, same pattern as model adapters). Emits partial and final transcripts. |
| `TurnDetector` | **ADR-0008.** Semantic end-of-turn: combines VAD silence with whether the partial transcript sounds finished. Detects barge-in (user speech while Jason is speaking) and signals L5 `Duplex`. Measures user energy (speech rate, turn length) for the Director. |
| `HintExtractor` | Regex/heuristic pass producing `context_hints`. Must run in < 5 ms. No model calls here. |
| `Coalescer` | Windowed debounce for bursty channels (file watchers, system events). |

## 5. Events emitted

```
percept.received           { channel, modality, byte_len, request_id }
percept.transcript.partial { request_id, text, confidence }          (voice only)
percept.transcript.final   { request_id, text, confidence, duration_ms }
percept.turn.ended         { request_id, silence_ms, semantic_confidence }
percept.bargein            { thread_id, during_request_id }
percept.normalized         { request_id, percept_summary, hints[] }
percept.coalesced          { request_id, merged_count }
percept.rejected           { channel, reason }                         (malformed / oversized / not addressed to Truly)
voice.live.started         { by, wake, keep_minutes }                  (ADR-0023: the PC's own mic is on)
voice.live.stopped         { by, reason }                              (level warn when the mic failed)
voice.live.wake            { request_id, text, follow_up_s }           ("Truly?" on its own: the next thing said is for her)
voice.live.transcript.completed { request_id, by, audio_s, lines, chars, duration_ms, summary }
```

## 6. Failure modes and degradation

| Failure | Behavior |
|---|---|
| STT provider down | Voice channel reports unhealthy; text channels unaffected. Dashboard shows voice-in as degraded. |
| Oversized input | Rejected with `percept.rejected`; user gets a one-line explanation via L5. Threshold configurable. |
| Channel crashes | Restarted by L0 with exponential backoff; other channels unaffected. |
| Ambiguous modality (e.g. audio file dropped into text channel) | Treated as an attachment, not transcribed automatically; L3 may request transcription as a tool. |

## 7. Latency allocation

- Text normalization + hints: **< 10 ms**.
- Voice: first partial transcript **< 300 ms** after speech start; final transcript **< 500 ms** after speech end. These numbers are provider-dependent — **[ASSUMPTION]** a streaming STT service or local model can meet them.

## 8. Open questions

- **[TBD]** Wake word / push-to-talk / always-listening for voice-in. Always-listening has privacy and CPU implications and should be a permission tier (see `permissions-model.md`).
- **[TBD]** Whether L1 should do any PII redaction before events hit the log. Lean: no — L6 redacts at display time, and the log is local and encrypted-at-rest by the OS. Revisit if the log ever leaves the machine.
- **[TBD]** How file-watch percepts are scoped (which directories), and whether that lives in L1 config or in L7 policy. Lean: L7 policy, L1 config just declares candidates.
