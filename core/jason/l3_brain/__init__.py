"""L3 Process brain (L3 spec, ADR-0003): the stage machine, for real.

    ROUTE → fast:        REASON (streamed) ─────────────────────────────→ COMMIT
          → deliberate:  PLAN → REASON per step → DRAFT → CRITIQUE (↺ revise ≤ N) → COMMIT
    Fast REASON may emit <escalate …> and re-enter at PLAN.

Every stage is a span with events; every model call records its prompt and output as artifacts,
so the dashboard shows exactly what each step saw and said.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
from pathlib import Path

from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid
from jason.l0_runtime.models import ModelResult, ModelUnavailable, parse_json
from jason.l1_perception import Percept
from jason.l2_memory import Context, Memory
from jason.l4_action import Actions
from jason.l5_expression.persona import PersonaGate, PersonaStore, core_persona
from jason.l5_expression.markup import strip_markup
from jason.l5_expression.shaper import StreamShaper, shape, split_sentences
from jason.l7_governance import Governance

from .router import FILE_VERBS, Route, route

PROMPTS = Path(__file__).resolve().parent / "prompts"

ROUTE_SCHEMA = {"type": "object", "properties": {
    "request_class": {"type": "string", "enum": ["chit_chat", "factual_q", "follow_up", "task_simple", "task_tool", "task_multi", "ambiguous"]},
    "path": {"type": "string", "enum": ["fast", "deliberate"]}, "confidence": {"type": "number"}, "reason": {"type": "string"}},
    "required": ["request_class", "path", "confidence", "reason"]}
PLAN_SCHEMA = {"type": "object", "properties": {"rationale": {"type": "string"}, "steps": {
    "type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "object", "properties": {
        "id": {"type": "string"}, "goal": {"type": "string"}, "done_when": {"type": "string"}},
        "required": ["id", "goal", "done_when"]}}}, "required": ["rationale", "steps"]}
CRITIQUE_SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["accept", "revise"]},
    "checks": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "pass": {"type": "boolean"}, "note": {"type": "string"}}, "required": ["name", "pass"]}},
    "revise_notes": {"type": "string"}, "tone": {"type": "string"}}, "required": ["verdict", "checks"]}
PERSONA_JUDGE_SCHEMA = {"type": "object", "properties": {"contradicts": {"type": "boolean"}, "why": {"type": "string"}},
                        "required": ["contradicts"]}

ESCALATE = re.compile(r'^\s*<escalate(?:\s+reason="([^"]*)")?\s*/?>', re.I)


def act_schema(tools: list[str]) -> dict:
    """The ACT reply shape. Built per step: connected apps come and go (ADR-0018)."""
    return {"type": "object", "properties": {
        "thought": {"type": "string"}, "tool": {"type": "string", "enum": tools + ["done"]},
        "args": {"type": "object"}, "notes": {"type": "string"}}, "required": ["thought", "tool", "args", "notes"]}
MAX_TOOLS_PER_STEP = 150  # the per-kind budgets in L4 decide; this is only a backstop
RESULT_CHARS = 6000        # one tool result as the model sees it
OLD_RESULT_CHARS = 600     # earlier results are shortened so the context stays small

PERSONA_TAG = re.compile(r"<persona_edit>(.*?)</persona_edit>", re.I | re.S)
# Jason changing his own voice (ADR-0014): <voice scope="always|session|reply">description</voice>
VOICE_TAG = re.compile(r"<voice(?:\s+scope\s*=\s*[\"']?(always|session|reply)[\"']?)?\s*>(.*?)</voice>", re.I | re.S)
HIDDEN_TAGS = re.compile(r"<persona_edit>.*?</persona_edit>|<voice\b[^>]*>.*?</voice>", re.I | re.S)


def now_text(at: float | None = None) -> str:
    """Local date and time from Ian's PC clock, in words: 'Wednesday, October 21, 2026, 10:46 PM (Pacific Daylight Time)'."""
    lt = time.localtime(at)
    zone = time.strftime("%Z", lt) or "local time"
    return time.strftime(f"%A, %B {lt.tm_mday}, %Y, {int(time.strftime('%I', lt))}:%M %p ({zone})", lt)


def fill(template: str, **values: str) -> str:
    """Replace only {known} placeholders; prompts contain literal JSON braces that str.format would choke on."""
    for k, v in values.items():
        template = template.replace("{" + k + "}", str(v))
    return template


class Cancelled(Exception):
    pass


