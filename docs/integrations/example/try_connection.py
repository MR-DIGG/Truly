"""Plays Truly's side of a connection, so app makers can test without Truly (contract version 1).

    python try_connection.py path/to/truly-connection.toml                 check the file and the health check
    python try_connection.py path/to/truly-connection.toml ACTION [JSON]   also call one action, e.g.
    python try_connection.py truly-connection.toml capture_idea "{\"text\": \"a lamp\"}"

Standard library only (Python 3.11 or newer). The checks match what Truly does when she reads the file.
"""
import http.client
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
EFFECTS = ("look", "make", "change", "remove")
TYPES = ("text", "number", "yes_no")


def check(path: Path) -> dict:
    d = tomllib.loads(path.read_text(encoding="utf-8"))
    problems = []
    if d.get("truly_connection") != 1:
        problems.append("truly_connection = 1 is missing")
    if not ID_RE.match(str(d.get("id", ""))) or d.get("id") in {"fs", "clock", "pc", "truly", "jason", "done", "app",
                                                                "apps", "system", "voice", "persona"}:
        problems.append("id must be 2–31 lowercase letters/digits/_ and not a reserved word")
    for k in ("name", "description"):
        if not str(d.get(k, "")).strip():
            problems.append(f"'{k}' is missing")
    if len(str(d.get("secret", ""))) < 24:
        problems.append("secret must be at least 24 characters")
    reach = d.get("reach", {})
    if reach.get("kind") == "http":
        u = urlparse(str(reach.get("url", "")))
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1") or not u.port:
            problems.append("[reach] url must be http://127.0.0.1:PORT")
    elif reach.get("kind") == "command":
        prog = Path(str(reach.get("program", "")))
        if prog.suffix.lower() not in (".exe", ".cmd", ".bat"):
            problems.append("[reach] program must be .exe, .cmd or .bat")
    else:
        problems.append('[reach] kind must be "http" or "command"')
    actions = d.get("actions", [])
    if not actions:
        problems.append("no [[actions]]")
    if len(actions) > 30:
        problems.append("more than 30 actions")
    for a in actions:
        n = a.get("name", "?")
        if not NAME_RE.match(str(n)):
            problems.append(f"action '{n}': bad name")
        if a.get("effect") not in EFFECTS:
            problems.append(f"action '{n}': effect must be one of {EFFECTS}")
        if not str(a.get("description", "")).strip():
            problems.append(f"action '{n}': description is missing")
        for an, spec in (a.get("args") or {}).items():
            if spec.get("type", "text") not in TYPES:
                problems.append(f"action '{n}', argument '{an}': type must be one of {TYPES}")
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        sys.exit(1)
    print(f"File OK: {d['name']} ({d['id']}), {len(actions)} actions, reach = {reach['kind']}")
    return d


def http_call(d, method, path, body=None):
    u = urlparse(d["reach"]["url"])
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=30)
    headers = {"X-Truly-Secret": d["secret"]}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=headers)
    r = c.getresponse()
    return r.status, r.read().decode("utf-8", "replace")


def main():
    path = Path(sys.argv[1])
    d = check(path)
    if d["reach"]["kind"] == "http":
        try:
            status, text = http_call(d, "GET", "/truly/v1/health")
            print(f"Health: HTTP {status} {text}")
        except OSError as exc:
            print(f"Health: your app isn't answering ({exc}). Is it running?")
            sys.exit(1)
    if len(sys.argv) > 2:
        action = sys.argv[2]
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        req = {"truly_connection": 1, "request_id": "test-request", "action": action, "args": args}
        if d["reach"]["kind"] == "http":
            status, text = http_call(d, "POST", f"/truly/v1/actions/{action}", req)
            print(f"Action {action}: HTTP {status}")
        else:
            prog = Path(d["reach"]["program"])
            prog = prog if prog.is_absolute() else path.parent / prog
            p = subprocess.run([str(prog), "--truly"], input=json.dumps(req).encode(), capture_output=True, timeout=30,
                               cwd=str(prog.parent))
            text = p.stdout.decode("utf-8", "replace").strip().splitlines()[-1] if p.stdout.strip() else ""
            print(f"Action {action}: exit code {p.returncode}")
        try:
            reply = json.loads(text)
        except ValueError:
            print("PROBLEM: the reply isn't JSON:", text[:300])
            sys.exit(1)
        if reply.get("ok"):
            print("Truly would tell Ian:", reply.get("summary", "(no summary)"))
            print("Truly would read:\n" + str(reply.get("output", "(no output)")))
        else:
            print("The action failed; Truly would say:", reply.get("error", "(no error message)"))


if __name__ == "__main__":
    main()
