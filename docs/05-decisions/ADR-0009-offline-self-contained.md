# ADR-0009 — Fully offline, self-contained in the project folder

- **Status:** Accepted
- **Date:** 2026-10-21
- **Deciders:** Ian (requirement), Claude as project director (mechanism)
- **Supersedes:** the cloud engine shortlist in ADR-0008 §4; every "cloud provider" assumption in `latency-budget.md`; the `net.*` rows of the L4 catalog.
- **Affects:** All layers. L0 (runtime, hardware probe, model manifest, egress guard), L1/L3/L5 (local models), L4/L7 (network capabilities), `latency-budget.md`, `08-phase1-kickoff.md`, roadmap.

## Context

Ian's requirement: **Jason is an offline system on this PC, and all of it lives in the project folder** (`C:\Users\iguth\Documents\Claude\Projects\Jason`).

Earlier docs assumed cloud model providers for the brain and a cloud voice engine (ElevenLabs/Inworld) with a local fallback. Those assumptions are now wrong. What follows from the requirement:

- Every model runs locally: brain, router, critic, embeddings, speech-to-text, turn detection, voice.
- There is no network at runtime. Jason works the same way with the network cable unplugged.
- The folder is the whole system: code, runtimes, model weights, memory, traces, persona history. Copying the folder to another machine moves Jason. Deleting it removes him completely.

Known hardware (2026-10-21): AMD Ryzen 9 5900X (12 cores), **NVIDIA RTX 5070 Ti, 16 GB** (Blackwell). See the addendum at the end. The drive holding the project has **73 GB free of 931 GB**, so disk is a real constraint.

## Decision

### 1. No network at runtime, enforced three ways

1. **Policy:** L7 `scopes.hosts.allow` is empty. `net.http_get` and `net.http_post` are removed from the L4 catalog. Re-enabling either is a tier 4 policy change only Ian can make.
2. **Process guard:** the core and observe processes install a socket guard at boot (L0) that refuses any outbound connection except to `127.0.0.1`/`::1`. A refused attempt emits `runtime.egress.blocked` and shows up red in the dashboard.
3. **Model runtimes bind to localhost only.** The local LLM server and the voice and speech workers listen on `127.0.0.1` with no remote access.

The **only** network use is the one-time installer (`tools/install`), which Ian runs on purpose. It downloads the runtimes and model weights listed in `models/manifest.toml`, checks each SHA-256, and then exits. Jason never downloads anything himself.

### 2. Everything inside the project folder

```
Jason/
├── CLAUDE.md                    base framework instructions (project director)
├── start-jason.cmd              one double-click to run
├── docs/  schema/  persona/  config/  tools/
├── core/  observe/  dashboard/  source code
├── runtime/                     portable, nothing installed system-wide
│   ├── python/                  standalone Python 3.12 + project venv
│   ├── llama.cpp/               llama-server binaries (CUDA or Vulkan build, chosen at install)
│   └── node/                    only for building the dashboard; not needed to run
├── models/
│   ├── manifest.toml            every model: name, file, size, sha256, license, hardware profile
│   ├── llm/   router/   embed/
│   ├── stt/   turn/   tts/
│   └── voices/                  Jason's designed voice reference + per-engine voice files
└── data/
    ├── eventlog/                NDJSON event log (L0)
    ├── observe.sqlite           traces, spans, metrics (L6)
    ├── artifacts/               content-addressed blobs (L6)
    ├── memory.sqlite            all four memory stores (L2)
    ├── persona/                 every living-persona version (L5)
    └── audit/                   hash-chained audit log (L7)
```

No registry keys, no files in `%APPDATA%`, no system-wide Python, no Ollama service, no Docker. Runtimes are portable builds stored in `runtime/`.

### 3. Model runtime

- **LLM serving:** `llama.cpp`'s `llama-server`, launched and supervised by L0 as a child process. It runs GGUF weights, has a CUDA build for NVIDIA and a Vulkan build for AMD/Intel, keeps a prefix cache (stage prompts are static, which makes TTFT fast), exposes an OpenAI-compatible HTTP API on localhost, and is a portable binary. The ADR-0004 adapter for it is `local.llamacpp`.
- **Speech/voice models:** ONNX Runtime or PyTorch inside dedicated Python worker processes, supervised by L0 and talking to the core over localhost. Each worker is one `VoiceEngineProvider` / `TranscriberProvider` adapter.
- Why not Ollama or LM Studio: both install system-wide and keep models in the user profile, which breaks the "everything in the folder" rule.

