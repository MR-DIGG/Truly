# ADR-0008 — Voice synthesis architecture: a directed performance, not text-to-speech

- **Status:** Accepted. **§4 engine table superseded by ADR-0009** (everything local). The architecture (Director, VoiceEngine, Duplex, TurnDetector) stands. **Voice ownership superseded by ADR-0014:** Jason may change his own voice (Ian keeps the home voice and a lock); never cloned from a real person still holds.
- **Date:** 2026-10-21
- **Deciders:** Ian (requirement), Claude (mechanism)
- **Affects:** L5 (new Director, VoiceEngine, Duplex components), L1 (turn detection, barge-in), L3 (delivery hints), `latency-budget.md`, `04-roadmap.md` Phase 4, Q13 in `07-open-questions.md`.

## Context

Ian's requirement: Jason's voice has to sound *generated and really good*, like a person talking, not a text-to-speech reader.

The original L5 spec treated voice as a `Synthesizer` stage, with text going in and audio coming out. That design is where the "reader voice" comes from. It flattens delivery because the speech engine gets one sentence at a time with no idea of what came before, what the line means, or how Jason feels about it. What makes speech sound human is mostly not timbre:

1. **Prosody that tracks meaning:** emphasis on the word that matters, a pause before the punchline, speeding up through the obvious part.
2. **Nonverbals:** a short laugh, a breath, "hm", a sigh at a bad stack trace.
3. **Conversational mechanics:** knowing when you're done talking (not just when you go quiet), stopping mid-word when you interrupt, saying "yeah" or "mm" while you think.
4. **A consistent, distinctive voice:** one that's Jason's, not a stock preset.

The state of the field (October 2026, sources at the end):

- **Expressive streaming TTS** is now good enough for this. On a 30,000-request agent benchmark, ElevenLabs v4 Turbo streams first audio in ~69 ms (est. naturalness 4.42/5), Inworld TTS-2 in ~127 ms (4.52), and Cartesia Sonic 3.5 in ~244 ms (4.41). Most of them accept inline delivery tags (laughs, whispers, pacing) or natural-language direction.
- **Context-aware speech-LLMs** (Hume Octave 2, Gemini 3.1 Flash TTS, OpenAI gpt-4o-mini-tts) read the meaning of the text and adjust delivery on their own. Gemini 3.1 Flash TTS tops the Artificial Analysis Speech Arena (ELO ~1216, May 2026). But it doesn't accept streamed text, and Octave 2 takes ~573 ms to first audio. Both are too slow for the fast path today.
- **Native speech-to-speech models** (OpenAI Realtime, Gemini Live, Kyutai Moshi) do the reasoning *on audio*, which gives low latency (~200–400 ms) and reacts to your tone of voice. The costs: preset voices only, no custom voice, the LLM is locked to the provider, voice fidelity reported lower than dedicated TTS, and reasoning that isn't a text trace.
- **Open-weight local models** have caught up for English. Chatterbox Turbo (MIT) sits at the top of the open entries on TTS Arena and has native [laugh]/[cough] tags and cloning. Qwen3-TTS (Apache 2.0) can be steered with a plain sentence ("say this dryly, a bit tired"). Both need a GPU for real-time speed.

## Decision

**Keep the cascade (speech in → text brain → speech out), and turn L5's voice output into a directed performance: a Director writes performance notes for every line, an expressive VoiceEngine performs them in Jason's own designed voice, and a Duplex controller handles turn-taking and interruptions.**

### 1. Why cascade, not speech-to-speech

Native S2S would make the process brain invisible. Its reasoning happens on audio, so the dashboard couldn't show plan → reason → critique, and the trace (ADR-0002) would have a hole in the middle. It would also lock the brain to one provider (against ADR-0004) and to a preset voice, which works against having a voice that's Jason's. The 2026 latency gap between cascades and S2S has mostly closed (Cartesia's summary of Coval's board: cascade median ~0.96 s vs. S2S ~1.0–1.45 s). Giving up transparency to gain a few hundred milliseconds isn't worth it here.

