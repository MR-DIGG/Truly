"""L4 Action (L4 spec; ADR-0011): Jason's hands.

Every capability goes through one pipeline, each step an event on the trace:

    requested → validated → permission query → L7 decision → (ask Ian ↺) → permitted/denied
              → audit pre-record → started → completed / failed / timeout → result back to L3

No action runs without a permission decision and an audit pre-record (CLAUDE.md non-negotiable 9).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid
from jason.l7_governance import Governance, canon

ASK_ANSWERS = ("once", "session", "standing", "deny")


@dataclass
class Capability:
    name: str
    tier: int
    side_effects: str          # none | reversible | irreversible
    timeout_ms: int
    description: str           # what the model reads
    args: dict = field(default_factory=dict)   # name -> (type, required, help)
    scope: str = "none"        # path:<arg> | app:<arg> | none
    executor: str = "inprocess"
    defaults: dict = field(default_factory=dict)   # filled in when the model leaves an argument out


def _cap(name, tier, effects, timeout_ms, desc, args=None, scope="none", executor="inprocess", defaults=None) -> Capability:
    return Capability(name, tier, effects, timeout_ms, desc, args or {}, scope, executor, defaults or {})


REGISTRY: dict[str, Capability] = {c.name: c for c in [
    _cap("clock.now", 0, "none", 500, "The current local date and time."),
    _cap("fs.list_dir", 1, "none", 5000, "List a folder: names, sizes, dates. Folders first.",
         {"path": ("str", True, "folder path")}, "path:path"),
    _cap("fs.read_file", 1, "none", 5000, "Read a text file (first 12,000 characters).",
         {"path": ("str", True, "file path")}, "path:path"),
    _cap("fs.search", 1, "none", 12000, "Find files under a folder by name pattern and/or containing some text.",
         {"folder": ("str", True, "where to look"), "name": ("str", False, "glob like *.md (default all)"),
          "text": ("str", False, "text the file must contain (case-insensitive)")}, "path:folder"),
    _cap("fs.write_file", 2, "reversible", 5000, "Create a NEW text file. Fails if it already exists.",
         {"path": ("str", True, "new file path"), "content": ("str", True, "full text")}, "path:path"),
    _cap("fs.overwrite_file", 3, "reversible", 5000,
         "Replace an existing text file's contents. Asks Ian first; the old version is backed up.",
         {"path": ("str", True, "existing file"), "content": ("str", True, "full new text")}, "path:path"),
    _cap("fs.move_to_trash", 2, "reversible", 10000, "Move a file or folder to the Recycle Bin (Ian can restore it).",
         {"path": ("str", True, "file or folder")}, "path:path"),
    _cap("fs.list_drives", 1, "none", 5000,
         "List the drives on this PC (C:, external drives, a plugged-in recorder or SD card): letter, name, kind, "
         "size and free space. Use it to find where things are before listing folders."),
    _cap("media.inspect", 1, "none", 30000,
         "What's in an audio or video file: length, format, video size, audio tracks and languages, subtitles, tags.",
         {"path": ("str", True, "audio or video file")}, "path:path"),
    _cap("media.transcribe", 1, "none", 60000,
         "Turn the speech in an audio or video file into text (English). Short recordings come back here; long ones "
         "keep going in the background and Truly posts the transcript in the chat when it's done. The text is saved "
         "in workspace/transcripts/, which fs.read_file can open.",
         {"path": ("str", True, "audio or video file")}, "path:path"),
    _cap("media.jobs", 1, "none", 2000, "Transcriptions running or finished since Truly started, with progress."),
    _cap("music.new_song", 2, "reversible", 5000,
         "Start a song for Ian's songwriting app, Spark Catcher: a new song file with a title and, if given, lyrics "
         "(a blank line between sections; a line like [Chorus] names the section below it), key (e.g. 'A minor'), "
         "tempo in BPM and genre. He opens it in Spark Catcher with Open. Saved in Music/Spark Catcher unless "
         "a folder is given.",
         {"title": ("str", True, "song title"), "lyrics": ("str", False, "lyrics, sections split by blank lines"),
          "key": ("str", False, "e.g. C major, A minor"), "tempo": ("num", False, "beats per minute, 20-400"),
          "genre": ("str", False, "e.g. pop, folk"), "folder": ("str", False, "where to save it")},
         "path:folder", defaults={"folder": "~/Music/Spark Catcher"}),
    _cap("app.open", 2, "reversible", 5000,
         "Open a file or folder in its usual app, or start an app by name (notepad, calc, explorer, mspaint...).",
         {"target": ("str", True, "path, or app name")}, "app:target", "os"),
    _cap("clock.set_reminder", 2, "reversible", 2000,
         "Remind Ian later: a pop-up and a chat message. Give 'at' (YYYY-MM-DD HH:MM or HH:MM, local) or 'in_minutes'.",
         {"text": ("str", True, "what to remind him"), "at": ("str", False, "local time"),
          "in_minutes": ("num", False, "minutes from now")}),
    _cap("clock.list_reminders", 1, "none", 1000, "List upcoming reminders."),
    _cap("clock.cancel_reminder", 2, "reversible", 1000, "Cancel a reminder by id.",
         {"id": ("str", True, "reminder id")}),
    _cap("proc.run_script", 2, "reversible", 125000,
         "Run a Python script in a sandbox (standard library only). It can read files in allowed folders, writes only to "
         "its own scratch folder, has no network. Whatever it prints comes back to you.",
         {"code": ("str", True, "python source"), "timeout_s": ("num", False, "default 20, max 120")},
         executor="sandbox"),
    _cap("jason.persona.edit", 2, "reversible", 2000,
         "Add one line to Truly's living persona (persona/living.md); gated by ADR-0007 checks."),
    _cap("jason.voice.edit", 2, "reversible", 2000,
         "Change the voice Truly speaks in (always / session / reply); permanent changes are versioned and revertible, "
         "Ian can lock it (ADR-0014)."),
]}

# Not offered to the model in the tool list: it reaches these through its own tags.
INTERNAL = {"jason.persona.edit", "jason.voice.edit"}


def catalog_for_prompt() -> str:
    lines = []
    for c in REGISTRY.values():
        if c.name in INTERNAL:
            continue
        a = ", ".join(f"{k}{'' if req else '?'}: {help_}" for k, (_t, req, help_) in c.args.items())
        lines.append(f"- {c.name}({a}) — {c.description}")
    return "\n".join(lines)


@dataclass
class ToolResult:
    ok: bool
    output: str = ""          # what the model reads
    summary: str = ""         # one line for Ian and the trace
    error: str = ""
    denied: bool = False
    tool_request_id: str = ""


class ToolError(Exception):
    """An expected failure with a plain-words message (file not found, not a text file, …)."""


@dataclass
class ToolCtx:
    root: Path
    data_dir: Path
    gov: Governance
    reminders: object
    opener: Callable[[str], None] | None
    tid: str
    scope: str
    progress: Callable[[str], None]
    media: object = None        # Transcriptions (ADR-0017), when the host runs them


class Asks:
    """Pending permission questions (permissions-model.md §4). The brain thread blocks in wait(); the channel
    (dashboard buttons, or Ian typing "yes") calls answer()."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: dict[str, dict] = {}

    def open(self, tid: str, info: dict) -> None:
        with self._lock:
            self._pending[tid] = {"info": info, "event": threading.Event(), "answer": None}

    def answer(self, tid: str | None, answer: str) -> bool:
        if answer not in ASK_ANSWERS:
            return False
        with self._lock:
            if not tid and self._pending:
                tid = next(reversed(self._pending))
            item = self._pending.get(tid or "")
        if not item:
            return False
        item["answer"] = answer
        item["event"].set()
        return True

    def wait(self, tid: str, timeout_s: float, cancel: threading.Event | None = None) -> str:
        with self._lock:
            item = self._pending[tid]
        deadline = time.monotonic() + timeout_s
        try:
            while time.monotonic() < deadline:
                if item["event"].wait(0.1):
                    return item["answer"]
                if cancel is not None and cancel.is_set():
                    return "cancelled"
            return "timeout"
        finally:
            with self._lock:
                self._pending.pop(tid, None)

    def pending(self) -> list[dict]:
        with self._lock:
            return [{"tool_request_id": k, **v["info"]} for k, v in self._pending.items()]


