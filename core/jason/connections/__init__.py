"""App connections (ADR-0018): one standard way for Ian's other programs to plug into Truly.

Each app brings one file, `truly-connection.toml`, in its own folder under Truly's `connections/` folder:

    connections/spark_catcher/truly-connection.toml

The file says who the app is, how Truly reaches it (a small web server on this PC, or a program she runs),
what actions it offers (each with an effect: look | make | change | remove) and what notices it may send her.
The full contract is docs/integrations/connecting-an-app-to-truly.md.

Rules (non-negotiables 1, 6, 9):
  - A new or changed connection file is OFF until Ian turns it on in the dashboard. Changing the file turns it
    off again, so an app can't quietly give itself new actions.
  - This PC only: http connections must be 127.0.0.1 / localhost. Truly never calls the internet.
  - Every action goes through the L4 pipeline: validated, permission-checked (L7), audited, evented.
    look/make actions run when the app is on; change actions ask until Ian says "always"; remove always asks.
  - Apps prove who they are with the secret in their file (header X-Truly-Secret) when they send notices.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import subprocess
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from jason.l0_runtime.ids import utc_now_iso
from jason.l4_action.base import Capability, ToolError

MANIFEST = "truly-connection.toml"
FORMAT = 1
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
ACTION_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
RESERVED = {"fs", "clock", "pc", "truly", "jason", "done", "app", "apps", "system", "voice", "persona"}
EFFECTS = ("look", "make", "change", "remove")
ARG_TYPES = {"text": "str", "number": "num", "yes_no": "bool"}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PROGRAM_KINDS = {".exe", ".cmd", ".bat"}
MAX_OUTPUT = 20000
MAX_NOTICE = 500
NOTICES_PER_MINUTE = 30


@dataclass
class Action:
    name: str
    description: str
    effect: str
    timeout_s: float
    args: dict          # name -> (type, required, help) in L4's validator form


@dataclass
class Connection:
    id: str
    name: str
    description: str
    maker: str
    version: str
    secret: str
    uses_internet: bool
    reach: dict
    actions: dict[str, Action]
    notices: dict[str, str]
    folder: Path
    hash: str
    state: str = "off"        # off | on | new | changed
    status: str = "unknown"   # up | down | unknown (http only)
    status_note: str = ""
    always: set = field(default_factory=set)   # change actions Ian said "always" to
    ask: set = field(default_factory=set)      # actions Ian wants asked every time

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description, "maker": self.maker,
                "version": self.version, "uses_internet": self.uses_internet, "reach": self.reach.get("kind"),
                "state": self.state, "status": self.status, "status_note": self.status_note,
                "folder": str(self.folder).replace("\\", "/"),
                "actions": [{"name": a.name, "description": a.description, "effect": a.effect,
                             "rule": "ask" if a.name in self.ask or a.effect == "remove" else
                             "always" if a.name in self.always or a.effect in ("look", "make") else "ask"}
                            for a in self.actions.values()],
                "notices": [{"name": k, "description": v} for k, v in self.notices.items()]}


class ManifestError(ValueError):
    pass


def _s(d: dict, key: str, *, required=True, max_len=400, default="") -> str:
    v = d.get(key, default)
    if v in (None, "") and required:
        raise ManifestError(f"'{key}' is missing")
    if not isinstance(v, str):
        raise ManifestError(f"'{key}' must be text")
    if len(v) > max_len:
        raise ManifestError(f"'{key}' is longer than {max_len} characters")
    return v.strip()


def parse_manifest(path: Path, max_actions: int = 30) -> Connection:
    """Read and check one truly-connection.toml. Raises ManifestError with a plain reason."""
    raw = Path(path).read_bytes()
    try:
        d = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ManifestError(f"the file isn't valid TOML: {exc}") from None
    if d.get("truly_connection") != FORMAT:
        raise ManifestError(f"'truly_connection = {FORMAT}' is missing (it must be the first line)")
    cid = _s(d, "id", max_len=31)
    if not ID_RE.match(cid) or cid in RESERVED:
        raise ManifestError("'id' must be 2–31 lowercase letters, digits or _ (starting with a letter), "
                            f"and not one of {', '.join(sorted(RESERVED))}")
    secret = _s(d, "secret", max_len=200)
    if len(secret) < 24:
        raise ManifestError("'secret' must be at least 24 characters (make a random one for each install)")
    reach = d.get("reach")
    if not isinstance(reach, dict):
        raise ManifestError("the [reach] section is missing")
    kind = reach.get("kind")
    if kind == "http":
        u = urlparse(_s(reach, "url"))
        if u.scheme != "http" or (u.hostname or "") not in LOOPBACK or not u.port:
            raise ManifestError("[reach] url must look like http://127.0.0.1:PORT (this PC only; Truly is offline)")
        reach = {"kind": "http", "url": f"http://{u.hostname}:{u.port}", "host": u.hostname, "port": u.port}
    elif kind == "command":
        prog = Path(_s(reach, "program"))
        if not prog.is_absolute():
            prog = Path(path).parent / prog
        if prog.suffix.lower() not in PROGRAM_KINDS:
            raise ManifestError("[reach] program must be an .exe, .cmd or .bat file")
        reach = {"kind": "command", "program": str(prog)}
    else:
        raise ManifestError("[reach] kind must be \"http\" or \"command\"")
    actions: dict[str, Action] = {}
    raw_actions = d.get("actions", [])
    if not isinstance(raw_actions, list) or not raw_actions:
        raise ManifestError("there are no [[actions]]")
    if len(raw_actions) > max_actions:
        raise ManifestError(f"more than {max_actions} actions")
    for a in raw_actions:
        if not isinstance(a, dict):
            raise ManifestError("each [[actions]] must be a table")
        name = _s(a, "name", max_len=41)
        if not ACTION_RE.match(name):
            raise ManifestError(f"action name '{name}' must be lowercase letters, digits or _")
        if name in actions:
            raise ManifestError(f"action '{name}' is listed twice")
        effect = a.get("effect")
        if effect not in EFFECTS:
            raise ManifestError(f"action '{name}': effect must be one of {', '.join(EFFECTS)}")
        try:
            timeout = float(a.get("timeout_s", 10))
        except (TypeError, ValueError):
            raise ManifestError(f"action '{name}': timeout_s must be a number") from None
        args = {}
        for an, spec in (a.get("args") or {}).items():
            if not isinstance(spec, dict) or not ACTION_RE.match(an):
                raise ManifestError(f"action '{name}': argument '{an}' needs a table with a type")
            t = spec.get("type", "text")
            if t not in ARG_TYPES:
                raise ManifestError(f"action '{name}': argument '{an}' type must be text, number or yes_no")
            args[an] = (ARG_TYPES[t], bool(spec.get("required", False)), str(spec.get("help", ""))[:200])
        actions[name] = Action(name, _s(a, "description", max_len=300), effect, max(1.0, min(timeout, 600.0)), args)
    notices = {}
    for n in d.get("notices", []) or []:
        if isinstance(n, dict) and ACTION_RE.match(str(n.get("name", ""))):
            notices[n["name"]] = str(n.get("description", ""))[:300]
    return Connection(id=cid, name=_s(d, "name", max_len=60), description=_s(d, "description", max_len=400),
                      maker=_s(d, "maker", required=False, max_len=100), version=_s(d, "version", required=False,
                                                                                   max_len=40),
                      secret=secret, uses_internet=bool(d.get("uses_internet", False)), reach=reach, actions=actions,
                      notices=notices, folder=Path(path).parent, hash="sha256:" + hashlib.sha256(raw).hexdigest())


class Connections:
    """All connections: found on disk, switched on/off by Ian, called by L4, checked for health."""

    def __init__(self, folder: Path, state_path: Path, publish: Callable[..., None], *, policy: dict | None = None,
                 on_found: Callable[[Connection], None] | None = None,
                 on_notice: Callable[[Connection, str, str], None] | None = None):
        self.folder = Path(folder)
        self.state_path = Path(state_path)
        self.publish = publish
        pol = policy or {}
        self.check_every_s = float(pol.get("check_every_s", 60))
        self.max_timeout_s = float(pol.get("call_timeout_s", 30))
        self.max_actions = int(pol.get("max_actions_per_app", 30))
        self.on_found = on_found
        self.on_notice = on_notice
        self._lock = threading.RLock()
        self.items: dict[str, Connection] = {}
        self.rejected: dict[str, str] = {}      # folder name -> reason
        self._notice_times: dict[str, list[float]] = {}
        self._stop = threading.Event()
        try:
            self._state = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}
        except (OSError, ValueError):
            self._state = {}

    # ---------------------------------------------------------------- state on disk (data/connections.json)
    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)

    # ---------------------------------------------------------------- finding connection files
    def scan(self) -> None:
        """Read every connections/*/truly-connection.toml. New or changed ones are announced and stay off."""
        found: dict[str, Connection] = {}
        rejected: dict[str, str] = {}
        if self.folder.is_dir():
            for sub in sorted(self.folder.iterdir()):
                mf = sub / MANIFEST
                if not sub.is_dir() or not mf.is_file():
                    continue
                try:
                    c = parse_manifest(mf, self.max_actions)
                    if c.id in found:
                        raise ManifestError(f"another connection already uses the id '{c.id}'")
                    found[c.id] = c
                except (ManifestError, OSError) as exc:
                    rejected[sub.name] = str(exc)
        announce: list[Connection] = []
        with self._lock:
            for name, why in rejected.items():
                if self.rejected.get(name) != why:
                    self.publish("connection.rejected", {"folder": name, "reason": why[:300],
                                                         "summary": f"Couldn't use the connection in {name}: {why}"[:140]},
                                 level="warn")
            self.rejected = rejected
            for cid, c in found.items():
                st = self._state.get(cid, {})
                old = self.items.get(cid)
                c.always, c.ask = set(st.get("always", [])), set(st.get("ask", []))
                if st.get("hash") == c.hash:
                    c.state = "on" if st.get("enabled") else "off"
                else:
                    c.state = "changed" if st.get("hash") else "new"
                if old is not None:
                    c.status, c.status_note = old.status, old.status_note
                if old is None or old.hash != c.hash:
                    if c.state in ("new", "changed"):
                        announce.append(c)
                        self.publish("connection.found", {"connection_id": cid, "name": c.name, "state": c.state,
                                                          "actions": len(c.actions),
                                                          "summary": f"{c.name} wants to connect ({c.state})"[:140]})
            for cid in set(self.items) - set(found):
                self.publish("connection.changed", {"connection_id": cid, "state": "gone", "actor": "system",
                                                    "summary": f"{self.items[cid].name}'s connection file was removed"[:140]})
            self.items = found
        for c in announce:
            if self.on_found:
                self.on_found(c)

    # ---------------------------------------------------------------- Ian's switches
    def set_enabled(self, cid: str, on: bool, actor: str = "ian") -> Connection:
        with self._lock:
            c = self.items.get(cid)
            if c is None:
                raise KeyError(cid)
            st = self._state.setdefault(cid, {})
            st.update({"enabled": bool(on), "hash": c.hash, "at": utc_now_iso()})
            c.state = "on" if on else "off"
            self._save()
        self.publish("connection.changed", {"connection_id": cid, "state": c.state, "actor": actor,
                                            "summary": f"{c.name} turned {c.state}"[:140]})
        if on and c.reach["kind"] == "http":
            threading.Thread(target=self.check_health, args=(cid,), daemon=True).start()
        return c

    def set_rule(self, cid: str, action: str, rule: str, actor: str = "ian") -> None:
        """rule: 'ask' (every time), 'always' (no question), 'default' (by effect)."""
        with self._lock:
            c = self.items.get(cid)
            if c is None or action not in c.actions:
                raise KeyError(f"{cid}.{action}")
            if rule not in ("ask", "always", "default"):
                raise ValueError("rule must be ask, always or default")
            if rule == "always" and c.actions[action].effect == "remove":
                raise ValueError("removing always asks")
            c.always.discard(action)
            c.ask.discard(action)
            if rule == "always":
                c.always.add(action)
            elif rule == "ask":
                c.ask.add(action)
            st = self._state.setdefault(cid, {})
            st["always"], st["ask"] = sorted(c.always), sorted(c.ask)
            self._save()
        self.publish("connection.changed", {"connection_id": cid, "state": c.state, "actor": actor, "action": action,
                                            "rule": rule, "summary": f"{c.name}: {action} set to {rule}"[:140]})

    # ---------------------------------------------------------------- permission (asked by L7)
    def permission(self, value: str, effect: str) -> tuple[str, str, bool]:
        """(allow | ask | deny, reason, may Ian answer 'always')."""
        cid, _, action = value.partition(".")
        with self._lock:
            c = self.items.get(cid)
            if c is None or action not in c.actions:
                return "deny", f"there's no connected app action {value}", False
            if c.state != "on":
                return "deny", f"Ian hasn't turned on {c.name}", False
            if effect == "remove":
                return "ask", f"{c.name} would remove something; that always asks", False
            if action in c.ask:
                return "ask", f"Ian asked to be asked before {c.name} does {action}", False
            if effect in ("look", "make") or action in c.always:
                return "allow", f"{c.name} is on", False
            return "ask", f"{c.name} would change something", True

    # ---------------------------------------------------------------- what the brain can use
    def capabilities(self) -> list[Capability]:
        out = []
        with self._lock:
            for c in self.items.values():
                if c.state != "on":
                    continue
                for a in c.actions.values():
                    out.append(Capability(
                        name=f"{c.id}.{a.name}", effect=a.effect, timeout_ms=int(min(a.timeout_s, self.max_timeout_s)
                                                                                 * 1000) + 2000,
                        description=f"[{c.name}] {a.description}", args=dict(a.args),
                        targets=[("connection", f"{c.id}.{a.name}", a.effect)],
                        handler=self._handler(c.id, a.name), executor=c.reach["kind"], source=c.name,
                        ask_words=f"use {c.name} to {a.name.replace('_', ' ')}"))
        return out

    def _handler(self, cid: str, action: str):
        def run(args, ctx):
            return self.call(cid, action, args, request_id=ctx.request_id)
        return run

    def call(self, cid: str, action: str, args: dict, *, request_id: str = "") -> tuple[str, str]:
        with self._lock:
            c = self.items.get(cid)
        if c is None or c.state != "on":
            raise ToolError("that app isn't connected")
        a = c.actions[action]
        timeout = min(a.timeout_s, self.max_timeout_s)
        body = {"truly_connection": FORMAT, "request_id": request_id, "action": action, "args": args}
        if c.reach["kind"] == "http":
            reply = self._http(c, "POST", f"/truly/v1/actions/{action}", body, timeout)
        else:
            reply = self._command(c, body, timeout)
        if not isinstance(reply, dict):
            raise ToolError(f"{c.name} sent back something I couldn't read")
        if not reply.get("ok"):
            raise ToolError(f"{c.name} said: {str(reply.get('error') or 'it did not work')[:300]}")
        summary = str(reply.get("summary") or f"{c.name} did {action}")[:200]
        output = str(reply.get("output") or summary)[:MAX_OUTPUT]
        return summary, output

    def _http(self, c: Connection, method: str, path: str, body: dict | None, timeout: float):
        conn = http.client.HTTPConnection(c.reach["host"], c.reach["port"], timeout=timeout)
        try:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"X-Truly-Secret": c.secret, "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read(MAX_OUTPUT * 4)
            if r.status == 404:
                raise ToolError(f"{c.name} doesn't know that action (404)")
            if r.status >= 400 and not raw:
                raise ToolError(f"{c.name} answered with an error ({r.status})")
            try:
                return json.loads(raw or b"{}")
            except ValueError:
                raise ToolError(f"{c.name} didn't answer in JSON") from None
        except (ConnectionRefusedError, ConnectionResetError, TimeoutError, OSError) as exc:
            if isinstance(exc, ToolError):
                raise
            raise ToolError(f"{c.name} isn't answering (is it running?)") from None
        finally:
            conn.close()

    def _command(self, c: Connection, body: dict, timeout: float):
        prog = c.reach["program"]
        if not Path(prog).is_file():
            raise ToolError(f"{c.name}'s program isn't there: {prog}")
        flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
        try:
            p = subprocess.run([prog, "--truly"], input=json.dumps(body).encode("utf-8"), capture_output=True,
                               timeout=timeout, cwd=str(Path(prog).parent), creationflags=flags, shell=False)
        except subprocess.TimeoutExpired:
            raise ToolError(f"{c.name} took longer than {timeout:.0f} s") from None
        except OSError as exc:
            raise ToolError(f"couldn't start {c.name}: {exc}") from None
        out = p.stdout[: MAX_OUTPUT * 4].decode("utf-8", errors="replace").strip()
        try:
            return json.loads(out.splitlines()[-1] if out else "{}")
        except ValueError:
            raise ToolError(f"{c.name} didn't answer in JSON (exit code {p.returncode})") from None

    # ---------------------------------------------------------------- health
    def check_health(self, cid: str) -> str:
        with self._lock:
            c = self.items.get(cid)
        if c is None or c.state != "on" or c.reach["kind"] != "http":
            return "unknown"
        try:
            r = self._http(c, "GET", "/truly/v1/health", None, 3.0)
            status, note = ("up", "") if isinstance(r, dict) and r.get("ok", True) else ("down", "not ready")
        except ToolError as exc:
            status, note = "down", str(exc)
        if status != c.status:
            c.status, c.status_note = status, note
            self.publish("connection.status", {"connection_id": cid, "status": status, "note": note[:200],
                                               "summary": f"{c.name} is {'up' if status == 'up' else 'not answering'}"[:140]},
                         level="info" if status == "up" else "warn")
        return status

    def start(self) -> None:
        def loop() -> None:
            while True:
                try:
                    self.scan()
                    for cid in list(self.items):
                        self.check_health(cid)
                except Exception:  # noqa: BLE001 — a bad file or app must never stop Truly
                    pass
                if self._stop.wait(self.check_every_s):
                    return
        threading.Thread(target=loop, name="Connections", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    # ---------------------------------------------------------------- notices from apps
    def notice(self, cid: str, secret: str, body: dict) -> tuple[int, dict]:
        """An app telling Truly something (POST /v1/connections/<id>/notice). Returns (http status, reply)."""
        with self._lock:
            c = self.items.get(cid)
        if c is None or not secret or not _same(secret, c.secret):
            return 403, {"ok": False, "error": "unknown app or wrong secret"}
        if c.state != "on":
            return 409, {"ok": False, "error": "Ian hasn't turned this connection on"}
        name = str(body.get("name", ""))
        if name not in c.notices:
            return 400, {"ok": False, "error": f"'{name}' isn't one of the notices in your connection file"}
        message = str(body.get("message", "")).strip()
        if not message:
            return 400, {"ok": False, "error": "'message' is empty"}
        now = time.time()
        times = [t for t in self._notice_times.get(cid, []) if now - t < 60] + [now]
        self._notice_times[cid] = times
        if len(times) > NOTICES_PER_MINUTE:
            return 429, {"ok": False, "error": f"more than {NOTICES_PER_MINUTE} notices a minute"}
        message = message[:MAX_NOTICE]
        self.publish("connection.notified", {"connection_id": cid, "name": name, "message": message,
                                             "summary": f"{c.name}: {message}"[:140]}, thread_id="main")
        if self.on_notice:
            self.on_notice(c, name, message)
        return 200, {"ok": True}

    def listing(self) -> dict:
        with self._lock:
            return {"folder": str(self.folder).replace("\\", "/"),
                    "apps": [c.public() for c in sorted(self.items.values(), key=lambda x: x.name.lower())],
                    "problems": [{"folder": k, "reason": v} for k, v in self.rejected.items()]}


def _same(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())