**Watched option:** S2S as a *front end* for chit-chat only, with the text brain behind it for anything real (OpenAI's GPT-Live does a version of this). Revisit if Phase 4 can't hit the voice latency target.

### 2. The voice pipeline

```
L3 CommittedResponse (+ delivery hints)
        │
        ▼
  [L5] Shaper ───────── hard rules, length, voice-format text
        │
        ▼
  [L5] Director ─────── per-sentence performance notes from conversation context:
        │                emotion, energy, pace, emphasis words, pauses, nonverbals
        │                → engine-specific markup (tags / SSML-like / NL instructions)
        ▼
  [L5] VoiceEngine ──── adapter → expressive streaming TTS, Jason's designed voice
        │                (cloud primary, local fallback), sentence-chunked streaming
        ▼
  [L5] Duplex ───────── plays audio; stops on barge-in; backchannels; hands turn back
        ▲
        │ speech-start / end-of-turn / interruption events
  [L1] TurnDetector ── semantic end-of-turn (not just silence), VAD, barge-in
```

### 3. Director (new L5 component)

The Director makes it a performance rather than a reading. For each sentence it produces a `PerformanceNote`:

```
PerformanceNote
  seq
  text                 shaped sentence
  emotion              neutral | warm | dry | amused | concerned | focused | tired | pleased
  energy               0..1
  pace                 slow | normal | brisk
  emphasis[]           word indices
  pause_before_ms?     0..800
  nonverbal?           laugh_short | breath | hm | sigh | none
  engine_markup        rendered for the active VoiceEngine
```

- **Inputs:** the sentence, the previous 2–3 turns, the request class, L3's `delivery_hints` (e.g. `{"tone": "good news"}` after a test suite passes), the user's measured energy from L1 (speech rate, length of the message), and the **delivery section of the living persona** (ADR-0007), so *how Jason sounds* can grow along with *what he says*.
- **Fast path:** a deterministic rule set plus a tiny model call at most, with a 30 ms budget. The first sentence's note must be ready when its text is.
- **Deliberate path:** a small model writes notes for the whole response at once, since there's already time.
- **Guardrails:** nonverbals are capped at about one per 4 sentences and never on error or permission prompts. Emotion has to fit the content, and a CRITIQUE-flagged bad-news response can't come out `amused`. The Director never changes the words.

### 4. VoiceEngine (replaces `Synthesizer`)

Provider-agnostic adapter (ADR-0004 pattern) with capability flags: `streams_text_in`, `tags`, `nl_direction`, `custom_voice`, `context_turns`. Each engine's adapter converts `PerformanceNote` into that engine's markup.

| Role | Lean | Why |
|---|---|---|
| **Primary (cloud)** | Shortlist ElevenLabs v4 Turbo and Inworld TTS-2. Pick by blind listening test in Phase 4. | Both stream from text in, both are under 130 ms to first audio, both are near the top of the naturalness benchmarks, and both support custom voices. |
| **Long-form / deliberate** | A context-aware speech-LLM (Hume Octave 2 or Gemini Flash TTS) for responses > 3 sentences where latency matters less. | Best at reading meaning, too slow for the fast path today. |
| **Local fallback** | Chatterbox Turbo (MIT) or Qwen3-TTS (Apache 2.0). | Works offline and keeps audio private. Commercial-friendly licences. Needs a GPU on Ian's machine, so check the hardware in Phase 4. |

**Jason's voice is designed, not borrowed.** It's built with the primary engine's voice-design tools, not cloned from a real person. One reference voice is defined once and recreated on each engine as closely as the engine allows, so a fallback doesn't sound like a different person. The voice spec (timbre description, pitch range, a 30-second reference read) lives in `persona/voice.md`, Ian-owned like the Core persona.

### 5. Duplex (new L5 component) + TurnDetector (new L1 component)

- **Semantic end-of-turn:** decide whether you're done from what you said *and* how long you've been silent. "So the thing is…" followed by silence isn't the end of a turn.
- **Barge-in:** if you start talking while Jason is talking, his audio stops within 150 ms. The interrupted sentence is recorded in working memory as *not heard*, so he doesn't assume you got it.
- **Backchannels:** short "mm" / "yeah" while you're giving a long explanation, at most one per ~8 seconds, and only in conversational request classes, never during a dictated task.
- **Thinking audio:** on the deliberate path, instead of silence, a short in-voice acknowledgment ("Okay, give me a sec — reading the folder"). This uses the existing L5 system utterances, now performed by the Director.

### 6. Visibility

Everything shows up in the trace like any other stage: `voice.direction.created` (with the full PerformanceNote), `voice.engine.*`, `voice.bargein`, `voice.backchannel`, `percept.turn.ended`. The dashboard's Voice view gains per-sentence playback with its performance note beside it, so you can hear *why* a line sounded the way it did.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Plain TTS, text in → audio out (original L5) | Simple | Flat delivery; this is the "reader voice" | Fails the requirement |
| Native speech-to-speech | Lowest latency; hears your tone | Hides the process brain; preset voices; LLM lock-in | Breaks ADR-0002 and ADR-0004 |
| S2S front end + text brain behind (hybrid) | Fast chit-chat | Two voices unless the S2S voice matches; two bills; split traces | Watched option, not Phase 4 |
| Expressive TTS with no Director, engine guesses | Less machinery | Engines that guess are too slow for the fast path; fast engines don't read context | The Director is what makes fast engines sound context-aware |
| Directed cascade (chosen) | Human-sounding delivery, own voice, full trace, provider-swappable | More components; Director quality matters | — |

## Consequences

- Easier: Jason sounds like himself on any engine; delivery is debuggable line by line; the persona can grow into his voice.
- Harder: three new components (Director, Duplex, TurnDetector); a voice to design; blind listening tests to run.
- Must do: in Phase 4, (1) design Jason's voice and write `persona/voice.md`, (2) blind-test the shortlist on the 30 voice-contract pairs, (3) measure first audio on Ian's actual connection, (4) check whether Ian's machine can run the local fallback.
- Giving up: the absolute lowest latency that S2S can reach.

## Revisit when

Phase 4 voice TTFT p95 misses 1.4 s with the cascade (try the S2S front-end hybrid), or a context-aware speech-LLM gains streaming text input under ~200 ms (it could replace the Director + fast engine pair).

## Sources (accessed 2026-10-21)

- Cekura, *26 Best Text-to-Speech Models for Voice Agents 2026 (Tested)*: https://benchmarks.cekura.ai/text-to-speech (updated 2026-10-19)
- MarkTechPost, *Best Text-to-Speech TTS Models in 2026: A Benchmark-Based Comparison*: https://www.marktechpost.com/2026/05/30/best-text-to-speech-tts-models-in-2026-a-benchmark-based-comparison/
- Cartesia, *Speech-to-speech models vs cascaded voice agents*: https://www.cartesia.ai/learn/speech-to-speech-vs-cascaded (vendor source; sells a cascade product)
- Inworld, *Best Speech-to-Speech Model 2026*: https://inworld.ai/resources/best-speech-to-speech-model (vendor source)
- Yaps, *Best Local TTS Models in 2026*: https://www.yaps.ai/blog/best-local-tts-models (vendor source)
