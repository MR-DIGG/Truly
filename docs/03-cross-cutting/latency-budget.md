# Latency Budget

"Fast" is a requirement only when it has a number. This document assigns per-stage time allocations for the two paths. All figures are **p95 targets with every model running locally on this PC (ADR-0009), measured on the `gpu-12` hardware profile** unless noted. On `cpu` and `gpu-8` profiles the same stages are measured and reported, not enforced. They are **[ASSUMPTION]**s until Phase 1 benchmarks replace them; the point now is to make the shape of the budget explicit so each layer knows what it may spend.

## 1. Definitions

- **TTFT** — time to first token visible to the user (text) or first audio (voice).
- **TTFP** — time to first *progress* visible in the dashboard (a `brain.route.decided` or `brain.step.started` event rendered).
- **TTC** — time to completion (`voice.delivered`).
- All times measured from `percept.received`.

## 2. Fast path budget (target TTFT ≤ 600 ms)

| Stage | Layer | Allocation | Notes |
|---|---|---|---|
| Perceive (text) | L1 | 10 ms | Normalize + hints. |
| Recall | L2 | 80 ms | Working + small episodic/semantic budget, parallel. |
| Route | L3 | 60 ms | ~1–2B model on CPU, or heuristics. Overlaps with Recall, so effectively adds 0. |
| Reason — first token | L3 | 400 ms | Local `llama-server` prefill + first token. The static stage-prompt prefix is cached, so only the new turn is prefilled. Usually ~150–300 ms on `gpu-12`. |
| Shape (first sentence) | L5 | 5 ms | Preamble strip on first ~20 tokens. |
| Transport to UI | — | 20 ms | Local. |
| **TTFT** | | **≈ 575 ms** | |
| Reason — streaming | L3 | GPU-bound | ~40–70 tok/s expected for a ~14B Q4 model on `gpu-12`. |
| Shape (per sentence) | L5 | < 5 ms each | |
| Remember (episodic) | L2 | 10 ms | After delivery; not on TTC. |
| **TTC (60-word answer)** | | **≈ 1.5–2.5 s** | |

Voice fast path (ADR-0008, local engines per ADR-0009) adds:

- Semantic end-of-turn decision ≤ 300 ms after the user stops.
- Streaming STT is already caught up; the final pass is ≤ 100 ms, on CPU.
- Director ≤ 30 ms per sentence.
- Local VoiceEngine first audio ≤ 300 ms after the first clause boundary. The Director may release a clause (not a full sentence) to start speech sooner.

**Voice TTFT target ≤ 1.4 s** from end of speech, with 1.2 s as the stretch goal. Barge-in stop ≤ 150 ms.

## 3. Deliberate path budget (target TTFP ≤ 1 s, TTFT ≤ 2 s for a visible acknowledgment)

| Stage | Layer | Allocation | Notes |
|---|---|---|---|
| Perceive | L1 | 10 ms | |
| Recall | L2 | 250 ms | Larger budget; all four stores. |
| Route | L3 | 60 ms | |
| **TTFP** | | **≈ 320 ms** | Dashboard lights up; "thinking" indicator in UI. |
| Plan | L3 | 1,500 ms | One strong-model call producing a short structured plan. |
| Ack to user (optional) | L5 | — | "On it — reading the folder first." Only if TTC is predicted > 4 s. Must be in-voice and never a filler phrase repeated every time. |
| Step i: Reason | L3 | 800–2,000 ms each | GPU-bound. |
| Step i: Act | L4 | capability-bound | `fs.read_file` ~ms; `proc.run_script` seconds; computer-use tens of seconds. Reported, not budgeted. |
| Draft | L3 | 1,500 ms | |
| Critique | L3 | 800 ms | Cheaper model; short output. |
| Shape | L5 | 5 ms | |
| Remember | L2 | 10 ms | |
| **TTC (3-step, 1 tool)** | | **≈ 8–12 s** | Soft limit 60 s, hard limit 180 s (L7 policy). |

## 4. Overlaps and tricks that keep the budget honest

- **Route ∥ Recall.** Route needs only the percept; run it concurrently with recall. Saves ~60 ms on every request.
- **Speculative fast start.** When Route confidence for `fast` is high (> 0.9), start the REASON stream immediately and let CRITIQUE-less delivery proceed; if `<escalate>` appears, cut the stream. The user sees at most a few words before "let me think about that properly."
- **Prompt caching.** Stage prompts are static per `prompt_version`. `llama-server` keeps the prefix KV cache warm, so each call only prefills the new part. `brain.step.model_call.cached` tracks the hit rate.
- **Sentence-level streaming through L5.** Shape and speak per sentence, never wait for the full response.
- **Memory extraction is never on the path.** Semantic extraction after COMMIT is a background task.
- **Dashboard rendering is never on the path.** L6 is a separate process; the core never waits for it.

## 5. What gets measured (Phase 1 instrumentation)

From events alone, L6 computes per request: TTFP, TTFT, TTC, per-stage durations, model-call durations by provider/model, tool durations by capability, and cache hit rate. The dashboard's Overview shows rolling p50/p95 for TTFT and TTC per path. Regression = p95 TTFT on fast path exceeds 600 ms for a day.

## 6. Open questions

- **Resolved (ADR-0009):** everything is local. Route, the turn detector, STT, and embeddings run on CPU so they never queue behind the brain on the GPU.
- **[TBD]** Whether to show the plan to the user as it's created (nice transparency, but noisy for short tasks). Lean: show in dashboard always; in chat only when TTC predicted > 10 s.
- **[RISK]** Brain and voice share one GPU. A long deliberate generation can delay voice first-audio. Mitigation: L0 schedules GPU work with voice at higher priority, and the VRAM budget check at boot prevents loading combinations that don't fit.
