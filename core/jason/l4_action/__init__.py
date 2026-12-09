"""L4 Action (L4 spec; ADR-0017): Truly's hands.

Every capability, built in or from a connected app, goes through one pipeline, each step an event:

    requested → validated → permission query → L7 decision → (ask Ian ↺) → permitted/denied
              → audit pre-record → started → completed / failed / timeout → result back to L3

No action runs without a permission decision and an audit pre-record (CLAUDE.md non-negotiable 9).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path, PureWindowsPath
from typing import Callable

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid
from jason.l7_governance import Governance, canon

from . import basics, files
from .base import EFFECT_WORDS, Capability, ToolCtx, ToolError, ToolResult  # noqa: F401 — re-exported
from .inbox import Inbox
from .journal import Journal
from .locate import Locator
from .namemap import NameMap

ASK_ANSWERS = ("once", "always", "deny")


def _internal(name: str, desc: str) -> Capability:
    return Capability(name, "change", 2000, desc, source="Truly herself")


# Truly's own things, reached through her own tags rather than the tool list (ADR-0007, ADR-0014).
INTERNAL_CAPS = [
    _internal("jason.persona.edit", "Add one line to Truly's living persona (persona/living.md); gated by ADR-0007 checks."),
    _internal("jason.voice.edit", "Change the voice Truly speaks in (always / session / reply); versioned and revertible, "
                                  "Ian can lock it (ADR-0014)."),
]
INTERNAL = {c.name for c in INTERNAL_CAPS}
BUILT_IN: dict[str, Capability] = {c.name: c for c in files.capabilities() + basics.capabilities() + INTERNAL_CAPS}
# Kept for callers that want the built-in catalog; connected apps are added per call by Actions.registry().
REGISTRY = BUILT_IN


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
        if typ == "bool" and not isinstance(v, bool) and str(v).lower() not in ("true", "false", "yes", "no"):
            errors.append(f"'{name}' must be true or false")
    extra = set(args) - set(cap.args)
    if extra:
        errors.append("unknown argument(s): " + ", ".join(sorted(extra)))
    return errors


def targets_of(cap: Capability, args: dict, root: Path, services: dict) -> tuple[list[tuple], object]:
    """[(kind, value, effect, key)], plus any extra the resolver hands the handler (fs.undo's journal entry)."""
    extra = None
    if cap.resolve is not None:
        out = cap.resolve(args, root, services)
        if isinstance(out, tuple):
            out, extra = out
        return list(out), extra
    t = []
    for kind, arg, effect in cap.targets:
        if kind == "path":
            t.append(("path", canon(args[arg], root), effect, arg))
        else:
            t.append((kind, args.get(arg, arg) if kind != "connection" else arg, effect, arg))
    return t, extra


def scope_text(targets: list[tuple]) -> str:
    return " → ".join(str(v) for _k, v, _e, _key in targets) or "-"


def ask_prompt(cap: Capability, targets: list[tuple], d, goal: str) -> str:
    """Template, not a model call (L4 §9): what, where, why I'm asking, whether it's undoable — in Truly's voice."""
    named = {key: (Path(v).name or v) if kind == "path" else v for kind, v, _e, key in targets}
    named.update({key + "_dir": Path(v).parent.as_posix() for kind, v, _e, key in targets if kind == "path"})
    try:
        what = (cap.ask_words or f"use {cap.name}").format(**named)
    except (KeyError, IndexError):
        what = f"use {cap.name} on {scope_text(targets)}"
    first = next((v for kind, v, _e, _k in targets if kind == "path"), None)
    where = f" in {Path(first).parent.as_posix()}" if first and "_dir}" not in (cap.ask_words or "") else ""
    if cap.effect == "remove":
        why_ask = "Removing anything needs your yes."
    elif d.offer and d.offer.get("kind") == "place":
        why_ask = "That's outside the folders I can " + ("change" if d.offer["level"] == "change" else "look in") + \
                  " on my own."
    elif d.offer and d.offer.get("kind") == "app":
        why_ask = "It isn't on my list of apps."
    else:
        why_ask = d.reason[:1].upper() + d.reason[1:] + "." if d.reason else ""
    undo = {"make": " I can undo it.", "change": " I can undo it.",
            "remove": " It goes to the Recycle Bin, so you can get it back."}.get(cap.effect, "")
    if cap.source not in ("built in", "Truly herself"):
        undo = ""
    why = f" It's for: {goal.rstrip('.')}." if goal else ""
    return f"I'd like to {what}{where}. {why_ask}{undo}{why} Go ahead?".replace("  ", " ")


def ask_spoken(cap: Capability, targets: list[tuple]) -> str:
    """ADR-0031: the same question, said out loud. Short: what and where, by name, then "Yes or no?". No folder paths,
    no reason, and never Ian's own message read back to him; the full question stays on screen (Ian, 2026-12-07)."""
    named = {key: (Path(v).name or v) if kind == "path" else v for kind, v, _e, key in targets}
    named.update({key + "_dir": _place_name(Path(v).parent) for kind, v, _e, key in targets if kind == "path"})
    try:
        what = (cap.ask_words or f"use {cap.name}").format(**named)
    except (KeyError, IndexError):
        what = f"use {cap.name}"
    first = next((v for kind, v, _e, _k in targets if kind == "path"), None)
    where = f" in {_place_name(Path(first).parent)}" if first and "_dir}" not in (cap.ask_words or "") else ""
    return f"Can I {what}{where}? Yes or no?".replace("  ", " ")


def _place_name(p: Path) -> str:
    """A folder as said aloud: its own name ("Downloads"), or the drive ("the C drive")."""
    p = PureWindowsPath(str(p))
    if p.name:
        return p.name
    drive = (p.drive or str(p)).rstrip(":/\\")
    return f"the {drive} drive" if drive else str(p)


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
        if answer == "always" and "always" not in item["info"]["options"]:
            answer = "once"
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


# Actions per job that DIDN'T WORK (failed or refused), by kind of work (Ian, 2026-12-06: "separate them by task").
# Actions that work never use these up, so a long job runs as long as it's getting somewhere (ADR-0032).
# policy.toml [budgets] can change them.
DEFAULT_BUDGETS = {"looking": 60, "changing": 40, "removing": 25, "apps": 40, "other": 15,
                   "tool_calls_per_request": 150}
BUDGET_WORDS = {"looking": "looks and searches", "changing": "file changes", "removing": "removals",
                "apps": "app actions", "other": "other actions", "tool_calls_per_request": "actions in all"}


def budget_kind(cap: Capability) -> str:
    if cap.source != "built in" or cap.name == "pc.open":
        return "apps"
    if cap.name.startswith(("clock.", "listen.")):
        return "other"
    return {"look": "looking", "make": "changing", "change": "changing", "remove": "removing"}.get(cap.effect, "other")


class Actions:
    def __init__(self, bus: EventBus, gov: Governance, *, root: Path | None = None, data_dir: Path | None = None,
                 reminders=None, opener: Callable[[str], None] | None = None, artifacts=None, drives=None,
                 connections=None):
        self.bus, self.gov = bus, gov
        self.root = Path(root or gov.root)
        self.data_dir = Path(data_dir) if data_dir else Path(gov.kill_file).parent
        self.artifacts = artifacts
        self.journal = Journal(self.data_dir / "journal.ndjson")
        self.services = {"reminders": reminders, "opener": opener, "journal": self.journal, "drives": drives,
                         "connections": connections, "home": Path.home(),   # tests point "home" at a temp folder
                         "namemap": NameMap(self.data_dir / "namemap.sqlite", gov,
                                            publish=lambda t, p, level="info": bus.publish(t, p, level=level),
                                            refresh_s=float(gov.policy.get("find", {}).get("refresh_s", 1800)))}
        self.services["inbox"] = Inbox()          # notices from apps, for clock.wait (ADR-0032)
        if connections is not None:
            connections.inbox = self.services["inbox"]
        self.asks = Asks()
        self.waited_s: dict[str, float] = {}  # request id -> seconds spent waiting for Ian (not her working time)
        self.asker: Callable[[str, dict], None] | None = None   # set by the brain: shows the question to Ian
        self._calls: dict[str, dict[str, int]] = {}  # request id -> actions used per kind

    # services can be swapped after construction (the host and tests do)
    @property
    def reminders(self):
        return self.services["reminders"]

    @reminders.setter
    def reminders(self, v):
        self.services["reminders"] = v

    @property
    def opener(self):
        return self.services["opener"]

    @opener.setter
    def opener(self, v):
        self.services["opener"] = v

    @property
    def connections(self):
        return self.services["connections"]

    @connections.setter
    def connections(self, v):
        self.services["connections"] = v
        self.gov.connections = v
        if v is not None:
            v.inbox = self.services["inbox"]

    # ------------------------------------------------------------------ the catalog
    def registry(self) -> dict[str, Capability]:
        reg = dict(BUILT_IN)
        c = self.services.get("connections")
        if c is not None:
            for cap in c.capabilities():
                reg.setdefault(cap.name, cap)
        return reg

    def tool_names(self) -> list[str]:
        return sorted(n for n in self.registry() if n not in INTERNAL)

    def catalog_for_prompt(self) -> str:
        lines, apps = [], []
        for cap in self.registry().values():
            if cap.name in INTERNAL:
                continue
            a = ", ".join(f"{k}{'' if req else '?'}: {help_}" for k, (_t, req, help_) in cap.args.items())
            line = f"- {cap.name}({a}) — {cap.description}"
            (apps if cap.source != "built in" else lines).append(line)
        if apps:
            lines += ["", "CONNECTED APPS (Ian's other programs on this PC):"] + apps
        return "\n".join(lines)

    # ------------------------------------------------------------------ public
    def invoke(self, capability: str, args: dict, *, goal: str, request_id: str, thread_id: str, step_id: str,
               step_span: str, cancel: threading.Event | None = None) -> ToolResult:
        cap = self.registry().get(capability)
        if cap is None or capability in INTERNAL:
            return ToolResult(False, error=f"there's no tool called {capability}",
                              output=f"ERROR: there's no tool called {capability}. Use one from the list.")
        return self._pipeline(cap, args, lambda ctx: cap.handler(args, ctx), goal=goal, request_id=request_id,
                              thread_id=thread_id, step_id=step_id, step_span=step_span, cancel=cancel)

    def run(self, capability: str, scope: str, args_text: str, fn: Callable[[], str], *, request_id: str,
            thread_id: str, step_id: str, step_span: str) -> tuple[bool, str]:
        """Internal capabilities (jason.persona.edit, jason.voice.edit): same pipeline, the work is a callable.
        They act only on Truly's own persona and voice, which have their own gates (ADR-0007, ADR-0014)."""
        cap = BUILT_IN[capability]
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
            if not res.ok and cap.name not in INTERNAL:   # only what didn't work counts (ADR-0032)
                counts = self._calls.setdefault(request_id, {})
                kind = budget_kind(cap)
                counts[kind] = counts.get(kind, 0) + 1
                counts["all"] = counts.get("all", 0) + 1
                if len(self._calls) > 200:
                    self._calls = dict(list(self._calls.items())[-100:])
            self.bus.publish("brain.step.tool_result", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid,
                                                        "ok": res.ok, "summary": (res.summary or res.error)[:140]},
                             request_id=request_id, thread_id=thread_id, span_id=step_span)
            return res

        args_text = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        errors = validate(cap, args) if validate_args else []
        targets, extra = [], None
        locator = None
        if not errors and validate_args and cap.name not in INTERNAL:
            # find what she means before anything is checked or run (ADR-0028): never trust a typed path
            locator = Locator(self.gov, self.root, self.services.get("home") or Path.home(), lambda a: self.invoke(
                "fs.find", a, goal=goal, request_id=request_id, thread_id=thread_id, step_id=step_id,
                step_span=step_span, cancel=cancel))
            try:
                locator.fix_args(cap, args)
            except ToolError as exc:
                errors.append(str(exc))
            except (OSError, ValueError) as exc:
                errors.append(f"bad path: {exc}")
            args_text = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        if not errors and validate_args:
            try:
                targets, extra = targets_of(cap, args, self.root, self.services)
            except ToolError as exc:
                errors.append(str(exc))
            except (OSError, ValueError) as exc:
                errors.append(f"bad path: {exc}")
        scope = scope or scope_text(targets)
        self.bus.publish("brain.step.tool_requested", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid,
                                                       "capability": cap.name, "scope": scope},
                         request_id=request_id, thread_id=thread_id, span_id=step_span)
        pub("tool.requested", {"request_id": request_id, "step_id": step_id, "tool_request_id": tid, "capability": cap.name,
                               "scope": scope, "args_hash": "sha256:" + hashlib.sha256(args_text.encode()).hexdigest(),
                               "dry_run": False, "source": cap.source})
        pub("tool.validated", {"tool_request_id": tid, "ok": not errors, "errors": errors},
            level="warn" if errors else "info")
        if errors:
            return done(ToolResult(False, error="; ".join(errors), output="ERROR: " + "; ".join(errors),
                                   summary=f"{cap.name}: {'; '.join(errors)}"[:140]))

        # budget (permissions-model.md §3 step 2), per kind of work (Ian, 2026-12-06). Since ADR-0032 it counts
        # only actions that didn't work: a long job that keeps getting somewhere is never cut off.
        if cap.name not in INTERNAL:
            kind = budget_kind(cap)
            budgets = self.gov.policy.get("budgets", {})
            limit = int(budgets.get(kind, DEFAULT_BUDGETS[kind]))
            total_limit = int(budgets.get("tool_calls_per_request", DEFAULT_BUDGETS["tool_calls_per_request"]))
            counts = self._calls.get(request_id, {})
            over = ((kind, counts.get(kind, 0), limit) if counts.get(kind, 0) >= limit else
                    ("tool_calls_per_request", counts.get("all", 0), total_limit)
                    if counts.get("all", 0) >= total_limit else None)
            if over:
                meter, used, lim = over
                pub("policy.budget.exhausted", {"meter": meter, "used": used, "limit": lim}, "warn")
                what = BUDGET_WORDS.get(meter, "actions")
                pub("tool.denied", {"tool_request_id": tid, "reason": f"{lim} {what} in this job didn't work",
                                    "decided_by": "policy"}, "warn")
                res = ToolResult(False, denied=True, error=f"{lim} {what} in this job didn't work",
                                 summary=f"{cap.name}: {lim} {what} didn't work",
                                 output=f"DENIED: {lim} {what} in this job have failed. Stop trying this way; do the "
                                        "other parts if you can, then tell Ian plainly what didn't work and why.")
                return done(res)

        pub("tool.permission.query", {"tool_request_id": tid, "effect": cap.effect, "scope": scope,
                                      "targets": [{"kind": k, "value": str(v), "effect": e} for k, v, e, _ in targets]})
        d = self.gov.decide(cap.name, [(k, str(v), e) for k, v, e, _ in targets])
        pub("policy.decision", {"tool_request_id": tid, "decision": d.decision, "reason": d.reason, "rule": d.rule,
                                "effect": cap.effect})
        grant_type, decided_by = d.grant_type, "policy"
        if d.decision == "ask":
            answer = self._ask(cap, targets, d, goal, tid, pub, request_id, thread_id, cancel, step_span)
            self.gov.audit.append({"kind": "answer", "tool_request_id": tid, "capability": cap.name, "scope": scope,
                                   "answer": answer, "request_id": request_id})
            if answer in ("once", "always"):
                grant_type, decided_by = answer, "user"
                if answer == "always" and d.offer:
                    self._remember(d.offer, pub)
            else:
                why = {"deny": "Ian said no", "timeout": "no answer within an hour",
                       "cancelled": "the request was stopped"}.get(answer, "not allowed")
                pub("tool.denied", {"tool_request_id": tid, "reason": why,
                                    "decided_by": "policy" if answer == "cancelled" else "user"}, "warn")
                return done(ToolResult(False, denied=True, error=why, summary=f"{cap.name}: {why}",
                                       output=f"DENIED: {why}. Don't retry this. Carry on with the other parts of the job, "
                                              "and tell Ian plainly what you couldn't do."))
        elif d.decision != "allow":
            self.gov.audit.append({"kind": "deny", "tool_request_id": tid, "capability": cap.name, "scope": scope,
                                   "reason": d.reason, "request_id": request_id})
            pub("tool.denied", {"tool_request_id": tid, "reason": d.reason, "decided_by": "policy"}, "warn")
            return done(ToolResult(False, denied=True, error=d.reason, summary=f"{cap.name}: not allowed ({d.reason})",
                                   output=f"DENIED: {d.reason}. Don't retry; tell Ian plainly."))
        pub("tool.permitted", {"tool_request_id": tid, "grant_type": grant_type, "decided_by": decided_by})

        # no unaudited actions: the pre-record must land before execution
        try:
            rec_hash, _prev = self.gov.audit.append({"kind": "tool", "tool_request_id": tid, "capability": cap.name,
                                                     "scope": scope, "decision": "allow", "grant_type": grant_type,
                                                     "request_id": request_id, "source": cap.source})
        except OSError as exc:
            pub("tool.failed", {"tool_request_id": tid, "error_class": "AuditWriteFailed", "message": str(exc)[:200],
                                "retryable": False}, "error")
            return done(ToolResult(False, error="couldn't write the audit record, so I didn't do it"))
        pub("tool.audit", {"tool_request_id": tid, "record_hash": rec_hash})
        pub("tool.started", {"tool_request_id": tid, "executor": cap.executor, "timeout_ms": cap.timeout_ms})
        paths = {key: v for _k, v, _e, key in targets}
        if extra is not None:
            paths["_entry"] = extra
        ctx = ToolCtx(root=self.root, data_dir=self.data_dir, gov=self.gov, tid=tid, paths=paths,
                      progress=lambda note: pub("tool.progress", {"tool_request_id": tid, "note": note[:200]}),
                      services=self.services, request_id=request_id)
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
        summary, output, *rest = box["out"]
        arts = [self.artifacts.put(output, "tool_output")] if self.artifacts is not None and len(output) > 2000 else []
        pub("tool.completed", {"tool_request_id": tid, "ok": True, "duration_ms": ms, "output_summary": summary[:300],
                               "artifacts": [a["hash"] for a in arts], "usage": {"duration_ms": ms},
                               "summary": summary[:140]}, artifacts=arts or None)
        nm = self.services.get("namemap")
        if nm is not None and cap.effect in ("make", "change", "remove") and cap.source == "built in":
            for _k, v, _e, _key in targets:       # what she changed is findable straight away (ADR-0030)
                if _k == "path":
                    try:
                        nm.touch(str(v))
                        nm.touch(str(Path(str(v)).parent))
                    except Exception:  # noqa: BLE001 — the map is a speed-up, never a reason to fail
                        pass
        if cap.name == "fs.undo" and isinstance(extra, dict):
            pub("fs.change.undone", {"change_id": extra["id"], "actor": "ian" if request_id.startswith("ian-") else "truly",
                                     "summary": summary[:140]})
        found = "\n".join(locator.notes) + "\n" if locator is not None and locator.notes else ""
        return done(ToolResult(True, output=found + (output or summary), summary=summary,
                               data=rest[0] if rest else None))

    def _remember(self, offer: dict, pub) -> None:
        """Ian answered "always": the place, app or action is remembered (and shown in the dashboard)."""
        if offer["kind"] == "place":
            self.gov.places.set(offer["path"], offer["level"])
            place, level = offer["path"], offer["level"]
        elif offer["kind"] == "app":
            self.gov.places.allow_app(offer["app"])
            place, level = "app:" + offer["app"], "open"
        else:
            cid, _, action = offer["action"].partition(".")
            self.services["connections"].set_rule(cid, action, "always", actor="ian")
            place, level = "action:" + offer["action"], "always"
        pub("policy.place.changed", {"place": place, "level": level, "actor": "ian",
                                     "summary": f"Ian allowed {level} on {place}"[:140]})
        self.gov.audit.append({"kind": "place", "place": place, "level": level, "actor": "ian"})

    def _ask(self, cap, targets, d, goal, tid, pub, request_id, thread_id, cancel, step_span) -> str:
        prompt = ask_prompt(cap, targets, d, goal)
        options = ["once"] + (["always"] if d.offer else []) + ["deny"]
        always_words = ""
        if d.offer and d.offer["kind"] == "place":
            always_words = f"Yes, and let her {'change things' if d.offer['level'] == 'change' else 'look'} in " \
                           f"{Path(d.offer['path']).name or d.offer['path']} from now on"
        elif d.offer and d.offer["kind"] == "app":
            always_words = f"Yes, and let her open {d.offer['app']} any time"
        elif d.offer:
            always_words = "Yes, and don't ask again for this"
        info = {"prompt": prompt, "spoken": ask_spoken(cap, targets), "capability": cap.name, "scope": scope_text(targets), "effect": cap.effect,
                "options": options, "always_words": always_words, "offer": d.offer,
                "request_id": request_id, "thread_id": thread_id}
        self.asks.open(tid, info)
        pub("tool.confirm.needed", {"tool_request_id": tid, "prompt": prompt})
        self.bus.publish("brain.waiting_for_user", {"request_id": request_id, "question": prompt},
                         request_id=request_id, thread_id=thread_id, span_id=step_span)  # on the step that's waiting
        if self.asker is None:  # nobody to ask (tests, headless): no
            self.asks.wait(tid, 0)
            return "deny"
        self.asker(tid, info)
        # She waits for Ian's answer, then carries on (2026-12-06): an hour, or until he stops her.
        timeout = float(self.gov.policy.get("escalation", {}).get("ask_timeout_s", 3600))
        t = time.monotonic()
        try:
            return self.asks.wait(tid, timeout, cancel)
        finally:
            self.waited_s[request_id] = self.waited_s.get(request_id, 0.0) + time.monotonic() - t


def catalog_for_prompt() -> str:
    """The built-in catalog (no connected apps); the brain uses Actions.catalog_for_prompt()."""
    return "\n".join(f"- {c.name} — {c.description}" for c in BUILT_IN.values() if c.name not in INTERNAL)
