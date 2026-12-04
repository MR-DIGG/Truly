"""L7 Governance (L7 spec), Phase 2 scope: policy snapshot, permission decisions, hash-chained audit log.

The decision procedure follows permissions-model.md §3. Phase 2 has exactly one capability
(jason.persona.edit, tier 2), so most of the procedure is exercised by tests rather than by use.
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


# ADR-0017 §1: look-only access to every local drive, unless policy.toml says otherwise ("read = []" turns it off).
DEFAULT_READ = ["?:/**"]


@dataclass
class Decision:
    decision: str        # allow | deny | ask
    rule: str
    reason: str
    tier_granted: int
    grant_type: str | None = None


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
    if len(s) > 1 and s[1] == ":" and drive_type(s[0]) == "network":
        return f"{s[0].upper()}: is a network drive, and Truly is offline"   # ADR-0017 §2
    return None


_DRIVE_TYPES = {0: "unknown", 1: "none", 2: "removable", 3: "fixed", 4: "network", 5: "cd", 6: "ramdisk"}


def drive_type(letter: str) -> str:
    """What kind of drive a letter is (Windows); "fixed" elsewhere, so tests and non-Windows behave like a local disk.
    GetDriveTypeW only reads the drive table: it never touches the drive or the network."""
    import os
    if os.name != "nt" or not letter.isalpha():
        return "fixed"
    import ctypes
    code = ctypes.windll.kernel32.GetDriveTypeW(f"{letter.upper()}:\\")
    return _DRIVE_TYPES.get(int(code), "unknown")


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


class Grants:
    """Permission grants (permissions-model.md §3 steps 6-8). Standing grants persist in data/grants.json;
    session grants last until restart; once grants are consumed on use. Exact (capability, scope) match."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.session: list[dict] = []
        self.once: list[dict] = []
        try:
            self.standing: list[dict] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []
        except (OSError, ValueError):
            self.standing = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.standing, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _key(capability: str, scope: str) -> tuple[str, str]:
        return capability, scope.replace("\\", "/").lower()

    def add(self, grant_type: str, capability: str, scope: str) -> dict:
        g = {"capability": capability, "scope": scope, "grant_type": grant_type, "at": utc_now_iso()}
        with self._lock:
            if grant_type == "standing":
                if not any(self._key(x["capability"], x["scope"]) == self._key(capability, scope) for x in self.standing):
                    self.standing.append(g)
                    self._save()
            elif grant_type == "session":
                self.session.append(g)
            else:
                self.once.append(g)
        return g

    def revoke(self, capability: str, scope: str) -> bool:
        k = self._key(capability, scope)
        with self._lock:
            before = len(self.standing) + len(self.session)
            self.standing = [g for g in self.standing if self._key(g["capability"], g["scope"]) != k]
            self.session = [g for g in self.session if self._key(g["capability"], g["scope"]) != k]
            self._save()
            return len(self.standing) + len(self.session) < before

    def match(self, capability: str, scope: str, tier: int) -> str | None:
        k = self._key(capability, scope)
        with self._lock:
            if tier < 4 and any(self._key(g["capability"], g["scope"]) == k for g in self.standing):
                return "standing"
            if any(self._key(g["capability"], g["scope"]) == k for g in self.session):
                return "session"
            for g in self.once:
                if self._key(g["capability"], g["scope"]) == k:
                    self.once.remove(g)
                    return "once"
        return None

    def listing(self) -> list[dict]:
        with self._lock:
            return [dict(g) for g in self.standing + self.session]


