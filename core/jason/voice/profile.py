"""Jason's voice as words (ADR-0014): a casting note he can rewrite himself.

A voice is a *description* ("a man in his late 30s, low warm baritone, London accent, dry, unhurried").
That one sentence is the prompt for engines that design voices from text (Qwen3-TTS VoiceDesign, GPU). For the
CPU engines it's mapped to the nearest voice they have (Supertonic's five male and five female voices, Kokoro's
British voices), and the dashboard says when that mapping is approximate.

Layers, like the persona (ADR-0007):
  persona/voice.md        Ian's "home" voice and the lock (jason_can_change: yes|no). Ian-owned.
  data/persona/voice/     Jason's living voice: every permanent change he makes, versioned, revertible.
  session / reply         temporary changes ("for now", "just this answer"); never written to disk.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from jason.l0_runtime.ids import utc_now_iso

DEFAULT_DESCRIPTION = ("A woman in her late thirties with a relaxed, mid-low voice, a little dry and unhurried, "
                       "with a hint of amusement")
MAX_CHARS = 300
MAX_PERMANENT_PER_DAY = 20

# Real people can't be imitated (ADR-0008: designed, not cloned from a person). Character types are fine.
_IMITATE = re.compile(
    r"\b(sound(s|ing)?|talk(s|ing)?|speak(s|ing)?|voice[ds]?)\s+(just\s+|exactly\s+)?like\s+(?!a\b|an\b|the\b|some|someone|"
    r"a\s|an\s)[A-Z][a-z]+|\b(impression|impersonation|imitation)\s+of\s+[A-Z]|\bimitate\s+[A-Z]|"
    r"\b(voice|accent)\s+of\s+[A-Z][a-z]+\s+[A-Z][a-z]+|\bclone\b", re.M)

SUPERTONIC_VOICES = {  # sid → name, measured median pitch (ADR-0014 §3)
    0: ("F1", 181), 1: ("F2", 187), 2: ("F3", 162), 3: ("F4", 190), 4: ("F5", 160),
    5: ("M1", 124), 6: ("M2", 90), 7: ("M3", 98), 8: ("M4", 128), 9: ("M5", 84)}
_FEMALE = re.compile(r"\b(woman|female|girl|lady|she|her|feminine|actress)\b", re.I)
_BRITISH = re.compile(r"\b(british|english|london|londoner|uk|cockney|received pronunciation|rp|posh|scottish|scots|"
                      r"irish|welsh|northern english|yorkshire|manchester|liverpool|scouse|brummie|geordie)\b", re.I)
_DEEP = re.compile(r"(?<!mid-)(?<!mid )\b(deep|deeper|low|lower|bass|baritone|gravel+y?|rumbl\w*|husky|gruff|older|old|elderly|"
                   r"weathered|grizzled|booming|resonant)\b", re.I)
_LIGHT = re.compile(r"\b(light|lighter|high|higher|bright|young|younger|youthful|boyish|teen\w*|thin|airy|chirpy)\b",
                    re.I)
_SLOW = re.compile(r"\b(slow|slower|unhurried|relaxed|laid[- ]back|measured|drawl\w*|lazy|calm|sleepy|tired)\b", re.I)
_FAST = re.compile(r"\b(fast|faster|quick|brisk|rapid|energetic|excited|hyper|snappy|urgent)\b", re.I)
_OTHER_ACCENT = re.compile(r"\b(australian|aussie|kiwi|new zealand|south african|southern|texan|cowboy|boston|"
                           r"new york|brooklyn|french|german|russian|italian|spanish|mexican|indian|japanese|"
                           r"jamaican|caribbean|canadian|pirate|robot\w*|alien)\b", re.I)


class VoiceRejected(Exception):
    """A voice change that isn't allowed; the message is plain words Jason can repeat."""


def check_description(desc: str) -> str:
    d = re.sub(r"\s+", " ", (desc or "")).strip().strip('"')
    if not d:
        raise VoiceRejected("the description is empty")
    if len(d) > MAX_CHARS:
        raise VoiceRejected(f"keep it under {MAX_CHARS} characters")
    if _IMITATE.search(d):
        raise VoiceRejected("I don't imitate real people's voices; describe the kind of voice instead")
    if re.search(r"<|>|\{|\}", d):
        raise VoiceRejected("no markup in a voice description")
    return d


