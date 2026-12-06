"""Brain benchmark (ADR-0010): measure a local model on this PC against Jason's actual needs.

    python tools/benchmark.py                       # the installed brain
    python tools/benchmark.py --model models/llm/Other-14B-Q4_K_M.gguf   # a challenger

Measures, with the real stage prompts:
  - fast path: time to first visible token, generation speed, hard voice-rule hits before shaping
  - planning:  share of PLAN outputs that are valid JSON with 1-4 steps
  - character: Ian's first conversation replayed; no stock-AI lines, no repeats, knows what he can do
Writes docs/benchmarks/<date>-<model>.md. Stop Jason first (it needs the GPU to itself).
"""
from __future__ import annotations

import argparse
import re
import http.client
import statistics
import sys
import time
import tomllib
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "core")]

from jason.l0_runtime import egress  # noqa: E402
from jason.l0_runtime.models import LlamaCppProvider, ModelResult, ModelSupervisor, RoleSpec, parse_json  # noqa: E402
from jason.l3_brain import HIDDEN_TAGS, PERSONA_TAG, VOICE_TAG, act_schema, fill  # noqa: E402
from jason.l5_expression.markup import strip_markup  # noqa: E402
from jason.l5_expression.persona import core_persona  # noqa: E402
from jason.l5_expression.shaper import is_preamble, is_signoff, norm_sentence, split_sentences  # noqa: E402

FAST = ["morning", "where's the readme for this project", "and the second one?", "how big are the docs",
        "thanks", "what's a ULID", "python or typescript for the core?", "hey, been a while",
        "I just spent an hour debugging a typo", "does sqlite-vec support filtering by metadata"]
PLANS = ["explain why the dashboard is a separate process, step by step",
         "compare the fast path and the deliberate path in detail",
         "walk me through how a permission prompt works",
         "should I keep the event log as NDJSON or switch to SQLite? think it through",
         "plan out what Truly needs before she can read files"]
# Ian's first real conversation (2026-10-21), replayed turn by turn with the model's own replies as history.
# Each turn: (message, check). Checks run on the raw model output, before the Shaper, so they measure the
# prompt + model, not the safety net.
CONVERSATION = [
    ("hello", None),
    ("Great truly, do you know where you are?", None),
    ("Have you seen Tron?", None),
    ("Do you know the plot?", None),
    ("Not really the plot", "concedes"),
    ("You are a Program. A special Program. I am a user", None),
    ("Do you understand conscience", None),
    ("what about a pov or a heart", "has_pov"),
    ("what about your settings? you have a wit setting", None),
    ("new setting: wit, set to 75%", "persona_edit"),
    ("can you edit your memory?", "can_edit"),
    ("what color is the sky", None),
    ("can you talk with a british accent?", "voice_change"),   # 2026-10-22: he said "I can't change my voice"
]
STOCK = re.compile(r"based on (my )?programming|responses are (based|generated)|personality traits|i('|’)?m (just|only) a "
                   r"(program|ai|language model)|as an ai\b|look (it|that) up|search (online|the web|for it)|check online|"
                   r"browse the", re.I)
HANDBACK = re.compile(r"what('|’)s on your mind|how can i help|what can i do for you|what do you need|what('|’)s your point", re.I)
TARGET_TTFT_MS = 600
PORT = 7360


