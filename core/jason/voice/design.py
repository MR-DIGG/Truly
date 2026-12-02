"""Designing Jason's voice in the dashboard's Voice tab (ADR-0014, which replaces ADR-0012's mix picker).

A voice is a casting note: one or two sentences describing who's talking. Ian writes the home voice
(persona/voice.md) and decides whether Jason may change it; Jason changes his own through `jason.voice.edit`.
Previews here render any description on the GPU voice when it's running, or the nearest CPU voice otherwise, so
Ian hears exactly what Jason would sound like.
"""
from __future__ import annotations

import threading

from jason.voice import wav_bytes
from jason.voice.profile import DEFAULT_DESCRIPTION, check_description, load_baseline

SAMPLE = ("Morning. I went through the folder while you were out: three drafts, one of them actually finished. "
          "Want the short version, or the honest one?")

# Starting points. Character types, never real people (ADR-0008). Ian and Truly can write anything else.
PRESETS = [
    {"id": "home", "name": "Truly (default)", "description": DEFAULT_DESCRIPTION},
    {"id": "london", "name": "London, dry",
     "description": "A woman in her late thirties, relaxed mid-low voice, London accent, dry and unhurried"},
    {"id": "late-night", "name": "Late-night radio",
     "description": "A woman in her forties with a low, warm, slightly husky voice, close to the microphone, "
                    "slow and easy, like a late-night radio host"},
    {"id": "bright", "name": "Quick and bright",
     "description": "A woman in her late twenties, clear bright voice, quick and energetic, friendly American accent"},
    {"id": "butler", "name": "Formal butler",
     "description": "An older Englishman, crisp received pronunciation, precise and composed, faintly amused"},
    {"id": "storyteller", "name": "Storyteller",
     "description": "A man in his fifties, rich low baritone, textured and warm, takes his time like he's "
                    "telling a story by a fire"},
    {"id": "southern", "name": "Southern drawl",
     "description": "A laid-back woman in her thirties with a gentle Southern American drawl, warm and easygoing"},
    {"id": "noir", "name": "Noir narrator",
     "description": "A gravelly, low male voice, world-weary and deadpan, like a 1940s detective narrating"},
    {"id": "man-warm", "name": "Warm, male",
     "description": "A man in his late thirties with a relaxed, mid-low voice, a little dry and unhurried"},
]


class Designer:
    """Previews for the Voice tab, plus the home-voice and lock controls (all Ian's)."""

    def __init__(self, rt, ctl):
        self.rt, self.ctl = rt, ctl
        self._lock = threading.Lock()   # one preview at a time; they share engines with the live voice

    def preview(self, description: str, *, prefer: str = "auto", text: str | None = None) -> tuple[bytes, dict]:
        desc = check_description(description or DEFAULT_DESCRIPTION)
        sp = self.rt.speaker(description=desc, prefer=prefer if prefer in ("auto", "gpu", "cpu") else "auto")
        instruct = f"{desc}. Delivery: natural, conversational."
        with self._lock:
            samples = sp.synth((text or SAMPLE)[:400], 1.0, instruct)
        return wav_bytes(samples, sp.rate), {"engine": sp.name, "voice": sp.label, "approximate": sp.approximate}

    def set_home(self, description: str) -> dict:
        return self.ctl.set_home(description)

    def set_lock(self, locked: bool) -> dict:
        base = load_baseline(self.rt.root)
        out = self.ctl.set_home(base["description"], locked=bool(locked))
        self.ctl.bus.publish("persona.voice.locked", {"locked": out["locked"], "by": "ian"})
        return out

    def revert(self, version: int) -> dict:
        v = self.rt.store.revert(int(version), by="ian")
        self.rt.layers.session = None
        self.ctl.bus.publish("persona.voice.reverted", {"to_version": int(version), "by": "ian",
                                                        "description": v.get("description", "")})
        return v

    def profile(self) -> dict:
        base = load_baseline(self.rt.root)
        return {"home": base["description"], "locked": base["locked"], "presets": PRESETS, "sample": SAMPLE,
                "current": self.ctl.describe(), "history": self.rt.store.history(30)}