def validate(cap: Capability, args: dict) -> list[str]:
    if not isinstance(args, dict):
        return ["args must be an object"]
    errors = []
    for name, (typ, required, _h) in cap.args.items():
        v = args.get(name)
        if v is None or v == "":
            if required:
                errors.append(f"missing '{name}'")
            continue
        if typ == "str" and not isinstance(v, str):
            errors.append(f"'{name}' must be text")
        if typ == "num" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            try:
                float(v)
            except (TypeError, ValueError):
                errors.append(f"'{name}' must be a number")
    extra = set(args) - set(cap.args)
    if extra:
        errors.append("unknown argument(s): " + ", ".join(sorted(extra)))
    return errors


def looks_like_path(t: str) -> bool:
    return any(ch in t for ch in "/\\") or (len(t) > 1 and t[1] == ":") or t.startswith("~") or \
        ("." in t and not t.endswith(":") and " " not in t)


def scope_of(cap: Capability, args: dict, root: Path) -> str:
    kind, _, arg = cap.scope.partition(":")
    if kind == "path":
        return canon(args[arg], root)
    if kind == "app":
        t = str(args[arg]).strip()
        return canon(t, root) if looks_like_path(t) else t.lower()
    return "-"


def ask_prompt(cap: Capability, scope: str, args: dict, goal: str) -> str:
    """Template, not a model call (L4 §9). In Jason's voice: what, on what, why, and whether it's undoable."""
    name = Path(scope).name if "/" in scope else scope
    what = {
        "fs.overwrite_file": f"I need to overwrite {name} (I'll keep a backup of the current version).",
        "fs.write_file": f"I'd like to create {scope}, which is outside the folders I can write in on my own.",
        "fs.move_to_trash": f"I'd like to move {scope} to the Recycle Bin.",
        "fs.read_file": f"I'd like to read {scope}, which is outside the folders I can read without asking.",
        "fs.list_dir": f"I'd like to look inside {scope}, which is outside the folders I can read without asking.",
        "fs.search": f"I'd like to search {scope}, which is outside the folders I can read without asking.",
        "media.inspect": f"I'd like to look at {name}, which is outside the folders I can read without asking.",
        "media.transcribe": f"I'd like to transcribe {name}, which is outside the folders I can read without asking.",
        "music.new_song": f"I'd like to save a new song file in {scope}, which is outside the folders I can write in "
                          "on my own.",
        "app.open": f"I'd like to open {args.get('target', scope)}.",
    }.get(cap.name, f"I'd like to use {cap.name} on {scope}.")
    why = f" It's for: {goal.rstrip('.')}." if goal else ""
    return f"{what}{why} Go ahead?"