### 4. Hardware profiles

At install, and at every boot, L0's `HardwareProbe` detects GPU vendor, VRAM, RAM, and free disk, then picks a **profile**. The profile decides which models are downloaded and loaded. Every model pick is per profile in `models/manifest.toml`.

| Profile | Detects | Brain (PLAN / REASON / DRAFT) | Router + Critic | Notes |
|---|---|---|---|---|
| `cpu` | no usable GPU | ~4B instruct, Q4 | ~1B, Q4 | Works, but the fast path will be slow. Voice falls back to a CPU engine. |
| `gpu-8` | 8–11 GB VRAM | ~8B instruct, Q4_K_M | ~1–2B on CPU | |
| `gpu-12` | 12–15 GB | ~14B instruct (Qwen3-14B class), Q4_K_M | ~1–2B on CPU | Expected sweet spot for a 5900X build. |
| `gpu-16` | 16–23 GB | ~14B at Q6, or ~20B MoE | ~1–2B on CPU | |
| `gpu-24` | 24 GB+ | ~27–32B instruct, Q4_K_M | ~3–4B on GPU | |

Specific models are chosen by the Phase 2 benchmark (ADR-0010), not here. Criteria: tool-calling reliability, instruction following on the voice-contract pairs, TTFT and tokens/s on this machine, and a license that permits personal use. Current candidates are the Qwen3 family for the brain and a 1–4B instruct model for the router and critic. **Embeddings:** a small local embedding model (≤ 1 GB) on CPU.

### 5. Local voice and speech (replaces ADR-0008 §4 table)

ADR-0008's architecture (Director → VoiceEngine → Duplex, TurnDetector in L1) is unchanged. Only the engines change:

| Role | Lean | Why |
|---|---|---|
| **Speech-to-text, streaming** | NVIDIA Nemotron Speech Streaming EN 0.6B (INT8 ONNX, CPU) | Built for streaming; latency configurable from 80 ms to 1.1 s; runs on CPU, which leaves the GPU for the brain and voice. |
| **Speech-to-text, final pass** | Parakeet TDT 0.6B (INT8 ONNX, CPU) | More accurate batch transcript of the finished turn, used if it differs from the streamed one. |
| **Turn detection** | VAD (Silero-class) + a small open semantic end-of-turn model, CPU | Detects whether you're actually done, not just quiet. |
| **Voice, primary** | Chatterbox Turbo (MIT) on GPU | Top open-weight entry on TTS Arena; native [laugh]/[cough] tags; voice from a reference clip; commercial-friendly license. |
| **Voice, alternative** | Qwen3-TTS (Apache 2.0), NVIDIA GPUs only | Takes plain-sentence direction ("say this dryly"), which pairs well with the Director. Picked over Chatterbox if the blind test prefers it. |
| **Voice, CPU fallback** | Kokoro-82M (Apache 2.0) | Clear but less expressive. Used only on the `cpu` profile or if the GPU engine fails. |

**Jason's voice** is still designed, not cloned from a person. Locally that means: generate candidate reference voices with the local engines, pick one in a listening session, and save the 30-second reference to `models/voices/jason-reference.wav` with its spec in `persona/voice.md`. If an engine is swapped, it rebuilds the voice from that same reference.

**GPU sharing:** brain and voice share the GPU. STT, turn detection, router, and embeddings run on the 12-core CPU by default so they never queue behind the brain. L0 checks the VRAM budget at boot and refuses to load a model combination that won't fit, instead of letting it thrash.

### 6. Disk budget

Target **≤ 35 GB** for `models/` + `runtime/` on the `gpu-12` profile. That's roughly 9 GB for the brain, 2 GB router/critic, 1 GB embeddings, 2 GB STT/turn, 4 GB voice, and 5 GB for runtimes, plus headroom. The installer refuses to start if free space after install would drop below 15 GB. `data/` retention defaults (L6) are capped at 10 GB with a dashboard warning at 80 %. **[RISK]** The drive is 93 % full. Free space is shown on the dashboard's Overview, and the installer prints exactly what it will use before downloading anything.