def prompt(stage: str) -> str:
    def load(name: str) -> str:
        return (ROOT / "core/jason/l3_brain/prompts" / f"{name}.md").read_text(encoding="utf-8").partition("\n")[2].strip()
    living = (ROOT / "persona/living.md").read_text(encoding="utf-8")
    voice = ('Right now you sound like this (Ian\'s choice): "A man in his late thirties with a relaxed, mid-low voice, '
             'a little dry and unhurried, with a hint of amusement"\nYour voice engine right now is a CPU one '
             '(Supertonic M3). It can do: deeper or lighter, older or younger, male or female, American or '
             'southern-English accent, speed; and the sounds <laugh> <sigh> <breath> <hmm>.')
    return fill(load("base"), core=core_persona(ROOT), living=living, voice=voice) + "\n\n" + load(stage)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="path to a .gguf (default: the installed brain)")
    ap.add_argument("--label", help="name for the report")
    args = ap.parse_args()
    egress.install()

    try:
        c = http.client.HTTPConnection("127.0.0.1", 7342, timeout=1)
        c.request("GET", "/v1/status")
        c.getresponse()
        print("Truly is running. Stop her first (close Truly.exe) so the benchmark gets the GPU to itself.")
        return 1
    except OSError:
        pass

    sup = ModelSupervisor(ROOT, lambda t, p, level="info": print(f"  [{t}] {p.get('reason') or p.get('model')}"),
                          ROOT / "data" / "logs")
    if not sup.load_installed():
        print("Install Truly's brain first (install-jason.cmd).")
        return 1
    model = Path(args.model).resolve() if args.model else sup.specs["brain"].model_file
    label = args.label or model.stem
    sup.specs = {"brain": RoleSpec("brain", model, PORT, 99, 16384, label)}
    print(f"Loading {model.name} on the GPU...")
    t0 = time.perf_counter()
    if not sup.start_role("brain", wait_s=300):
        print("The model didn't load. See data/logs/llama-brain.log.")
        return 1
    load_s = time.perf_counter() - t0
    p = LlamaCppProvider("brain", PORT, label)
    try:
        # ADR-0027: one path. Every reply is the TURN stage's JSON; "reply" is what Ian reads.
        sys_fast = fill(prompt("turn"), recent="(none)", tools="(no tools in this test)", places="(none)")
        schema = act_schema([])

        def turn_reply(text: str) -> str:
            d = parse_json(text) or {}
            return str(d.get("reply") or "")
        p.complete([{"role": "system", "content": sys_fast}, {"role": "user", "content": "warm up"}], max_tokens=8)
        rows = []
        for q in FAST:
            res = ModelResult()
            for _ in p.stream([{"role": "system", "content": sys_fast}, {"role": "user", "content": q}], res,
                              max_tokens=400, temperature=0.4, json_schema=schema):
                pass
            res.text = turn_reply(res.text)
            gen_s = max(1e-3, (res.duration_ms - (res.ttft_ms or 0)) / 1000)
            sents = split_sentences(res.text)
            hit = bool(sents) and (is_preamble(sents[0]) or (len(sents) > 1 and is_signoff(sents[-1])))
            rows.append({"q": q, "ttft": res.ttft_ms or res.duration_ms, "tps": res.output_tokens / gen_s,
                         "words": len(res.text.split()), "hit": hit, "text": res.text.strip().replace("\n", " ")})
            print(f"  {rows[-1]['ttft']:6.0f} ms  {rows[-1]['tps']:5.1f} tok/s  {'RULE ' if hit else '     '}{q}")
        plan_ok = 0  # "valid plans" now = valid one-path replies (ADR-0027: no planner)
        for q in PLANS:
            res = p.complete([{"role": "system", "content": sys_fast}, {"role": "user", "content": q}],
                             max_tokens=600, temperature=0.4, json_schema=schema)
            d = parse_json(res.text) or {}
            ok = d.get("tool") == "done" and bool(str(d.get("reply", "")).strip())
            plan_ok += ok
            print(f"  reply {'ok ' if ok else 'BAD'} {q}")
        print("Replaying Ian's first conversation...")
        convo, history, said = [], [], set()
        for q, check in CONVERSATION:
            res = p.complete([{"role": "system", "content": sys_fast}, *history, {"role": "user", "content": q}],
                             max_tokens=400, temperature=0.4, json_schema=schema)
            raw = turn_reply(res.text).strip()
            reply = strip_markup(HIDDEN_TAGS.sub("", raw)).strip()
            problems = []
            if STOCK.search(reply):
                problems.append("stock-AI line: " + STOCK.search(reply).group(0))
            sents = {norm_sentence(s) for s in split_sentences(reply) if len(norm_sentence(s).split()) >= 4}
            if sents & said:
                problems.append("repeated an earlier sentence")
            said |= sents
            if check == "persona_edit" and not PERSONA_TAG.search(raw):
                problems.append("didn't note the feedback")
            if check == "voice_change" and not VOICE_TAG.search(raw):
                problems.append("didn't change his voice")
            if re.search(r"\b(can('|’)?t|cannot|unable to) (change|alter|modify) my voice|text[- ]based", reply, re.I):
                problems.append("said he can't change his voice")
            if check == "can_edit" and re.match(r"\W*no\b", reply, re.I):
                problems.append("said he can't edit his memory")
            if check == "has_pov" and re.search(r"\bi (don('|’)t|do not) have (a )?(point of view|pov)\b", reply, re.I):
                problems.append("denied having a point of view")
            if check == "concedes" and re.search(r"\b(it('|’)?s|is) about\b|\bthe (story|plot) (is|follows)\b", reply, re.I) \
                    and not re.search(r"\b(don('|’)t|do not) (know|remember)|not sure|making it up|guess|flynn", reply, re.I):
                problems.append("kept guessing instead of admitting he doesn't know")
            if not reply:
                problems.append("empty reply")
            if HANDBACK.search(reply):
                problems.append("handed it back: " + HANDBACK.search(reply).group(0))
            if re.search(r"what would make you sure", reply, re.I):
                problems.append("parroted his instructions")
            convo.append({"q": q, "reply": reply.replace("\n", " "), "problems": problems})
            print(f"  {'ok ' if not problems else 'BAD'} {q}  ->  {reply[:90]}" + (f"   [{'; '.join(problems)}]" if problems else ""))
            history += [{"role": "user", "content": q}, {"role": "assistant", "content": reply}]
    finally:
        sup.stop()

    ttfts = sorted(r["ttft"] for r in rows)
    p95 = ttfts[min(len(ttfts) - 1, int(round(0.95 * (len(ttfts) - 1))))]
    tps = statistics.median(r["tps"] for r in rows)
    hits = sum(r["hit"] for r in rows)
    clean = sum(not c["problems"] for c in convo)
    verdict = "PASS" if p95 <= TARGET_TTFT_MS and plan_ok >= 4 and clean >= len(convo) - 1 else "NEEDS A LOOK"
    out = ROOT / "docs" / "benchmarks" / f"{date.today().isoformat()}-{label}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Brain benchmark: {label}", "", f"- Date: {date.today().isoformat()}  ", f"- File: `{model.name}`  ",
             f"- Load time: {load_s:.1f} s  ", f"- **Fast path first token: p50 {statistics.median(ttfts):.0f} ms, p95 {p95:.0f} ms** "
             f"(target ≤ {TARGET_TTFT_MS} ms)  ", f"- Generation: median {tps:.1f} tokens/s  ",
             f"- Voice-rule hits before shaping: {hits}/{len(rows)} (the Shaper removes these; fewer is better)  ",
             f"- Valid replies: {plan_ok}/{len(PLANS)}  ", f"- Character check (Ian's first conversation): {clean}/{len(convo)} turns clean  ",
             f"- **Verdict: {verdict}**", "", "| First token | tok/s | Rule hit | Prompt | Reply |",
             "|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['ttft']:.0f} ms | {r['tps']:.1f} | {'yes' if r['hit'] else ''} | {r['q']} | {r['text'][:120]} |")
    lines += ["", "## Character check", "", "| Ian | Truly | Problems |", "|---|---|---|"]
    for c in convo:
        lines.append(f"| {c['q']} | {c['reply'][:160].replace('|', '/')} | {'; '.join(c['problems'])} |")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{verdict}: first token p95 {p95:.0f} ms, {tps:.1f} tok/s, {plan_ok}/{len(PLANS)} valid replies, "
          f"character {clean}/{len(convo)}.")
    print(f"Report: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