@dataclass
class CpuVoice:
    """The nearest thing a CPU engine can do for a description."""
    engine: str                 # supertonic | kokoro
    sid: int = 7                # supertonic voice
    mix: str = ""               # kokoro blend ("bm_george 0.6, bm_lewis 0.4")
    speed: float = 1.0
    approximate: list[str] = field(default_factory=list)   # what the description asked for that this can't do

    @property
    def label(self) -> str:
        if self.engine == "supertonic":
            return f"Supertonic {SUPERTONIC_VOICES[self.sid][0]}"
        return f"Kokoro {self.mix}"


def map_to_cpu(desc: str, *, have_supertonic: bool = True, have_kokoro: bool = True) -> CpuVoice:
    female = bool(_FEMALE.search(desc))
    deep, light = bool(_DEEP.search(desc)), bool(_LIGHT.search(desc))
    speed = 0.93 if _SLOW.search(desc) else 1.07 if _FAST.search(desc) else 1.0
    approx = [m.group(0) for m in _OTHER_ACCENT.finditer(desc)]
    if (_BRITISH.search(desc) and have_kokoro) or not have_supertonic:
        if female:
            mix = "bf_emma 0.6, bf_isabella 0.4" if deep else "bf_alice 0.5, bf_lily 0.5" if light else \
                "bf_emma 0.5, bf_alice 0.5"
        else:
            mix = "bm_george 0.6, bm_lewis 0.4" if deep else "bm_fable 0.6, bm_daniel 0.4" if light else \
                "bm_daniel 0.5, bm_george 0.5"
        if not _BRITISH.search(desc) and not female:
            mix = "am_onyx 0.6, am_michael 0.4" if deep else "am_liam 0.6, am_puck 0.4" if light else \
                "am_michael 0.5, am_fenrir 0.5"
        if re.search(r"\b(scottish|scots|irish|welsh)\b", desc, re.I):
            approx.append("a regional British accent (the CPU voices only do southern English)")
        return CpuVoice("kokoro", mix=mix, speed=speed, approximate=approx)
    if female:
        sid = 4 if deep else 3 if light else 2
    else:
        sid = 9 if deep and re.search(r"\b(older|old|elderly|bass|booming|grizzled)\b", desc, re.I) else \
            6 if deep else 8 if light else 7
    return CpuVoice("supertonic", sid=sid, speed=speed, approximate=approx)


# ---------------------------------------------------------------- Ian's home voice (persona/voice.md)
def voice_md(root: Path) -> Path:
    return Path(root) / "persona" / "voice.md"


def load_baseline(root: Path) -> dict:
    """{"description", "locked", "chosen", plus optional CPU overrides "engine"/"mix"/"speed" from Phase 4a}."""
    f = voice_md(root)
    spec = {"description": DEFAULT_DESCRIPTION, "locked": False, "chosen": False}
    if not f.exists():
        return spec
    text = f.read_text(encoding="utf-8")
    for key in ("description", "engine", "mix", "speed", "jason_can_change"):
        m = re.search(rf"^{key}:\s*(.+)$", text, re.M)
        if m:
            spec[key] = m.group(1).strip()
    spec["locked"] = str(spec.pop("jason_can_change", "yes")).lower() in ("no", "false", "off")
    try:
        spec["description"] = check_description(spec["description"])
    except VoiceRejected:
        spec["description"] = DEFAULT_DESCRIPTION
    spec["chosen"] = True
    return spec


def write_baseline(root: Path, description: str, *, locked: bool | None = None, extra: dict | None = None) -> dict:
    old = load_baseline(root)
    desc = check_description(description)
    locked = old["locked"] if locked is None else locked
    lines = [f"description: {desc}", f"jason_can_change: {'no' if locked else 'yes'}"]
    for k in ("engine", "mix", "speed"):
        v = (extra or {}).get(k, old.get(k) if old.get("chosen") else None)
        if v not in (None, ""):
            lines.append(f"{k}: {v}")
    f = voice_md(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"""# Truly's voice

Ian's file (ADR-0008, ADR-0014). Last set {date.today().isoformat()} from the dashboard's Voice tab, or edit by hand.

{chr(10).join(lines)}

- **description** is Truly's home voice, written like a casting note. Engines that design voices from text use it
  directly; the CPU engines use the nearest voice they have.
- **jason_can_change**: `yes` lets Truly change her own voice (each change is versioned and revertible in the Voice
  tab); `no` locks her to this description.
- **engine / mix / speed** (optional) pin a CPU voice instead of letting it follow the description.
""", encoding="utf-8")
    return load_baseline(root)


