"""Tools and permissions (ADR-0017): places, file basics, the change journal, drives, asks, reminders, audit."""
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
from jason.l4_action import BUILT_IN, targets_of
from jason.l4_action.drives import DriveWatcher
from jason.l4_action.reminders import Reminders
from jason.l7_governance import AuditLog, Governance, canon, load_policy


def act_script(plan):
    """A mock brain that runs `plan` (a list of (tool, args)) in the ACT loop, then drafts `reply`."""
    def script(body):
        msgs = body["messages"]
        system = msgs[0]["content"]
        if "STAGE: TURN" in system:  # ADR-0027: one loop; the last step carries the reply
            n = sum(1 for m in msgs if m["role"] == "user" and m["content"].startswith("RESULT of"))
            if n < len(plan):
                tool, args = plan[n]
                return json.dumps({"thought": f"step {n}", "tool": tool, "args": args, "reply": ""})
            results = " | ".join(m["content"].splitlines()[0] for m in msgs if m["content"].startswith("RESULT of"))
            made = "RESULT of fs.create_file: ok" in results
            return json.dumps({"thought": "finished", "tool": "done", "args": {},
                               "reply": "Done. " + ("I made notes-summary.md next to it." if made else "Checked.")})
        if "STAGE: DRAFT" in system:
            notes = system.split("WORKING NOTES:", 1)[1]
            return "Done. " + ("I made notes-summary.md next to it." if "fs.create_file" in notes else "Checked.")
        return default_script(body)
    return script


class ToolRig(Rig):
    """A Rig with a temp 'Documents' place (look and change) and a reminders service."""

    def __init__(self, script, **kw):
        super().__init__(script, **kw)
        self.home = Path(tempfile.mkdtemp()) / "Documents"
        self.home.mkdir()
        self.outside = Path(tempfile.mkdtemp()) / "Elsewhere"
        self.outside.mkdir()
        self.gov.places.set(str(self.home), "change")
        self.fired: list[dict] = []
        self.reminders = Reminders(self.data / "reminders.json", on_fire=self.fired.append, popup=False)
        self.opened: list[str] = []
        a = self.brain.actions
        a.reminders, a.opener, a.root, a.data_dir = self.reminders, self.opened.append, self.proj, self.data
        a.services["home"] = self.home.parent     # a temp "Home" around the Documents place (not a place itself)

    def inv(self, cap, args, rid=None):
        return self.brain.actions.invoke(cap, args, goal="test", request_id=rid or ("r-" + cap), thread_id="main",
                                         step_id="s1", step_span="sp")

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
        """From one request: look in a folder, read a file, write a summary beside it, report."""
        rig = None
        try:
            rig = ToolRig(lambda b: "")
            folder = str(rig.home).replace("\\", "/")
            (rig.home / "notes.md").write_text("# Notes\nBuy film.\nCall Sam.\n", encoding="utf-8")
            rig.mock.script = act_script([("fs.list", {"path": folder}), ("fs.read", {"path": folder + "/notes.md"}),
                                          ("fs.create_file", {"path": folder + "/notes-summary.md",
                                                              "content": "Two to-dos: film, Sam.\n"})])
            rid, out = rig.say("summarize the notes file in my documents folder into a new file next to it")
            self.assertEqual((rig.home / "notes-summary.md").read_text(encoding="utf-8"), "Two to-dos: film, Sam.\n")
            self.assertIn("notes-summary.md", out[-1]["text"])
            route = next(e for e in rig.events if e["type"] == "brain.route.decided" and e["request_id"] == rid)
            self.assertEqual((route["payload"]["request_class"], route["payload"]["path"]), ("task_tool", "one"))
            caps = [e["payload"]["capability"] for e in tool_events(rig, "tool.requested")]
            self.assertEqual(caps, ["fs.list", "fs.read", "fs.create_file"])
            for t in ("tool.validated", "tool.permission.query", "policy.decision", "tool.permitted", "tool.audit",
                      "tool.started", "tool.completed", "brain.step.tool_result"):
                self.assertEqual(len(tool_events(rig, t)), 3, t)
            permitted = tool_events(rig, "tool.permitted")[0]["payload"]
            self.assertEqual((permitted["grant_type"], permitted["decided_by"]), ("place", "policy"))
            self.assertTrue(rig.gov.audit.verify())
            self.assertTrue(any(m["type"] == "status" and m.get("stage") == "act" for m in out), "chat shows the work")
        finally:
            if rig:
                rig.close()

    def test_outside_a_place_asks_and_always_adds_the_folder(self):
        rig = ToolRig(lambda b: "")
        try:
            target = rig.outside / "report.md"
            target.write_text("old", encoding="utf-8")
            path = str(target).replace("\\", "/")
            rig.mock.script = act_script([("fs.edit_file", {"path": path, "content": "new"})])
            asks_seen = []
            real = rig.brain.actions.asker
            rig.brain.actions.asker = lambda tid, info: (asks_seen.append(info), real(tid, info))
            rig.ask_answerer("always")
            rid, out = rig.say("update report.md in the Elsewhere folder to say new")
            self.assertEqual(target.read_text(encoding="utf-8"), "new")
            self.assertEqual(len(asks_seen), 1)
            self.assertIn("change report.md", asks_seen[0]["prompt"])
            self.assertIn("I can undo it", asks_seen[0]["prompt"])
            self.assertEqual(asks_seen[0]["options"], ["once", "always", "deny"])
            self.assertIn("Elsewhere", asks_seen[0]["always_words"])
            self.assertTrue(any(m["type"] == "ask" for m in out), "the question reaches the chat")
            self.assertIn("tool.confirm.needed", rig.types(rid))
            self.assertIn("brain.waiting_for_user", rig.types(rid))
            permitted = [e for e in tool_events(rig, "tool.permitted") if e["request_id"] == rid][-1]["payload"]
            self.assertEqual((permitted["grant_type"], permitted["decided_by"]), ("always", "user"))
            changed = tool_events(rig, "policy.place.changed")[-1]["payload"]
            self.assertEqual((changed["place"], changed["level"]), (canon(rig.outside), "change"))
            backups = list((rig.data / "backups").rglob("*report.md"))
            self.assertEqual([b.read_text(encoding="utf-8") for b in backups], ["old"], "the old version is kept")
            saved = json.loads((rig.data / "places.json").read_text(encoding="utf-8"))
            self.assertIn({"path": canon(rig.outside), "level": "change"},
                          [{"path": p["path"], "level": p["level"]} for p in saved["places"]])

            # second time: no question, the place covers it
            rig.mock.script = act_script([("fs.edit_file", {"path": path, "content": "newer"})])
            asks_seen.clear()
            rid2, _ = rig.say("update report.md again to say newer")
            self.assertEqual(target.read_text(encoding="utf-8"), "newer")
            self.assertEqual(asks_seen, [])
            d = [e for e in tool_events(rig, "policy.decision") if e["request_id"] == rid2][-1]["payload"]
            self.assertEqual(d["rule"], "6 inside a place")

            # Ian takes it back → it asks again
            rig.gov.places.set(str(rig.outside), "none")
            self.assertEqual(rig.gov.decide("fs.edit_file", [("path", canon(target), "change")]).decision, "ask")
        finally:
            rig.close()

    def test_denied_and_unanswered_asks_are_reported_not_hidden(self):
        rig = ToolRig(lambda b: "")
        try:
            f = rig.outside / "x.txt"
            f.write_text("hi", encoding="utf-8")
            rig.gov.policy.setdefault("escalation", {})["ask_timeout_s"] = 0.3
            rig.mock.script = act_script([("fs.read", {"path": str(f)})])
            rid, out = rig.say("read x.txt in the Elsewhere folder")  # nobody answers
            denied = [e["payload"] for e in tool_events(rig, "tool.denied") if e["request_id"] == rid]
            self.assertEqual(denied[0]["reason"], "no answer within an hour")
            self.assertNotIn("tool.started", rig.types(rid))
            rig.ask_answerer("deny")
            rid, out = rig.say("read x.txt in the Elsewhere folder")
            denied = [e["payload"] for e in tool_events(rig, "tool.denied") if e["request_id"] == rid]
            self.assertEqual((denied[0]["reason"], denied[0]["decided_by"]), ("Ian said no", "user"))
        finally:
            rig.close()