class Governance:
    def __init__(self, root: Path, data_dir: Path, policy: dict | None = None):
        self.root = Path(root)
        self.policy = policy or load_policy(root)
        self.kill_file = Path(data_dir) / "KILL"
        self.audit = AuditLog(Path(data_dir) / "audit" / "audit.ndjson")
        self.grants = Grants(Path(data_dir) / "grants.json")

    def bound(self, key: str, default):
        b = self.policy.get("bounds", {})
        return b.get(key, default)

    def killed(self) -> bool:
        return self.kill_file.exists()

    def _paths(self, key: str) -> list[str]:
        paths = self.policy.get("scopes", {}).get("paths", {})
        if key == "read" and "read" not in paths:
            return list(DEFAULT_READ)   # policies written before ADR-0017 have no read line: Ian asked for this
        return list(paths.get(key, []))

    def path_allowed(self, path: str, *, write: bool) -> tuple[bool, str]:
        """For the sandbox and executors: may this canonical path be read (or written) without asking?"""
        if path_matches(path, self._paths("deny"), self.root):
            return False, "on the deny list"
        if write and path_matches(path, self._paths("deny_write"), self.root) and \
                not path_matches(path, self._paths("writable"), self.root):
            return False, "read-only to Truly's tools"
        if not write and path_matches(path, self._paths("read"), self.root):
            return True, "in a read-only folder"
        return path_matches(path, self._paths("allow"), self.root), "in an allowed folder"

    def decide(self, capability: str, scope: str, tier: int, side_effects: str) -> Decision:
        """permissions-model.md §3, in order."""
        if self.killed():
            return Decision("deny", "step 1: kill switch", "Truly is halted", 0)
        is_path = "/" in scope or "\\" in scope or ":" in scope
        is_internal = capability.startswith("jason.") or capability.startswith("clock.") or capability == "proc.run_script"
        if is_path and not is_internal:
            odd = odd_path(scope)
            if odd:
                return Decision("deny", "step 2: scope denied", odd, 0)
            if path_matches(scope, self._paths("deny"), self.root):
                return Decision("deny", "step 2: scope denied", f"{scope} is on the deny list", 0)
            if capability == "fs.move_to_trash":
                if path_matches(scope, self._paths("protected"), self.root):
                    return Decision("deny", "step 2: protected folder",
                                    f"{scope} is one of Ian's main folders; it never goes in the Recycle Bin", 0)
                if Path(scope).is_dir():
                    tier = max(tier, 3)   # binning a whole folder always asks (ADR-0013 §3)
            if side_effects != "none" and path_matches(scope, self._paths("deny_write"), self.root) and \
                    not path_matches(scope, self._paths("writable"), self.root):
                return Decision("deny", "step 2: scope denied",
                                "Truly's own folder is read-only to her tools (only workspace/ is writable)", 0)
        always_confirm = self.policy.get("escalation", {}).get("always_confirm_capabilities", [])
        default_max = int(self.policy.get("tiers", {}).get("default_max", 2))
        if capability in always_confirm:
            return Decision("ask", "step 5: always confirm", f"{capability} always asks", tier)
        if capability.startswith("app.") and not is_path:
            in_scope = scope.lower() in {a.lower() for a in self.policy.get("scopes", {}).get("apps", {}).get("allow", [])}
        elif scope == "-":
            # acts on nothing of Ian's (permissions-model.md §5 "none"): only look-only tools, e.g. listing drives
            in_scope = is_internal or side_effects == "none"
        else:
            # look-only tools (tier ≤ 1, no side effects) may also use the read-only folders (ADR-0017 §1)
            look_only = side_effects == "none" and tier <= 1
            in_scope = is_internal or path_matches(scope, self._paths("allow"), self.root) or \
                (look_only and path_matches(scope, self._paths("read"), self.root))
        if tier <= default_max and in_scope:
            return Decision("allow", "step 4: default tier", f"tier {tier} ≤ default_max {default_max}, scope allowed",
                            default_max, "policy")
        g = self.grants.match(capability, scope, tier)
        if g:
            return Decision("allow", {"standing": "step 6", "session": "step 7", "once": "step 8"}[g] + f": {g} grant",
                            f"Ian granted {capability} on this ({g})", tier, g)
        return Decision("ask", "step 9: ask", "no grant covers this", tier)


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