class Hub:
    """In-process pub/sub of conversation updates per thread (what the chat UI shows)."""

    def __init__(self) -> None:
        self._subs: dict[str, list[queue.Queue]] = {}
        self._lock = threading.Lock()

    def subscribe(self, thread_id: str) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self._lock:
            self._subs.setdefault(thread_id, []).append(q)
        return q

    def unsubscribe(self, thread_id: str, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs.get(thread_id, []):
                self._subs[thread_id].remove(q)

    def send(self, thread_id: str, msg: dict) -> None:
        with self._lock:
            subs = list(self._subs.get(thread_id, []))
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass


class TagFilter:
    """Hides <persona_edit>…</persona_edit> and <voice …>…</voice> from the visible stream (tags can be split
    across chunks). Each closed tag is captured; `on_capture(kind, attrs, body)` runs the moment it closes, so a
    voice change takes effect before the rest of the reply is spoken (ADR-0014)."""

    OPENERS = ("<persona_edit", "<voice")

    def __init__(self, on_capture=None) -> None:
        self.buf, self.inside, self.captured = "", None, []
        self.voice: list[tuple[str, str]] = []
        self.on_capture = on_capture
        self._open = ""

    def _closed(self, kind: str, opener: str, body: str) -> None:
        if kind == "persona_edit":
            self.captured.append(body)
        else:
            m = re.search(r"scope\s*=\s*[\"']?(always|session|reply)", opener, re.I)
            scope = (m.group(1).lower() if m else "always")
            self.voice.append((scope, body.strip()))
        if self.on_capture:
            try:
                self.on_capture(kind, opener, body.strip())
            except Exception:  # noqa: BLE001 — a failed side effect never breaks the reply
                pass

    def feed(self, piece: str) -> str:
        self.buf += piece
        out = ""
        while True:
            if self.inside:
                close = f"</{self.inside}>"
                i = self.buf.lower().find(close)
                if i < 0:
                    return out
                self._closed(self.inside, self._open, self.buf[:i])
                self.buf = self.buf[i + len(close):]
                self.inside = None
                continue
            low = self.buf.lower()
            hits = [(low.find(o), o) for o in self.OPENERS if low.find(o) >= 0]
            hits = [(i, o) for i, o in hits if re.match(r"[\s>]", self.buf[i + len(o):i + len(o) + 1] or " ")]
            if hits:
                i, o = min(hits)
                end = self.buf.find(">", i)
                if end < 0:                       # the opening tag isn't complete yet
                    out += self.buf[:i]
                    self.buf = self.buf[i:]
                    return out
                out += self.buf[:i]
                self._open = self.buf[i:end + 1]
                self.inside = o[1:]
                self.buf = self.buf[end + 1:]
                continue
            j = self.buf.rfind("<")
            if j >= 0 and any(o.startswith(self.buf[j:].lower()) or self.buf[j:].lower().startswith(o)
                              for o in self.OPENERS) and ">" not in self.buf[j:]:
                out += self.buf[:j]
                self.buf = self.buf[j:]
                return out
            out += self.buf
            self.buf = ""
            return out

    def finish(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


class Brain:
    def __init__(self, *, root: Path, bus: EventBus, artifacts: ArtifactStore, memory: Memory, persona: PersonaStore,
                 gov: Governance, actions: Actions, models, hub: Hub):
        self.root, self.bus, self.art, self.memory = root, bus, artifacts, memory
        self.persona, self.gov, self.actions, self.models, self.hub = persona, gov, actions, models, hub
        self.prompts = {p.stem: self._load_prompt(p) for p in PROMPTS.glob("*.md")}
        self.core = core_persona(root)
        self.gate = PersonaGate(persona, bus, gov.policy.get("persona", {}), root,
                                judge=self._persona_judge, answer=self._persona_answer)
        self.queue: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self._recent_results: list[tuple[float, str]] = []  # what tools found in earlier requests (2026-12-06)
        self.actions.asker = self._ask_ian
        self._worker = threading.Thread(target=self._loop, name="Brain", daemon=True)
        self._worker.start()

    # ---------------------------------------------------------------- prompts
    @staticmethod
    def _load_prompt(path: Path) -> tuple[str, str]:
        text = path.read_text(encoding="utf-8")
        first, _, rest = text.partition("\n")
        version = first.split(":", 1)[1].strip() if first.startswith("version:") else "0"
        return version, rest.strip()

    def _living(self, override: str | None = None) -> str:
        text = override if override is not None else self.persona.current()
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        lines = [l.rstrip() for l in text.splitlines() if l.strip() and not l.startswith("# ")]
        return "\n".join(lines) or "(nothing yet)"

    def system(self, stage: str, living: str | None = None, **fmt) -> tuple[str, str]:
        bv, base = self.prompts["base"]
        sv, st = self.prompts[stage]
        text = fill(base, core=self.core, living=self._living(living), voice=self._voice_block()) + "\n\n" + fill(st, **fmt)
        # The clock goes last so the long, stable prefix above stays in llama-server's prompt cache.
        text += "\n\nRIGHT NOW: " + now_text()
        return text, f"base@{bv}+{stage}@{sv}+living@v{self.persona.version}"

    def _voice_block(self) -> str:
        """YOUR VOICE, filled from the voice runtime (ADR-0014). Stable between voice changes, so it caches."""
        ctl = getattr(self, "voice_ctl", None)
        d = ctl.describe() if ctl is not None else {"available": False, "description": "", "note": ""}
        if not d.get("available"):
            return ("Your voice isn't running right now, so you're text only. You do have a voice that you can "
                    "change, described as: \"" + (d.get("description") or "not set") + "\".")
        src = {"home": "Ian's choice", "living": "your own choice", "session": "for now",
               "reply": "this reply"}.get(d.get("source", ""), "")
        return (f"Right now you sound like this ({src}): \"{d['description']}\"\n{d['note']}"
                + ("\nIan has locked your voice, so don't change it; tell him he can unlock it in the Voice tab."
                   if d.get("locked") else ""))

    def messages(self, system: str, ctx: Context | None, user_text: str) -> list[dict]:
        sys_text = system + self.memory_block(ctx)
        msgs = [{"role": "system", "content": sys_text}]
        if ctx:
            for t in ctx.working[-10:]:
                msgs.append({"role": "user" if t["role"] == "user" else "assistant", "content": t["text"]})
        msgs.append({"role": "user", "content": user_text})
        return msgs

    @staticmethod
    def memory_block(ctx: Context | None) -> str:
        """Long-term and short-term memory for the prompt (ADR-0022). Empty when there's nothing to remember."""
        if not ctx:
            return ""
        out = ""
        facts = getattr(ctx, "facts", None) or []
        if facts:
            out += ("\n\nWHAT YOU KNOW ABOUT IAN (your long-term memory; use it naturally, don't recite it):\n"
                    + "\n".join(f"- {f['text']}" for f in facts))
        convs = getattr(ctx, "conversations", None) or []
        if convs:
            out += ("\n\nEARLIER CONVERSATIONS (summaries; use only if relevant):\n"
                    + "\n".join(f"- ({c['at'][:10]}) {c['title'] + ': ' if c['title'] else ''}{c['summary'][:400]}"
                                 for c in convs))
        if ctx.episodic:
            out += ("\n\nEARLIER EXCHANGES YOU REMEMBER (use only if relevant):\n"
                    + "\n".join(f"- ({e['at'][:10]}) Ian: {e['percept'][:200]} | you: {e['response'][:200]}"
                                 for e in ctx.episodic))
        if getattr(ctx, "rolling", ""):
            out += "\n\nEARLIER IN THIS CONVERSATION (summary of the part before the messages below):\n" + ctx.rolling
        if getattr(ctx, "note", ""):
            out += "\n\nMEMORY, JUST NOW: " + ctx.note
        return out

    def is_idle(self) -> bool:
        """For the memory keeper: not answering and nothing waiting."""
        return not self.busy and self.queue.empty()

    @staticmethod
    def _recent_replies(ctx: Context | None, n: int = 6) -> list[str]:
        """Jason's own recent replies, so the Shaper can drop sentences he'd be repeating (no_repeat)."""
        return [t["text"] for t in (ctx.working if ctx else []) if t["role"] != "user"][-n:]

    # ---------------------------------------------------------------- entry
    def submit(self, percept: Percept) -> None:
        self.queue.put(percept)

    def cancel_current(self) -> None:
        self.cancel.set()

    def _loop(self) -> None:
        while True:
            p = self.queue.get()
            if p is None:
                return
            self.busy = True
            self.cancel.clear()
            try:
                self.handle(p)
            except Exception as exc:  # noqa: BLE001 — the brain must never die silently
                self.bus.publish("brain.error", {"request_id": p.request_id, "stage": "unknown",
                                                 "error_class": type(exc).__name__, "message": str(exc)[:300]},
                                 request_id=p.request_id, thread_id=p.thread_id, span_id=ulid(),
                                 parent_span_id=getattr(p, "root_span", None), level="error")
                self.hub.send(p.thread_id, {"type": "done", "request_id": p.request_id, "error": True,
                                            "text": "Something broke on my side — it's in the trace."})
            finally:
                self.busy = False

    def stop(self) -> None:
        self.cancel.set()
        self.queue.put(None)

    # ---------------------------------------------------------------- helpers
    def _pub(self, rid, thread, span, root, type, payload, artifacts=None, level="info"):
        return self.bus.publish(type, {"request_id": rid, **payload} if type.startswith(("brain.", "voice.")) else payload,
                                request_id=rid, thread_id=thread, span_id=span, parent_span_id=root,
                                artifacts=artifacts, level=level)

    def _busy_ms(self, t0: float, rid: str) -> float:
        """Her own working time on a request: waiting for Ian's answer doesn't count (2026-12-06)."""
        return (time.perf_counter() - t0 - self.actions.waited_s.get(rid, 0.0)) * 1000

    def _check(self, t0: float) -> None:
        if self.cancel.is_set() or self.gov.killed():
            raise Cancelled()

    def _call(self, role: str, *, rid, thread, span, root, step_id, messages, version, json_schema=None,
              max_tokens=600, temperature=0.5, on_piece=None) -> ModelResult:
        provider = self.models.provider(role) if self.models else None
        if provider is None:
            raise ModelUnavailable(f"no {role} model is running")
        res = ModelResult()
        for piece in provider.stream(messages, res, max_tokens=max_tokens, temperature=temperature,
                                     json_schema=json_schema, cancel=self.cancel):
            if on_piece:
                on_piece(piece)
        arts = [self.art.put_json(messages, "prompt"), self.art.put(res.text or "(empty)", "model_output")]
        if res.reasoning.strip():
            arts.append(self.art.put(res.reasoning, "reasoning"))
        self._pub(rid, thread, span, root, "brain.step.model_call", {
            "step_id": step_id, "model": res.model, "prompt_version": version, "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens, "duration_ms": res.duration_ms, "cached": res.cached_tokens > 0,
            "cached_tokens": res.cached_tokens, "ttft_ms": res.ttft_ms, "provider": res.provider, "params": res.params,
            "role": role}, artifacts=arts)
        if res.finish_reason == "cancelled":
            raise Cancelled()
        return res

    def _router_call(self, text: str) -> str:
        provider = self.models.provider("router") if self.models else None
        if provider is None:
            return ""
        _, st = self.prompts["route"]
        res = provider.complete([{"role": "system", "content": st}, {"role": "user", "content": text}],
                                max_tokens=80, temperature=0.0, json_schema=ROUTE_SCHEMA)
        return res.text

    def _persona_judge(self, system: str, user: str) -> dict | None:
        provider = self.models.provider("brain") if self.models else None
        if provider is None:
            return None
        res = provider.complete([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                max_tokens=120, temperature=0.0, json_schema=PERSONA_JUDGE_SCHEMA)
        return parse_json(res.text)

    def _persona_answer(self, persona_text: str, prompt: str) -> str:
        provider = self.models.provider("brain") if self.models else None
        if provider is None:
            return ""
        sys_text, _ = self.system("reason_fast", living=persona_text)
        return provider.complete([{"role": "system", "content": sys_text}, {"role": "user", "content": prompt}],
                                 max_tokens=160, temperature=0.2).text

    # ---------------------------------------------------------------- the request
    def handle(self, p: Percept) -> None:
        rid, thread = p.request_id, p.thread_id
        root = getattr(p, "root_span", None) or ulid()
        t0 = time.perf_counter()
        st = {"tokens": 0, "first_words": False, "flags": []}
        self.bus.publish("brain.request.accepted", {"request_id": rid, "thread_id": thread, "percept_summary": p.text[:200]},
                         request_id=rid, thread_id=thread, span_id=root)
        self.hub.send(thread, {"type": "user", "request_id": rid, "text": p.text, "channel": p.channel})
        self.memory.add_turn(thread, rid, "user", p.text)

        # ROUTE ∥ RECALL (route is heuristic-first, so it's cheap)
        span = ulid()
        rt0 = time.perf_counter()
        wait_ms = float(self.gov.policy.get("escalation", {}).get("router_model_ms", 0) or 0)
        conns = self.actions.connections
        apps = [c["name"] for c in conns.listing()["apps"] if c["state"] == "on"] if conns is not None else []
        r: Route = route(p, model_call=self._router_call if wait_ms > 0 else None, timeout_s=wait_ms / 1000,
                         app_names=apps)
        always = self.gov.policy.get("escalation", {}).get("always_deliberate", [])
        if r.request_class in always and r.path == "fast":
            r.path, r.reason = "deliberate", r.reason + "; policy: always deliberate"
        self._pub(rid, thread, span, root, "brain.route.decided", {
            "request_class": r.request_class, "path": r.path, "confidence": round(r.confidence, 2), "reason": r.reason,
            "duration_ms": round((time.perf_counter() - rt0) * 1000, 1), "source": r.source})
        note = self.memory.apply_instruction(p.text, request_id=rid, thread_id=thread, root=root)  # ADR-0022 §4
        st["memory_note"] = bool(note)
        ctx = self.memory.recall(p.text, request_id=rid, thread_id=thread, root=root, deliberate=r.path == "deliberate",
                                 note=note)
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "route", "path": r.path})

        final, path = "", r.path
        try:
            self._check(t0)
            if r.path == "fast":
                final, escalate = self._fast(p, r, ctx, rid, thread, root, t0, st)
                if escalate is not None:
                    self._pub(rid, thread, ulid(), root, "brain.route.escalated", {"from": "fast", "reason": escalate})
                    if "tool" in escalate.lower():
                        r.request_class = "task_tool"
                    self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "escalate",
                                           "text": "Let me think about that properly."})
                    st["flags"].append("escalated")
                    path = "deliberate"
                    final = self._deliberate(p, r, ctx, rid, thread, root, t0, st)
            else:
                final = self._deliberate(p, r, ctx, rid, thread, root, t0, st)
        except Cancelled:
            self._pub(rid, thread, ulid(), root, "brain.cancelled",
                      {"by": "policy" if self.gov.killed() else "user", "at_stage": "in progress"}, level="warn")
            self.hub.send(thread, {"type": "done", "request_id": rid, "cancelled": True, "text": "Stopped."})
            return
        except ModelUnavailable as exc:
            self._pub(rid, thread, ulid(), root, "brain.error", {"stage": "reason", "error_class": "ModelUnavailable",
                                                                  "message": str(exc)[:300]}, level="error")
            status = getattr(self.models, "status", {}) or {}
            if not getattr(self.models, "specs", None):
                msg = "My model isn't installed yet. Run install-jason.cmd to install Truly's brain."
            elif any(v in ("loading", "restarting") for v in status.values()):
                msg = "Still loading my model. Give me a minute and try again."
            else:
                msg = "I can't reach my model right now. The dashboard's Layers panel shows what failed."
            self.hub.send(thread, {"type": "done", "request_id": rid, "error": True, "text": msg})
            return

        if not final.strip():
            final = "I lost my train of thought there — say that again?"
            st["flags"].append("empty_output")
        salience = 0.6 if r.persona_feedback else 0.4 if path == "deliberate" else 0.1 if r.request_class == "chit_chat" else 0.25
        cspan = ulid()
        self._pub(rid, thread, cspan, root, "brain.commit", {
            "response_hash": "sha256:" + hashlib.sha256(final.encode()).hexdigest(), "salience": salience,
            "total_duration_ms": round((time.perf_counter() - t0) * 1000, 1), "total_tokens": st["tokens"],
            "path": path, "flags": st["flags"], "final_preview": final[:200]})
        self.memory.add_turn(thread, rid, "jason", final)
        self.memory.remember(request_id=rid, thread_id=thread, percept=p.text, response=final, salience=salience,
                             span=ulid(), root=root)
        self.hub.send(thread, {"type": "done", "request_id": rid, "text": final, "path": path,
                               "ms": round((time.perf_counter() - t0) * 1000)})

    # ---------------------------------------------------------------- fast path
    def _deliver_start(self, rid, thread, root, request_class, espan):
        self._pub(rid, thread, espan, root, "voice.shaping.started", {"request_class": request_class, "channel": "text_ui",
                                                                       "input_chars": 0})

    def _send_sentence(self, s, rid, thread, root, espan, t0, st) -> None:
        if not s:
            return
        if not st["first_words"]:
            st["first_words"] = True
            self._pub(rid, thread, espan, root, "voice.first_words",
                      {"chars": len(s), "ttft_ms": round((time.perf_counter() - t0) * 1000, 1)})
        # "sep" is the whitespace before this sentence ("" first, then " ", "\n" or "\n\n"), so lists and code
        # keep their line breaks on screen (ADR-0013 §7).
        sep = getattr(s, "sep", " ") if st.get("sent") else ""
        st["sent"] = True
        plain = strip_markup(s)
        msg = {"type": "delta", "request_id": rid, "text": plain, "sep": sep}
        if plain != s:
            msg["speech"] = str(s)               # the voice gets Jason's performance markup (ADR-0014)
        self.hub.send(thread, msg)

    def _finish_delivery(self, text, rules, trimmed, rid, thread, root, espan, request_class) -> None:
        n = len(split_sentences(text)) or 1
        what = ", ".join(sorted(set(rules))) if rules else "no rules fired"
        self._pub(rid, thread, espan, root, "voice.shaping.completed", {
            "output_chars": len(text), "rules_applied": sorted(set(rules)), "trimmed": trimmed,
            "summary": f"{n} sentence{'s' if n != 1 else ''}; {what}"[:140]}, artifacts=[self.art.put(text, "output")])
        self._pub(rid, thread, espan, root, "voice.delivered", {"channel": "text_ui", "chars": len(text)})

    def _fast(self, p, r, ctx, rid, thread, root, t0, st):
        span = ulid()
        self._pub(rid, thread, span, root, "brain.step.started", {"step_id": "s1", "goal": "reply directly"})
        system, version = self.system("reason_fast")
        msgs = self.messages(system, ctx, p.text)
        shaper = StreamShaper(r.request_class, user_uses_emoji=bool(re.search(r"[\U0001F300-\U0001FAFF]", p.text)),
                              recent=self._recent_replies(ctx))
        tags = TagFilter(on_capture=lambda kind, opener, body: self._voice_tag(kind, opener, body, rid, thread,
                                                                               root, span))
        espan = ulid()
        head = {"buf": "", "decided": False, "escalate": None, "started": False}
        # only when Ian asked her to do something, and not for things she does without tools (remembering)
        guard = bool(FILE_VERBS.search(p.text)) and not st.get("memory_note")

        def send(sent: str) -> None:
            # The fast path has no tools, so it may never say it did something (2026-12-06: "Project renamed to
            # Raw Audio" with no tool call). A claim before anything is said hands the job to the tool path; a claim
            # later on is dropped and the job still goes to the tool path.
            if head["escalate"] is not None:
                return
            if guard and unbacked_claims(sent, []):
                head["escalate"] = "needs tools: the reply claimed an action"
                return
            if not head["started"]:
                head["started"] = True
                self._deliver_start(rid, thread, root, r.request_class, espan)
            self._send_sentence(sent, rid, thread, root, espan, t0, st)

        def on_piece(piece: str) -> None:
            if not head["decided"]:
                head["buf"] += piece
                stripped = head["buf"].lstrip()
                if not stripped:
                    return
                if "<escalate".startswith(stripped[:9].lower()) and len(stripped) < 9:
                    return  # could still become <escalate
                m = ESCALATE.match(head["buf"])
                if stripped.lower().startswith("<escalate"):
                    if m or ">" in stripped:
                        head["escalate"] = (m.group(1) if m and m.group(1) else "needs more thought")
                        head["decided"] = True
                    return
                head["decided"] = True
                piece = head["buf"]
            if head["escalate"] is not None:
                return
            for s in shaper.feed(tags.feed(piece)):
                send(s)

        res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id="s1", messages=msgs,
                         version=version, max_tokens=500 if r.request_class != "chit_chat" else 160, temperature=0.6,
                         on_piece=on_piece)
        st["tokens"] += res.input_tokens + res.output_tokens
        if head["escalate"] is not None:
            self._pub(rid, thread, span, root, "brain.step.completed", {
                "step_id": "s1", "outcome": "escalate", "duration_ms": res.duration_ms,
                "summary": f"Escalated: {head['escalate']}"[:140]})
            if head["started"]:  # some true sentences already went out: close that reply before the real work
                self._finish_delivery(shaper.plain, shaper.rules, shaper.trimmed, rid, thread, root, espan,
                                      r.request_class)
            return "", head["escalate"]
        if not head["decided"] and head["buf"].lstrip().lower().startswith("<escalate"):
            m = ESCALATE.match(head["buf"])
            reason = m.group(1) if m and m.group(1) else "needs more thought"
            self._pub(rid, thread, span, root, "brain.step.completed", {
                "step_id": "s1", "outcome": "escalate", "duration_ms": res.duration_ms, "summary": f"Escalated: {reason}"[:140]})
            return "", reason
        if not head["decided"]:  # very short reply that never left the head buffer
            head["decided"] = True
            for s in shaper.feed(tags.feed(head["buf"])):
                send(s)
        for s in shaper.feed(tags.finish()) + shaper.finish():
            send(s)
        if head["escalate"] is not None:
            self._pub(rid, thread, span, root, "brain.step.completed", {
                "step_id": "s1", "outcome": "escalate", "duration_ms": res.duration_ms,
                "summary": f"Escalated: {head['escalate']}"[:140]})
            if head["started"]:
                self._finish_delivery(shaper.plain, shaper.rules, shaper.trimmed, rid, thread, root, espan,
                                      r.request_class)
            return "", head["escalate"]
        if not head["started"]:
            head["started"] = True
            self._deliver_start(rid, thread, root, r.request_class, espan)
        final = shaper.plain
        if not final:  # never leave Ian with nothing (e.g. the model wrote only a <persona_edit> tag)
            retry = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id="s1",
                               messages=msgs + [{"role": "assistant", "content": res.text},
                                                {"role": "user", "content": "(You didn't say anything visible. Reply to me now in "
                                                 "one or two short sentences, in your voice, with no tags.)"}],
                               version=version, max_tokens=120, temperature=0.6)
            st["tokens"] += retry.input_tokens + retry.output_tokens
            for s in shaper.feed(HIDDEN_TAGS.sub("", retry.text)) + shaper.finish():
                self._send_sentence(s, rid, thread, root, espan, t0, st)
            final = shaper.plain
        edits = [e.strip() for e in tags.captured if e.strip()]
        if not edits and r.persona_feedback:
            m = PERSONA_TAG.search(res.text)
            if m:
                edits = [m.group(1).strip()]
        self._pub(rid, thread, span, root, "brain.step.completed", {
            "step_id": "s1", "outcome": "content", "duration_ms": res.duration_ms,
            "summary": (split_sentences(final)[0] if final else "(no reply)")[:140]})
        for line in edits[:1]:
            self._persona_edit(line, rid, thread, root, span)
        self._finish_delivery(final, shaper.rules, shaper.trimmed, rid, thread, root, espan, r.request_class)
        return final, None

    def _voice_tag(self, kind: str, opener: str, body: str, rid, thread, root, step_span) -> None:
        """<voice scope=…>description</voice> closed in the stream: change the voice now (ADR-0014)."""
        if kind != "voice" or not body:
            return
        m = re.search(r"scope\s*=\s*[\"']?(always|session|reply)", opener, re.I)
        scope = m.group(1).lower() if m else "always"
        ctl = getattr(self, "voice_ctl", None)
        if ctl is None:
            return
        self.actions.run("jason.voice.edit", f"voice/{scope}", body,
                         lambda: ctl.change(scope, body, request_id=rid, thread_id=thread),
                         request_id=rid, thread_id=thread, step_id="s1", step_span=step_span)

    def _persona_edit(self, line: str, rid, thread, root, step_span) -> None:
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            return
        self.actions.run("jason.persona.edit", "persona/living.md", line,
                         lambda: (self.gate.propose(line, trigger="feedback", reason="Direct feedback from Ian", request_id=rid,
                                                    thread_id=thread, span=step_span, root_span=root, background=True),
                                  f"Proposed 1 line for living persona; checks running")[1],
                         request_id=rid, thread_id=thread, step_id="s1", step_span=step_span)

    # ---------------------------------------------------------------- deliberate path
    def _deliberate(self, p, r, ctx, rid, thread, root, t0, st) -> str:
        hard_ms = float(self.gov.bound("hard_request_ms", 600000))
        max_loops = int(self.gov.bound("max_critique_loops", 2))
        max_steps = min(4, int(self.gov.bound("max_steps_per_request", 12)))

        # PLAN (a plain tool request is one step: no planning call)
        span = ulid()
        if r.request_class == "task_tool":
            ask = re.sub(r"\s+", " ", p.text).strip()
            steps = [{"id": "s1", "goal": ask if len(ask) <= 100 else ask[:97] + "…", "done_when": "it's done, or I'm blocked"}]
            self._pub(rid, thread, span, root, "brain.plan.created", {
                "steps": steps, "model": "-", "prompt_version": "-", "tokens": 0, "rationale": "tool request: one step"})
            return self._after_plan(p, r, ctx, rid, thread, root, t0, st, steps)
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "plan"})
        system, version = self.system("plan")
        res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id="plan",
                         messages=self.messages(system, ctx, p.text), version=version, json_schema=PLAN_SCHEMA,
                         max_tokens=400, temperature=0.3)
        st["tokens"] += res.input_tokens + res.output_tokens
        plan = parse_json(res.text) or {}
        steps = [s for s in plan.get("steps", []) if isinstance(s, dict) and s.get("goal")][:max_steps]
        if not steps:
            steps = [{"id": "s1", "goal": "think it through", "done_when": "answer is clear"}]
            st["flags"].append("plan_unparsed")
        for i, s in enumerate(steps):
            s["id"] = f"s{i + 1}"
            s.setdefault("done_when", "done")
        self._pub(rid, thread, span, root, "brain.plan.created", {
            "steps": steps, "model": res.model, "prompt_version": version, "tokens": res.output_tokens,
            "rationale": str(plan.get("rationale", ""))[:280]})
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "plan", "steps": [s["goal"] for s in steps]})
        return self._after_plan(p, r, ctx, rid, thread, root, t0, st, steps)

    def _after_plan(self, p, r, ctx, rid, thread, root, t0, st, steps) -> str:
        hard_ms = float(self.gov.bound("hard_request_ms", 600000))
        max_loops = int(self.gov.bound("max_critique_loops", 2))
        # ACT per step (each step may call tools)
        notes: list[str] = []
        plan_txt = "\n".join(f"{s['id']}: {s['goal']}" for s in steps)
        for s in steps:
            self._check(t0)
            if self._busy_ms(t0, rid) > hard_ms:
                st["flags"].append("truncated_plan")
                break
            span = ulid()
            self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "reason", "step": s["goal"]})
            self._pub(rid, thread, span, root, "brain.step.started", {"step_id": s["id"], "goal": s["goal"]})
            note, ms, used = self._act_step(p, ctx, s, plan_txt, notes, rid, thread, root, span, t0, st)
            notes.append(f"[{s['id']}] {note}")
            self._pub(rid, thread, span, root, "brain.step.completed", {
                "step_id": s["id"], "outcome": "tool" if used else "content", "duration_ms": ms,
                "summary": (note.splitlines()[0] if note else "(no notes)")[:140]})

        # DRAFT (the record of what the tools really did goes first; it's the only thing she may claim)
        self._check(t0)
        if st.get("ledger"):
            notes.insert(0, "WHAT ACTUALLY HAPPENED (from the tools; the only actions you may say you did):\n"
                         + record_lines(st["ledger"]))
        draft, revise_note = self._draft(p, ctx, notes, "", rid, thread, root, st, step_id="draft")
        # CRITIQUE ↺
        loop = 0
        while True:
            self._check(t0)
            span = ulid()
            self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "critique"})
            system, version = self.system("critique", draft=draft, notes="\n".join(notes) or "(none)")
            res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id=f"critique-{loop}",
                             messages=self.messages(system, ctx, p.text), version=version, json_schema=CRITIQUE_SCHEMA,
                             max_tokens=300, temperature=0.0)
            st["tokens"] += res.input_tokens + res.output_tokens
            c = parse_json(res.text) or {"verdict": "accept", "checks": []}
            checks = [ch for ch in c.get("checks", []) if isinstance(ch, dict)]
            failed = [ch for ch in checks if ch.get("pass") is False]
            verdict = c.get("verdict", "accept")
            if verdict == "revise" and not failed:
                verdict = "accept"  # L3 §5: a critique with no specific failed check must accept
            notes_txt = str(c.get("revise_notes", "")).strip()
            failed_names = ", ".join(str(ch.get("name", "check")) for ch in failed)
            summary = ("Accepted" if verdict == "accept" else "Revise: " + (notes_txt or failed_names))
            self._pub(rid, thread, span, root, "brain.critique.completed", {
                "verdict": verdict, "loop_index": loop, "checks": checks, "revise_notes": notes_txt, "summary": summary[:140]})
            if verdict == "accept":
                break
            if loop >= max_loops - 1 or self._busy_ms(t0, rid) > hard_ms:
                st["flags"].append("critique_exhausted")
                break
            loop += 1
            draft, _ = self._draft(p, ctx, notes, notes_txt or failed_names,
                                   rid, thread, root, st, step_id=f"revise-{loop}", previous=draft)

        # HONESTY: never send a reply that claims something her tools didn't do (Ian, 2026-12-06).
        facts_failed = verdict != "accept" and any(ch.get("name") == "facts_supported" for ch in failed)
        ledger = st.get("ledger", [])
        if unbacked_claims(draft, ledger, known=p.text) or (facts_failed and ledger):
            draft = what_happened(ledger)
            st["flags"].append("grounded_fallback")
            self._pub(rid, thread, ulid(), root, "brain.draft.created", {
                "draft_hash": "sha256:" + hashlib.sha256(draft.encode()).hexdigest(), "length_chars": len(draft),
                "model": "-", "prompt_version": "what-happened@1"}, artifacts=[self.art.put(draft, "draft")])

        # EXPRESS (deliberate answers are complete before delivery; sentences still go out one by one)
        espan = ulid()
        self._deliver_start(rid, thread, root, r.request_class, espan)
        shaped = shape(draft, r.request_class if r.request_class != "factual_q" else "task_simple",
                       recent=self._recent_replies(ctx))
        for s in split_sentences(shaped.text):
            self._send_sentence(s, rid, thread, root, espan, t0, st)
        if shaped.conflict:
            self._pub(rid, thread, espan, root, "voice.shaping.conflict", {"rule": shaped.conflict,
                                                                            "reason": "trimming would cut the answer"})
        self._finish_delivery(shaped.text, shaped.rules_applied, shaped.trimmed, rid, thread, root, espan, r.request_class)
        return shaped.text

    # ---------------------------------------------------------------- ACT (tools)
    def _places(self) -> str:
        """Where she may work (ADR-0017): the places in effect, plus drives. Paths are what the tools take."""
        home = Path.home()
        rows = [f"- Home: {str(home).replace(chr(92), '/')}"]
        words = {"look": "look only", "change": "look and change", "off": "OFF: never"}
        for p in self.gov.places.listing():
            rows.append(f"- {p['path']}: {words.get(p['level'], p['level'])}")
        rows.append("- Anywhere else: you must ask first (the tool asks Ian for you). Removing anything always asks.")
        rows.append("- Your own app folder is look only. You have no scratch folder: make things where Ian asks.")
        return "\n".join(rows)

    def _act_step(self, p, ctx, s, plan_txt, notes, rid, thread, root, span, t0, st) -> tuple[str, float, int]:
        """One plan step as a tool loop (ADR-0011 §1). Returns (notes for the draft, model ms, tools used)."""
        system, version = self.system("act", recent=self._recent_text(), plan=plan_txt, notes="\n".join(notes) or "(none yet)", step_id=s["id"],
                                      goal=s["goal"], done_when=s["done_when"], tools=self.actions.catalog_for_prompt(),
                                      places=self._places())
        schema = act_schema(self.actions.tool_names())
        base_msgs = self.messages(system, ctx, p.text)
        turns: list[dict] = []
        log: list[str] = []
        total_ms, used, failures = 0.0, 0, 0
        for i in range(MAX_TOOLS_PER_STEP + 1):
            self._check(t0)
            for old in turns[:-2]:  # keep the context small: only the latest result in full
                if old["role"] == "user" and len(old["content"]) > OLD_RESULT_CHARS:
                    old["content"] = old["content"][:OLD_RESULT_CHARS] + "\n…(shortened)"
            res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id=s["id"],
                             messages=base_msgs + turns, version=version, json_schema=schema,
                             max_tokens=900, temperature=0.2)
            st["tokens"] += res.input_tokens + res.output_tokens
            total_ms += res.duration_ms
            a = parse_json(res.text) or {}
            tool = str(a.get("tool", "done"))
            if tool == "done" or i == MAX_TOOLS_PER_STEP:
                note = str(a.get("notes", "")).strip()
                if i == MAX_TOOLS_PER_STEP and tool != "done":
                    note += f" (stopped after {MAX_TOOLS_PER_STEP} tool calls)"
                    st["flags"].append("tool_limit")
                return ("\n".join(log + [note]).strip() or "(no notes)"), total_ms, used
            args = a.get("args") if isinstance(a.get("args"), dict) else {}
            words = {"fs.list": "looking in", "fs.read": "reading", "fs.search": "searching", "fs.info": "checking",
                     "fs.create_file": "writing", "fs.edit_file": "updating", "fs.recycle": "binning",
                     "fs.move": "moving", "fs.rename": "renaming", "fs.copy": "copying", "fs.new_folder": "making",
                     "fs.remove_empty_folder": "tidying", "fs.undo": "undoing", "fs.list_drives": "checking drives",
                     "pc.open": "opening", "clock.set_reminder": "setting a reminder"}
            target = args.get("path") or args.get("folder") or args.get("target") or ""
            self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "act", "tool": tool,
                                   "text": f"{words.get(tool, tool)} {Path(str(target)).name if target else ''}".strip()})
            r = self.actions.invoke(tool, args, goal=s["goal"], request_id=rid, thread_id=thread, step_id=s["id"],
                                    step_span=span, cancel=self.cancel)
            used += 1
            cap = self.actions.registry().get(tool)
            st.setdefault("ledger", []).append({
                "tool": tool, "effect": getattr(cap, "effect", "look"), "ok": r.ok, "denied": r.denied,
                "summary": r.summary, "error": r.error, "output": r.output[:4000]})
            if r.ok:
                self._recent_results.append((time.time(), f"{tool}: {r.summary}\n{r.output[:500]}"))
                self._recent_results = self._recent_results[-12:]
            log.append(f"{tool}({json.dumps(args, ensure_ascii=False)[:160]}) -> "
                       f"{'ok: ' + r.summary if r.ok else ('DENIED: ' if r.denied else 'FAILED: ') + r.error[:200]}")
            if not r.ok and not r.denied:
                failures += 1
            out = r.output if len(r.output) <= RESULT_CHARS else r.output[:RESULT_CHARS] + "\n…(cut)"
            turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                      {"role": "user", "content": f"RESULT of {tool}: {'ok' if r.ok else 'not ok'}\n{out}"}]
            if failures >= 5:
                return "\n".join(log + ["(stopped: tools kept failing)"]), total_ms, used
        return "\n".join(log), total_ms, used

    def _recent_text(self) -> str:
        """Tool results from earlier requests in the last hour, so a path she found isn't guessed again."""
        cut = time.time() - 3600
        rows = [t for at, t in self._recent_results if at >= cut]
        return "\n".join(rows[-8:]) or "(none)"

    def _ask_ian(self, tid: str, info: dict) -> None:
        """L4 needs a yes/no: show it in the chat and on the dashboard (permissions-model.md §4)."""
        thread = info.get("thread_id") or "main"
        self.hub.send(thread, {"type": "ask", "request_id": info.get("request_id"), "tool_request_id": tid,
                               "prompt": info["prompt"], "options": info["options"],
                               "always_words": info.get("always_words", "")})
        self.hub.send(thread, {"type": "status", "request_id": info.get("request_id"), "stage": "waiting",
                               "text": "waiting for you"})

    def _draft(self, p, ctx, notes, revise, rid, thread, root, st, *, step_id, previous: str = ""):
        span = ulid()
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "revise" if previous else "draft"})
        if previous:  # a revision is a reasoning step (the dashboard draws the loop back to it)
            self._pub(rid, thread, span, root, "brain.step.started", {"step_id": step_id, "goal": f"revise: {revise}"[:200]})
        rev = f"REVISE THE PREVIOUS DRAFT. Critique said: {revise}\nPREVIOUS DRAFT:\n{previous}" if previous else ""
        system, version = self.system("draft", notes="\n".join(notes) or "(none)", revise=rev)
        res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id=step_id if previous else "draft",
                         messages=self.messages(system, ctx, p.text), version=version, max_tokens=700, temperature=0.5)
        st["tokens"] += res.input_tokens + res.output_tokens
        text = strip_markup(HIDDEN_TAGS.sub("", res.text)).strip()
        if previous:
            self._pub(rid, thread, span, root, "brain.step.completed", {
                "step_id": step_id, "outcome": "content", "duration_ms": res.duration_ms,
                "summary": f"Rewrote the draft ({len(text)} chars)"})
            span = ulid()
        self._pub(rid, thread, span, root, "brain.draft.created", {
            "draft_hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(), "length_chars": len(text),
            "model": res.model, "prompt_version": version}, artifacts=[self.art.put(text, "draft")])
        return text, revise


