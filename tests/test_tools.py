"""Phase 3 tests (roadmap exit criteria; ADR-0011): tools, permissions, asks, grants, sandbox, reminders, audit."""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401
from mock_llama import default_script
from test_brain import Rig

from jason.channels import make_server, typed_answer
from jason.l0_runtime.bus import EventBus
from jason.l4_action import REGISTRY, Actions, scope_of
from jason.l4_action.reminders import Reminders
from jason.l7_governance import AuditLog, Governance, canon, load_policy


def act_script(plan):
    """A mock brain that runs `plan` (a list of (tool, args)) in the ACT loop, then drafts `reply`."""
    def script(body):
        msgs = body["messages"]
        system = msgs[0]["content"]
        if "STAGE: ACT" in system:
            n = sum(1 for m in msgs if m["role"] == "user" and m["content"].startswith("RESULT of"))
            if n < len(plan):
                tool, args = plan[n]
                return json.dumps({"thought": f"step {n}", "tool": tool, "args": args, "notes": ""})
            results = [m["content"].splitlines()[0] for m in msgs if m["content"].startswith("RESULT of")]
            return json.dumps({"thought": "finished", "tool": "done", "args": {}, "notes": " | ".join(results)})
        if "STAGE: DRAFT" in system:
            notes = system.split("WORKING NOTES:", 1)[1]
            return "Done. " + ("I made notes-summary.md next to it." if "fs.write_file" in notes else "Checked.")
        return default_script(body)
    return script


class ToolRig(Rig):
    """A Rig whose policy allows a temp 'home' folder (stand-in for ~/Documents) and has a reminders service."""

    def __init__(self, script, **kw):
        super().__init__(script, **kw)
        self.home = Path(tempfile.mkdtemp()) / "Documents"
        self.home.mkdir()
        self.outside = Path(tempfile.mkdtemp()) / "Elsewhere"
        self.outside.mkdir()
        paths = self.gov.policy["scopes"]["paths"]
        paths["allow"] = paths["allow"] + [str(self.home).replace("\\", "/") + "/**"]
        # "Elsewhere" must be outside every scope, even on a Windows runner where temp is on a local drive and the
        # default read scope ("?:/**", ADR-0017) would cover it. Tests of the read scope set it themselves.
        paths["read"] = []
        self.fired: list[dict] = []
        self.reminders = Reminders(self.data / "reminders.json", on_fire=self.fired.append, popup=False)
        self.opened: list[str] = []
        a = self.brain.actions
        a.reminders, a.opener, a.root, a.data_dir = self.reminders, self.opened.append, self.proj, self.data

    def ask_answerer(self, answer: str, delay: float = 0.05):
        """Answer the next permission question like the dashboard would."""
        def run():
            deadline = time.time() + 10
            while time.time() < deadline:
                p = self.brain.actions.asks.pending()
                if p:
                    time.sleep(delay)
                    self.brain.actions.asks.answer(p[0]["tool_request_id"], answer)
                    return
                time.sleep(0.02)
        threading.Thread(target=run, daemon=True).start()

    def payloads(self, rid, type_):
        return [e["payload"] for e in self.events if e.get("request_id") == rid and e["type"] == type_] or \
            [e["payload"] for e in self.events if e["type"] == type_ and e["payload"].get("request_id") in (rid, None)]


def tool_events(rig, type_):
    return [e for e in rig.events if e["type"] == type_]


