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
from jason.l5_expression.shaper import shape, split_sentences
from jason.l7_governance import Governance

from .router import Route, route
from jason.l4_action import findwords as fw

PROMPTS = Path(__file__).resolve().parent / "prompts"

PERSONA_JUDGE_SCHEMA = {"type": "object", "properties": {"contradicts": {"type": "boolean"}, "why": {"type": "string"}},
                        "required": ["contradicts"]}


def act_schema(tools: list[str]) -> dict:
    """The TURN reply shape (ADR-0027). Built per request: connected apps come and go (ADR-0018)."""
    return {"type": "object", "properties": {
        "thought": {"type": "string"}, "tool": {"type": "string", "enum": tools + ["done"]},
        "args": {"type": "object"}, "reply": {"type": "string"}}, "required": ["thought", "tool", "args", "reply"]}


RESULT_CHARS = 6000        # one tool result as the model sees it
STALL_LIMIT = 12           # steps in a row that got nowhere (failed, refused, repeated) before she stops (ADR-0032)
OUT_TOKENS = 1200          # room kept for her reply in the model's context
CONTEXT_OVERFLOW = re.compile(r"context|exceed|too long|too many tokens", re.I)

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


class JobContext:
    """Keeps a long job inside the model's context (ADR-0032). The newest steps are sent in full; older steps
    are folded into a short log of what she did and what came back (one line each), added to Ian's message.
    When even the log is too long, its oldest lines are counted, not shown. Folding happens in chunks so the
    start of the prompt stays the same for many steps (llama-server's prompt cache)."""

    LINE = 240

    def __init__(self, base: list[dict], context_tokens: int) -> None:
        self.base = base
        self.ctx = max(2048, int(context_tokens))
        self.base_chars = sum(len(m["content"]) for m in base)
        self.cpt = 3.2                       # characters per token, corrected from the model's own counts
        self.base_tokens = self.base_chars / self.cpt
        self.folded = 0                      # turns[:folded] are in the log
        self.log: list[str] = []
        self.shrink = 1.0

    def learn(self, msgs: list[dict], input_tokens: int) -> None:
        chars = sum(len(m["content"]) for m in msgs)
        if input_tokens and chars:
            self.cpt = min(5.0, max(2.0, chars / input_tokens))
            self.base_tokens = self.base_chars / self.cpt

    def squeeze(self) -> None:
        self.shrink *= 0.6

    def _room(self) -> float:
        """Characters left for this job's steps."""
        tokens = self.ctx - self.base_tokens - OUT_TOKENS - 300
        return max(1500.0, tokens * self.cpt * self.shrink)

    @staticmethod
    def _line(m: dict) -> str:
        text = m["content"]
        if m["role"] == "assistant":
            a = parse_json(text) or {}
            args = json.dumps(a.get("args") or {}, ensure_ascii=False, default=str)
            return f"- you: {a.get('tool', '?')} {args}"[:JobContext.LINE]
        first = " ".join(text.split())
        return f"  → {first}"[:JobContext.LINE]

    def messages(self, turns: list[dict]) -> list[dict]:
        room = self._room()
        recent_room, log_room = room * 0.65, room * 0.35
        size = sum(len(m["content"]) for m in turns[self.folded:])
        if size > recent_room:
            # fold the oldest steps until the rest takes half the room, so this doesn't happen every step
            while self.folded < len(turns) - 2 and size > recent_room * 0.5:
                m = turns[self.folded]
                self.log.append(self._line(m))
                size -= len(m["content"])
                self.folded += 1
        kept = [dict(m) for m in turns[self.folded:]]
        if kept and size > recent_room:          # the newest result alone is too big: shorten it
            over = int(size - recent_room)
            last = kept[-1]
            last["content"] = last["content"][:max(400, len(last["content"]) - over)] + "\n…(cut to fit)"
        msgs = [dict(m) for m in self.base]
        if self.log:
            lines, total, hidden = [], 0, 0
            for line in reversed(self.log):
                if total + len(line) + 1 > log_room:
                    hidden = len(self.log) - len(lines)
                    break
                lines.append(line)
                total += len(line) + 1
            lines.reverse()
            head = ("\n\nSO FAR IN THIS JOB (your earlier steps, shortened; the newest are below in full):\n"
                    + (f"({hidden} earlier steps not shown. Check with your tools if you need what they found.)\n"
                       if hidden else ""))
            msgs[-1]["content"] = msgs[-1]["content"] + head + "\n".join(lines)
        if kept and kept[0]["role"] == "user" and msgs[-1]["role"] == "user":
            msgs[-1]["content"] += "\n\n" + kept.pop(0)["content"]   # keep the turns alternating
        return msgs + kept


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
        self.actions.services["cancel"] = self.cancel   # clock.wait wakes when Ian presses stop (ADR-0032)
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

    # ---------------------------------------------------------------- entry
    def submit(self, percept: Percept) -> None:
        self.queue.put(percept)
        inbox = self.actions.services.get("inbox")
        if inbox is not None and self.busy:
            inbox.poke(getattr(percept, "text", "") or "")   # a waiting job hears that Ian wrote (ADR-0032)

    def cancel_current(self) -> None:
        self.cancel.set()
        inbox = self.actions.services.get("inbox")
        if inbox is not None:
            inbox.poke("stopped")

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

    def _context_tokens(self) -> int:
        specs = getattr(self.models, "specs", None) or {}
        spec = specs.get("brain") if isinstance(specs, dict) else None
        return int(getattr(spec, "context", 0) or 16384)

    def _call_fitting(self, job: "JobContext", turns: list[dict], *, rid, thread, span, root, version, schema):
        """One TURN model call with the job's steps fitted into the model's context (ADR-0032): newest steps in
        full, older ones as a short log. If the model still says it's too long, fit tighter and try again."""
        for attempt in range(4):
            msgs = job.messages(turns)
            try:
                res = self._call("brain", rid=rid, thread=thread, span=span, root=root, step_id="s1", messages=msgs,
                                 version=version, json_schema=schema, max_tokens=OUT_TOKENS, temperature=0.4)
            except ModelUnavailable as exc:
                if attempt == 3 or not CONTEXT_OVERFLOW.search(str(exc)) or "port" in str(exc):
                    raise
                job.squeeze()
                continue
            job.learn(msgs, res.input_tokens)
            return res
        raise ModelUnavailable("the job didn't fit in my model's memory")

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
        # One mind, one path (ADR-0027): every message goes to the same tool-capable loop. The heuristic only
        # labels the request for the dashboard and memory; it decides nothing.
        conns = self.actions.connections
        apps = [c["name"] for c in conns.listing()["apps"] if c["state"] == "on"] if conns is not None else []
        r: Route = route(p, app_names=apps)
        r.path, r.reason, r.source = "one", "one path for every message (ADR-0027)", "fixed"
        self._pub(rid, thread, span, root, "brain.route.decided", {
            "request_class": r.request_class, "path": r.path, "confidence": round(r.confidence, 2), "reason": r.reason,
            "duration_ms": round((time.perf_counter() - rt0) * 1000, 1), "source": r.source})
        note = self.memory.apply_instruction(p.text, request_id=rid, thread_id=thread, root=root)  # ADR-0022 §4
        st["memory_note"] = bool(note)
        ctx = self.memory.recall(p.text, request_id=rid, thread_id=thread, root=root, deliberate=True, note=note)
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "route", "path": r.path})

        final, path = "", r.path
        try:
            self._check(t0)
            final = self._turn(p, r, ctx, rid, thread, root, t0, st)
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
        salience = (0.6 if r.persona_feedback else 0.4 if st.get("ledger") else 0.1 if r.request_class == "chit_chat"
                    else 0.25)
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

    # ---------------------------------------------------------------- delivery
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

    # ---------------------------------------------------------------- one path (ADR-0027)
    def _turn(self, p, r, ctx, rid, thread, root, t0, st) -> str:
        """Every message: one loop that may use tools and ends with the reply to Ian. Then one honest check in
        code (ADR-0024/26) instead of a model critique, and delivery without trimming."""
        span = ulid()
        self._pub(rid, thread, span, root, "brain.step.started", {"step_id": "s1", "goal": "answer Ian"})
        self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "reason"})
        system, version = self.system("turn", recent=self._recent_text(), tools=self.actions.catalog_for_prompt(),
                                      places=self._places())
        schema = act_schema(self.actions.tool_names())
        base_msgs = self.messages(system, ctx, p.text)
        turns: list[dict] = []
        reply, total_ms, used, failures, nudged, said = "", 0.0, 0, 0, False, []
        guard = not st.get("memory_note")
        job = JobContext(base_msgs, self._context_tokens())
        inbox = self.actions.services.get("inbox")
        if inbox is not None:
            self.actions.services.setdefault("inbox_seen", {})[rid] = inbox.last_seq
        pending: dict[str, str] = {}       # app id -> app name, still working on something she started (ADR-0032)
        stalled, progress, nudge_mark = 0, 0, -1
        i = -1
        while True:                        # no step cap: she stops when done or when she's getting nowhere (ADR-0032)
            i += 1
            self._check(t0)
            limit_ms = float(self.gov.bound("hard_request_ms", 0) or 0)
            if limit_ms > 0 and self._busy_ms(t0, rid) > limit_ms:
                st["flags"].append("time_limit")
                break
            res = self._call_fitting(job, turns, rid=rid, thread=thread, span=span, root=root, version=version,
                                     schema=schema)
            st["tokens"] += res.input_tokens + res.output_tokens
            total_ms += res.duration_ms
            a = parse_json(res.text) or {}
            tool = str(a.get("tool", "done"))
            if tool == "done":
                reply = str(a.get("reply") or a.get("notes") or "").strip()
                visible = HIDDEN_TAGS.sub("", reply)
                if not strip_markup(visible).strip() and "empty_retry" not in st["flags"]:
                    # never leave Ian with nothing (e.g. only a <persona_edit> tag): keep the tag, ask for words
                    st["flags"].append("empty_retry")
                    said.append(reply)
                    turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                              {"role": "user", "content": "(You didn't say anything visible. Reply to me now in one or "
                               "two short sentences, in your voice, with no tags.)"}]
                    continue
                if pending and progress != nudge_mark and stalled < STALL_LIMIT:
                    # an app is still doing work she started: waiting is part of the job, not the end (ADR-0032)
                    nudge_mark = progress
                    st["flags"].append("wait_nudged")
                    names = ", ".join(pending.values())
                    first = next(iter(pending.values()))
                    turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                              {"role": "user", "content": f"CHECK: {names} is still working on something you started, "
                               "so Ian's request isn't finished. Wait for it with clock.wait (\"app\": \"" + first +
                               "\"), then check the result and carry on with the rest of what he asked. Only stop now "
                               "if Ian asked you to stop or something really blocks you; then say so plainly."}]
                    continue
                bad = unbacked_claims(strip_markup(visible), st.get("ledger", []), known=p.text) if guard else []
                if bad and not nudged:
                    # one chance to actually do it (or say it isn't done) before the plain fallback
                    nudged = True
                    st["flags"].append("claim_nudged")
                    turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                              {"role": "user", "content": "CHECK: your reply says you did something no tool result "
                               "shows (" + " ".join(bad)[:200] + "). Do it now with a tool, or reply saying "
                               "plainly what you haven't done."}]
                    continue
                led = st.get("ledger", [])
                last = led[-1] if led else None
                if (last and not last["ok"] and not last["denied"] and MISSING.search(last.get("error") or "")
                        and "find_nudged" not in st["flags"]
                        and not any(e["tool"] == "fs.find" for e in led)):
                    # one miss never ends a job (Ian, ADR-0028): look by name everywhere before giving up
                    st["flags"].append("find_nudged")
                    turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                              {"role": "user", "content": "CHECK: your last tool couldn't find something. Before "
                               "giving up, look for it by name with fs.find (it searches all of Home, ignores "
                               "capitals, spaces, dashes and underscores, and finds close matches), then carry on."}]
                    continue
                goal = self._goal_check(p.text, visible, led, rid, thread, span) \
                    if "goal_nudged" not in st["flags"] else None
                if goal:
                    # she must not stop one step short or ask Ian to pick when his words point at one thing
                    # (ADR-0030 §6: the goal check, in code)
                    st["flags"].append("goal_nudged")
                    turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                              {"role": "user", "content": goal}]
                    continue
                break
            args = a.get("args") if isinstance(a.get("args"), dict) else {}
            key = tool + " " + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
            done_calls = st.setdefault("done_calls", {})
            cap0 = self.actions.registry().get(tool)
            # A connected app's answers change on their own (a job's progress), and so does the clock: only
            # repeated looks at files are blocked (ADR-0032).
            repeatable = cap0 is None or getattr(cap0, "source", "built in") != "built in" or tool.startswith("clock.")
            if key in done_calls and getattr(cap0, "effect", "look") == "look" and not repeatable:
                # no going round in circles (Ian, 2026-12-06: the same search 5 times, the same folders 4 times):
                # a repeated look isn't run again; she's shown what it found the first time
                st["flags"].append("repeat_blocked")
                stalled += 1
                repeats = st["flags"].count("repeat_blocked")
                if repeats > 5 or stalled >= STALL_LIMIT:
                    break   # the honest what-happened reply below says what she found
                turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                          {"role": "user", "content": f"RESULT of {tool}: not run, you already did exactly this in "
                           f"this job. What it showed then:\n{done_calls[key][:1500]}\nDon't repeat it. Use what you "
                           "found, try something different, or finish with \"done\"."
                           + (" You keep repeating yourself: finish now with \"done\" and tell Ian what you found."
                              if repeats >= 3 else "")}]
                continue
            target = args.get("path") or args.get("folder") or args.get("target") or ""
            label = (f"waiting for {args.get('app') or 'an app'}" if tool == "clock.wait" else
                     f"{tool} {Path(str(target)).name if target else ''}".strip())
            self.hub.send(thread, {"type": "status", "request_id": rid, "stage": "act", "tool": tool, "text": label})
            w0 = time.perf_counter()
            rr = self.actions.invoke(tool, args, goal=p.text[:200], request_id=rid, thread_id=thread, step_id="s1",
                                     step_span=span, cancel=self.cancel)
            if tool == "clock.wait":    # waiting isn't her working time (like waiting for Ian's answer)
                self.actions.waited_s[rid] = self.actions.waited_s.get(rid, 0.0) + (time.perf_counter() - w0)
                done_calls.clear()      # time has passed: earlier looks may be out of date
            used += 1
            cap = self.actions.registry().get(tool)
            if rr.ok and getattr(cap, "effect", "look") != "look":
                done_calls.clear()   # something changed: earlier looks may be out of date
            done_calls[key] = (rr.output if rr.ok else "ERROR: " + (rr.error or "failed"))[:4000]
            info = rr.data if isinstance(rr.data, dict) else {}
            if rr.ok and info.get("app"):
                if info.get("pending"):
                    pending[info["app"]] = getattr(cap, "source", info["app"])
                else:
                    pending.pop(info["app"], None)
            for app_id in (info.get("heard_from") or []) if rr.ok else []:
                pending.pop(app_id, None)
            st.setdefault("ledger", []).append({
                "tool": tool, "effect": getattr(cap, "effect", "look"), "ok": rr.ok, "denied": rr.denied,
                "summary": rr.summary, "error": rr.error, "output": rr.output[:4000]})
            if rr.ok:
                failures = 0   # only failures in a row count (Ian: let her keep trying, ADR-0028)
                stalled = 0
                progress += 1
                self._recent_results.append((time.time(), f"{tool}: {rr.summary}\n{rr.output[:500]}"))
                self._recent_results = self._recent_results[-20:]
            else:
                stalled += 1
                if not rr.denied:
                    failures += 1
            out = rr.output if len(rr.output) <= RESULT_CHARS else rr.output[:RESULT_CHARS] + "\n…(cut)"
            turns += [{"role": "assistant", "content": json.dumps(a, ensure_ascii=False)},
                      {"role": "user", "content": f"RESULT of {tool}: {'ok' if rr.ok else 'not ok'}\n{out}"}]
            if stalled >= STALL_LIMIT:
                st["flags"].append("stalled")   # getting nowhere: the honest what-happened reply says why
                break
            if failures == 8:
                st["flags"].append("tools_kept_failing")
                turns.append({"role": "user", "content": "8 tools in a row failed. Try a different way (fs.find "
                              "finds things by name anywhere in Home). If there is truly no other way, reply to Ian "
                              "with \"tool\": \"done\": what worked, what didn't and why."})
        self._pub(rid, thread, span, root, "brain.step.completed", {
            "step_id": "s1", "outcome": "tool" if used else "content", "duration_ms": total_ms,
            "summary": (f"{used} tool call{'s' if used != 1 else ''}; " if used else "") + (reply[:100] or "(no reply)")})

        # voice and persona tags in the reply (ADR-0014, ADR-0007), then the honest check
        tags = TagFilter(on_capture=lambda kind, opener, body: self._voice_tag(kind, opener, body, rid, thread,
                                                                               root, span))
        text = "".join(tags.feed(x) for x in said)  # tags from a reply that had no words still count
        text = (text + tags.feed(reply) + tags.finish()).strip()
        ledger = st.get("ledger", [])
        if not text and not ledger:
            draft, _ = self._draft(p, ctx, [], "", rid, thread, root, st, step_id="draft")
            text = draft
        if guard and (unbacked_claims(strip_markup(text), ledger, known=p.text) or (not text and ledger)):
            text = what_happened(ledger)
            st["flags"].append("grounded_fallback")
        self._pub(rid, thread, ulid(), root, "brain.draft.created", {
            "draft_hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(), "length_chars": len(text),
            "model": "-", "prompt_version": version}, artifacts=[self.art.put(text, "draft")])

        espan = ulid()
        self._deliver_start(rid, thread, root, r.request_class, espan)
        shaped = shape(text, r.request_class, user_uses_emoji=bool(re.search(r"[\U0001F300-\U0001FAFF]", p.text)))
        for s in split_sentences(shaped.text):
            self._send_sentence(s, rid, thread, root, espan, t0, st)
        plain = strip_markup(shaped.text).strip()   # performance markup is for the voice only (ADR-0014)
        self._finish_delivery(plain, shaped.rules_applied, shaped.trimmed, rid, thread, root, espan,
                              r.request_class)
        for line in [e.strip() for e in tags.captured if e.strip()][:1]:
            self._persona_edit(line, rid, thread, root, span)
        return plain

    def _goal_check(self, said_by_ian: str, reply: str, ledger: list, rid, thread, span) -> str | None:
        """Before she stops: if Ian asked about a file or folder and his own words clearly fit one real thing she
        hasn't reached (not in her reply, not in any result), send her on to it. Only for file/folder asks."""
        words = fw.words_of(said_by_ian)
        asks_for_thing = any(w in fw.WANT_DIR | fw.WANT_FILE or w in fw.TYPE_EXTS for w in words) or \
            any(e["tool"].startswith("fs.") for e in ledger)
        if not asks_for_thing or not fw.parse(said_by_ian).tokens:
            return None
        home = self.actions.services.get("home")
        nm = self.actions.services.get("namemap")
        if home is None or not self.gov.readable(str(home)) or nm is None or not nm.covered(str(home)):
            return None                                  # never ask Ian, or walk the whole drive, just to double-check
        rr = self.actions.invoke("fs.find", {"name": said_by_ian, "folder": str(home)}, goal="check the goal",
                                 request_id=rid, thread_id=thread, step_id="goal", step_span=span, cancel=self.cancel)
        data = rr.data if rr.ok and isinstance(rr.data, dict) else None
        if not data or data.get("kind") != "one" or not data.get("ranked"):
            return None
        best = data["best"][0]
        score = next((sc for sc, pth in data["ranked"] if pth == best), 0)
        if score < fw.CLEAR:
            return None
        seen = reply + "\n" + "\n".join(e.get("output", "") for e in ledger if e.get("ok"))
        name = best.rstrip("/").rsplit("/", 1)[-1]
        if best in seen.replace("\\", "/") or (name in reply and best in seen.replace("\\", "/")):
            return None
        return (f"CHECK: Ian's own words fit {best} best (fit {round(score * 100)}%), and you haven't reached it. "
                "If that's what he means, go on to it and finish the job with it. If it isn't, say in your reply "
                "why not.")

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

    def _recent_text(self) -> str:
        """Tool results from earlier requests in the last hour, so a path she found isn't guessed again."""
        cut = time.time() - 3600
        rows = [t for at, t in self._recent_results if at >= cut]
        return "\n".join(rows[-8:]) or "(none)"

    def _ask_ian(self, tid: str, info: dict) -> None:
        """L4 needs a yes/no: show it in the chat and on the dashboard (permissions-model.md §4)."""
        thread = info.get("thread_id") or "main"
        self.hub.send(thread, {"type": "ask", "request_id": info.get("request_id"), "tool_request_id": tid,
                               "prompt": info["prompt"], "spoken": info.get("spoken", ""), "options": info["options"],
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
MISSING = re.compile(r"not found|doesn't exist|does not exist|no such|couldn't find|can't find|cannot find|"
                     r"isn't there|no project|missing", re.I)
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