# ---------------------------------------------------------------- honesty (Ian, 2026-12-06)
# She may only say she did what her tools report. These turn the tool record into plain words and catch a
# draft that claims an action the record doesn't show.
CHANGE_EFFECTS = ("make", "change", "remove")
# claim kind -> (strong words: a claim wherever they appear, weak words: a claim only after "I"/"has been"/start)
_CLAIMS = {
    "remove": (("deleted", "removed", "binned", "recycled", "trashed", "got rid of"), ()),
    "change": (("moved", "renamed", "copied", "created", "added", "updated", "edited"),
               ("made", "wrote", "saved", "set up", "changed", "fixed", "tidied")),
    "put": ((), ("put",)),
    "open": ((), ("opened", "launched", "started")),
    "remind": (("set a reminder", "set the reminder", "reminder is set", "reminder set"), ()),
}
_NEG = re.compile(r"\b(not|never|nothing|no|unable|failed|couldn't|can't|didn't|wasn't|weren't|haven't|hasn't"
                  r"|won't|isn't|aren't|tried)\b|n't\b", re.I)
_FIRST = re.compile(r"(^\W*|\b(i|i've|i have|i just|i also|i've now|i now)\s+|\b(has|have|was|were|is|are|got)"
                    r"\s+(now\s+|just\s+|also\s+)?(been\s+)?)$", re.I)