class Actions:
    def __init__(self, bus: EventBus, gov: Governance, *, root: Path | None = None, data_dir: Path | None = None,
                 reminders=None, opener: Callable[[str], None] | None = None, artifacts=None):
        self.bus, self.gov = bus, gov
        self.root = Path(root or gov.root)
        self.data_dir = Path(data_dir) if data_dir else Path(gov.kill_file).parent
        self.reminders = reminders
        self.opener = opener
        self.artifacts = artifacts
        self.media = None            # Transcriptions, set by the host (ADR-0017)
        self.asks = Asks()
        self.asker: Callable[[str, dict], None] | None = None   # set by the brain: shows the question to Ian
        self._calls: dict[str, int] = {}

    # ------------------------------------------------------------------ public
    def invoke(self, capability: str, args: dict, *, goal: str, request_id: str, thread_id: str, step_id: str,
               step_span: str, cancel: threading.Event | None = None) -> ToolResult:
        cap = REGISTRY.get(capability)
        if cap is None or capability in INTERNAL:
            return ToolResult(False, error=f"there's no tool called {capability}",
                              output=f"ERROR: there's no tool called {capability}. Use one from the list.")
        from jason.l4_action import tools  # local import: tools uses this module's types
        if cap.defaults and isinstance(args, dict):
            args = {**cap.defaults, **{k: v for k, v in args.items() if v not in (None, "")}}
        return self._pipeline(cap, args, lambda ctx: tools.run(cap, args, ctx), goal=goal, request_id=request_id,
                              thread_id=thread_id, step_id=step_id, step_span=step_span, cancel=cancel)

    def run(self, capability: str, scope: str, args_text: str, fn: Callable[[], str], *, request_id: str,
            thread_id: str, step_id: str, step_span: str) -> tuple[bool, str]:
        """Internal capabilities (jason.persona.edit): same pipeline, the work is a callable."""
        cap = REGISTRY[capability]
        res = self._pipeline(cap, {"_text": args_text}, lambda ctx: (fn(), ""), goal="", request_id=request_id,
                             thread_id=thread_id, step_id=step_id, step_span=step_span, scope=scope, validate_args=False)
        return res.ok, res.summary if res.ok else res.error

    # ------------------------------------------------------------------ the pipeline
    def _pipeline(self, cap: Capability, args: dict, work, *, goal, request_id, thread_id, step_id, step_span,
                  cancel=None, scope: str | None = None, validate_args: bool = True) -> ToolResult:
        tid = ulid()
        span = ulid()

        def pub(t: str, p: dict, level: str = "info", artifacts=None) -> None:
            self.bus.publish(t, p, request_id=request_id, thread_id=thread_id, span_id=span, parent_span_id=step_span,
                             level=level, artifacts=artifacts)

        def done(res: ToolResult) -> ToolResult:
            res.tool_request_id = tid
            self.bus.publish("brain.step.tool_result", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid,
                                                        "ok": res.ok, "summary": (res.summary or res.error)[:140]},
                             request_id=request_id, thread_id=thread_id, span_id=step_span)
            return res

        args_text = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        errors = validate(cap, args) if validate_args else []
        if scope is None:
            try:
                scope = "-" if errors else scope_of(cap, args, self.root)
            except (OSError, ValueError) as exc:
                scope, errors = "-", errors + [f"bad path: {exc}"]
        self.bus.publish("brain.step.tool_requested", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid,
                                                       "capability": cap.name, "scope": scope},
                         request_id=request_id, thread_id=thread_id, span_id=step_span)
        pub("tool.requested", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid, "capability": cap.name,
                               "scope": scope, "args_hash": "sha256:" + hashlib.sha256(args_text.encode()).hexdigest(),
                               "dry_run": False})
        pub("tool.validated", {"tool_request_id": tid, "ok": not errors, "errors": errors},
            level="warn" if errors else "info")
        if errors:
            return done(ToolResult(False, error="; ".join(errors), output="ERROR: " + "; ".join(errors),
                                   summary=f"{cap.name}: bad arguments"))

        # budget (permissions-model.md §3 step 3)
        limit = int(self.gov.policy.get("budgets", {}).get("tool_calls_per_request", 20))
        used = self._calls.get(request_id, 0) + (0 if cap.name in INTERNAL else 1)
        self._calls[request_id] = used
        if len(self._calls) > 200:
            self._calls = dict(list(self._calls.items())[-100:])
        if used > limit:
            pub("policy.budget.exhausted", {"meter": "tool_calls_per_request", "used": used, "limit": limit}, "warn")
            pub("tool.denied", {"tool_request_id": tid, "reason": f"more than {limit} tool calls in one request",
                                "decided_by": "policy"}, "warn")
            return done(ToolResult(False, denied=True, error="tool budget used up", summary=f"{cap.name}: budget used up",
                                   output=f"DENIED: you've used {limit} tools on this request. Stop and answer with what you have."))

        pub("tool.permission.query", {"tool_request_id": tid, "tier_required": cap.tier, "scope": scope,
                                      "side_effects": cap.side_effects})
        d = self.gov.decide(cap.name, scope, cap.tier, cap.side_effects)
        pub("policy.decision", {"tool_request_id": tid, "decision": d.decision, "reason": d.reason,
                                "tier_required": cap.tier, "tier_granted": d.tier_granted, "rule": d.rule})
        # policy allows count as standing grants on the event (schema: standing | session | once)
        grant_type, decided_by = (d.grant_type if d.grant_type in ("session", "once") else "standing"), "policy"
        if d.decision == "ask":
            answer = self._ask(cap, scope, args, goal, tid, pub, request_id, thread_id, cancel, step_span)
            self.gov.audit.append({"kind": "answer", "tool_request_id": tid, "capability": cap.name, "scope": scope,
                                   "answer": answer, "request_id": request_id})
            if answer in ("once", "session", "standing"):
                grant_type, decided_by = answer, "user"
                if answer != "once":
                    self.gov.grants.add(answer, cap.name, scope)
                    pub("policy.grant.added", {"capability": cap.name, "scope": scope, "grant_type": answer, "actor": "ian"})
                    self.gov.audit.append({"kind": "grant", "capability": cap.name, "scope": scope, "grant_type": answer})
            else:
                why = {"deny": "Ian said no", "timeout": "no answer within the time limit",
                       "cancelled": "the request was stopped"}.get(answer, "not allowed")
                pub("tool.denied", {"tool_request_id": tid, "reason": why,
                                    "decided_by": "policy" if answer == "cancelled" else "user"}, "warn")
                return done(ToolResult(False, denied=True, error=why, summary=f"{cap.name}: {why}",
                                       output=f"DENIED: {why}. Don't retry this; tell Ian plainly what you couldn't do."))
        elif d.decision != "allow":
            self.gov.audit.append({"kind": "deny", "tool_request_id": tid, "capability": cap.name, "scope": scope,
                                   "reason": d.reason, "request_id": request_id})
            pub("tool.denied", {"tool_request_id": tid, "reason": d.reason, "decided_by": "policy"}, "warn")
            return done(ToolResult(False, denied=True, error=d.reason, summary=f"{cap.name}: not allowed ({d.reason})",
                                   output=f"DENIED by policy: {d.reason}. Don't retry; tell Ian plainly."))
        pub("tool.permitted", {"tool_request_id": tid, "grant_type": grant_type, "decided_by": decided_by})

        # no unaudited actions: the pre-record must land before execution
        try:
            rec_hash, _prev = self.gov.audit.append({"kind": "tool", "tool_request_id": tid, "capability": cap.name,
                                                     "scope": scope, "decision": "allow", "grant_type": grant_type,
                                                     "request_id": request_id})
        except OSError as exc:
            pub("tool.failed", {"tool_request_id": tid, "error_class": "AuditWriteFailed", "message": str(exc)[:200],
                                "retryable": False}, "error")
            return done(ToolResult(False, error="couldn't write the audit record, so I didn't do it"))
        pub("tool.audit", {"tool_request_id": tid, "record_hash": rec_hash})
        pub("tool.started", {"tool_request_id": tid, "executor": cap.executor, "timeout_ms": cap.timeout_ms})
        ctx = ToolCtx(root=self.root, data_dir=self.data_dir, gov=self.gov, reminders=self.reminders,
                      opener=self.opener, tid=tid, scope=scope,
                      progress=lambda note: pub("tool.progress", {"tool_request_id": tid, "note": note[:200]}),
                      media=self.media)
        box: dict = {}

        def target() -> None:
            try:
                box["out"] = work(ctx)
            except ToolError as exc:
                box["err"] = ("ToolError", str(exc))
            except Exception as exc:  # noqa: BLE001
                box["err"] = (type(exc).__name__, str(exc) or type(exc).__name__)

        t0 = time.perf_counter()
        th = threading.Thread(target=target, name=f"tool-{cap.name}", daemon=True)
        th.start()
        th.join(cap.timeout_ms / 1000)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if th.is_alive():
            pub("tool.timeout", {"tool_request_id": tid, "after_ms": cap.timeout_ms}, "warn")
            return done(ToolResult(False, error=f"timed out after {cap.timeout_ms / 1000:.0f} s",
                                   output=f"ERROR: {cap.name} timed out.", summary=f"{cap.name}: timed out"))
        if "err" in box:
            cls, msg = box["err"]
            pub("tool.failed", {"tool_request_id": tid, "error_class": cls, "message": msg[:300], "retryable": False}, "warn")
            return done(ToolResult(False, error=msg, output=f"ERROR: {msg}", summary=f"{cap.name}: {msg}"[:140]))
        summary, output = box["out"]
        arts = [self.artifacts.put(output, "tool_output")] if self.artifacts is not None and len(output) > 2000 else []
        pub("tool.completed", {"tool_request_id": tid, "ok": True, "duration_ms": ms, "output_summary": summary[:300],
                               "artifacts": [a["hash"] for a in arts], "usage": {"duration_ms": ms},
                               "summary": summary[:140]}, artifacts=arts or None)
        return done(ToolResult(True, output=output or summary, summary=summary))

    def _ask(self, cap, scope, args, goal, tid, pub, request_id, thread_id, cancel, step_span) -> str:
        prompt = ask_prompt(cap, scope, args, goal)
        options = ["once", "session", "deny"] + (["standing"] if cap.tier < 4 else [])
        info = {"prompt": prompt, "capability": cap.name, "scope": scope, "tier": cap.tier, "options": options,
                "request_id": request_id, "thread_id": thread_id}
        self.asks.open(tid, info)
        pub("tool.confirm.needed", {"tool_request_id": tid, "prompt": prompt})
        self.bus.publish("brain.waiting_for_user", {"request_id": request_id, "question": prompt},
                         request_id=request_id, thread_id=thread_id, span_id=step_span)  # on the step that's waiting
        if self.asker is None:  # nobody to ask (tests, headless): no
            self.asks.wait(tid, 0)
            return "deny"
        self.asker(tid, info)
        timeout = float(self.gov.policy.get("escalation", {}).get("ask_timeout_s", 120))
        return self.asks.wait(tid, timeout, cancel)
