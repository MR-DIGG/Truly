# ADR-0012 — Phase 4a voice: sherpa-onnx on the CPU, browser audio, Ian designs the voice by ear

- **Status:** Accepted. **The Kokoro-mix recipe and Voice tab are superseded by ADR-0014** (casting notes, Supertonic, GPU voice designer, Jason changes his own voice). The CPU pipeline stands.
- **Date:** 2026-10-22
- **Deciders:** Claude as project director (Ian can veto any line; the voice itself is Ian's pick)
- **Affects:** L1 (voice channel, TurnDetector), L5 (Director, VoiceEngine, Duplex), the channel API, dashboard, installer stage 3. Implements ADR-0008's pipeline with ADR-0009's local engines. First new third-party Python dependency (CLAUDE.md: needs an ADR).

## Context

ADR-0008 fixed the architecture: Director → VoiceEngine → Duplex, plus a TurnDetector in L1. ADR-0009 made every engine local and named the candidates:
- **GPU voice:** Chatterbox Turbo or Qwen3-TTS.
- **CPU fallback voice:** Kokoro.
- **Speech-to-text:** Nemotron streaming.

What we found in October 2026:
- **The GPU voice engines need PyTorch.** That's a multi-gigabyte install from download.pytorch.org and Hugging Face, and a cu128+ build for Blackwell. Chatterbox's own packaging pins an older torch. Neither the build sandbox nor the tool VM on Ian's PC can reach those hosts, so nothing built on them could be tested before shipping.
- **sherpa-onnx 1.13.8 (Apache 2.0, k2-fsa) bundles everything else in one package:**
  - Silero VAD;
  - NVIDIA Nemotron Speech Streaming EN 0.6B (160 ms chunks, int8);
  - Kokoro v1.0;
  - Kyutai's Pocket TTS, which copies a voice from a reference clip.

  The Windows wheel is 19 MB including ONNX Runtime, has no numpy or torch dependency, and every model has a published SHA-256 on GitHub.
- **Tested before shipping, on the real models**, in the sandbox and on Ian's PC's helper VM:
  - Nemotron transcribed the test clips word for word, faster than real time on 2 cores.
  - Kokoro and Pocket TTS output, fed back through Nemotron, came back word for word: the voices are intelligible.
  - A spoken question went all the way through the brain and came back as audio.
  - In a real browser with a fake microphone, push-to-talk and hands-free both completed the loop.

## Decision

**Phase 4a ships a complete, fully local voice loop on the CPU with sherpa-onnx, running in the core process. The browser does the audio I/O. Jason's voice is a blend of Kokoro voices that Ian picks by ear in a new Voice tab. The expressive GPU engine is Phase 4b.**

### 1. Engines

| Job | Engine | Where |
|---|---|---|
| Is someone talking? | Silero VAD | CPU |
| What did they say? | Nemotron Speech Streaming EN 0.6B, 160 ms, int8 | CPU, streaming partials |
| Jason's voice | Kokoro-82M v1.0 with a designed blend | CPU |
| Jason's voice, alternative | Pocket TTS (Kyutai), speaking in the blend's voice from a generated reference read | CPU |

- **Everything on the CPU** leaves the GPU to the brain. Nothing new competes for VRAM.
- **Pocket TTS licence:** its ONNX export is non-commercial, which is fine for a personal assistant. It's recorded here and printed by the installer.

### 2. In-process, guarded

sherpa-onnx runs inside the core. It releases the Python GIL during inference, so the brain keeps streaming. That's simpler than a worker process for one machine and one user.

One sharp edge: sherpa-onnx **exits the whole process** on an invalid config instead of raising an error, which would take Jason down with it. So every model is checked before it reaches sherpa:
- the files exist;
- the config passes `validate()`;
- the Kokoro voices file keeps its exact speaker count.

Voice failures leave text working. **Revisit** (move to a supervised worker like llama-server) if a native crash ever happens in use.

### 3. Audio in and out through the dashboard

- **The browser does the audio I/O.** It captures the microphone at 16 kHz with echo cancellation, noise suppression and gain control on. Echo cancellation is what makes hands-free usable without headphones. It plays Jason's audio gaplessly and can stop it instantly.
- **One WebSocket carries both directions** on the loopback channel (`/v1/voice`, port 7342). It uses a small standard-library implementation and accepts only the dashboard's origin, so a web page elsewhere can't reach the microphone stream.
- **Push-to-talk** is the default: hold the button, or hold Space.
- **Hands-free** is a toggle. It can answer everything it hears, or only lines that start with "Jason".

### 4. Turn-taking and interruptions (ADR-0008 §5)

- **TurnDetector (L1):** silence plus meaning. A line that sounds finished ends after 650 ms of quiet. One that trails off ("…and", "um", "the") gets up to 1.7 s.
- **Barge-in:**
  - If Ian talks over Jason in hands-free mode for 250 ms, or presses talk, Jason stops. Stopping takes well under 150 ms in tests.
  - The rest of that answer is dropped, and `voice.bargein` records how much was heard.
  - A new typed message also ends the old answer.
- **Voice replies** are spoken for voice requests by default. "Speak every reply" and "Silent" are options.
- **Length:** answers are capped at about 70 spoken words, then "The rest is on screen."

### 5. The Director, as built

Deterministic rules, no model call:
- **Emotion** from the content (warm, dry, concerned, pleased, focused…).
- **Pace:** numbers and long lines go slower, quick chit-chat a little brisker.
- **Pauses:** a short beat between sentences and a longer one before "but" or "honestly".
- **Nonverbals** only on engines that support tags, and never on permission questions.
- **Speech-safe text:** no markdown read aloud; full paths become "todo.md in Documents".

Kokoro and Pocket TTS can render only speed and pauses. The Director still records emotion and emphasis in every `voice.direction.created` event, marked `unrendered`, so the gap is visible in the trace and the notes are ready for the 4b engine.

### 6. Jason's voice is designed, not cloned (ADR-0008 §4)

- **A voice is a recipe:** a weighted blend of two of Kokoro's English style tables, a speed, and an engine. A blend isn't any single stock speaker.
- **The recipe lives in `persona/voice.md`, which is Ian's.** Jason's tools can't write it, because the Jason folder is read-only to them. Only the Voice tab changes it.
- **The Voice tab:** eight starting blends (low-to-mid male voices, US and UK, relaxed rather than bright), a mixer (voice A, voice B, blend, speed, engine, your own test line), and "Make this Jason's voice".
- **The reference read** (`models/voices/jason-reference.wav`) is regenerated from the recipe, so any engine that copies a voice starts from the same clip.

### 7. Install

- Installer stage 3 downloads two PyPI wheels and four GitHub release assets, all SHA-256-pinned, and unpacks them into `runtime/pylib` and `models/voice`. About 0.9 GB to download, 1.3 GB unpacked.
- It checks that the Visual C++ runtime is present (`msvcp140.dll`), since ONNX Runtime needs it.
- For Ian's PC it was done during the build, verified the same way, and recorded in `models/voice/installed.toml`.

## Consequences

- Jason talks and listens today, fully offline, without touching the GPU.
- The brain doesn't change: a voice turn is a normal percept on channel `voice`, and the voice listens to the same Hub as the chat.
- The dashboard diagram gains **listen** and **speak** stations.
- First audio after Ian stops talking was 1.2 s in the 2-core sandbox (0.9 s of it Kokoro). On the 5900X it should be well under ADR-0009's 1.4 s target. Each answer's `voice.engine.completed` records `first_audio_ms`, so the real number shows up in the trace.
- Not yet (Phase 4b):
  - an expressive GPU engine that renders the Director's emotion and nonverbals;
  - backchannels;
  - spoken "one sec" acknowledgments on the deliberate path (only the escalation line is spoken today);
  - a wake word that works with the dashboard closed;
  - the blind listening test of 30 pairs.

## Alternatives considered

| Option | Why not now |
|---|---|
| Chatterbox Turbo / Qwen3-TTS first (PyTorch on GPU) | Multi-GB install from hosts the build couldn't reach, so it couldn't be tested; competes with the brain for VRAM. Phase 4b, verified on Ian's PC. |
| Python audio I/O (PortAudio) instead of the browser | Another native dependency, and no echo cancellation, so hands-free would need headphones. |
| A separate voice worker process | More moving parts for one user; revisit on the first native crash (§2). |
| Whisper (whisper.cpp) for speech-to-text | Not streaming; Nemotron gives partials while Ian talks and is more accurate on English in 2026 comparisons. |

## Sources (accessed 2026-10-22)

- sherpa-onnx releases and changelog (k2-fsa), version 1.13.8: https://pub.dev/packages/sherpa_onnx_linux/changelog
- sherpa-onnx Kokoro speaker list: https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html
- OpenWhispr, *Streaming Speech-to-Text on Your CPU: Shipping NVIDIA Nemotron in a Desktop App*: https://openwhispr.com/blog/local-streaming-speech-to-text (vendor source)
- E. Feronato, *Running Chatterbox Turbo locally on Windows* (Jan 2026), install pitfalls: https://emanueleferonato.com/?p=15585
