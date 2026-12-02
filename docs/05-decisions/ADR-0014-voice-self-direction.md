# ADR-0014 — Jason directs and changes his own voice: casting notes, performance markup, a GPU voice designer

- **Status:** Accepted
- **Date:** 2026-10-22
- **Deciders:** Claude as project director. The requirement is Ian's; he can veto any line.
- **Affects:**
  - L3: prompts base v6 and reason_fast v5, the TagFilter, and the `speech` field on deltas.
  - L4: `jason.voice.edit`.
  - L5: markup, Director, Shaper, VoiceOut, voice profile.
  - The channel's `/v1/voice/*` endpoints, the dashboard Voice tab, and installer stages 3 and 4.
  - ModelSupervisor (`kv_cache`), `schema/events.schema.json`, and `persona/voice.md`.
- **Supersedes:**
  - ADR-0008's rule that `persona/voice.md` is Ian-only and that Jason never changes his voice (§ "Jason's voice is designed, not borrowed", the ownership sentence only).
  - ADR-0012's Kokoro-mix recipe and its Voice tab.
  - The rest of both ADRs stands, and so does the rule against cloning a real person.

## Context

After Phase 4a, Ian said the voice "doesn't feel how I want it to." On his PC:
- He hadn't picked a voice, so Jason used the default Kokoro blend.
- Asked for a British accent, Jason said "I can't change my voice… my responses are text-based". That was true of the code and wrong for the product.
- Every sentence was read the same way. The Director's notes (emotion, emphasis) had no engine that could perform them.

Ian wants a voice that is more complex, and wants Jason to be able to change it himself. He expected this to take "a lot of preprompting", and allowed free online resources for the parts only Claude can fetch.

## Decision

### 1. A voice is a casting note, in layers

The voice is one or two sentences of description, for example "A man in his late thirties, relaxed mid-low voice, London accent, dry and unhurried". The layers below are resolved per request, and the highest one that is set wins:

| Layer | Where it lives | Who sets it |
|---|---|---|
| reply | memory, one request | Jason (`<voice scope="reply">`) |
| session | memory, until restart | Jason or Ian (Voice tab, "Use for now") |
| living | `data/persona/voice/versions.json`, versioned | Jason (`scope="always"`), Ian (Revert) |
| home | `persona/voice.md` | Ian only (Voice tab or by hand) |

Rules that hold across the layers:
- `persona/voice.md` stays Ian's file. It now holds `description:` and `jason_can_change: yes|no` (**the lock**).
- If Ian locks the voice, Jason's changes are refused with a plain reason.
- Jason may make at most 20 permanent changes a day.
- "default" returns to the home voice.
- A Phase-4a `engine/mix/speed` pin in `voice.md` is still honoured for the home voice.

### 2. How Jason changes it

- **The prompt.** A **YOUR VOICE** section (base v6) gives Jason three things:
  - his current voice;
  - what the running engine can do with it;
  - the `<voice scope=…>casting note</voice>` tag, and the instruction "never tell Ian you can't change your voice".
- **Applying the tag.**
  - The TagFilter hides the tag from the screen and applies it **the moment it closes**, so the rest of the same reply is spoken in the new voice.
  - The change goes through L4 as `jason.voice.edit`: tier 2, reversible, internal (`INTERNAL`), with the full pipeline (permission, audit, events).
- **The guard.**
  - A description that imitates a real person ("sound like X", "impression of", "the voice of First Last", "clone") is refused.
  - Character types such as "pirate" or "noir narrator" are fine. This keeps ADR-0008's rule against cloning.

### 3. Performance markup (Jason directs himself)

- **Tone cues.** `<tone>a few words</tone>` before a sentence sets the delivery. The cue carries on to later sentences, but a carried cue yields to bad news (`_CONCERN`).
- **Sounds.**
  - `<laugh> <sigh> <breath> <hmm>`, plus `cough`, `yawn` and `um`. Common spellings are normalised (`[laughs]`, `*sighs*`, `<chuckle>`).
  - At most 2 per reply.
  - Never on permission questions or errors.
- **Where the markup goes.**
  - Ian never sees it: `strip_markup` is applied to the screen and to memory.
  - The Shaper judges plain text but emits sentences with their markup, and keeps the cue of a dropped preamble.
  - Deltas carry `speech` (the marked-up text) beside `text` (what is shown).
- **The Director's note per engine.**
  - `tagged`: sound tags in place, for engines that perform them.
  - `instruct`: "<casting note>. Delivery: <tone/emotion>, <pace>, <sounds>, <Delivery notes from the living persona>", for engines that take written direction.
  - `unrendered`: what the current engine can't do, shown on the trace.