_YOU = re.compile(r"\b(you|you've|you just|you have)\s+(just\s+)?$", re.I)


def _backed(kind: str, done: list[dict]) -> bool:
    app = [e for e in done if not e["tool"].startswith(("fs.", "pc.", "clock.")) and e.get("effect") != "look"]
    if kind == "remove":
        return any(e.get("effect") == "remove" for e in done) or bool(app)
    if kind == "change":
        return any(e.get("effect") in ("make", "change") for e in done) or bool(app)
    if kind == "put":
        return any(e.get("effect") in CHANGE_EFFECTS for e in done) or bool(app)
    if kind == "open":
        return any(e["tool"] == "pc.open" for e in done) or bool(app)
    return any(e["tool"] == "clock.set_reminder" for e in done)


_FILE = re.compile(r"\b[\w\-]+\.(?:[a-z][a-z0-9]{1,4})\b", re.I)


def unbacked_claims(text: str, ledger: list[dict], known: str = "") -> list[str]:
    """Sentences in a reply that say she did something with no successful tool call behind it, or that name a
    file nothing she saw mentions (known = Ian's message and anything else she was shown)."""
    done = [e for e in ledger if e.get("ok")]
    seen = (known + "\n" + "\n".join(f"{e.get('summary', '')}\n{e.get('error', '')}\n{e.get('output', '')}"
                                       for e in ledger)).lower()
    out = []
    for sent in split_sentences(text or ""):
        low = sent.lower()
        if ledger and any(f.lower() not in seen for f in _FILE.findall(sent)):
            out.append(sent)
            continue
        if _NEG.search(low):
            continue
        for kind, (strong, weak) in _CLAIMS.items():
            claimed = False
            for w, need_first in [(w, False) for w in strong] + [(w, True) for w in weak]:
                for m in re.finditer(r"\b" + re.escape(w) + r"\b", low):
                    before = low[max(0, m.start() - 30):m.start()]
                    if _YOU.search(before):
                        continue  # "the files you added": Ian's doing, not hers
                    if not need_first or _FIRST.search(before):
                        claimed = True
                        break
                if claimed:
                    break
            if claimed and not _backed(kind, done):
                out.append(sent)
                break
    return out


