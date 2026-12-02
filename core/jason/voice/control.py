"""How a voice change happens (ADR-0014). One entry point for Jason (through L4 `jason.voice.edit`) and Ian
(the Voice tab), so every change is checked, recorded, versioned when permanent, and visible on the trace."""
from __future__ import annotations

from jason.voice.profile import VoiceRejected, load_baseline, write_baseline


class VoiceControl:
    def __init__(self, rt, bus, hub):
        self.rt, self.bus, self.hub = rt, bus, hub

    def describe(self, request_id: str | None = None) -> dict:
        d = self.rt.describe(request_id)
        d["locked"] = load_baseline(self.rt.root)["locked"]
        return d

    def change(self, scope: str, description: str, *, request_id: str = "", thread_id: str = "main",
               by: str = "jason", reason: str = "") -> str:
        """Returns a one-line summary; raises ToolError (Jason) / VoiceRejected (Ian) with a plain reason."""
        from jason.l4_action import ToolError
        scope = scope if scope in ("always", "session", "reply") else "always"
        try:
            v = self.rt.layers.set(scope, description, request_id=request_id, by=by, reason=reason)
        except VoiceRejected as exc:
            self.bus.publish("persona.voice.rejected", {"scope": scope, "description": description[:300],
                                                        "reason": str(exc), "by": by},
                             request_id=request_id or None, thread_id=thread_id, level="warn")
            if by == "jason":
                raise ToolError(str(exc)) from None
            raise
        now = self.rt.layers.resolve(request_id or None)
        sp = self.rt.speaker(request_id or None) if self.rt.state == "ready" else None
        payload = {"scope": scope, "description": now.description, "by": by, "source": now.source,
                   "version": v.get("version"), "engine": sp.name if sp else "none",
                   "voice": sp.label if sp else "", "approximate": sp.approximate if sp else []}
        self.bus.publish("persona.voice.changed", payload, request_id=request_id or None, thread_id=thread_id)
        self.hub.send(thread_id, {"type": "voice_change", "request_id": request_id, **payload})
        where = {"always": "from now on", "session": "for now", "reply": "for this reply"}[scope]
        approx = f" (CPU voice can't do: {', '.join(payload['approximate'])})" if payload["approximate"] else ""
        return f"Voice changed {where}: {now.description[:120]}{approx}"

    def set_home(self, description: str, *, locked: bool | None = None) -> dict:
        """Ian's home voice (persona/voice.md). Also clears Jason's session override so the change is heard."""
        base = write_baseline(self.rt.root, description, locked=locked)
        self.rt.layers.session = None
        self.bus.publish("persona.voice.chosen", {"engine": "described", "mix": "", "speed": 1.0, "actor": "ian",
                                                  "description": base["description"], "locked": base["locked"]})
        return base