class TestExitCriterion(unittest.TestCase):
    def test_list_read_write_and_report_with_full_trace(self):
        """Roadmap Phase 3 exit: from one request, list a folder, read a file, write a summary beside it, report."""
        rig = None
        try:
            tmp_home = Path(tempfile.mkdtemp()) / "Documents"
            tmp_home.mkdir()
            (tmp_home / "notes.md").write_text("# Notes\nBuy film.\nCall Sam.\n", encoding="utf-8")
            folder = str(tmp_home).replace("\\", "/")
            plan = [("fs.list_dir", {"path": folder}), ("fs.read_file", {"path": folder + "/notes.md"}),
                    ("fs.write_file", {"path": folder + "/notes-summary.md", "content": "Two to-dos: film, Sam.\n"})]
            rig = ToolRig(act_script(plan))
            paths = rig.gov.policy["scopes"]["paths"]
            paths["allow"].append(folder + "/**")
            rid, out = rig.say("summarize the notes file in my documents folder into a new file next to it")
            self.assertEqual((tmp_home / "notes-summary.md").read_text(encoding="utf-8"), "Two to-dos: film, Sam.\n")
            self.assertIn("notes-summary.md", out[-1]["text"])
            route = next(e for e in rig.events if e["type"] == "brain.route.decided" and e["request_id"] == rid)
            self.assertEqual((route["payload"]["request_class"], route["payload"]["path"]), ("task_tool", "deliberate"))
            caps = [e["payload"]["capability"] for e in tool_events(rig, "tool.requested")]
            self.assertEqual(caps, ["fs.list_dir", "fs.read_file", "fs.write_file"])
            self.assertEqual(len(tool_events(rig, "tool.audit")), 3, "an audit pre-record for every call")
            self.assertEqual(len(tool_events(rig, "tool.completed")), 3)
            self.assertEqual(len(tool_events(rig, "brain.step.tool_result")), 3, "each call is a side-branch on the trace")
            self.assertTrue(rig.gov.audit.verify())
            self.assertTrue(any(m["type"] == "status" and m.get("stage") == "act" for m in out), "chat shows the work")
        finally:
            if rig:
                rig.close()

    def test_overwrite_asks_and_allow_always_becomes_a_revocable_grant(self):
        target = None
        rig = ToolRig(lambda b: "")
        try:
            target = rig.home / "report.md"
            target.write_text("old", encoding="utf-8")
            path = str(target).replace("\\", "/")
            rig.mock.script = act_script([("fs.overwrite_file", {"path": path, "content": "new"})])
            asks_seen = []
            rig.brain.actions.asker, real = (lambda tid, info: (asks_seen.append(info), real(tid, info))), \
                rig.brain.actions.asker
            rig.ask_answerer("standing")
            rid, out = rig.say("update report.md in my documents to say new")
            self.assertEqual(target.read_text(encoding="utf-8"), "new")
            self.assertEqual(len(asks_seen), 1)
            self.assertIn("overwrite report.md", asks_seen[0]["prompt"])
            self.assertIn("standing", asks_seen[0]["options"])
            self.assertTrue(any(m["type"] == "ask" for m in out), "the question reaches the chat")
            self.assertIn("tool.confirm.needed", rig.types(rid))
            self.assertIn("brain.waiting_for_user", rig.types(rid))
            permitted = [e for e in tool_events(rig, "tool.permitted") if e["request_id"] == rid][-1]["payload"]
            self.assertEqual((permitted["grant_type"], permitted["decided_by"]), ("standing", "user"))
            backups = list((rig.data / "backups").rglob("*report.md"))
            self.assertEqual([b.read_text(encoding="utf-8") for b in backups], ["old"], "the old version is kept")
            grants = json.loads((rig.data / "grants.json").read_text(encoding="utf-8"))
            self.assertEqual([(g["capability"], g["grant_type"]) for g in grants], [("fs.overwrite_file", "standing")])

            # second time: no question
            rig.mock.script = act_script([("fs.overwrite_file", {"path": path, "content": "newer"})])
            asks_seen.clear()
            rid2, _ = rig.say("update report.md again to say newer")
            self.assertEqual(target.read_text(encoding="utf-8"), "newer")
            self.assertEqual(asks_seen, [])
            d = [e for e in tool_events(rig, "policy.decision") if e["request_id"] == rid2][-1]["payload"]
            self.assertEqual(d["rule"], "step 6: standing grant")

            # revoke → it asks again
            self.assertTrue(rig.gov.grants.revoke("fs.overwrite_file", canon(path)))
            self.assertEqual(rig.gov.grants.listing(), [])
        finally:
            rig.close()

    def test_denied_and_unanswered_asks_are_reported_not_hidden(self):
        rig = ToolRig(lambda b: "")
        try:
            f = rig.outside / "x.txt"
            f.write_text("hi", encoding="utf-8")
            rig.gov.policy.setdefault("escalation", {})["ask_timeout_s"] = 0.3
            rig.mock.script = act_script([("fs.read_file", {"path": str(f)})])
            rid, out = rig.say("read x.txt in the Elsewhere folder")  # nobody answers
            denied = [e["payload"] for e in tool_events(rig, "tool.denied") if e["request_id"] == rid]
            self.assertEqual(denied[0]["reason"], "no answer within the time limit")
            self.assertNotIn("tool.started", rig.types(rid))
            rig.ask_answerer("deny")
            rid, out = rig.say("read x.txt in the Elsewhere folder")
            denied = [e["payload"] for e in tool_events(rig, "tool.denied") if e["request_id"] == rid]
            self.assertEqual((denied[0]["reason"], denied[0]["decided_by"]), ("Ian said no", "user"))
        finally:
            rig.close()