class TestPlaces(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "Truly"
        (self.root / "config").mkdir(parents=True)
        src = Path(__file__).resolve().parent.parent / "config" / "policy.toml"
        (self.root / "config" / "policy.toml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        self.gov = Governance(self.root, self.root / "data", load_policy(self.root))

    def d(self, path, effect="look"):
        return self.gov.decide("x", [("path", canon(path), effect)]).decision

    def test_her_own_folder_is_look_only(self):
        self.assertEqual(self.d(self.root / "config" / "policy.toml"), "allow")
        self.assertEqual(self.d(self.root / "config" / "evil.toml", "make"), "deny")
        self.assertEqual(self.d(self.root / "config" / "policy.toml", "change"), "deny")
        self.assertEqual(self.d(self.root / "data" / "places.json", "change"), "deny", "she can't edit her own permissions")
        self.assertEqual(self.d(self.root / "core", "remove"), "deny")
        self.assertEqual(self.d(self.root / "workspace" / "draft.md", "make"), "deny", "no workspace (ADR-0025)")
        self.gov.places.set(str(self.root / "config"), "change")
        self.assertEqual(self.d(self.root / "config" / "policy.toml", "change"), "deny", "no place unlocks her own code")

    def test_home_folders_ask_until_ian_adds_them_and_off_limits(self):
        home = Path.home()
        # 2026-12-04: by default she only has her own folder; everything else asks until Ian adds it
        self.assertEqual(self.d(home / "Documents"), "ask")
        self.assertEqual(self.d(home / "Desktop" / "new.txt", "make"), "ask")
        self.assertEqual({p["path"] for p in self.gov.places.listing()},
                         {canon(self.root)})
        self.gov.places.set(str(home / "Desktop"), "change")
        self.assertEqual(self.d(home / "Desktop" / "new.txt", "make"), "allow")
        self.assertEqual(self.d(home / "Desktop" / "new.txt", "change"), "allow", "changes are undoable")
        self.assertEqual(self.d(home / "Desktop" / "new.txt", "remove"), "ask", "the Recycle Bin always asks")
        self.gov.places.set(str(home / "Documents"), "change")
        self.assertEqual(self.d(home / ".ssh" / "id_rsa"), "deny")
        self.assertEqual(self.d(home / "Documents" / "keys" / "server.pem"), "deny")
        self.assertEqual(self.d(home / "AppData" / "Roaming" / "x"), "deny")
        self.assertEqual(self.d(Path(tempfile.gettempdir()) / "x.txt"), "ask")

    def test_most_specific_place_wins_and_off_means_never(self):
        docs = Path.home() / "Documents"
        self.gov.places.set(str(docs), "change")
        self.gov.places.set(str(docs / "Private"), "off")
        self.gov.places.set(str(docs / "Archive"), "look")
        self.assertEqual(self.d(docs / "Private" / "diary.txt"), "deny")
        self.assertEqual(self.d(docs / "Archive" / "a.txt"), "allow")
        self.assertEqual(self.d(docs / "Archive" / "a.txt", "change"), "ask")
        d = self.gov.decide("x", [("path", canon(docs / "Archive" / "a.txt"), "change")])
        self.assertEqual(d.offer, {"kind": "place", "path": canon(docs / "Archive"), "level": "change"})
        self.assertEqual(self.d(docs / "a.txt", "change"), "allow")
        self.gov.places.set(str(docs / "Private"), "none")
        self.assertEqual(self.d(docs / "Private" / "diary.txt"), "allow", "back to the Documents place")
        levels = {p["path"]: (p["level"], p["by"]) for p in self.gov.places.listing()}
        self.assertEqual(levels[canon(docs / "Archive")], ("look", "ian"))
        self.assertEqual(levels[canon(docs)], ("change", "ian"))

    def test_kill_switch_stops_everything(self):
        (self.root / "data").mkdir(exist_ok=True)
        (self.root / "data" / "KILL").write_text("x")
        self.assertEqual(self.gov.decide("clock.now", []).decision, "deny")

    def test_apps(self):
        c = BUILT_IN["pc.open"]
        self.assertEqual(self.gov.decide("pc.open", [("app", "notepad", "look")]).decision, "allow")
        d = self.gov.decide("pc.open", [("app", "regedit", "look")])
        self.assertEqual((d.decision, d.offer), ("ask", {"kind": "app", "app": "regedit"}))
        self.gov.places.allow_app("regedit")
        self.assertEqual(self.gov.decide("pc.open", [("app", "regedit", "look")]).decision, "allow")
        t, _ = targets_of(c, {"target": "Notepad"}, self.root, {})
        self.assertEqual(t[0][:2], ("app", "notepad"))
        t, _ = targets_of(c, {"target": "~/Documents/a.txt"}, self.root, {})
        self.assertTrue(t[0][1].endswith("/Documents/a.txt"))

    def test_audit_chain_verifies_after_1000_entries(self):
        log = AuditLog(self.root / "data" / "audit2.ndjson")
        for i in range(1000):
            log.append({"kind": "tool", "i": i})
        self.assertTrue(log.verify())
        self.assertEqual(log.tail(3)[0]["i"], 999)


class TestFileBasics(unittest.TestCase):
    def setUp(self):
        self.rig = ToolRig(lambda b: "")
        self.h = self.rig.home

    def tearDown(self):
        self.rig.close()

    def inv(self, cap, args):
        return self.rig.inv(cap, args)

    def test_look(self):
        h = self.h
        (h / "sub").mkdir()
        (h / "a.md").write_text("alpha\nthe needle is here\n", encoding="utf-8")
        (h / "sub" / "b.txt").write_text("beta", encoding="utf-8")
        (h / "bin.dat").write_bytes(b"\x00\x01\x02")
        r = self.inv("fs.list", {"path": str(h)})
        self.assertTrue(r.ok, r.error)
        self.assertTrue(r.output.splitlines()[1].startswith("[folder] sub"), r.output)
        r = self.inv("fs.search", {"folder": str(h), "text": "NEEDLE"})
        self.assertIn("a.md", r.output)
        self.assertIn("line 2", r.output)
        self.assertIn("1 found", r.summary)
        r = self.inv("fs.search", {"folder": str(h), "name": "b"})
        self.assertIn("b.txt", r.output, "a plain name is a part-of-the-name match")
        (h / "Recording Data").mkdir()
        r = self.inv("fs.search", {"folder": str(h), "name": "recording_data"})
        self.assertIn("Recording Data/", r.output, "capitals, spaces and underscores don't matter (2026-12-06)")
        r = self.inv("fs.info", {"path": str(h / "sub")})
        self.assertIn("folder with 1 item", r.output)
        r = self.inv("fs.read", {"path": str(h / "bin.dat")})
        self.assertIn("isn't a text file", r.error)
        r = self.inv("fs.read", {"path": str(h / "missing.md")})
        self.assertIn("nothing fits", r.error, "a missing file is searched for everywhere first (ADR-0028)")
        self.assertIn("Don't make it", r.error)
        r = self.inv("fs.read", {"pth": "x"})
        self.assertIn("missing 'path'", r.error)

    def test_make_move_rename_and_never_replace(self):
        h = self.h
        r = self.inv("fs.new_folder", {"path": str(h / "Taxes" / "2026")})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((h / "Taxes" / "2026").is_dir())
        (h / "receipt.pdf").write_bytes(b"%PDF")
        r = self.inv("fs.move", {"path": str(h / "receipt.pdf"), "to": str(h / "Taxes" / "2026")})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((h / "Taxes" / "2026" / "receipt.pdf").exists())
        self.assertFalse((h / "receipt.pdf").exists())
        r = self.inv("fs.rename", {"path": str(h / "Taxes" / "2026" / "receipt.pdf"), "new_name": "Receipt - Jan.pdf"})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((h / "Taxes" / "2026" / "Receipt - Jan.pdf").exists())
        self.assertIn("a name can't contain", self.inv("fs.rename", {"path": str(h / "Taxes"), "new_name": "a/b"}).error)
        (h / "other.pdf").write_bytes(b"x")
        r = self.inv("fs.rename", {"path": str(h / "other.pdf"), "new_name": "Receipt - Jan.pdf"})
        self.assertTrue(r.ok, "different folder, no clash")
        r = self.inv("fs.move", {"path": str(h / "Receipt - Jan.pdf"), "to": str(h / "Taxes" / "2026")})
        self.assertIn("already something called", r.error)
        self.assertEqual((h / "Receipt - Jan.pdf").read_bytes(), b"x", "nothing replaced")
        r = self.inv("fs.copy", {"path": str(h / "Taxes"), "to": str(h / "Taxes copy")})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((h / "Taxes copy" / "2026" / "Receipt - Jan.pdf").exists())
        self.assertIn("into itself", self.inv("fs.move", {"path": str(h / "Taxes"), "to": str(h / "Taxes" / "2026")}).error)
        r = self.inv("fs.create_file", {"path": str(h / "todo.md"), "content": "x"})
        self.assertTrue(r.ok)
        self.assertIn("already exists", self.inv("fs.create_file", {"path": str(h / "todo.md"), "content": "y"}).error)
        r = self.inv("fs.edit_file", {"path": str(h / "todo.md"), "content": "y", "add_to_end": True})
        self.assertEqual((h / "todo.md").read_text(encoding="utf-8"), "x\ny")

    def test_remove_empty_folders_only_and_bin_asks(self):
        h = self.h
        (h / "empty").mkdir()
        (h / "full").mkdir()
        (h / "full" / "keep.txt").write_text("k")
        self.assertTrue(self.inv("fs.remove_empty_folder", {"path": str(h / "empty")}).ok)
        self.assertFalse((h / "empty").exists())
        r = self.inv("fs.remove_empty_folder", {"path": str(h / "full")})
        self.assertIn("isn't empty", r.error)
        self.assertTrue((h / "full" / "keep.txt").exists())
        self.rig.ask_answerer("deny")
        r = self.inv("fs.recycle", {"path": str(h / "full")})
        self.assertTrue(r.denied)
        self.assertTrue((h / "full").exists())
        self.rig.ask_answerer("once")
        r = self.inv("fs.recycle", {"path": str(h / "full")})
        self.assertTrue(r.ok, r.error)
        self.assertFalse((h / "full").exists())
        asked = [e for e in self.rig.events if e["type"] == "tool.confirm.needed"]
        self.assertEqual(len(asked), 2)
        self.assertIn("Recycle Bin", asked[-1]["payload"]["prompt"])
        self.assertEqual(self.inv("fs.recycle", {"path": str(Path.home() / "Documents")}).denied, True, "protected: no ask")

    def test_every_change_can_be_undone(self):
        h = self.h
        self.inv("fs.new_folder", {"path": str(h / "Box")})
        (h / "a.txt").write_text("one", encoding="utf-8")
        self.inv("fs.move", {"path": str(h / "a.txt"), "to": str(h / "Box")})
        self.inv("fs.rename", {"path": str(h / "Box" / "a.txt"), "new_name": "b.txt"})
        self.inv("fs.edit_file", {"path": str(h / "Box" / "b.txt"), "content": "two"})
        self.inv("fs.create_file", {"path": str(h / "new.md"), "content": "made"})
        recent = self.inv("fs.recent_changes", {})
        self.assertIn("Created", recent.output)
        # undo newest first
        r = self.inv("fs.undo", {})
        self.assertTrue(r.ok, r.error)
        self.assertFalse((h / "new.md").exists())
        self.assertEqual(len(list((self.rig.data / "undone").rglob("new.md"))), 1, "set aside, not deleted")
        self.assertTrue(self.inv("fs.undo", {}).ok)
        self.assertEqual((h / "Box" / "b.txt").read_text(encoding="utf-8"), "one")
        self.assertTrue(self.inv("fs.undo", {}).ok)
        self.assertTrue((h / "Box" / "a.txt").exists())
        self.assertTrue(self.inv("fs.undo", {}).ok)
        self.assertTrue((h / "a.txt").exists())
        self.assertTrue(self.inv("fs.undo", {}).ok)
        self.assertFalse((h / "Box").exists(), "the empty folder she made is gone again")
        self.assertIn("no change of mine to undo", self.inv("fs.undo", {}).error)
        undone = [e["payload"] for e in self.rig.events if e["type"] == "fs.change.undone"]
        self.assertEqual((len(undone), undone[0]["actor"]), (5, "truly"))
        self.assertTrue(all(c["undone"] for c in self.rig.brain.actions.journal.recent() if c["undo"]))

    def test_a_file_changed_since_she_made_it_is_left_alone(self):
        self.inv("fs.create_file", {"path": str(self.h / "n.md"), "content": "mine"})
        (self.h / "n.md").write_text("Ian's edit", encoding="utf-8")
        self.assertIn("has changed since", self.inv("fs.undo", {}).error)
        self.assertTrue((self.h / "n.md").exists())

    def test_open_and_refuse_programs(self):
        (self.h / "pic.png").write_bytes(b"png")
        (self.h / "setup.exe").write_bytes(b"MZ")
        self.assertTrue(self.inv("pc.open", {"target": str(self.h / "pic.png")}).ok)
        self.assertTrue(self.inv("pc.open", {"target": "notepad"}).ok)
        r = self.inv("pc.open", {"target": str(self.h / "setup.exe")})
        self.assertIn("start it with pc.run", r.error)
        self.rig.ask_answerer("deny")
        self.assertTrue(self.inv("pc.open", {"target": "regedit"}).denied, "not on the apps list: asks")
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
        self.rig.reminders.add("stretch", in_minutes=1)
        later = self.rig.reminders.check(now=time.time() + 3600)
        self.assertTrue(later[0]["missed"])
        self.assertIn(time.strftime("%Y"), self.inv("clock.now", {}).output)

    def test_unknown_tool_and_budget(self):
        self.assertIn("no tool called", self.inv("fs.format_disk", {}).error)
        self.assertIn("no tool called", self.inv("proc.run_script", {}).error, "the sandbox is gone (ADR-0017)")
        # budgets are per kind of work (2026-12-06): using up one kind leaves the others
        self.rig.gov.policy["budgets"].update({"other": 2, "looking": 3})
        for _ in range(2):
            self.assertTrue(self.rig.inv("clock.now", {}, rid="b").ok)
        r = self.rig.inv("clock.now", {}, rid="b")
        self.assertTrue(r.denied)
        self.assertIn("used all 2 other actions", r.error)
        ex = [e["payload"] for e in self.rig.events if e["type"] == "policy.budget.exhausted"]
        self.assertEqual(ex[-1]["meter"], "other")
        for _ in range(3):
            self.assertTrue(self.rig.inv("fs.list", {"path": str(self.h)}, rid="b").ok, "looking has its own budget")
        self.assertIn("looks and searches", self.rig.inv("fs.list", {"path": str(self.h)}, rid="b").error)
        self.rig.gov.policy["budgets"].update({"tool_calls_per_request": 2})
        self.assertTrue(self.rig.inv("fs.list", {"path": str(self.h)}, rid="c").ok)
        self.assertTrue(self.rig.inv("clock.now", {}, rid="c").ok)
        self.assertIn("actions in all", self.rig.inv("clock.now", {}, rid="c").error)


class TestDrives(unittest.TestCase):
    def test_plugging_in_and_out_is_announced(self):
        drives = [{"path": "C:", "label": "Windows", "kind": "fixed", "total": 100, "free": 50}]
        events, added = [], []
        w = DriveWatcher(lambda t, p: events.append((t, p)), lister=lambda: list(drives), on_added=added.append)
        w.check()
        self.assertEqual(events, [], "the first look is the baseline")
        drives.append({"path": "E:", "label": "SANDISK", "kind": "removable", "total": 64, "free": 60})
        w.check()
        self.assertEqual(events[-1][0], "fs.drive.added")
        self.assertEqual((events[-1][1]["drive"], events[-1][1]["label"]), ("E:", "SANDISK"))
        self.assertEqual(added[0]["path"], "E:")
        drives.pop()
        w.check()
        self.assertEqual(events[-1][0], "fs.drive.removed")
        self.assertEqual(len(w.current()), 1)

    def test_drive_events_validate_and_new_drives_ask(self):
        rig = ToolRig(lambda b: "")
        try:
            lst = [{"path": "/", "label": "", "kind": "fixed", "total": 1, "free": 1}]
            w = DriveWatcher(lambda t, p: rig.bus.publish(t, p), lister=lambda: list(lst))
            w.check()
            lst.append({"path": "E:", "label": "USB", "kind": "removable", "total": 1, "free": 1})
            w.check()
            self.assertIn("fs.drive.added", [e["type"] for e in rig.events])
            rig.brain.actions.services["drives"] = w
            out = rig.inv("fs.list_drives", {}).output
            self.assertIn("E:  USB  removable", out)
            self.assertIn("I'd have to ask", out)
            self.assertEqual(rig.gov.decide("fs.list", [("path", "E:", "look")]).decision, "ask")
        finally:
            rig.close()


class TestChannelTools(unittest.TestCase):
    def test_typed_answers(self):
        self.assertEqual(typed_answer("yes"), "once")
        self.assertEqual(typed_answer("yeah, always"), "always")
        self.assertEqual(typed_answer("yes from now on"), "always")
        self.assertEqual(typed_answer("no"), "deny")
        self.assertIsNone(typed_answer("what's the weather"))

    def test_tools_view_answer_places_and_undo(self):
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
            target = rig.outside / "r.md"
            target.write_text("old", encoding="utf-8")
            rig.mock.script = act_script([("fs.edit_file", {"path": str(target), "content": "new"})])
            rig.brain.submit(rig.perception.perceive("update r.md"))
            deadline = time.time() + 10
            while time.time() < deadline and not rig.brain.actions.asks.pending():
                time.sleep(0.02)
            status, view = call("GET", "/v1/tools")
            self.assertEqual(status, 200)
            self.assertEqual(len(view["pending"]), 1)
            names = [c["name"] for c in view["catalog"]]
            for n in ("fs.list", "fs.move", "fs.rename", "fs.new_folder", "fs.remove_empty_folder", "fs.list_drives",
                      "fs.undo", "pc.open", "clock.set_reminder"):
                self.assertIn(n, names)
            self.assertNotIn("proc.run_script", names)
            status, body = call("POST", "/v1/say", {"text": "yes, always"})
            self.assertEqual(body, {"answered": "always"})
            deadline = time.time() + 10
            while time.time() < deadline and target.read_text(encoding="utf-8") != "new":
                time.sleep(0.02)
            self.assertEqual(target.read_text(encoding="utf-8"), "new")
            time.sleep(0.2)
            status, view = call("GET", "/v1/tools")
            mine = [p for p in view["places"] if p["by"] == "ian"]
            self.assertIn(canon(rig.outside), [p["path"] for p in mine])
            self.assertTrue(any(a.get("kind") == "place" for a in view["recent_actions"]))
            self.assertEqual(view["changes"][0]["undo"]["kind"], "restore")
            # Ian undoes it from the Tools tab
            self.assertEqual(call("POST", "/v1/changes/undo", {"id": view["changes"][0]["id"]})[0], 202)
            deadline = time.time() + 10
            while time.time() < deadline and target.read_text(encoding="utf-8") != "old":
                time.sleep(0.02)
            self.assertEqual(target.read_text(encoding="utf-8"), "old")
            time.sleep(0.1)
            self.assertEqual([e["payload"]["actor"] for e in rig.events if e["type"] == "fs.change.undone"], ["ian"])
            # Ian removes the place and turns another off
            self.assertEqual(call("POST", "/v1/places", {"path": str(rig.outside), "level": "none"})[0], 200)
            self.assertEqual(call("POST", "/v1/places", {"path": str(rig.home), "level": "off"})[0], 200)
            self.assertEqual(call("POST", "/v1/places", {"path": str(rig.home), "level": "bogus"})[0], 400)
            self.assertEqual(rig.gov.decide("fs.read", [("path", canon(rig.home / "a"), "look")]).decision, "deny")
            self.assertIn("policy.place.changed", [e["type"] for e in rig.events])
            self.assertEqual(call("POST", "/v1/apps", {"app": "winword", "allowed": True})[0], 200)
            self.assertTrue(rig.gov.places.app_allowed("winword"))
            self.assertEqual(call("POST", "/v1/answer", {"answer": "once"})[0], 409, "nothing pending")
            self.assertEqual(call("POST", "/v1/grants/revoke", {})[0], 404, "the old grants endpoint is gone")
        finally:
            srv.shutdown()
            rig.close()


if __name__ == "__main__":
    unittest.main()


class TestFindingThings(unittest.TestCase):
    """2026-12-06: she guessed paths for "recording data" twice and then tried to make the folder."""

    def setUp(self):
        self.rig = ToolRig(lambda b: "")
        self.h = self.rig.home

    def tearDown(self):
        self.rig.close()

    def test_underscores_and_capitals_never_matter(self):
        """Ian, 2026-12-06: she typed recording_data, looked for that exact name once, and gave up (ADR-0028)."""
        real = self.h / "Recording Data"
        real.mkdir()
        r = self.rig.inv("fs.list", {"path": str(self.h / "recording_data")})
        self.assertTrue(r.ok, r.error)
        self.assertIn(canon(real), r.output)
        self.assertIn("found", r.output.splitlines()[0])

    def test_a_wrong_folder_guess_is_found_by_searching_wider(self):
        real = self.h / "Music" / "Recording Data"
        real.mkdir(parents=True)
        r = self.rig.inv("fs.list", {"path": str(self.h / "Downloads" / "recording_data")})
        self.assertTrue(r.ok, r.error)
        self.assertIn(canon(real), r.output)
        caps = [e["payload"]["capability"] for e in tool_events(self.rig, "tool.requested")]
        self.assertEqual(sorted(caps), ["fs.find", "fs.list"], "the search is a real, audited tool call")

    def test_outside_her_places_she_asks_once_to_look_through_home(self):
        home = self.h.parent
        real = home / "Projects" / "Recording Data"
        real.mkdir(parents=True)
        self.rig.ask_answerer("always")
        r = self.rig.inv("fs.info", {"path": "C:/Users/someone/Downloads/recording data"})
        self.assertTrue(r.ok, r.error)
        self.assertIn(canon(real), r.output)
        self.assertEqual(self.rig.gov.places.level_of(canon(real))[0], "look", "'always' lets her look in Home")

    def test_several_matches_ask_and_none_says_where_she_looked(self):
        (self.h / "a" / "Twin").mkdir(parents=True)
        (self.h / "b" / "twin").mkdir(parents=True)
        r = self.rig.inv("fs.list", {"path": str(self.h / "Twin")})
        self.assertIn("several things fit", r.error)
        self.assertIn("ask him, naming them", r.error)
        r = self.rig.inv("fs.list", {"path": str(self.h / "Nothing Like It")})
        self.assertIn("nothing fits", r.error)
        self.assertIn(canon(self.h), r.error, "she says where she looked")

    def test_a_close_match_is_used_to_look_but_confirmed_before_a_change(self):
        (self.h / "Recording Data 2026").mkdir()
        r = self.rig.inv("fs.list", {"path": str(self.h / "recording_data_take")})
        self.assertTrue(r.ok, r.error)
        self.assertIn("Recording Data 2026", r.output)
        r = self.rig.inv("fs.rename", {"path": str(self.h / "recording_data_take"), "new_name": "Old"})
        self.assertIn("closest is", r.error)
        self.assertTrue((self.h / "Recording Data 2026").exists(), "nothing changed on a guess")

    def test_new_things_go_in_the_real_folder_and_never_duplicate_it(self):
        (self.h / "Recording Data").mkdir()
        r = self.rig.inv("fs.create_file", {"path": str(self.h / "recording_data" / "notes.txt"), "content": "hi"})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((self.h / "Recording Data" / "notes.txt").exists())
        r = self.rig.inv("fs.new_folder", {"path": str(self.h / "recording-data")})
        self.assertIn("already exists", r.error)
        self.assertFalse((self.h / "recording-data").exists())
        (self.h / "Song.wav").write_text("x")
        r = self.rig.inv("fs.move", {"path": str(self.h / "song.wav"), "to": str(self.h / "RECORDING_DATA")})
        self.assertTrue(r.ok, r.error)
        self.assertTrue((self.h / "Recording Data" / "Song.wav").exists())

    def test_connected_app_args_are_found_too(self):
        from jason.l4_action import Capability
        from jason.l4_action.locate import Locator
        real = self.h / "Music" / "Recording Data"
        real.mkdir(parents=True)
        a = self.rig.brain.actions
        loc = Locator(self.rig.gov, a.root, a.services["home"], lambda x: a.invoke(
            "fs.find", x, goal="t", request_id="r-app", thread_id="main", step_id="s1", step_span="sp"))
        cap = Capability("storm.add_folder", "make", 1000, "", {"project": ("str", True, ""),
                                                                 "folder": ("str", True, "")}, source="Storm")
        args = {"project": "Raw Audio", "folder": "recording_data"}
        loc.fix_args(cap, args)
        self.assertEqual(args, {"project": "Raw Audio", "folder": canon(real)})
        args = {"project": "Raw Audio", "folder": "C:/Users/x/Downloads/recording data"}
        loc.fix_args(cap, args)
        self.assertEqual(args["folder"], canon(real), "a wrong guess is replaced by the real folder")
        args = {"folder": "brand new mix name"}
        loc.fix_args(cap, args)
        self.assertEqual(args["folder"], "brand new mix name", "a bare new name with no match is left for the app")

    def test_his_exact_case_through_the_whole_one_path_flow(self):
        """"add the recording data folder…": she guesses Downloads/recording_data; the tool finds the real one,
        the job carries on, and the reply only says what happened."""
        real = self.h / "Music" / "Recording Data"
        real.mkdir(parents=True)
        (real / "take1.wav").write_text("x")
        guess = str(self.h / "Downloads" / "recording_data").replace("\\", "/")
        self.rig.mock.script = act_script([("fs.list", {"path": guess})])
        rid, out = self.rig.say("look in my recording data folder")
        res = [e["payload"] for e in self.rig.events if e["type"] == "brain.step.tool_result"
               and e["payload"]["request_id"] == rid]
        self.assertTrue(res and res[0]["ok"], res)
        done = [e["payload"] for e in self.rig.events if e["type"] == "tool.completed"]
        self.assertTrue(any("Recording Data" in d["output_summary"] for d in done), done)
        self.assertEqual(out[-1]["type"], "done")

    def test_one_miss_never_ends_the_job(self):
        """If a tool says something isn't there and she tries to stop, she's told to look by name first."""
        (self.h / "Music" / "Raw Audio").mkdir(parents=True)
        seen = []

        def script(body):
            msgs = body["messages"]
            if "STAGE: TURN" not in msgs[0]["content"]:
                return default_script(body)
            last = msgs[-1]["content"]
            seen.append(last[:60])
            if last.startswith("CHECK: your last tool couldn't find"):
                return json.dumps({"thought": "look", "tool": "fs.find", "args": {"name": "raw_audio"}, "reply": ""})
            if last.startswith("RESULT of fs.find"):
                return json.dumps({"thought": "ok", "tool": "done", "args": {}, "reply": "Found it in Music."})
            if last.startswith("RESULT of"):
                return json.dumps({"thought": "gone", "tool": "done", "args": {}, "reply": "It isn't there."})
            return json.dumps({"thought": "try", "tool": "fs.info", "args": {"path": "Z:/nope/raw_audio"},
                               "reply": ""})
        orig = self.rig.brain.actions.invoke

        def info_says_missing(cap, args, **kw):     # an app-style "not found" (no path search can fix it)
            if cap == "fs.info":
                from jason.l4_action import ToolResult
                return ToolResult(False, error="project not found", output="ERROR: project not found")
            return orig(cap, args, **kw)
        self.rig.brain.actions.invoke = info_says_missing
        self.rig.mock.script = script
        self.rig.ask_answerer("once")
        rid, out = self.rig.say("open my raw audio project")
        self.assertTrue(any(s.startswith("CHECK: your last tool") for s in seen), seen)
        self.assertIn("Music", out[-1]["text"])

    # ---- Ian's 1.0.35 log, 2026-12-06: "can you locate the manifest studio backups folder"
    def _ians_folders(self):
        self.rig.gov.places.set(str(self.h.parent), "look")   # he answered "Always" to looking through Home
        proj = self.h / "Claude" / "Projects"
        backups = proj / "Manifest Studio" / "Backups"
        (backups / "TP-7" / "TP-7 MTP Device" / "library").mkdir(parents=True)
        (backups / "TP-7" / "TP-7 MTP Device" / "recordings").mkdir()
        (proj / "Manifest Studio" / "Projects").mkdir()
        (proj / "Truly" / "connections" / "manifest_studio").mkdir(parents=True)
        (proj / "Truly" / "connections" / "manifest_studio" / "truly-connection.toml").write_text("x")
        return backups

    def test_a_folder_said_as_one_name_is_found_as_a_path(self):
        """She asked for 'manifest_studio_backups'. The real folder is Manifest Studio/Backups; the two parents
        that only contain part of the name used to tie, so she stopped and asked."""
        backups = self._ians_folders()
        r = self.rig.inv("fs.find", {"name": "manifest_studio_backups"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.summary, f"Found 'manifest studio backups': {canon(backups)}")
        self.assertEqual(r.data["best"][0], canon(backups), "the real folder, not a parent that holds part of the name")
        r = self.rig.inv("fs.list", {"path": str(self.h / "manifest_studio_backups")})
        self.assertTrue(r.ok, r.error)
        self.assertIn("TP-7", r.output, "a tool given the made-up name lands in the real folder")

    def test_a_folder_windows_cant_open_is_a_plain_message(self):
        from unittest import mock
        backups = self._ians_folders()
        bad = backups / "TP-7" / "TP-7 MTP Device" / "recordings"
        real = os.scandir

        def scandir(p):
            if Path(p) == bad:
                raise OSError(22, "Invalid argument")
            return real(p)
        with mock.patch("jason.l4_action.files.os.scandir", scandir):
            r = self.rig.inv("fs.list", {"path": str(bad)})
        self.assertIn("can't be looked in; don't try it again", r.error)

    def test_his_manifest_studio_case_through_the_whole_flow(self):
        """The whole job, as she did it: find by the made-up name, then answer, with no ask and no browsing."""
        backups = self._ians_folders()

        def script(body):
            msgs = body["messages"]
            if "STAGE: TURN" not in msgs[0]["content"]:
                return default_script(body)
            last = msgs[-1]["content"]
            if last.startswith("RESULT of fs.find"):
                path = last.splitlines()[2].split("/  (")[0]
                return json.dumps({"thought": "got it", "tool": "done", "args": {},
                                   "reply": f"It's here: {path}"})
            return json.dumps({"thought": "find", "tool": "fs.find", "args": {"name": "manifest_studio_backups"},
                               "reply": ""})
        self.rig.mock.script = script
        rid, out = self.rig.say("can you locate the manifest studio backups folder")
        self.assertIn(canon(backups), out[-1]["text"])
        self.assertEqual(self.rig.brain.actions.asks.pending(), [])
        caps = [e["payload"]["capability"] for e in tool_events(self.rig, "tool.requested")]
        self.assertEqual(caps, ["fs.find"])

    def test_she_cannot_go_round_in_circles(self):
        """After his answer she re-ran the same search 5 times and walked the same 4 folders 4 times."""
        backups = self._ians_folders()
        seen = []

        def script(body):
            msgs = body["messages"]
            if "STAGE: TURN" not in msgs[0]["content"]:
                return default_script(body)
            seen.append(msgs[-1]["content"][:80])
            if sum("not run, you already did exactly this" in m["content"] for m in msgs) >= 3:
                return json.dumps({"thought": "stop", "tool": "done", "args": {}, "reply": "It's Manifest Studio's "
                                   "Backups folder; inside is a TP-7 backup."})
            return json.dumps({"thought": "again", "tool": "fs.list", "args": {"path": str(backups)}, "reply": ""})
        self.rig.mock.script = script
        rid, out = self.rig.say("what do you think")
        lists = [e for e in tool_events(self.rig, "tool.requested") if e["payload"]["capability"] == "fs.list"]
        self.assertEqual(len(lists), 1, "the same look runs once")
        self.assertTrue(any("not run, you already did" in s for s in seen))
        self.assertIn("Backups", out[-1]["text"])

    def test_asking_her_to_do_something_goes_to_the_tools(self):
        from jason.l1_perception import Percept
        from jason.l3_brain.router import heuristic
        for t in ["take that newproject you made and rename it to Raw Audio",
                  "add the recording data folder to that project"]:
            self.assertEqual(heuristic(Percept("r", "t", "text", "text", t, "now")).request_class, "task_tool", t)
        for t in ["How are you doing today?", "I love that song"]:
            self.assertNotEqual(heuristic(Percept("r", "t", "text", "text", t, "now")).request_class, "task_tool", t)


def make_lnk(target: str) -> bytes:
    """A minimal Windows shortcut (MS-SHLLINK) whose LinkInfo points at `target`."""
    import struct
    header = bytearray(0x4C)
    struct.pack_into("<I", header, 0, 0x4C)
    struct.pack_into("<I", header, 0x14, 0x02)                   # HasLinkInfo
    vol = struct.pack("<IIII", 0x11, 3, 0x1234, 0x10) + b"\0"
    base = target.encode("latin-1") + b"\0"
    suffix = b"\0"
    base_off = 0x1C + len(vol)
    suffix_off = base_off + len(base)
    size = suffix_off + len(suffix)
    info = struct.pack("<IIIIIII", size, 0x1C, 1, 0x1C, base_off, 0, suffix_off) + vol + base + suffix
    return bytes(header) + info


class TestPrograms(unittest.TestCase):
    """Ian, 2026-12-07: "can truly not open exes?" — "Yes, asking me first" (ADR-0031)."""

    def setUp(self):
        self.rig = ToolRig(lambda b: "")
        self.h = self.rig.home
        self.ran: list[str] = []
        self.rig.brain.actions.services["runner"] = self.ran.append
        self.exe = self.h / "Claude" / "Projects" / "TP Transcriber" / "TP Transcriber.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"MZ fake program")
        (self.h / "Desktop").mkdir()
        self.lnk = self.h / "Desktop" / "TP Transcriber.lnk"
        self.lnk.write_bytes(make_lnk(str(self.exe)))

    def tearDown(self):
        self.rig.close()

    def asked(self):
        return [e for e in self.rig.events if e["type"] == "tool.confirm.needed"]

    def test_a_shortcut_is_read_to_the_real_program(self):
        from jason.l4_action.programs import lnk_target, program_of
        self.assertEqual(lnk_target(str(self.lnk)), str(self.exe))
        self.assertEqual(program_of(str(self.lnk)), canon(self.exe))

    def test_a_new_program_asks_first_and_always_remembers_that_exact_file(self):
        r = self.rig.inv("pc.run", {"program": str(self.exe)})       # nobody answers: not started
        self.assertTrue(r.denied)
        self.assertEqual(self.ran, [])
        self.assertIn("TP Transcriber (", self.asked()[-1]["payload"]["prompt"], "the question names the program")
        self.rig.ask_answerer("always")
        r = self.rig.inv("pc.run", {"program": str(self.lnk)}, rid="r2")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.ran, [canon(self.exe)], "the shortcut starts the real program")
        n = len(self.asked())
        r = self.rig.inv("pc.run", {"program": str(self.exe)}, rid="r3")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(len(self.asked()), n, "Always: no question next time")
        self.exe.write_bytes(b"MZ a different program")
        r = self.rig.inv("pc.run", {"program": str(self.exe)}, rid="r4")
        self.assertTrue(r.denied, "a changed file asks again")
        self.assertIn("has changed", self.asked()[-1]["payload"]["prompt"])

    def test_found_from_ians_words(self):
        self.rig.ask_answerer("once")
        r = self.rig.inv("pc.run", {"program": "tp transcriber"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.ran, [canon(self.exe)], "the shortcut and the program it starts are one match")

    def test_scripts_installers_and_her_own_folder_stay_off(self):
        bat = self.h / "go.bat"
        bat.write_text("echo hi")
        self.assertIn("isn't a program she can start", self.rig.inv("pc.run", {"program": str(bat)}).error)
        mine = self.rig.proj / "Truly.exe"
        mine.write_bytes(b"MZ")
        self.assertTrue(self.rig.inv("pc.run", {"program": str(mine)}).denied)
        r = self.rig.inv("pc.open", {"target": str(self.exe)})
        self.assertIn("pc.run", r.error, "opening a program points her at pc.run")
        self.assertEqual(self.ran, [])
