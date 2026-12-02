"""L6 LiveState (L6 §4): what Jason is doing right now, rebuilt purely from events."""
from __future__ import annotations

import threading
import time

from .store import parse_ts

LAYERS = ["L0", "L1", "L2", "L3", "L4", "L5", "L6", "L7"]
LAYER_NAMES = {"L0": "Runtime", "L1": "Perception", "L2": "Memory", "L3": "Process brain",
               "L4": "Action & tools", "L5": "Expression & voice", "L6": "Observability", "L7": "Governance"}

STAGE_OF = [  # (event type prefix, stage label)
    ("percept.", "perceive"), ("memory.recall", "recall"), ("memory.store", "recall"),
    ("brain.route", "route"), ("brain.plan", "plan"), ("brain.step", "reason"),
    ("tool.", "act"), ("policy.decision", "act"), ("brain.waiting_for_user", "waiting for you"),
    ("brain.resumed", "act"), ("brain.draft", "draft"), ("brain.critique", "critique"),
    ("voice.", "express"), ("brain.commit", "commit"), ("memory.write", "remember"), ("persona.", "persona"),
]


def stage_for(t: str) -> str | None:
    for prefix, label in STAGE_OF:
        if t.startswith(prefix):
            return label
    return None


class LiveState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.layers = {l: {"name": LAYER_NAMES[l], "health": "idle", "last_event_at": None, "events": 0,
                           "warn_at": 0.0, "error_at": 0.0} for l in LAYERS}
        self.components: dict[str, dict] = {}
        self.active: dict[str, dict] = {}
        self.pending_confirmations: dict[str, dict] = {}
        self.hardware: dict = {}
        self.config: dict = {}
        self.boot: dict = {}
        self.egress_blocked = 0
        self.disk_low: dict | None = None
        self.data_usage: dict | None = None
        self.policy: dict = {}
        self.persona_version = 1
        self.ingest: dict = {}
        self.errors: list[str] = []
        self.models: dict[str, dict] = {}
        self.core_up_at: str | None = None
        self.core_down = False

    def note_error(self, msg: str) -> None:
        with self._lock:
            self.errors = (self.errors + [msg])[-20:]

    def apply(self, e: dict, replay: bool = False) -> bool:
        """Returns True if this event opened a new active request."""
        t, p, layer = e["type"], e.get("payload") or {}, e.get("layer")
        now = parse_ts(e["ts"]) / 1000.0
        opened = False
        with self._lock:
            L = self.layers.get(layer)
            if L:
                L["last_event_at"] = e["ts"]
                L["events"] += 1
                if e.get("level") == "warn":
                    L["warn_at"] = now
                if e.get("level") == "error":
                    L["error_at"] = now
            if t == "runtime.boot.started":
                self.core_up_at, self.core_down = e["ts"], False
                self.active.clear()
                self.models.clear()
                self.pending_confirmations.clear()
            elif t == "runtime.shutdown.completed":
                self.core_down = True
                self.active.clear()
            elif t == "runtime.boot.completed":
                self.boot = p
            elif t == "runtime.model.loaded":
                self.models[p["role"]] = {"state": "ready", "model": p.get("model"), "device": p.get("device"),
                                          "load_ms": p.get("duration_ms"), "at": e["ts"]}
            elif t == "runtime.model.unhealthy":
                self.models[p["role"]] = {**self.models.get(p["role"], {}), "state": "unhealthy", "model": p.get("model"),
                                          "reason": p.get("reason"), "at": e["ts"]}
            elif t == "runtime.model.restarted":
                self.models[p["role"]] = {**self.models.get(p["role"], {}), "state": "restarting", "at": e["ts"]}
            elif t == "runtime.hardware.profiled":
                self.hardware = p
            elif t == "runtime.config.loaded":
                self.config = p.get("redacted_summary", {})
            elif t == "runtime.component.healthy":
                self.components[p["component"]] = {"health": "ok", "at": e["ts"]}
            elif t == "runtime.component.unhealthy":
                self.components[p["component"]] = {"health": "unhealthy", "reason": p.get("reason"), "at": e["ts"]}
            elif t == "runtime.egress.blocked":
                self.egress_blocked += 1
            elif t == "runtime.disk.low":
                self.disk_low = p
            elif t == "observe.data.usage":
                self.data_usage = {k: p.get(k) for k in ("used_bytes", "cap_bytes", "pct")}
            elif t == "policy.loaded":
                self.policy = p
            elif t == "persona.edit.applied":
                self.persona_version = int(p.get("version", self.persona_version))
            elif t == "tool.confirm.needed":
                self.pending_confirmations[p["tool_request_id"]] = {"prompt": p.get("prompt"), "since": e["ts"],
                                                                    "request_id": e.get("request_id")}
            elif t in ("tool.permitted", "tool.denied"):
                self.pending_confirmations.pop(p.get("tool_request_id"), None)

            rid = e.get("request_id")
            if rid and layer != "L6":
                st = stage_for(t)
                if t in ("brain.commit", "brain.cancelled"):
                    self.active.pop(rid, None)
                elif st:
                    a = self.active.get(rid)
                    if a is None and t.startswith(("percept.", "brain.request")):
                        a = self.active[rid] = {"request_id": rid, "since": e["ts"], "stage": st, "path": None,
                                                "percept": "", "stage_since": e["ts"]}
                        opened = not replay
                    if a is not None:
                        if a["stage"] != st:
                            a["stage"], a["stage_since"] = st, e["ts"]
                        if t == "percept.normalized":
                            a["percept"] = p.get("percept_summary", "")
                        if t == "brain.route.decided":
                            a["path"] = p.get("path")
                        if t == "brain.route.escalated":
                            a["path"] = "deliberate"
        return opened

    def closed_trace(self, e: dict) -> dict | None:
        if e["type"] == "brain.commit":
            p = e["payload"]
            return {"request_id": e["request_id"], "outcome": "committed", "total_ms": p.get("total_duration_ms", 0)}
        if e["type"] == "brain.cancelled":
            return {"request_id": e["request_id"], "outcome": "cancelled", "total_ms": 0}
        return None

    def snapshot(self) -> dict:
        now = time.time()
        with self._lock:
            layers = {}
            for k, L in self.layers.items():
                health = "idle"
                if L["last_event_at"]:
                    age = now - parse_ts(L["last_event_at"]) / 1000.0
                    health = "ok" if age < 120 else "idle"
                if now - L["warn_at"] < 60:
                    health = "warn"
                if now - L["error_at"] < 60:
                    health = "error"
                layers[k] = {"name": L["name"], "health": health, "last_event_at": L["last_event_at"],
                             "events": L["events"]}
            if any(c["health"] == "unhealthy" for c in self.components.values()):
                layers["L0"]["health"] = "error"
            if self.core_down:
                for k in layers:
                    if k != "L6":
                        layers[k]["health"] = "down"
            return {
                "layers": layers,
                "components": self.components,
                "active_requests": sorted(self.active.values(), key=lambda a: a["since"]),
                "pending_confirmations": [{"tool_request_id": k, **v} for k, v in self.pending_confirmations.items()],
                "hardware": self.hardware,
                "config": self.config,
                "boot": self.boot,
                "policy": self.policy,
                "persona_version": self.persona_version,
                "egress_blocked": self.egress_blocked,
                "disk_low": self.disk_low,
                "data_usage": self.data_usage,
                "ingest": self.ingest,
                "core_up_at": self.core_up_at,
                "core_down": self.core_down,
                "models": self.models,
                "brain": self.boot.get("brain"),
                "missing": self.boot.get("missing", []),
                "errors": self.errors[-5:],
            }
