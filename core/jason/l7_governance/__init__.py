"""L7 Governance (L7 spec; ADR-0017): policy snapshot, places, permission decisions, hash-chained audit log.

Permissions are about *places* (permissions-model.md v2): a place is a folder or drive with a level,
off / look / change. The most specific place that covers a path decides. Anything outside every place,
and anything that removes something, asks Ian first.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path

from jason.l0_runtime.ids import utc_now_iso


def load_policy(root: Path) -> dict:
    path = Path(root) / "config" / "policy.toml"
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    data["_hash"] = "sha256:" + hashlib.sha256(raw).hexdigest()
    return data


LEVELS = ("off", "look", "change")
EFFECTS = ("look", "make", "change", "remove")   # what an action does (ADR-0017 §2)


@dataclass
class Decision:
    decision: str              # allow | deny | ask
    rule: str                  # which step of the procedure fired
    reason: str                # plain words
    grant_type: str = "place"  # place | built_in | connection | always | once
    offer: dict | None = None  # what answering "always" would add (None: "always" isn't offered)


def canon(path: str | Path, root: Path | None = None) -> str:
    """Real absolute path with forward slashes: links resolved (so they can't escape a scope), ~ expanded.
    Relative paths are relative to Ian's home folder (ADR-0011 §2)."""
    raw = str(path).strip()
    if raw.replace("\\", "/").startswith("//"):
        return raw.replace("\\", "/")   # never resolve a network path: resolving it would reach the network
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.home() / p
    try:
        p = p.resolve(strict=False)
    except OSError:
        p = p.absolute()
    return str(p).replace("\\", "/")


def odd_path(path: str) -> str | None:
    """Windows path forms that slip past glob rules (ADR-0013 §5). Returns why it's refused, or None.

    - network paths (//server/share, \\\\?\\UNC\\…) make Windows talk SMB to another machine, outside the
      socket-level offline guard (ADR-0009);
    - device paths (//./, //?/) bypass normal path parsing;
    - NTFS alternate data streams (file.txt:stream, .env::$DATA) name a file's contents under another name,
      so ".env::$DATA" would get past a "**/.env" deny rule.
    """
    s = str(path).replace("\\", "/")
    if s.startswith("//"):
        return "network and device paths aren't allowed (Truly is offline)"
    tail = s[2:] if len(s) > 1 and s[1] == ":" else s
    if ":" in tail:
        return "paths with ':' after the drive (alternate data streams) aren't allowed"
    return None


def expand_pattern(pat: str, root: Path) -> str:
    pat = pat.replace("{jason}", str(Path(root).resolve()).replace("\\", "/"))
    if pat.startswith("~"):
        pat = str(Path.home()).replace("\\", "/") + pat[1:]
    return pat.replace("\\", "/")


def path_matches(path: str, patterns: list[str], root: Path) -> bool:
    """Case-insensitive glob match; 'X/**' also matches the folder X itself."""
    s = path.replace("\\", "/").lower().rstrip("/")
    for pat in patterns:
        pp = expand_pattern(pat, root).lower()
        if fnmatch.fnmatch(s, pp) or fnmatch.fnmatch(s + "/", pp) or fnmatch.fnmatch(s + "/x", pp):
            return True
    return False


def _norm(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower() or "/"


def covers(place: str, path: str) -> bool:
    """A place covers itself and everything under it (case-insensitive, like Windows)."""
    pl, pa = _norm(place), _norm(path)
    if pl.endswith(":"):              # a drive root, "e:"
        return pa == pl or pa.startswith(pl + "/")
    return pa == pl or pa.startswith(pl.rstrip("/") + "/")


class Places:
    """Where Truly may work (ADR-0017 §1). Defaults come from policy.toml [places]; Ian's changes live in
    data/places.json as a list of {path, level} that override the defaults for the same path, plus app names
    she may open without asking. The most specific place covering a path decides its level."""

    def __init__(self, path: Path, defaults: dict, root: Path):
        self.path = Path(path)
        self.root = Path(root)
        self._lock = threading.Lock()
        self.defaults: list[dict] = []
        for level in ("look", "change", "off"):
            for raw in defaults.get(level, []):
                self.defaults.append({"path": canon(expand_pattern(raw, root)), "level": level, "by": "default"})
        self.default_apps = [a.lower() for a in defaults.get("apps", [])]
        self.mine: list[dict] = []
        self.apps: list[str] = []
        self.programs: list[dict] = []   # programs Ian said she may start any time: {path, sha256} (ADR-0031)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            self.mine = [p for p in data.get("places", []) if p.get("level") in LEVELS and p.get("path")]
            self.apps = [str(a).lower() for a in data.get("apps", [])]
            self.programs = [p for p in data.get("programs", []) if isinstance(p, dict) and p.get("path")]
        except (OSError, ValueError, AttributeError):
            self.mine, self.apps, self.programs = [], [], []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"places": self.mine, "apps": self.apps, "programs": self.programs}, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    def listing(self) -> list[dict]:
        """Every place in effect, Ian's choices winning over defaults for the same folder."""
        with self._lock:
            mine = {_norm(p["path"]): p for p in self.mine}
            out = [dict(p) for p in self.defaults if _norm(p["path"]) not in mine]
            out += [dict(p, by="ian") for p in self.mine]
        return sorted(out, key=lambda p: _norm(p["path"]))

    def level_of(self, path: str) -> tuple[str | None, str | None]:
        """(level, the place that decided it), or (None, None) when no place covers the path."""
        best = None
        for p in self.listing():
            if covers(p["path"], path) and (best is None or len(_norm(p["path"])) > len(_norm(best["path"]))):
                best = p
        return (best["level"], best["path"]) if best else (None, None)

    def set(self, path: str, level: str) -> dict:
        """Ian sets a folder's level (or removes his own entry with level 'none'). Returns the entry."""
        if level not in LEVELS + ("none",):
            raise ValueError(f"level must be one of {', '.join(LEVELS)} or none")
        path = canon(path, self.root)
        with self._lock:
            self.mine = [p for p in self.mine if _norm(p["path"]) != _norm(path)]
            entry = {"path": path, "level": level, "at": utc_now_iso()}
            if level != "none":
                self.mine.append(entry)
            self._save()
        return entry

    def program_allowed(self, path: str, sha256: str) -> bool:
        """Ian said Always to this exact program file (same path, same contents)."""
        return any(_norm(p["path"]) == _norm(path) and p.get("sha256") == sha256 for p in self.programs)

    def allow_program(self, path: str, sha256: str, allowed: bool = True) -> None:
        with self._lock:
            self.programs = [p for p in self.programs if _norm(p["path"]) != _norm(path)]
            if allowed:
                self.programs.append({"path": path, "sha256": sha256, "at": utc_now_iso()})
            self._save()

    def app_allowed(self, name: str) -> bool:
        return name.lower() in set(self.default_apps) | set(self.apps)

    def allow_app(self, name: str, allowed: bool = True) -> None:
        with self._lock:
            self.apps = [a for a in self.apps if a != name.lower()] + ([name.lower()] if allowed else [])
            self._save()

    def app_listing(self) -> list[dict]:
        return [{"app": a, "by": "default"} for a in self.default_apps] + \
            [{"app": a, "by": "ian"} for a in self.apps if a not in self.default_apps]


class Governance:
    def __init__(self, root: Path, data_dir: Path, policy: dict | None = None):
        self.root = Path(root)
        self.policy = policy or load_policy(root)
        self.kill_file = Path(data_dir) / "KILL"
        self.audit = AuditLog(Path(data_dir) / "audit" / "audit.ndjson")
        self.places = Places(Path(data_dir) / "places.json", self.policy.get("places", {}), self.root)
        self.connections = None   # set by the host: jason.connections.Connections (ADR-0018)

    def bound(self, key: str, default):
        b = self.policy.get("bounds", {})
        return b.get(key, default)

    def killed(self) -> bool:
        return self.kill_file.exists()

    def off_limits(self, path: str) -> bool:
        return path_matches(path, list(self.policy.get("places", {}).get("off_limits", [])), self.root)

    def protected(self, path: str) -> bool:
        """Folders that can never be moved, renamed or removed themselves (what's inside them can)."""
        pats = list(self.policy.get("places", {}).get("protected", []))
        s = _norm(path)
        return any(_norm(canon(expand_pattern(p, self.root))) == s if "*" not in p and "?" not in p
                   else path_matches(path, [p], self.root) for p in pats)

    def own_folder_locked(self, path: str) -> bool:
        """Truly's own folder is look-only to her tools (non-negotiable 7, ADR-0017 §1; no workspace since ADR-0025).
        No place Ian adds can change this: otherwise she could edit her code, policy or persona around the gate."""
        root = canon(self.root)
        return covers(root, path)

    def readable(self, path: str) -> bool:
        """For listings and searches: may this path be shown without asking? (no off-limits, inside a look place)"""
        if odd_path(path) or self.off_limits(path):
            return False
        level, _ = self.places.level_of(path)
        return level in ("look", "change")

    def decide(self, capability: str, targets: list[tuple[str, str, str]]) -> Decision:
        """permissions-model.md §3. targets: (kind, value, effect), kind = path | app | connection.

        Every target must pass; the first refusal wins, then the first 'ask'."""
        if self.killed():
            return Decision("deny", "1 kill switch", "Truly is halted")
        if not targets:
            return Decision("allow", "2 built in", "acts only on Truly's own things", "built_in")
        asks: list[Decision] = []
        for kind, value, effect in targets:
            d = self._one(capability, effect, kind, value)
            if d.decision == "deny":
                return d
            if d.decision == "ask":
                asks.append(d)
        if asks:
            first = asks[0]
            if len(asks) > 1:   # "always" would have to cover several places: only offer it if they're the same offer
                if any(a.offer != first.offer for a in asks[1:]):
                    first.offer = None
            return first
        if targets[0][0] == "connection":
            return Decision("allow", "6 app is on", "the app is on", "connection")
        return Decision("allow", "6 inside a place", "inside a place she may use", "place")

    def _one(self, capability: str, effect: str, kind: str, value: str) -> Decision:
        if kind == "app":
            if self.places.app_allowed(value):
                return Decision("allow", "6 app allowed", f"{value} is on the apps list")
            return Decision("ask", "8 ask", f"{value} isn't on the apps she may open",
                            offer={"kind": "app", "app": value})
        if kind == "program":                 # "<path>|<sha256>" of a program to start (ADR-0031)
            path, _, sha = value.partition("|")
            if odd_path(path) or self.off_limits(path):
                return Decision("deny", "3 off limits", f"{path} is off limits")
            if self.own_folder_locked(path):
                return Decision("deny", "4 her own folder", "she never starts programs from her own folder")
            if self.places.program_allowed(path, sha):
                return Decision("allow", "6 program allowed", f"Ian lets her start {Path(path).name}")
            known = any(_norm(p["path"]) == _norm(path) for p in self.places.programs)
            why = (f"{Path(path).name} has changed since Ian allowed it" if known
                   else f"starting {Path(path).name} needs Ian's yes")
            return Decision("ask", "8 ask", why, offer={"kind": "program", "path": path, "sha256": sha})
        if kind == "connection":
            if self.connections is None:
                return Decision("deny", "3 connection", "app connections aren't running")
            verdict, why, can_always = self.connections.permission(value, effect)
            if verdict == "ask":
                return Decision("ask", "8 ask", why, offer={"kind": "action", "action": value} if can_always else None)
            return Decision(verdict, "3 connection" if verdict == "deny" else "6 app is on", why, "connection")
        # a path
        odd = odd_path(value)
        if odd:
            return Decision("deny", "3 off limits", odd)
        if self.off_limits(value):
            return Decision("deny", "3 off limits", f"{value} is off limits")
        writes = effect in ("make", "change", "remove")
        if writes and self.own_folder_locked(value):
            return Decision("deny", "4 her own folder", "Truly's own folder is look-only")
        if effect in ("change", "remove") and self.protected(value):
            return Decision("deny", "4 protected", f"{value} is a main folder; it can't be moved, renamed or removed")
        level, place = self.places.level_of(value)
        if level == "off":
            return Decision("deny", "5 place is off", f"Ian turned off {place}")
        need = "look" if effect == "look" else "change"
        if effect == "remove":
            return Decision("ask", "7 removing asks", "removing something always asks first")
        if level == "change" or (need == "look" and level == "look"):
            return Decision("allow", "6 inside a place", f"inside {place} ({level})")
        p = Path(value)
        folder = value if p.is_dir() else str(p.parent).replace("\\", "/")   # "always" covers the folder
        where = f"in {place}, which is look-only" if level == "look" else "outside the places she may use"
        return Decision("ask", "8 ask", f"{value} is {where}", offer={"kind": "place", "path": folder, "level": need})


class AuditLog:
    """Append-only, each record carries the previous record's hash (tamper-evident)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._prev = self._last_hash()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "sha256:" + "0" * 64
        last = ""
        with open(self.path, "rb") as fh:
            for line in fh:
                if line.strip():
                    last = line
        return json.loads(last)["hash"] if last else "sha256:" + "0" * 64

    def append(self, record: dict) -> tuple[str, str]:
        with self._lock:
            body = {"at": utc_now_iso(), "prev": self._prev, **record}
            digest = "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
            body["hash"] = digest
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(body, ensure_ascii=False) + "\n")
            prev, self._prev = self._prev, digest
            return digest, prev

    def tail(self, n: int = 40) -> list[dict]:
        """The newest n records, newest first (reads only the end of the file)."""
        if not self.path.exists():
            return []
        with open(self.path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 256 * 1024))
            lines = fh.read().splitlines()
        if size > 256 * 1024:
            lines = lines[1:]  # first line may be partial
        out = []
        for line in reversed(lines):
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
            if len(out) >= n:
                break
        return out

    def verify(self) -> bool:
        prev = "sha256:" + "0" * 64
        if not self.path.exists():
            return True
        for line in self.path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            h = rec.pop("hash")
            if rec["prev"] != prev:
                return False
            if "sha256:" + hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest() != h:
                return False
            prev = h
        return True