### 7. Latency, re-based for local

Local inference removes network round-trips but makes the GPU the bottleneck. The budgets in `latency-budget.md` are re-based (see that doc). Text fast-path TTFT stays ≤ 600 ms. Voice TTFT is relaxed from 1.2 s to **≤ 1.4 s** because local voice engines take ~200–300 ms to first audio instead of ~70–130 ms in the cloud; 1.2 s remains the stretch goal. Both are measured on the `gpu-12` profile. On `cpu` and `gpu-8`, the targets are reported, not enforced.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Cloud brain + cloud voice (previous docs) | Best raw quality; no hardware limits | Not offline; data leaves the machine; ongoing cost | Violates the requirement |
| Hybrid: local by default, cloud "boost" | Quality headroom | Still needs network; two behaviors to debug | Violates the requirement; can be reconsidered only by Ian (tier 4) |
| Ollama / LM Studio as runtime | Easiest setup | System-wide install; models in user profile | Breaks "everything in the folder" |
| Docker / WSL2 containers | Strong isolation | Heavy; GPU passthrough friction on Windows; lives outside the folder | P8 (boring infrastructure) |
| Portable llama.cpp + Python workers in `runtime/` (chosen) | Self-contained, fast, vendor-flexible, inspectable | We supervise child processes ourselves | — |

## Consequences

- Easier: privacy (nothing leaves the PC), no API bills, works anywhere, the whole system is one folder to back up.
- Harder: quality is capped by local hardware; model management (manifest, checksums, profiles) becomes real work; the GPU is a shared resource.
- Must do: `HardwareProbe` and the egress guard in Phase 1 (L0); `tools/install` with the manifest before Phase 2; model benchmark (ADR-0010) at the start of Phase 2.
- Giving up: frontier-cloud model quality and cloud voices.

## Revisit when

Never for the offline rule itself; only Ian can change that. The model picks get revisited whenever the hardware changes or a model release clearly beats the current pick on the Phase 2 benchmark.

## Addendum (2026-10-21): hardware confirmed, RTX 5070 Ti 16 GB

This PC runs the **`gpu-16`** profile. The decision above is unchanged; this records what it means on this machine.

- **Blackwell (compute capability 12.0) needs CUDA 12.8 or newer.** The installer fetches the CUDA 12.8+ build of `llama.cpp` and CUDA 12.8 PyTorch wheels for the voice workers. Older CUDA builds fail on this card, sometimes silently falling back to CPU. `HardwareProbe` reads `compute_cap` and refuses to start a runtime built for an older architecture.
- **VRAM budget (16 GB; plan for ~14.5 GB usable after Windows takes its share):**

  | Resident on GPU | Plan |
  |---|---|
  | Brain, ~14B instruct at Q4_K_M | ~9 GB weights |
  | Brain KV cache, 16k context, q8 cache | ~1.5 GB |
  | Voice engine (Chatterbox Turbo or Qwen3-TTS) | ~2–3 GB |
  | Headroom | ~1 GB |
  | **Total** | **~13.5–14.5 GB** |

  Router/critic (~1.7B), STT, turn detection, and embeddings run on the 5900X so they never compete for VRAM.
- **Deliberate-path candidate for the Phase 2 benchmark:** a ~30B mixture-of-experts model (~3B active), with experts partly offloaded to system RAM. It's often stronger than a dense 14B at similar speed on a 12-core CPU. It costs ~18 GB of disk, so it only gets tested if the disk budget allows.
- The `models/manifest.toml` draft lists the `gpu-16` picks as `status = "planned"`; files and checksums get filled in by the Phase 2 benchmark.

## Sources (accessed 2026-10-21)

- OpenWhispr, *Parakeet vs Whisper vs Nemotron: Best Local STT 2026*: https://openwhispr.com/blog/parakeet-vs-whisper-vs-nemotron (vendor source)
- PromptQuorum, *Best Local AI & LLMs 2026: Tier List by VRAM*: https://www.promptquorum.com/local-llms
- Yaps, *Best Local TTS Models in 2026*: https://www.yaps.ai/blog/best-local-tts-models (vendor source)
- Cekura, *26 Best Text-to-Speech Models for Voice Agents 2026*: https://benchmarks.cekura.ai/text-to-speech