# ---------------------------------------------------------------- Jason's living voice (versioned)
class VoiceStore:
    """Permanent voice changes, newest last. Version 0 is "Ian's home voice" (no entry)."""

    def __init__(self, root: Path, data_dir: Path):
        self.root = Path(root)
        self.dir = Path(data_dir) / "persona" / "voice"
        self.file = self.dir / "versions.json"
        self._lock = threading.Lock()
        try:
            self.versions: list[dict] = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else []
        except (OSError, ValueError):
            self.versions = []

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.versions, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.file)

    @property
    def current(self) -> dict | None:
        """The active living version, or None when Jason is in Ian's home voice."""
        with self._lock:
            return dict(self.versions[-1]) if self.versions and self.versions[-1].get("description") else None

    def description(self) -> str:
        cur = self.current
        return cur["description"] if cur else load_baseline(self.root)["description"]

    def changes_today(self) -> int:
        today = date.today().isoformat()
        return sum(1 for v in self.versions if v.get("by") == "jason" and v.get("at", "").startswith(today))

    def apply(self, description: str, *, by: str, reason: str = "", request_id: str = "") -> dict:
        """by: jason | ian. "default" (or "home") returns to Ian's home voice."""
        base = load_baseline(self.root)
        if by == "jason" and base["locked"]:
            raise VoiceRejected("Ian has locked my voice; he can unlock it in the Voice tab")
        home = description.strip().lower() in ("default", "home", "usual", "my usual voice", "reset")
        desc = "" if home else check_description(description)
        if by == "jason" and self.changes_today() >= MAX_PERMANENT_PER_DAY:
            raise VoiceRejected(f"I've already changed my voice {MAX_PERMANENT_PER_DAY} times today")
        with self._lock:
            v = {"version": len(self.versions) + 1, "description": desc, "by": by, "at": utc_now_iso(),
                 "reason": reason[:200], "request_id": request_id}
            self.versions.append(v)
            self._save()
            return dict(v)

    def revert(self, version: int, *, by: str = "ian") -> dict:
        """Make an earlier version current again (0 = Ian's home voice). History is never rewritten."""
        if version == 0:
            return self.apply("default", by=by, reason="revert to home voice")
        with self._lock:
            old = next((v for v in self.versions if v["version"] == version), None)
        if not old:
            raise VoiceRejected(f"there's no voice version {version}")
        return self.apply(old["description"] or "default", by=by, reason=f"revert to version {version}")

    def history(self, n: int = 30) -> list[dict]:
        with self._lock:
            return [dict(v) for v in self.versions[-n:]][::-1]


@dataclass
class VoiceState:
    """What the voice is right now, after every layer (reply > session > living > home)."""
    description: str
    source: str                 # reply | session | living | home
    cpu: CpuVoice | None = None


class VoiceLayers:
    """Resolves the current voice. Session changes live in memory; reply changes are per request."""

    def __init__(self, store: VoiceStore):
        self.store = store
        self.session: str | None = None
        self.reply: dict[str, str] = {}
        self._t = time.monotonic()

    def resolve(self, request_id: str | None = None) -> VoiceState:
        if request_id and request_id in self.reply:
            return VoiceState(self.reply[request_id], "reply")
        if self.session:
            return VoiceState(self.session, "session")
        cur = self.store.current
        if cur:
            return VoiceState(cur["description"], "living")
        return VoiceState(load_baseline(self.store.root)["description"], "home")

    def set(self, scope: str, description: str, *, request_id: str = "", by: str = "jason", reason: str = "") -> dict:
        base = load_baseline(self.store.root)
        if by == "jason" and base["locked"]:
            raise VoiceRejected("Ian has locked my voice; he can unlock it in the Voice tab")
        home = description.strip().lower() in ("default", "home", "usual", "my usual voice", "reset")
        if scope == "always":
            self.session = None
            return self.store.apply(description, by=by, reason=reason, request_id=request_id)
        desc = None if home else check_description(description)
        if scope == "session":
            self.session = desc
        else:  # reply
            if desc is None:
                self.reply.pop(request_id, None)
            else:
                self.reply[request_id] = desc
                if len(self.reply) > 30:
                    self.reply.pop(next(iter(self.reply)))
        return {"scope": scope, "description": desc or "", "by": by}