def record_lines(ledger: list[dict]) -> str:
    rows = []
    for e in ledger:
        if e.get("ok"):
            rows.append(f"- DONE ({e['tool']}): {e.get('summary') or 'ok'}")
        elif e.get("denied"):
            rows.append(f"- NOT DONE, not allowed ({e['tool']}): {e.get('error', '')[:200]}")
        else:
            rows.append(f"- NOT DONE, failed ({e['tool']}): {e.get('error', '')[:200]}")
    return "\n".join(rows) or "- nothing: no tool did anything"


def what_happened(ledger: list[dict]) -> str:
    """The plain, true reply used when her own draft claimed something the tools didn't do."""
    def name(e):
        app, _, act = e["tool"].partition(".")
        return act.replace("_", " ") + f" in {app.replace('_', ' ').title()}" if not e["tool"].startswith(
            ("fs.", "pc.", "clock.")) else e["tool"]
    changed = [e for e in ledger if e.get("ok") and e.get("effect") != "look"]
    looked = [e for e in ledger if e.get("ok") and e.get("effect") == "look"]
    failed = [e for e in ledger if not e.get("ok")]
    parts = ["I didn't manage everything, so here's exactly what happened."]
    if changed:
        parts.append("Done: " + "; ".join((e.get("summary") or name(e)).rstrip(".") for e in changed) + ".")
    else:
        parts.append("I didn't change anything.")
    if looked:
        parts.append("What I checked: " + "; ".join((e.get("summary") or name(e)).rstrip(".") for e in looked[-3:]) + ".")
    if failed:
        why = []
        for e in failed[:3]:
            err = (e.get("error") or "it failed").strip().rstrip(".")
            why.append(f"{name(e)} didn't work ({'not allowed: ' if e.get('denied') else ''}{err[:160]})")
        line = "; ".join(why)
        parts.append(line[:1].upper() + line[1:] + ".")
    parts.append("Tell me what to try next.")
    return " ".join(parts)
