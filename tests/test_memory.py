"""ADR-0022: short-term (this conversation) and long-term (facts, conversation summaries) memory.

Every memory event is asserted against the schema (strict bus). The keeper is driven by hand with a fake model,
so no GPU and no waiting for idle time.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401

from jason.l0_runtime.bus import EventBus
from jason.l2_memory import Memory, instructions
from jason.l2_memory.keeper import Keeper


class FakeResult:
    def __init__(self, text):
        self.text, self.model = text, "fake"


class FakeProvider:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, messages, **kw):
        self.calls.append(messages)
        r = self.reply(messages) if callable(self.reply) else self.reply
        return FakeResult(r)


class FakeModels:
    def __init__(self, provider):
        self.p = provider

    def provider(self, role):
        return self.p


def digest(title="Planning the shed", summary="Ian planned a garden shed.", facts=()):
    return json.dumps({"title": title, "summary": summary, "facts": [{"text": f} for f in facts]})


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.events = []
        self.bus = EventBus(None, strict=True)
        self.bus.subscribe(self.events.append)
        self.mem = Memory(self.dir / "memory.sqlite", self.bus)

    def tearDown(self):
        self.mem.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def types(self):
        return [e["type"] for e in self.events]

    def exchange(self, rid, said, answer="Ok.", thread="main"):
        self.mem.add_turn(thread, rid, "user", said)
        self.mem.add_turn(thread, rid, "jason", answer)
        self.mem.remember(request_id=rid, thread_id=thread, percept=said, response=answer, salience=0.2,
                          span="s", root="r")

    def age_session(self, seconds):
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        self.mem.db.execute("UPDATE sessions SET last_at=?", (old,))
        self.mem.db.execute("UPDATE turns SET at=?", (old,))
        self.mem.db.commit()


class TestInstructions(unittest.TestCase):
    def test_remember_and_forget_are_understood(self):
        cases = {
            "remember that my sister is called Ana": ("remember", "Ian's sister is called Ana"),
            "Please remember I'm vegetarian.": ("remember", "Ian is vegetarian"),
            "don't forget that I work nights": ("remember", "Ian works nights"),
            "forget that my sister is called Ana": ("forget", "my sister is called Ana"),
        }
        for text, (kind, what) in cases.items():
            ins = instructions.parse(text)
            self.assertIsNotNone(ins, text)
            self.assertEqual((ins.kind, ins.what), (kind, what), text)

    def test_questions_reminders_and_never_mind_are_left_alone(self):
        for text in ("do you remember my sister?", "remember to call Ana at 5", "forget it", "never mind, forget it",
                     "what did we talk about?", "remember that?", "forget everything"):
            self.assertIsNone(instructions.parse(text), text)


class TestSessions(Base):
    def test_turns_share_a_session_until_a_long_pause(self):
        self.exchange("r1", "hello")
        s1 = self.mem.current_session("main")["id"]
        self.exchange("r2", "still here")
        self.assertEqual(self.mem.current_session("main")["id"], s1)
        self.age_session(3 * 3600)
        self.assertIsNone(self.mem.current_session("main"), "a 3-hour pause ends it")
        self.exchange("r3", "back again")
        self.assertNotEqual(self.mem.current_session("main")["id"], s1)
        ended = [e for e in self.events if e["type"] == "memory.session.ended"]
        self.assertEqual(ended[-1]["payload"]["reason"], "pause")
        self.assertEqual(self.types().count("memory.session.started"), 2)

    def test_new_conversation_ends_it_now_and_working_memory_starts_empty(self):
        self.exchange("r1", "talk about the shed")
        r = self.mem.new_session("main")
        self.assertIsNotNone(r["ended"])
        ended = [e for e in self.events if e["type"] == "memory.session.ended"][-1]
        self.assertEqual((ended["payload"]["reason"], ended["payload"]["actor"]), ("new_conversation", "ian"))
        self.mem.add_turn("main", "r2", "user", "new topic")
        ctx = self.mem.recall("new topic", request_id="r2", thread_id="main", root="x", deliberate=False)
        self.assertEqual(ctx.working, [], "the last conversation isn't replayed word for word")
        self.assertEqual(self.mem.new_session("other"), {"ended": None})

    def test_old_turns_get_sessions_when_upgrading(self):
        path = self.dir / "old.sqlite"
        db = sqlite3.connect(str(path))
        db.executescript("""CREATE TABLE turns (id TEXT PRIMARY KEY, thread_id TEXT, request_id TEXT, role TEXT, text TEXT, at TEXT);
            CREATE TABLE episodic (record_id TEXT PRIMARY KEY, request_id TEXT, thread_id TEXT, percept TEXT,
            response TEXT, salience REAL, at TEXT);""")
        rows = [("01A", "main", "a", "user", "hi", "2026-11-01T10:00:00Z"),
                ("01B", "main", "a", "jason", "hey", "2026-11-01T10:00:05Z"),
                ("01C", "main", "b", "user", "later", "2026-11-02T09:00:00Z")]
        db.executemany("INSERT INTO turns VALUES (?,?,?,?,?,?)", rows)
        db.commit()
        db.close()
        m = Memory(path, self.bus)
        try:
            sess = m.db.execute("SELECT * FROM sessions ORDER BY started_at").fetchall()
            self.assertEqual([s["turns"] for s in sess], [2, 1])
            self.assertTrue(all(s["ended_at"] for s in sess), "old conversations are finished")
            self.assertEqual(len(m.sessions_to_digest(limit=10)), 2, "the keeper will sum them up")
        finally:
            m.close()


class TestFacts(Base):
    def test_remember_saves_before_she_answers_and_shows_in_every_prompt(self):
        self.mem.add_turn("main", "r1", "user", "remember that my sister is called Ana")
        note = self.mem.apply_instruction("remember that my sister is called Ana", request_id="r1", thread_id="main")
        self.assertIn("Ian's sister is called Ana", note)
        saved = [e for e in self.events if e["type"] == "memory.fact.saved"][-1]["payload"]
        self.assertEqual((saved["source"], saved["updated"]), ("ian", False))
        ctx = self.mem.recall("what's for dinner", request_id="r9", thread_id="main", root="x", deliberate=False)
        self.assertEqual([f["text"] for f in ctx.facts], ["Ian's sister is called Ana"])
        done = [e for e in self.events if e["type"] == "memory.recall.completed"][-1]["payload"]
        self.assertEqual(done["counts"]["semantic"], 1)

    def test_near_duplicates_update_instead_of_piling_up(self):
        self.mem.save_fact("Ian's sister is called Ana", source="truly")
        f = self.mem.save_fact("Ian's sister is called Ana.", source="ian")
        self.assertTrue(f["updated"])
        self.assertEqual(len(self.mem.facts()), 1)
        self.assertEqual(self.mem.facts()[0]["source"], "ian", "Ian's word wins")

    def test_forget_by_words_and_bring_back(self):
        f = self.mem.save_fact("Ian's sister is called Ana", source="ian")
        self.mem.save_fact("Ian has a dog called Rex", source="truly")
        note = self.mem.apply_instruction("forget that my sister is called Ana", request_id="r2", thread_id="main")
        self.assertIn("removed", note)
        self.assertEqual([x["text"] for x in self.mem.facts()], ["Ian has a dog called Rex"])
        forget = [e for e in self.events if e["type"] == "memory.forget"][-1]["payload"]
        self.assertEqual((forget["target"], forget["actor"]), (f["id"], "ian"))
        self.assertIn("nothing in your long-term memory", self.mem.apply_instruction(
            "forget that I like opera", request_id="r3", thread_id="main"))
        self.assertTrue(self.mem.restore_fact(f["id"]))
        self.assertIn("memory.fact.restored", self.types())
        self.assertEqual(len(self.mem.facts()), 2)
        ov = self.mem.overview()
        self.assertEqual(len(ov["facts"]), 2)

    def test_a_long_fact_list_keeps_ians_and_the_relevant_ones(self):
        for i in range(60):
            self.mem.save_fact(f"Ian noted filler item number {i} about topic{i} and nothing else much", source="truly")
        self.mem.save_fact("Ian's boat is called Wavelength", source="ian")
        self.mem.save_fact("Ian keeps bees in the garden", source="truly")
        got = [f["text"] for f in self.mem._facts_for("how are the bees doing")]
        self.assertIn("Ian keeps bees in the garden", got)
        self.assertIn("Ian's boat is called Wavelength", got)
        self.assertLessEqual(sum(len(t) for t in got), 1600)


class TestKeeper(Base):
    def keeper(self, reply):
        self.provider = FakeProvider(reply)
        k = Keeper(self.mem, FakeModels(self.provider), working_turns=4)
        self.mem.keeper = k
        return k

    def test_finished_conversation_gets_a_summary_and_facts(self):
        k = self.keeper(digest(facts=["Ian is building a garden shed"]))
        for i in range(3):
            self.exchange(f"r{i}", f"let's plan the shed, part {i}, with lots of detail about timber and roofing",
                          "Sounds good, timber first.")
        self.mem.new_session("main")
        self.assertTrue(k.tick())
        self.assertFalse(k.tick(), "nothing left to do")
        ov = self.mem.overview()
        self.assertEqual(ov["conversations"][0]["title"], "Planning the shed")
        self.assertEqual([f["source"] for f in ov["facts"]], ["truly"])
        done = [e for e in self.events if e["type"] == "memory.extract.completed"][-1]["payload"]
        self.assertEqual(done["facts_written"], 1)
        self.assertIn("memory.extract.started", self.types())
        # the next conversation starts with the last one in mind
        self.mem.add_turn("main", "n1", "user", "hi")
        ctx = self.mem.recall("hi", request_id="n1", thread_id="main", root="x", deliberate=False)
        self.assertEqual(ctx.conversations[0]["title"], "Planning the shed")
        self.assertEqual(ctx.episodic, [])

    def test_long_conversation_keeps_a_rolling_summary(self):
        k = self.keeper(digest(summary="They started by talking about the shed roof."))
        for i in range(10):
            self.exchange(f"r{i}", f"message {i}")
        self.assertTrue(k.tick())
        ctx = self.mem.recall("next", request_id="rX", thread_id="main", root="x", deliberate=False)
        self.assertEqual(ctx.rolling, "They started by talking about the shed roof.")
        self.assertIn("CONVERSATION (continues)", self.provider.calls[-1][-1]["content"])

    def test_short_chats_skip_the_model_and_bad_answers_give_up(self):
        k = self.keeper("not json")
        self.exchange("r1", "morning", "Morning.")
        self.mem.new_session("main")
        self.assertTrue(k.tick())
        self.assertEqual(self.provider.calls, [], "a one-liner is summed up without the model")
        self.exchange("r2", "x" * 400, "y" * 200)
        self.mem.new_session("main")
        for _ in range(3):
            k.tick()
        self.assertEqual(len(self.provider.calls), 3)
        self.assertFalse(k.tick(), "after three failures it's skipped")
        warn = [e for e in self.events if e["type"] == "memory.extract.completed" and e["level"] == "warn"]
        self.assertEqual(len(warn), 3)

    def test_no_model_means_wait(self):
        k = Keeper(self.mem, None, working_turns=4)
        self.exchange("r1", "z" * 400)
        self.mem.new_session("main")
        self.assertFalse(k.tick())
        self.assertEqual(len(self.mem.sessions_to_digest()), 1)


class TestInTheBrain(unittest.TestCase):
    def test_remember_reaches_her_prompt_and_facts_stay_in_mind(self):
        from test_brain import Rig
        rig = Rig()
        try:
            rig.say("remember that my sister is called Ana")
            sys1 = rig.mock.requests[-1]["messages"][0]["content"]
            self.assertIn("MEMORY, JUST NOW", sys1)
            self.assertIn("Ian's sister is called Ana", sys1)
            rig.say("thanks")
            sys2 = rig.mock.requests[-1]["messages"][0]["content"]
            self.assertIn("WHAT YOU KNOW ABOUT IAN", sys2)
            self.assertNotIn("MEMORY, JUST NOW", sys2)
            self.assertIn("memory.fact.saved", [e["type"] for e in rig.events])
        finally:
            rig.close()

    def test_memory_endpoints(self):
        import http.client
        from jason.channels import make_server
        from test_brain import Rig
        import threading
        rig = Rig()
        srv = make_server("127.0.0.1", 0, perception=rig.perception, brain=rig.brain, hub=rig.hub, memory=rig.memory,
                          status_fn=lambda: {}, gov=rig.gov)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def call(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=json.dumps(body) if body is not None else None,
                      headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        try:
            st, r = call("POST", "/v1/memory/remember", {"text": "Ian likes sailing"})
            self.assertEqual(st, 200, r)
            fid = r["fact"]["id"]
            st, ov = call("GET", "/v1/memory")
            self.assertEqual([f["text"] for f in ov["facts"]], ["Ian likes sailing"])
            self.assertEqual(call("POST", "/v1/memory/forget", {"id": fid})[0], 200)
            self.assertEqual(call("POST", "/v1/memory/forget", {"id": fid})[0], 404)
            self.assertEqual(call("POST", "/v1/memory/restore", {"id": fid})[0], 200)
            self.assertEqual(call("POST", "/v1/memory/new", {})[0], 200)
            self.assertEqual(call("POST", "/v1/memory/remember", {"text": ""})[0], 400)
        finally:
            srv.shutdown()
            rig.close()


if __name__ == "__main__":
    unittest.main()
