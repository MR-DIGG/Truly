# ADR-0010 — Local models for Phase 2, and how they're chosen

- **Status:** Accepted (provisional: the default ships now; the benchmark on Ian's PC confirms or replaces it)
- **Date:** 2026-10-21
- **Deciders:** Claude as project director
- **Affects:** `tools/install.ps1`, `tools/benchmark.py`, `models/manifest.toml`, L0 `ModelSupervisor`, L3. Resolves Q4 and Q5 in `07-open-questions.md`.

## Context

Phase 2 needs a real brain on an RTX 5070 Ti (16 GB, Blackwell) with a Ryzen 9 5900X, fully offline (ADR-0009). It has to:

- stream a first token fast (≤ 600 ms p95 on the fast path),
- follow the voice rules,
- return valid JSON for the PLAN and CRITIQUE stages,
- fit in VRAM next to the Phase 4 voice engine (~2–3 GB).

The router and critic-sized work must not touch the GPU.

The October 2026 landscape for 16 GB cards (sources below):

- Qwen3 14B at Q4_K_M (~9.3 GB VRAM, 128K context) is the overall pick at this size.
- Ministral 3 14B (8.2 GB at 4-bit, Apache 2.0) has native function calling and JSON output.
- Most 26–32B models don't fit 16 GB with room for context.

## Decision

**Default brain: Qwen3-14B Q4_K_M on the GPU. Router: Qwen3-1.7B Q8_0 on the CPU (6 threads). Both run on llama.cpp build b11803, CUDA 13.4.** Ministral 3 14B is the named challenger. The benchmark decides between them on Ian's machine.

Specifics:

**Runtime: llama.cpp b11803, Windows CUDA 13.4 build plus its CUDA runtime.** SHA-256 pinned from GitHub's release metadata:

| File | SHA-256 (prefix) |
|---|---|
| `llama-b11803-bin-win-cuda-13.4-x64.zip` | `04b36b76…` |
| `cudart-llama-bin-win-cuda-13.4-x64.zip` | `738f8c25…` |

The CUDA 12.4 build can't target Blackwell. CUDA 13 needs NVIDIA driver 580 or newer, so the installer checks the driver before downloading anything.

**Model files** come from the publishers' own Hugging Face repos:

- `Qwen/Qwen3-14B-GGUF` → `Qwen3-14B-Q4_K_M.gguf`
- `Qwen/Qwen3-1.7B-GGUF` → `Qwen3-1.7B-Q8_0.gguf`

Each is verified against the SHA-256 that Hugging Face publishes for the file, fetched at install time. The hash is written into `models/installed.toml`.

**Thinking mode is off by default** (`enable_thinking: false`): the fast path can't afford it. If a model thinks anyway, its thinking is filtered out of what Ian sees and kept as a `reasoning` artifact in the trace.

**JSON stages use grammar-constrained output** (`response_format` with a schema) and are still parsed forgivingly.

**How a model is judged** (`tools/benchmark.py`, run via `benchmark-jason.cmd`):

| Measure | Pass |
|---|---|
| Fast-path first visible token, p95 over 10 voice-contract prompts | ≤ 600 ms |
| Valid PLAN JSON (1–4 steps) | ≥ 4 of 5 |
| Voice-rule hits before shaping (the Shaper removes them; fewer means a better fit) | reported |
| Generation speed (tokens/s) | reported |

To try the challenger, put its GGUF in `models/llm/` and run `benchmark-jason.cmd --model models/llm/<file>.gguf`. If it beats the default on first-token time and plan validity, point `[models.brain]` in `installed.toml` at it.

## Alternatives considered

| Option | Why not (now) |
|---|---|
| A ~27–32B dense model | Doesn't fit 16 GB with context and room for the voice engine. |
| ~30B MoE with experts offloaded to RAM | Strong and plausibly fast on a 5900X (llama.cpp now caches host-memory experts on the GPU), but an ~18 GB download for an unproven gain. Benchmark it later if 14B quality disappoints. |
| Router on the GPU | It would compete for VRAM and queue behind the brain. On the CPU it never blocks the brain. |
| Ollama / LM Studio | Install outside the folder (ADR-0009). |

## Consequences

- Jason can talk for real once `install-jason.cmd` stage 2 finishes, about 11.5 GB of downloads.
- Every answer's trace names the exact model, prompt version and persona version that produced it.
- The benchmark report lands in `docs/benchmarks/`, so the choice is backed by numbers from this PC.

## Revisit when

The benchmark says FAIL on Ian's PC, a new model clearly beats the default on the benchmark, or Phase 4's voice engine needs more VRAM than the brain leaves free.

## Addendum 2026-10-21: the router model is off the hot path

Ian's first real conversation showed the router model taking more than 1.2 s on the CPU. It timed out twice, adding about 1.2 s to those replies and returning nothing. Unsure messages now take the fast path immediately, and the fast path escalates itself (`<escalate>`) when a question turns out to be hard. The setting is `[escalation] router_model_ms` in `config/policy.toml`, default 0. The router model stays installed and loaded, so turning it back on is a one-line change once a measurement shows it answers within budget.

## Sources (accessed 2026-10-21)

- LocalAIMaster, *Best LLM for 16GB VRAM (2026)*: https://localaimaster.com/vram/best-llm-16gb-vram
- VDF AI, *Best Local LLM for Agents and Tool Calling (2026)*: https://vdf.ai/blog/best-local-llm-for-agents-tool-calling/
- llama.cpp release b11803 asset metadata (GitHub API), fetched from Ian's PC.
