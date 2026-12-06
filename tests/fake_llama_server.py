"""A process that pretends to be llama-server (same flags, same HTTP API) for end-to-end tests of the
ModelSupervisor without a GPU:  python fake_llama_server.py -m model.gguf --port 7350 ..."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mock_llama import MockLlama, default_script  # noqa: E402


def act(body: dict) -> str:
    """Phase 3 stand-in: a few canned tool plans, keyed off what Ian said."""
    import json
    from pathlib import Path as P
    msgs = body["messages"]
    ian = next(m["content"].lower() for m in reversed(msgs) if m["role"] == "user" and not m["content"].startswith("RESULT of"))
    results = [m["content"] for m in msgs if m["role"] == "user" and m["content"].startswith("RESULT of")]
    docs = str(P.home() / "Documents").replace("\\", "/")
    if "remind" in ian or "timer" in ian:
        plan = [("clock.set_reminder", {"text": "stretch your legs", "in_minutes": 0.15})]
    elif "update" in ian or "overwrite" in ian:
        plan = [("fs.edit_file", {"path": docs + "/todo.md", "content": "- film\n- call Sam\n"})]
    elif "list" in ian or "what's in" in ian:
        plan = [("fs.list", {"path": docs})]
    else:
        plan = []
    if len(results) < len(plan):
        tool, args = plan[len(results)]
        return json.dumps({"thought": "do it", "tool": tool, "args": args, "notes": ""})
    notes = " | ".join(r.splitlines()[0] + " " + (r.splitlines()[1] if len(r.splitlines()) > 1 else "") for r in results)
    return json.dumps({"thought": "done", "tool": "done", "args": {}, "notes": notes or "nothing needed"})


def turn_words(notes: str) -> str:
    """What she says after the canned tool plan (ADR-0027: the reply comes with the last step)."""
    if "clock.set_reminder: ok" in notes or "Reminder" in notes:
        return "Done. I'll remind you to stretch in about ten seconds."
    if "Updated" in notes or "fs.edit_file" in notes:
        return "Updated todo.md in Documents. The old version is saved."
    if "DENIED" in notes or "not ok" in notes:
        return "I didn't change it: you said no."
    if "Looked in" in notes:
        return "Your Documents folder has todo.md and a couple of other things."
    return "Done."


def script(body: dict) -> str:
    last = body["messages"][-1]["content"].lower()
    sys_text = body["messages"][0]["content"]
    if "STAGE: ACT" in sys_text or ("STAGE: TURN" in sys_text and any(
            w in last for w in ("remind", "timer", "update", "overwrite", "list", "what's in"))):
        out = json.loads(act(body))
        if out["tool"] == "done":
            out["reply"] = turn_words(out.get("notes", ""))
        return json.dumps(out)
    if "STAGE: DRAFT" in sys_text:
        notes = sys_text.split("WORKING NOTES:", 1)[1]
        if "clock.set_reminder: ok" in notes:
            return "Done. I'll remind you to stretch in about ten seconds."
        if "fs.edit_file: ok" in notes:
            return "Updated todo.md in Documents. The old version is saved."
        if "DENIED" in notes or "not ok" in notes:
            return "I didn't change it: you said no."
        if "fs.list: ok" in notes:
            return "Your Documents folder has todo.md and a couple of other things."
    if "STAGE: REASON (fast)" in sys_text or "STAGE: TURN" in sys_text:
        if "morning" in last:
            return "Morning. What are we doing?"
        if "name" in last:
            return "Truly. I run on your PC, offline, and I'm still learning how you like to work."
    return default_script(body)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-m")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("-c")
    ap.add_argument("-ngl")
    ap.add_argument("-t")
    ap.add_argument("--jinja", action="store_true")
    args = ap.parse_args()
    time.sleep(1.5)  # pretend to load weights
    from http.server import ThreadingHTTPServer
    mock = MockLlama(script, chunk_delay_s=0.03, prefill_delay_s=0.12)
    # re-bind the mock's handler on the requested port
    server = ThreadingHTTPServer((args.host, args.port), mock.server.RequestHandlerClass)
    server.daemon_threads = True
    print(f"fake llama-server listening on {args.port} for {args.m}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