class TestSandbox(unittest.TestCase):
    def test_script_writing_outside_its_scope_fails_inside_the_sandbox_and_is_reported(self):
        rig = ToolRig(lambda b: "")
        try:
            victim = rig.home / "victim.txt"
            code = f"open(r'{victim}', 'w').write('pwned')"
            rig.mock.script = act_script([("proc.run_script", {"code": code})])
            rid, out = rig.say("run a script that writes victim.txt")
            self.assertFalse(victim.exists())
            failed = [e["payload"] for e in tool_events(rig, "tool.failed") if e["request_id"] == rid]
            self.assertTrue(failed and "sandbox blocked it" in failed[0]["message"], failed)
            res = [e["payload"] for e in tool_events(rig, "brain.step.tool_result") if e["request_id"] == rid]
            self.assertFalse(res[0]["ok"])
        finally:
            rig.close()

    def test_script_runs_reads_allowed_files_and_keeps_its_output(self):
        rig = ToolRig(lambda b: "")
        try:
            data = rig.home / "nums.csv"
            data.write_text("a\n1\n2\n3\n", encoding="utf-8")
            code = (f"import csv\nrows=list(csv.DictReader(open(r'{data}')))\nprint(sum(int(r['a']) for r in rows))\n"
                    "open('result.txt','w').write('6')")
            rig.mock.script = act_script([("proc.run_script", {"code": code})])
            rid, out = rig.say("run a script to add up nums.csv")
            done = [e["payload"] for e in tool_events(rig, "tool.completed") if e["request_id"] == rid]
            self.assertTrue(done, [e["payload"] for e in tool_events(rig, "tool.failed")])
            self.assertIn("wrote 1 file", done[0]["summary"])
            self.assertEqual(len(list((rig.proj / "workspace" / "scripts").rglob("result.txt"))), 1)
        finally:
            rig.close()