### 4. Engines

| Engine | Where | What it does with a casting note |
|---|---|---|
| **Qwen3-TTS 12Hz 1.7B VoiceDesign** (Apache 2.0, `qwen-tts` 0.1.1) | GPU, optional, installer stage 4 | Performs the description and the `instruct` directly, including any accent, age or attitude. The seed is derived from the description (crc32), so the same note gives the same person on every line. |
| **Supertonic 3** (sherpa-onnx, int8, 44.1 kHz) | CPU, installer stage 3 | Nearest of 10 voices: M3 is the default; deep → M2; older/bass → M5; light → M4; female → F2–F5. Speed follows slow/fast words. Performs `<laugh> <sigh> <breath> <hmm> <cough> <yawn> <um>` (measured: each adds about 0.3 s of real sound). |
| **Kokoro** (sherpa-onnx) | CPU | Southern-English voices (blends of bm_/bf_) for British descriptions. Other accents are reported as "can't do here". |

**The GPU worker.**
- It is a separate process (`voice/qwen_worker.py`) running in its own Python, `runtime/voicegpu`, which has PyTorch cu128. PyTorch never enters the core.
- It listens on loopback HTTP (port 7353) and blocks all non-loopback sockets.
- Hugging Face offline mode is on.
- It sits in a kill-on-close Job Object.
- It refuses to start with less than 4.5 GB of free VRAM.
- After 3 failed synth calls in a row, the speaker falls back to the CPU.

To make room for it, stage 4 sets the brain's KV cache to `q8_0` (`-ctk q8_0 -ctv q8_0 -fa on`). That saves about 1.3 GB at 16k context.

**Why Qwen3-TTS.**
- It is the only open model that designs a voice from a written description and also takes per-line natural-language direction, under a permissive licence.
- It fits beside the 14B brain on a 16 GB card.
- The GGUF port (HaujetZhao/Qwen3-TTS-GGUF) was rejected because its prebuilt weights are hosted only on a cloud drive, with no checksums.
- llama.cpp's PR only does Base-model cloning, which is ruled out.

### 5. Ian's controls

The Voice tab shows:
- the current voice: description, source, engine, and what the engine can't do;
- the GPU status;
- a casting-note editor with Play, "Make this his home voice" and "Use for now";
- nine starting presets, all character types;
- the lock;
- Jason's change history, with Revert on each entry and "Back to home voice".

The endpoints (all behind `localguard`) are `/v1/voice/profile`, `preview`, `home`, `lock`, `revert` and `set`.

### 6. Events

New events:
- `persona.voice.changed`
- `persona.voice.rejected`
- `persona.voice.reverted`
- `persona.voice.locked`

`voice.direction.created` gains the fields `tone`, `sounds`, `instruct`, `engine` and `voice_source`. `persona.voice.chosen` is emitted when Ian sets the home voice.

## Consequences

- **Asking for a British accent works.** Jason answers with a `<voice>` tag and keeps talking in the new voice. On the CPU it's Kokoro's southern-English voices; on the GPU it's whatever he describes.
- **CPU-only gaps are visible.** Accents other than American and southern English, and the finer acting, need stage 4. The dashboard and Jason's own prompt say so, so he never pretends.
- **The CPU voice now performs sounds.** Supertonic acts out Jason's `<laugh>` and `<sigh>` instead of reading them aloud.
- **Stage 4 is a big install.** It is optional, about 12 GB on disk, and downloads from download.pytorch.org and huggingface.co.
  - pip checks every wheel against its index hash.
  - Model files are checked against Hugging Face's metadata (LFS SHA-256, or git blob SHA-1 for small files).
  - It could not be tested here: neither the build sandbox nor the PC's helper VM can reach those hosts. The worker's HTTP contract is tested against a fake, and the core falls back to the CPU if the worker won't start.
- **Benchmark.** The character check adds "can you talk with a british accent?". It fails if no `<voice>` tag is produced or he says he can't change his voice.
- **Tests.** 141 in total, 20 of them new in `tests/test_voice_self.py`. The real-model tests use Supertonic.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep the voice Ian-only, add more presets | Ian asked for Jason to manipulate his own voice. |
| Chatterbox / other cloning engines | Need a reference recording, which pushes toward cloning a person. They don't take a written description. |
| SSML-style markup | The CPU engines ignore SSML. Small tags that the Director translates per engine work everywhere and are easy for a 14B model to write. |
| Run Qwen3-TTS inside the core | It would put PyTorch and CUDA in the core process. A crash or out-of-memory error would take the brain's process down with it. |
