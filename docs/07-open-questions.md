# 07 — Open Questions

Things deliberately not decided yet. Each has an owner (Ian, by default), a phase by which it must be resolved, and a lean where there is one. Resolving a **blocking** question means writing an ADR.

Per-layer open questions live at the bottom of each layer spec; this file collects the cross-cutting and blocking ones.

## Blocking for Phase 1 — all resolved 2026-10-21; Phase 1 may start

| # | Question | Lean | Resolve by |
|---|---|---|---|
| Q1 | **Implementation language** for the core (L0–L5, L7) and for L6. Criteria: good async story, easy subprocess/sandbox control on Windows, mature model-provider SDKs, fast iteration. | Python for the core (ecosystem, iteration speed); L6 API in the same language; dashboard in TypeScript. Revisit if latency measurements point at Python overhead on the hot path (unlikely — the hot path is provider-bound). | **Resolved — ADR-0005 accepted 2026-10-21** |
| Q2 | **Event log format.** NDJSON (greppable, debuggable) vs. binary (compact). | NDJSON. Volume is a Phase 1 measurement. | **Resolved — ADR-0005 accepted 2026-10-21** |
| Q3 | **Dashboard stack.** Needs SSE, a live pipeline/DAG renderer, zero-friction local dev. | A small TypeScript app; evaluate a graph library that handles live updates well. Avoid heavy frameworks until the views are known. | **Resolved — ADR-0006 accepted 2026-10-21** |

## Important for Phase 2

| # | Question | Lean | Resolve by |
|---|---|---|---|
| Q4 | **Model(s) per stage.** Different adapters for ROUTE (tiny), PLAN/REASON (strong), CRITIQUE (mid), extraction (small). | Benchmark TTFT and quality on a fixed prompt set; choose per stage. | **Resolved: ADR-0010** (Qwen3-14B brain, Qwen3-1.7B router, benchmark decides on this PC) |
| Q5 | **Router v0 design.** Pure heuristics vs. tiny classifier vs. small model. | Heuristics + a short hand-labeled set, instrumented from day one so v1 can be trained from real traces. | **Resolved: heuristics first; router model under 1.2 s only when unsure (`l3_brain/router.py`)** |
| Q6 | **Voice contract authorship.** Who writes the 30+ example pairs and what prompts generate the test set? | Resolved: Claude authored v1.0 (persona, 30 pairs); Ian delegated. Pairs get replaced by real-trace pairs over time. | **Resolved 2026-10-21** |
| Q7 | **Text UI.** Custom chat window vs. CLI vs. reuse an existing client. | CLI first (fastest to build, trivially scriptable for tests); a simple local web chat alongside the dashboard once L6 exists. | **Resolved: chat box on the dashboard's Now view + `python -m jason.chat`** |
| Q8 | **Content policy location.** Rules like "show me before sending" — L7 rule + CRITIQUE check, or something else? | L7 holds the rule; CRITIQUE verifies. See L7 §9. | Phase 2 |

| Q16 | **What GPU is in this PC?** | `HardwareProbe` detects it at first boot; knowing earlier lets the installer pre-size downloads. | Phase 1 (ask Ian or detect) |

## Important for Phase 3+

| # | Question | Lean | Resolve by |
|---|---|---|---|
| Q9 | **Sandbox technology on Windows** for `proc.run_script` and anything tier 2 that executes code. | Spike: restricted-user subprocess + job objects first (lowest friction); WSL2 with restricted mounts as the stronger option. | Phase 3 → ADR |
| Q10 | **Vector store** for L2 embeddings. | Keep it in SQLite (sqlite-vec) to hold the one-file footprint. | Phase 3 |
| Q11 | **Computer-use loop ownership.** L4 sub-loop (lean) vs. L3 primitive steps. | L4 sub-loop, so L3 traces stay at task granularity and the UI-agent detail nests under the tool span. | Phase 5 |
| Q12 | **Procedural memory writes.** Automatic from successful traces vs. only on user confirmation. | Confirmation-only in Phase 3; evaluate auto with a review queue in Phase 5. | Phase 3 |
| Q13 | **Local voice engine choice.** | Architecture in ADR-0008; local engines in ADR-0009: Chatterbox Turbo vs Qwen3-TTS on GPU, Kokoro on CPU; STT Nemotron streaming + Parakeet final. Pick by blind test on this PC. | Phase 4 |
| Q14 | **Trace export / sharing.** | Not before redaction is solid and tested. | Later |
| Q15 | **Multiple policy profiles.** | Phase 5 if confirmation fatigue shows up in L6 metrics. | Phase 5 |

## Explicitly rejected (so they don't come back)

- **Any cloud dependency at runtime** — models, voice, telemetry, update checks (ADR-0009). Only Ian can change this.
- **Native speech-to-speech as the main brain.** It would hide the process brain and lock the voice and model to one provider (ADR-0008). Only allowed as a possible chit-chat front end.
- **Running Jason as a cloud service.** It's a local, single-user system. Multi-device access to L6 is a possible later addition with its own ADR; the brain stays local.
- **Letting the main model decide its own permission tier.** Tiers are declared per capability and enforced by L4/L7; the model requests, it doesn't grant.
- **A "temperature of personality" knob.** The voice is one voice. Register adapts to the user's energy (soft rule), not to a slider.
