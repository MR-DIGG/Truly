"""Phase 1 fake brain: realistic event sequences with no models (08-phase1-kickoff.md step 3).

Each scenario plays one request through the stage machine (L3 §4) and emits exactly the events
the real layers will emit, with realistic timing, spans, and artifacts. The dashboard is built
against these, so when the real brain arrives every step is already visible.

Scenarios:
  a  fast path chit-chat
  b  fast path that escalates to deliberate
  c  deliberate, 3 steps, one tool call
  d  deliberate with a critique revise loop
  e  tool needs permission -> ask user -> resumed
  f  tool error mid-step -> partial answer
  g  persona feedback -> living persona edit applied
"""
from __future__ import annotations

import hashlib
import random
import threading
import time
from dataclasses import dataclass, field

from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import monotonic_ms, ulid

BRAIN = "local.llamacpp/brain-14b-q4"
ROUTER = "local.llamacpp/router-1.7b-q8"
PV = "fake-v0"


@dataclass
class Run:
    bus: EventBus
    art: ArtifactStore
    stop: threading.Event
    speed: float = 1.0
    request_id: str = field(default_factory=ulid)
    thread_id: str = "thread-main"
    root: str = field(default_factory=ulid)
    t0: float = field(default_factory=monotonic_ms)
    tokens: int = 0

    # ---- helpers -----------------------------------------------------------
    def wait(self, ms: float, jitter: float = 0.2) -> None:
        ms = ms * (1 + random.uniform(-jitter, jitter)) * self.speed
        if self.stop.wait(max(ms, 0) / 1000.0):
            raise StopIteration

    def span(self) -> str:
        return ulid()

    def emit(self, type: str, payload: dict, span: str | None = None, parent: str | None = None,
             artifacts: list | None = None, level: str = "info") -> dict:
        if type.startswith(("brain.", "memory.recall", "memory.store", "memory.write", "percept.",
                            "voice.", "persona.reflection")) and "request_id" not in payload \
                and type not in ("voice.backchannel", "percept.bargein", "percept.rejected"):
            payload = {"request_id": self.request_id, **payload}
        return self.bus.publish(type, payload, request_id=self.request_id, thread_id=self.thread_id,
                                span_id=span or self.root, parent_span_id=parent if span else None,
                                artifacts=artifacts, level=level)

    def elapsed(self) -> float:
        return round(monotonic_ms() - self.t0, 1)

    def put(self, text: str, kind: str) -> dict:
        return self.art.put(text, kind)

    # ---- common stages -----------------------------------------------------
    def perceive(self, text: str, channel: str = "text_ui") -> None:
        s = self.span()
        self.emit("percept.received", {"channel": channel, "modality": "text", "byte_len": len(text.encode())},
                  s, self.root)
        self.wait(6)
        hints = []
        if "?" in text:
            hints.append({"name": "has_question", "value": True})
        if "/" in text or "\\" in text or "folder" in text:
            hints.append({"name": "mentions_path", "value": True})
        self.emit("percept.normalized", {"percept_summary": text[:120], "hints": hints}, s, self.root)
        self.emit("brain.request.accepted", {"thread_id": self.thread_id, "percept_summary": text[:120]})

    def recall(self, hits: int = 2, deliberate: bool = False) -> None:
        s = self.span()
        self.emit("memory.recall.started", {"budget_tokens": 3000 if deliberate else 1200}, s, self.root)
        ids = []
        stores = ["working", "episodic", "semantic", "procedural"]
        for store in stores:
            self.wait(8 if not deliberate else 35)
            if hits and store != "procedural":
                iid = ulid()
                ids.append(iid)
                self.emit("memory.store.hit", {"store": store, "item_id": iid, "score": round(random.uniform(0.55, 0.93), 2)}, s, self.root)
                hits -= 1
            else:
                self.emit("memory.store.miss", {"store": store}, s, self.root)
        self.emit("memory.recall.completed", {
            "counts": {"working": 6, "episodic": 1 if ids else 0, "semantic": 1 if len(ids) > 1 else 0, "procedural": 0},
            "duration_ms": 60 if not deliberate else 180, "provenance_ids": ids,
            "summary": f"Recalled {len(ids)} relevant items + last 6 turns"}, s, self.root)

    def route(self, request_class: str, path: str, confidence: float, reason: str) -> None:
        s = self.span()
        self.wait(45)
        self.emit("brain.route.decided", {"request_class": request_class, "path": path,
                                          "confidence": confidence, "reason": reason, "duration_ms": 45}, s, self.root)

    def model_call(self, span: str, step_id: str, in_tok: int, out_tok: int, ms: float, prompt: str,
                   output: str, model: str = BRAIN) -> None:
        self.wait(ms)
        self.tokens += in_tok + out_tok
        self.emit("brain.step.model_call", {
            "step_id": step_id, "model": model, "prompt_version": PV, "input_tokens": in_tok,
            "output_tokens": out_tok, "duration_ms": ms, "cached": in_tok > 1500,
            "provider": "local.llamacpp", "params": {"temperature": 0.4}},
            span, self.root, artifacts=[self.put(prompt, "prompt"), self.put(output, "model_output")])

    def express(self, text: str, request_class: str, sentences: list[str] | None = None,
                emotions: list[str] | None = None) -> None:
        s = self.span()
        sentences = sentences or [text]
        self.emit("voice.shaping.started", {"request_class": request_class, "channel": "text_ui",
                                            "input_chars": len(text) + random.randint(0, 40)}, s, self.root)
        self.wait(4)
        rules = ["no_preamble"] if random.random() < 0.4 else []
        self.emit("voice.shaping.completed", {"output_chars": len(text), "rules_applied": rules, "trimmed": False,
                                              "summary": (f"Shaped {len(sentences)} sentence(s); stripped preamble" if rules
                                                          else f"Shaped {len(sentences)} sentence(s); no rules fired")},
                  s, self.root, artifacts=[self.put(text, "output")])
        for i, sent in enumerate(sentences):
            emo = (emotions or ["dry"])[min(i, len(emotions or ["dry"]) - 1)]
            self.emit("voice.direction.created", {"seq": i, "emotion": emo, "energy": round(random.uniform(0.35, 0.7), 2),
                                                  "pace": "normal", "emphasis": [1] if len(sent.split()) > 2 else [],
                                                  "nonverbal": "none", "text": sent}, s, self.root)
            self.wait(3)
        self.emit("voice.delivered", {"channel": "text_ui", "chars": len(text)}, s, self.root)

    def commit(self, path: str, text: str, salience: float = 0.3, flags: list[str] | None = None) -> None:
        s = self.span()
        self.emit("brain.commit", {"response_hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(),
                                   "salience": salience, "total_duration_ms": self.elapsed(),
                                   "total_tokens": self.tokens, "path": path, "flags": flags or [],
                                   "final_preview": text[:140]}, s, self.root)

    def remember(self, salience: float) -> None:
        s = self.span()
        rid = ulid()
        self.emit("memory.write.episodic", {"record_id": rid, "salience": salience}, s, self.root)

    def step(self, step_id: str, goal: str) -> str:
        s = self.span()
        self.emit("brain.step.started", {"step_id": step_id, "goal": goal}, s, self.root)
        return s

    def step_done(self, s: str, step_id: str, outcome: str, ms: float, summary: str) -> None:
        self.emit("brain.step.completed", {"step_id": step_id, "outcome": outcome, "duration_ms": ms,
                                           "summary": summary[:140]}, s, self.root)

    def tool(self, step_span: str, step_id: str, capability: str, scope: str, tier: int, side: str,
             exec_ms: float, summary: str, output: str, ok: bool = True, ask: bool = False,
             error: str | None = None) -> bool:
        tid = ulid()
        ts = self.span()
        self.emit("brain.step.tool_requested", {"step_id": step_id, "tool_request_id": tid,
                                                "capability": capability, "scope": scope}, step_span, self.root)
        self.bus.publish("tool.requested", {"request_id": self.request_id, "step_id": step_id, "tool_request_id": tid,
                                            "capability": capability, "scope": scope, "args_hash": "sha256:" + hashlib.sha256(scope.encode()).hexdigest()[:16],
                                            "dry_run": False},
                         request_id=self.request_id, thread_id=self.thread_id, span_id=ts, parent_span_id=step_span)
        pub = lambda t, p, level="info": self.bus.publish(t, {"tool_request_id": tid, **p}, request_id=self.request_id,
                                                          thread_id=self.thread_id, span_id=ts, parent_span_id=step_span, level=level)
        self.wait(2)
        pub("tool.validated", {"ok": True, "errors": []})
        pub("tool.permission.query", {"tier_required": tier, "scope": scope, "side_effects": side})
        if ask:
            pub("policy.decision", {"decision": "ask", "reason": "irreversible; no standing grant",
                                    "tier_required": tier, "tier_granted": 2, "rule": "step 9: ask"})
            pub("tool.confirm.needed", {"prompt": f"That overwrites {scope.split('/')[-1]} and there's no undo — go ahead?"})
            q = f"That overwrites `{scope.split('/')[-1]}` and there's no undo — go ahead?"
            self.emit("brain.waiting_for_user", {"question": q}, step_span, self.root)
            waited = random.uniform(2500, 4500)
            self.wait(waited, 0)
            self.emit("brain.resumed", {"after_ms": round(waited)}, step_span, self.root)
            pub("policy.decision", {"decision": "allow", "reason": "Ian allowed once", "tier_required": tier,
                                    "tier_granted": tier, "rule": "step 8: one-time grant"})
            pub("tool.permitted", {"grant_type": "once", "decided_by": "user"})
        else:
            pub("policy.decision", {"decision": "allow", "reason": f"tier {tier} ≤ default_max 2, scope allowed",
                                    "tier_required": tier, "tier_granted": 2, "rule": "step 4: default tier"})
            pub("tool.permitted", {"grant_type": "standing", "decided_by": "policy"})
        pub("tool.audit", {"record_hash": "sha256:" + hashlib.sha256(tid.encode()).hexdigest()})
        pub("tool.started", {"executor": "inprocess", "timeout_ms": 2000})
        self.wait(exec_ms)
        if not ok:
            pub("tool.failed", {"error_class": "PermissionError", "message": error or "failed", "retryable": False}, "warn")
            self.emit("brain.step.tool_result", {"step_id": step_id, "tool_request_id": tid, "ok": False,
                                                 "summary": f"{capability} failed: {error}"[:140]}, step_span, self.root)
            return False
        pub("tool.completed", {"ok": True, "duration_ms": exec_ms, "output_summary": summary, "artifacts": [],
                               "usage": {"duration_ms": exec_ms}, "summary": summary[:140]})
        self.bus.publish("brain.step.tool_result",
                         {"request_id": self.request_id, "step_id": step_id, "tool_request_id": tid, "ok": True,
                          "summary": summary[:140]},
                         request_id=self.request_id, thread_id=self.thread_id, span_id=step_span,
                         parent_span_id=self.root, artifacts=[self.put(output, "tool_output")])
        return True

    def plan(self, steps: list[dict], ms: float = 1400) -> None:
        s = self.span()
        prompt = "SYSTEM: You are Truly (Core persona + living persona)...\nTASK: decompose into ≤8 steps.\n"
        out = "\n".join(f"{st['id']}: {st['goal']}" for st in steps)
        self.model_call(s, "plan", 1850, 120, ms, prompt, out)
        self.emit("brain.plan.created", {"steps": steps, "model": BRAIN, "prompt_version": PV, "tokens": 120,
                                         "rationale": f"{len(steps)} steps"}, s, self.root)

    def draft(self, text: str, ms: float = 1200) -> None:
        s = self.span()
        self.model_call(s, "draft", 2400, len(text) // 4, ms, "SYSTEM: assemble step outputs into one answer...", text)
        self.emit("brain.draft.created", {"draft_hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(),
                                          "length_chars": len(text), "model": BRAIN, "prompt_version": PV},
                  s, self.root, artifacts=[self.put(text, "draft")])

    def critique(self, verdict: str, loop: int, checks: list[tuple[str, bool, str]], notes: str = "") -> None:
        s = self.span()
        self.model_call(s, f"critique-{loop}", 2100, 80, 650, "SYSTEM: check draft vs goal, facts, policy, voice rules...",
                        notes or "all checks pass", model=ROUTER)
        summ = ("Accepted — " if verdict == "accept" else "Revise — ") + (notes or ", ".join(c[0] for c in checks if c[1]))
        self.emit("brain.critique.completed", {"verdict": verdict, "loop_index": loop,
                                               "checks": [{"name": n, "pass": p, "note": note} for n, p, note in checks],
                                               "revise_notes": notes, "summary": summ[:140]}, s, self.root)


# ------------------------------------------------------------------ scenarios
def scenario_a(r: Run) -> None:
    """Fast path chit-chat."""
    r.perceive("morning")
    r.recall(hits=0)
    r.route("chit_chat", "fast", 0.97, "greeting, no task")
    s = r.step("s1", "reply to greeting")
    reply = "Morning. What are we doing?"
    r.model_call(s, "s1", 1650, 9, 190, "SYSTEM: Truly persona...\nUSER: morning", reply)
    r.step_done(s, "s1", "content", 290, "Greeting reply, 6 words")
    r.express(reply, "chit_chat", emotions=["warm"])
    r.commit("fast", reply, 0.05)
    r.remember(0.05)


def scenario_b(r: Run) -> None:
    """Fast path that escalates."""
    r.perceive("actually, do that for every folder under Projects")
    r.recall(hits=1)
    r.route("follow_up", "fast", 0.71, "short follow-up; low confidence")
    s = r.step("s1", "answer follow-up")
    r.model_call(s, "s1", 1700, 6, 240, "SYSTEM...\nUSER: actually, do that for every folder", "<escalate reason=\"needs tools over many files\">")
    r.step_done(s, "s1", "escalate", 250, "Needs tools across many folders → escalate")
    r.emit("brain.route.escalated", {"from": "fast", "reason": "needs tools across many folders"}, s, r.root)
    r.express("Let me think about that properly — that's a few hundred files.", "follow_up", emotions=["focused"])
    r.plan([{"id": "s2", "goal": "list folders under Projects", "needs_tool": "fs.list_dir", "done_when": "have folder list"},
            {"id": "s3", "goal": "summarize each folder's README", "needs_tool": "fs.read_file", "done_when": "one line per folder"}])
    s2 = r.step("s2", "list folders under Projects")
    r.tool(s2, "s2", "fs.list_dir", "C:/Users/iguth/Documents/Claude/Projects/**", 1, "none", 40,
           "Listed 7 folders under Projects", "Truly/\nCriter-Ian/\narchive/\n...")
    r.step_done(s2, "s2", "tool", 120, "7 folders found")
    s3 = r.step("s3", "summarize each folder's README")
    r.tool(s3, "s3", "fs.read_file", "C:/Users/iguth/Documents/Claude/Projects/*/README.md", 1, "none", 90,
           "Read 5 READMEs (2 folders have none)", "# Truly\n...\n# Criter-Ian\n...")
    r.model_call(s3, "s3", 3900, 160, 1800, "SYSTEM...\nSummarize each README in one line", "Truly — layered local AI...\n")
    r.step_done(s3, "s3", "content", 1950, "One-line summaries for 5 folders")
    text = "Done — 7 folders, 5 with READMEs. Summaries are below; archive and scratch have none."
    r.draft(text)
    r.critique("accept", 0, [("answers_the_question", True, ""), ("facts_supported", True, ""),
                             ("policy_ok", True, ""), ("voice_hard_rules", True, "")])
    r.express(text, "task_multi", sentences=[text.split(" — ")[0] + ".", text.split(" — ")[1]])
    r.commit("deliberate", text, 0.4, ["escalated"])
    r.remember(0.4)


def scenario_c(r: Run) -> None:
    """Deliberate, 3 steps, one tool call."""
    r.perceive("what's the biggest file in the Truly folder and what is it?")
    r.recall(hits=2, deliberate=True)
    r.route("task_tool", "deliberate", 0.93, "needs filesystem access")
    r.plan([{"id": "s1", "goal": "list files with sizes", "needs_tool": "fs.list_dir", "done_when": "sizes known"},
            {"id": "s2", "goal": "identify the largest file", "done_when": "one file chosen"},
            {"id": "s3", "goal": "describe what it is", "done_when": "one-line description"}])
    s1 = r.step("s1", "list files with sizes")
    r.tool(s1, "s1", "fs.list_dir", "C:/Users/iguth/Documents/Claude/Projects/Truly/**", 1, "none", 35,
           "Listed 52 files, 1.9 MB total", "schema/events.schema.json 61204\n...")
    r.step_done(s1, "s1", "tool", 110, "52 files listed with sizes")
    s2 = r.step("s2", "identify the largest file")
    r.model_call(s2, "s2", 2600, 30, 700, "SYSTEM...\nPick the largest", "schema/events.schema.json (61 KB)")
    r.step_done(s2, "s2", "content", 720, "Largest: schema/events.schema.json, 61 KB")
    s3 = r.step("s3", "describe what it is")
    r.model_call(s3, "s3", 2700, 40, 800, "SYSTEM...\nDescribe file", "The machine-readable registry of every event type.")
    r.step_done(s3, "s3", "content", 820, "Described the event registry")
    text = "`schema/events.schema.json`, 61 KB — the registry of every event Truly can emit. Everything else is under 30 KB."
    r.draft(text)
    r.critique("accept", 0, [("answers_the_question", True, ""), ("facts_supported", True, "sizes from fs.list_dir"),
                             ("policy_ok", True, ""), ("voice_hard_rules", True, "")])
    r.express(text, "task_tool", sentences=[text.split(" Everything")[0], "Everything else is under 30 KB."],
              emotions=["focused", "dry"])
    r.commit("deliberate", text, 0.3)
    r.remember(0.3)


def scenario_d(r: Run) -> None:
    """Deliberate with a critique revise loop."""
    r.perceive("explain why the dashboard is a separate process, in two sentences")
    r.recall(hits=2, deliberate=True)
    r.route("factual_q", "deliberate", 0.62, "low confidence → deliberate")
    r.plan([{"id": "s1", "goal": "recall the deployment rationale", "done_when": "reason found"},
            {"id": "s2", "goal": "write a two-sentence answer", "done_when": "≤ 2 sentences"}])
    s1 = r.step("s1", "recall the deployment rationale")
    r.model_call(s1, "s1", 2900, 60, 900, "SYSTEM...", "L6 is a sibling so a brain crash doesn't take the window down.")
    r.step_done(s1, "s1", "content", 920, "Found rationale in architecture doc memory")
    s2 = r.step("s2", "write a two-sentence answer")
    long = ("Great question! The dashboard runs separately for several reasons. First, isolation. Second, it means a crash "
            "in the brain doesn't take the dashboard down. Third, it can catch up from the log.")
    r.model_call(s2, "s2", 3000, 50, 1000, "SYSTEM...", long)
    r.step_done(s2, "s2", "content", 1010, "Drafted answer (5 sentences)")
    r.draft(long)
    r.critique("revise", 0, [("answers_the_question", True, ""), ("facts_supported", True, ""),
                             ("policy_ok", True, ""), ("voice_hard_rules", False, "preamble + 5 sentences, asked for 2")],
               "Cut preamble; two sentences as asked")
    s2b = r.step("s2", "rewrite in two sentences")
    short = "So a crash in the brain never takes the window down with it. And it can always catch up — it just re-reads the event log."
    r.model_call(s2b, "s2", 3100, 34, 800, "SYSTEM... revise per notes", short)
    r.step_done(s2b, "s2", "content", 810, "Rewritten: 2 sentences, no preamble")
    r.draft(short, 900)
    r.critique("accept", 1, [("answers_the_question", True, ""), ("facts_supported", True, ""),
                             ("policy_ok", True, ""), ("voice_hard_rules", True, "")])
    r.express(short, "factual_q", sentences=short.split(". ", 1), emotions=["focused", "dry"])
    r.commit("deliberate", short, 0.2)
    r.remember(0.2)


def scenario_e(r: Run) -> None:
    """Tool needs permission → ask user → resumed."""
    r.perceive("replace the readme with the new version in drafts/")
    r.recall(hits=1, deliberate=True)
    r.route("task_tool", "deliberate", 0.95, "file overwrite requested")
    r.plan([{"id": "s1", "goal": "read drafts/README.md", "needs_tool": "fs.read_file", "done_when": "content loaded"},
            {"id": "s2", "goal": "overwrite README.md", "needs_tool": "fs.overwrite_file", "done_when": "written"}])
    s1 = r.step("s1", "read drafts/README.md")
    r.tool(s1, "s1", "fs.read_file", "C:/Users/iguth/Documents/Claude/Projects/Truly/drafts/README.md", 1, "none", 8,
           "Read drafts/README.md (4.1 KB)", "# Truly\n...")
    r.step_done(s1, "s1", "tool", 60, "Loaded new README (4.1 KB)")
    s2 = r.step("s2", "overwrite README.md")
    r.tool(s2, "s2", "fs.overwrite_file", "C:/Users/iguth/Documents/Claude/Projects/Truly/README.md", 3, "irreversible", 12,
           "Overwrote README.md (4.1 KB)", "ok", ask=True)
    r.step_done(s2, "s2", "tool", 80, "README.md replaced after Ian allowed once")
    text = "Done — `README.md` now has the drafts version. The old one isn't kept, so say if you want it back from the trace."
    r.draft(text, 700)
    r.critique("accept", 0, [("answers_the_question", True, ""), ("facts_supported", True, ""),
                             ("policy_ok", True, "confirmed by user"), ("voice_hard_rules", True, "")])
    r.express(text, "task_tool", sentences=text.split(". ", 1))
    r.commit("deliberate", text, 0.5)
    r.remember(0.5)


def scenario_f(r: Run) -> None:
    """Tool error mid-step → partial answer."""
    r.perceive("check all three configs for typos")
    r.recall(hits=1, deliberate=True)
    r.route("task_multi", "deliberate", 0.9, "multi-file check")
    r.plan([{"id": "s1", "goal": "read config-a", "needs_tool": "fs.read_file", "done_when": "read"},
            {"id": "s2", "goal": "read config-b", "needs_tool": "fs.read_file", "done_when": "read"},
            {"id": "s3", "goal": "read config-c", "needs_tool": "fs.read_file", "done_when": "read"}])
    for sid, name, ok in (("s1", "config-a.toml", True), ("s2", "config-b.toml", True), ("s3", "config-c.toml", False)):
        s = r.step(sid, f"read {name}")
        good = r.tool(s, sid, "fs.read_file", f"C:/Users/iguth/Documents/Claude/Projects/Truly/config/{name}", 1, "none", 15,
                      f"Read {name}", "timeout = 30\ntokne = \"x\"" if name == "config-b.toml" else "ok = true",
                      ok=ok, error="access denied")
        if good:
            r.step_done(s, sid, "tool", 70, f"{name}: {'1 typo (tokne)' if name == 'config-b.toml' else 'clean'}")
        else:
            r.emit("brain.error", {"stage": "act", "error_class": "ToolFailed", "message": f"{name}: access denied"},
                   s, r.root, level="warn")
            r.step_done(s, sid, "tool", 40, f"{name}: couldn't open (access denied) — skipped")
    text = "`config-b.toml` has one — `tokne` on line 2. `config-a` is clean; I couldn't open `config-c` (access denied), so that one's unchecked."
    r.draft(text, 900)
    r.critique("accept", 0, [("answers_the_question", True, "partial"), ("facts_supported", True, ""),
                             ("policy_ok", True, ""), ("voice_hard_rules", True, "")], "Partial: one file unreadable, said so")
    r.express(text, "task_multi", sentences=text.split("; "), emotions=["focused", "concerned"])
    r.commit("deliberate", text, 0.35, ["partial_tool_failure"])
    r.remember(0.35)


def scenario_g(r: Run) -> None:
    """Persona feedback → living persona edit."""
    r.perceive("stop explaining the permission tiers every time, I get it")
    r.recall(hits=1)
    r.route("chit_chat", "fast", 0.88, "persona feedback")
    s = r.step("s1", "acknowledge + record persona feedback")
    r.model_call(s, "s1", 1700, 20, 300, "SYSTEM...", "<persona_edit>Ian knows the tier system; don't explain it.</persona_edit>")
    eid = ulid()
    r.tool(s, "s1", "jason.persona.edit", "persona/living.md", 2, "reversible", 6,
           "Added 1 line to living persona", "+ Ian knows the tier system; don't explain it — just ask \"go ahead?\"")
    pub = lambda t, p, level="info": r.bus.publish(t, p, request_id=r.request_id, thread_id=r.thread_id,
                                                   span_id=s, parent_span_id=r.root, level=level)
    pub("persona.edit.proposed", {"edit_id": eid, "trigger": "feedback",
                                  "diff_summary": "+ Ian knows the tier system; don't explain it — just ask \"go ahead?\"",
                                  "reason": "Direct feedback from Ian", "evidence_request_ids": [r.request_id]})
    r.wait(120)
    pub("persona.edit.checked", {"edit_id": eid, "pass": True, "checks": [
        {"name": "scope", "pass": True}, {"name": "contradiction", "pass": True},
        {"name": "regression", "pass": True, "note": "hard-rule delta +0.0 pts; length −3%"},
        {"name": "rate", "pass": True, "note": "1 of 5 today"}]})
    pub("persona.edit.applied", {"edit_id": eid, "version": 2, "version_hash": "sha256:" + hashlib.sha256(eid.encode()).hexdigest()})
    r.step_done(s, "s1", "content", 450, "Recorded feedback in living persona v2")
    reply = "Noted — I'll keep it to \"go ahead?\" from now on."
    r.express(reply, "chit_chat", emotions=["warm"])
    r.commit("fast", reply, 0.6)
    r.remember(0.6)


SCENARIOS = {"a": scenario_a, "b": scenario_b, "c": scenario_c, "d": scenario_d,
             "e": scenario_e, "f": scenario_f, "g": scenario_g}