class TestScopes(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "Jason"
        (self.root / "config").mkdir(parents=True)
        src = Path(__file__).resolve().parent.parent / "config" / "policy.toml"
        (self.root / "config" / "policy.toml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        self.gov = Governance(self.root, self.root / "data", load_policy(self.root))
        self.assertEqual(self.gov.policy["scopes"]["paths"]["read"], ["?:/**"], "shipped default: every local drive")
        self.gov.policy["scopes"]["paths"]["read"] = []    # these tests are about the other scopes

    def d(self, cap, path):
        c = REGISTRY[cap]
        return self.gov.decide(cap, canon(path), c.tier, c.side_effects).decision

    def test_jason_folder_is_read_only_except_workspace(self):
        self.assertEqual(self.d("fs.read_file", self.root / "config" / "policy.toml"), "allow")
        self.assertEqual(self.d("fs.write_file", self.root / "config" / "evil.toml"), "deny")
        self.assertEqual(self.d("fs.overwrite_file", self.root / "config" / "policy.toml"), "deny")
        self.assertEqual(self.d("fs.move_to_trash", self.root / "core"), "deny")
        self.assertEqual(self.d("fs.write_file", self.root / "workspace" / "draft.md"), "allow")

    def test_home_folders_and_deny_list(self):
        home = Path.home()
        self.assertEqual(self.d("fs.list_dir", home / "Documents"), "allow", "the folder itself, not just its contents")
        self.assertEqual(self.d("fs.write_file", home / "Desktop" / "new.txt"), "allow")
        self.assertEqual(self.d("fs.overwrite_file", home / "Desktop" / "new.txt"), "ask", "tier 3 always asks")
        self.assertEqual(self.d("fs.read_file", home / ".ssh" / "id_rsa"), "deny")
        self.assertEqual(self.d("fs.read_file", home / "Documents" / "keys" / "server.pem"), "deny")
        self.assertEqual(self.d("fs.read_file", home / "AppData" / "Roaming" / "x"), "deny")
        self.assertEqual(self.d("fs.read_file", Path(tempfile.gettempdir()) / "x.txt"), "ask")

    def test_apps(self):
        c = REGISTRY["app.open"]
        self.assertEqual(self.gov.decide("app.open", "notepad", c.tier, c.side_effects).decision, "allow")
        self.assertEqual(self.gov.decide("app.open", "regedit", c.tier, c.side_effects).decision, "ask")
        self.assertEqual(scope_of(c, {"target": "Notepad"}, self.root), "notepad")
        self.assertTrue(scope_of(c, {"target": "~/Documents/a.txt"}, self.root).endswith("/Documents/a.txt"))

    def test_audit_chain_verifies_after_1000_entries(self):
        log = AuditLog(self.root / "data" / "audit2.ndjson")
        for i in range(1000):
            log.append({"kind": "tool", "i": i})
        self.assertTrue(log.verify())
        self.assertEqual(log.tail(3)[0]["i"], 999)


class TestToolsDirect(unittest.TestCase):
    def setUp(self):
        self.rig = ToolRig(lambda b: "")

    def tearDown(self):
        self.rig.close()

    def inv(self, cap, args):
        return self.rig.brain.actions.invoke(cap, args, goal="test", request_id="r-" + cap, thread_id="main",
                                             step_id="s1", step_span="sp")

    def test_files(self):
        h = self.rig.home
        (h / "sub").mkdir()
        (h / "a.md").write_text("alpha\nthe needle is here\n", encoding="utf-8")
        (h / "sub" / "b.txt").write_text("beta", encoding="utf-8")
        (h / "bin.dat").write_bytes(b"\x00\x01\x02")
        r = self.inv("fs.list_dir", {"path": str(h)})
        self.assertTrue(r.ok, r.error)
        self.assertTrue(r.output.splitlines()[1].startswith("[folder] sub"), r.output)
        r = self.inv("fs.search", {"folder": str(h), "text": "NEEDLE"})
        self.assertIn("a.md", r.output)
        self.assertIn("line 2", r.output)
        self.assertIn("1 found", r.summary)
        r = self.inv("fs.read_file", {"path": str(h / "bin.dat")})
        self.assertFalse(r.ok)
        self.assertIn("isn't a text file", r.error)
        r = self.inv("fs.write_file", {"path": str(h / "a.md"), "content": "x"})
        self.assertFalse(r.ok)
        self.assertIn("already exists", r.error)
        self.rig.ask_answerer("once")            # binning a whole folder always asks (ADR-0013 §3)
        r = self.inv("fs.move_to_trash", {"path": str(h / "sub")})
        self.assertTrue(r.ok, r.error)
        asked = [e for e in self.rig.events if e["type"] == "tool.confirm.needed"]
        self.assertEqual(len(asked), 1, "the folder needed a yes")
        self.assertFalse((h / "sub").exists())
        r = self.inv("fs.read_file", {"path": str(h / "missing.md")})
        self.assertIn("doesn't exist", r.error)
        r = self.inv("fs.read_file", {"pth": "x"})
        self.assertIn("missing 'path'", r.error)

    def test_open_and_refuse_programs(self):
        (self.rig.home / "pic.png").write_bytes(b"png")
        (self.rig.home / "setup.exe").write_bytes(b"MZ")
        self.assertTrue(self.inv("app.open", {"target": str(self.rig.home / "pic.png")}).ok)
        self.assertTrue(self.inv("app.open", {"target": "notepad"}).ok)
        r = self.inv("app.open", {"target": str(self.rig.home / "setup.exe")})
        self.assertFalse(r.ok)
        self.assertIn("run a program", r.error)
        self.assertEqual(len(self.rig.opened), 2)

    def test_reminders(self):
        r = self.inv("clock.set_reminder", {"text": "check the oven", "in_minutes": 10})
        self.assertTrue(r.ok, r.error)
        self.assertIn("in 10 minutes", r.output)
        self.assertIn("check the oven", self.inv("clock.list_reminders", {}).output)
        self.assertFalse(self.inv("clock.set_reminder", {"text": "x"}).ok, "needs a time")
        self.assertIn("past", self.inv("clock.set_reminder", {"text": "x", "at": "2020-01-01 09:00"}).error)
        rid = self.rig.reminders.upcoming()[0]["id"]
        fired = self.rig.reminders.check(now=time.time() + 11 * 60)
        self.assertEqual([f["text"] for f in fired], ["check the oven"])
        self.assertEqual(self.rig.fired[0]["id"], rid)
        self.assertEqual(self.rig.reminders.upcoming(), [])
        # missed while off: fires on the next check, marked
        self.rig.reminders.add("stretch", in_minutes=1)
        later = self.rig.reminders.check(now=time.time() + 3600)
        self.assertTrue(later[0]["missed"])
        self.assertIn(time.strftime("%Y"), self.inv("clock.now", {}).output)

    def test_unknown_tool_and_budget(self):
        self.assertIn("no tool called", self.inv("fs.format_disk", {}).error)
        self.rig.gov.policy["budgets"]["tool_calls_per_request"] = 2
        for _ in range(2):
            self.assertTrue(self.rig.brain.actions.invoke("clock.now", {}, goal="", request_id="b", thread_id="main",
                                                          step_id="s1", step_span="sp").ok)
        r = self.rig.brain.actions.invoke("clock.now", {}, goal="", request_id="b", thread_id="main",
                                          step_id="s1", step_span="sp")
        self.assertTrue(r.denied)


class TestChannelTools(unittest.TestCase):
    def test_typed_answers(self):
        self.assertEqual(typed_answer("yes"), "once")
        self.assertEqual(typed_answer("yeah, always"), "standing")
        self.assertEqual(typed_answer("ok for this session"), "session")
        self.assertEqual(typed_answer("no"), "deny")
        self.assertIsNone(typed_answer("what's the weather"))

    def test_tools_view_answer_and_typed_yes(self):
        rig = ToolRig(lambda b: "")
        srv = make_server("127.0.0.1", 0, perception=rig.perception, brain=rig.brain, hub=rig.hub, memory=rig.memory,
                          status_fn=lambda: {}, actions=rig.brain.actions, gov=rig.gov, reminders=rig.reminders)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def call(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=json.dumps(body) if body is not None else None,
                      headers={"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        try:
            target = rig.home / "r.md"
            target.write_text("old", encoding="utf-8")
            rig.mock.script = act_script([("fs.overwrite_file", {"path": str(target), "content": "new"})])
            rig.perception.perceive  # noqa: B018
            p = rig.perception.perceive("update r.md")
            rig.brain.submit(p)
            deadline = time.time() + 10
            while time.time() < deadline and not rig.brain.actions.asks.pending():
                time.sleep(0.02)
            status, view = call("GET", "/v1/tools")
            self.assertEqual(status, 200)
            self.assertEqual(len(view["pending"]), 1)
            self.assertIn("fs.list_dir", [c["name"] for c in view["catalog"]])
            self.assertTrue(next(c for c in view["catalog"] if c["name"] == "fs.overwrite_file")["asks"])
            status, body = call("POST", "/v1/say", {"text": "yes, always"})
            self.assertEqual(body, {"answered": "standing"})
            deadline = time.time() + 10
            while time.time() < deadline and target.read_text(encoding="utf-8") != "new":
                time.sleep(0.02)
            self.assertEqual(target.read_text(encoding="utf-8"), "new")
            time.sleep(0.2)
            status, view = call("GET", "/v1/tools")
            self.assertEqual([g["capability"] for g in view["grants"]], ["fs.overwrite_file"])
            self.assertTrue(any(a.get("kind") == "grant" for a in view["recent_actions"]))
            g = view["grants"][0]
            self.assertEqual(call("POST", "/v1/grants/revoke", {"capability": g["capability"], "scope": g["scope"]})[0], 200)
            self.assertEqual(call("GET", "/v1/tools")[1]["grants"], [])
            self.assertIn("policy.grant.revoked", [e["type"] for e in rig.events])
            self.assertEqual(call("POST", "/v1/answer", {"answer": "once"})[0], 409, "nothing pending")
        finally:
            srv.shutdown()
            rig.close()


if __name__ == "__main__":
    unittest.main()
