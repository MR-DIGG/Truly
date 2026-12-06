"""Phase 2 tests: the real brain, end to end, against a mock llama-server (same HTTP protocol)."""
from __future__ import annotations

import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401
from mock_llama import MockLlama, default_script

from jason.channels import make_server
from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.eventlog import EventLog
from jason.l0_runtime.models import LlamaCppProvider, ModelResult, ThinkFilter
from jason.l1_perception import Perception
from jason.l2_memory import Memory
from jason.l3_brain import Brain, Hub, TagFilter
from jason.l3_brain.router import heuristic
from jason.l4_action import Actions
from jason.l5_expression.persona import PersonaStore, add_line
from jason.l5_expression.shaper import StreamShaper, shape
from jason.l7_governance import AuditLog, Governance, load_policy

ROOT = Path(__file__).resolve().parent.parent


def make_project() -> Path:
    """An isolated copy of the bits the brain reads, so tests never touch the real persona."""
    tmp = Path(tempfile.mkdtemp())
    proj = tmp / "proj"
    for rel in ("persona/living.md", "docs/02-layers/voice-contract.md", "config/policy.toml"):
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, proj / rel)
    return proj


class Rig:
    def __init__(self, script=default_script, chunk_delay_s=0.0, prefill_delay_s=0.0, models=True):
        self.proj = make_project()
        self.data = self.proj / "data"
        self.mock = MockLlama(script, chunk_delay_s=chunk_delay_s, prefill_delay_s=prefill_delay_s)
        port = self.mock.port

        class Models:
            specs = {"brain": 1} if models else {}
            status = {"brain": "ready"} if models else {}

            def provider(self, role):
                return LlamaCppProvider(role, port, "mock-14b") if models else None

        self.events: list[dict] = []
        self.log = EventLog(self.data / "eventlog")
        self.bus = EventBus(self.log, strict=True)
        self.bus.subscribe(self.events.append)
        self.gov = Governance(self.proj, self.data, load_policy(self.proj))
        self.hub = Hub()
        self.q = self.hub.subscribe("main")
        self.memory = Memory(self.data / "memory.sqlite", self.bus)
        self.persona = PersonaStore(self.proj, self.data)
        self.brain = Brain(root=self.proj, bus=self.bus, artifacts=ArtifactStore(self.data / "artifacts"),
                           memory=self.memory, persona=self.persona, gov=self.gov, actions=Actions(self.bus, self.gov),
                           models=Models(), hub=self.hub)
        self.perception = Perception(self.bus)

    def say(self, text: str, wait: float = 10.0) -> tuple[str, list[dict]]:
        p = self.perception.perceive(text)
        self.brain.submit(p)
        out, t0 = [], time.time()
        while time.time() - t0 < wait:
            m = self.q.get(timeout=wait)
            if m.get("request_id") != p.request_id:
                continue
            out.append(m)
            if m["type"] == "done":
                break
        return p.request_id, out

    def types(self, rid: str) -> list[str]:
        return [e["type"] for e in self.events if e.get("request_id") == rid]

    def close(self):
        self.brain.stop()
        time.sleep(0.05)
        self.mock.close()
        self.log.close()
        self.memory.close()


class TestFastPath(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(chunk_delay_s=0.005)

    def tearDown(self):
        self.rig.close()

    def test_greeting_streams_and_commits(self):
        rid, out = self.rig.say("morning")
        deltas = [m["text"] for m in out if m["type"] == "delta"]
        self.assertEqual(deltas, ["Morning.", "What are we doing?"], "sentences stream one at a time")
        self.assertEqual(out[-1]["text"], "Morning. What are we doing?")
        t = self.rig.types(rid)
        for expected in ("percept.normalized", "brain.request.accepted", "brain.route.decided", "memory.recall.completed",
                         "brain.step.model_call", "voice.first_words", "voice.shaping.completed", "brain.commit",
                         "memory.write.episodic"):
            self.assertIn(expected, t)
        route = next(e for e in self.rig.events if e["type"] == "brain.route.decided" and e["request_id"] == rid)
        self.assertEqual(route["payload"]["path"], "fast")
        call = next(e for e in self.rig.events if e["type"] == "brain.step.model_call" and e["request_id"] == rid)
        self.assertTrue(call["payload"]["cached"])
        self.assertTrue(call["payload"]["prompt_version"].startswith("base@10+reason_fast@6+living@v"))
        self.assertEqual({a["kind"] for a in call["artifacts"]}, {"prompt", "model_output"})

    def test_memory_carries_the_conversation(self):
        self.rig.say("morning")
        self.rig.say("thanks")
        last = self.rig.mock.requests[-1]["messages"]
        roles = [m["role"] for m in last]
        self.assertEqual(roles[:1], ["system"])
        self.assertIn("assistant", roles, "earlier turns are in the prompt")
        self.assertEqual(last[-1]["content"], "thanks")


class TestShaperInTheLoop(unittest.TestCase):
    def test_preamble_and_signoff_never_reach_ian(self):
        script = lambda body: "Great question! I'd be happy to help. It's in Documents. Let me know if you need anything else!"
        rig = Rig(script)
        try:
            rid, out = rig.say("where's the readme?")
            self.assertEqual(out[-1]["text"], "It's in Documents.")
            done = next(e for e in rig.events if e["type"] == "voice.shaping.completed" and e["request_id"] == rid)
            self.assertIn("no_preamble", done["payload"]["rules_applied"])
            self.assertIn("no_signoff", done["payload"]["rules_applied"])
        finally:
            rig.close()


class TestDeliberateAndEscalation(unittest.TestCase):
    def test_deliberate_path_runs_every_stage(self):
        rig = Rig()
        try:
            rid, out = rig.say("explain why the dashboard is a separate process, step by step")
            self.assertEqual(out[-1]["type"], "done")
            self.assertEqual(out[-1]["path"], "deliberate")
            t = rig.types(rid)
            for expected in ("brain.plan.created", "brain.step.started", "brain.draft.created",
                             "brain.critique.completed", "brain.commit"):
                self.assertIn(expected, t)
            stages = [m.get("stage") for m in out if m["type"] == "status"]
            self.assertIn("plan", stages)
            self.assertIn("critique", stages)
        finally:
            rig.close()

    def test_critique_revise_loop(self):
        state = {"critiques": 0}

        def script(body):
            sys_text = body["messages"][0]["content"]
            if "STAGE: CRITIQUE" in sys_text:
                state["critiques"] += 1
                if state["critiques"] == 1:
                    return json.dumps({"verdict": "revise", "checks": [{"name": "length_fits", "pass": False, "note": "too long"}],
                                       "revise_notes": "two sentences", "tone": "dry"})
            if "STAGE: DRAFT" in sys_text and "REVISE THE PREVIOUS DRAFT" in sys_text:
                return "Shorter now. Two sentences."
            return default_script(body)

        rig = Rig(script)
        try:
            rid, out = rig.say("compare the fast path and the deliberate path in detail")
            self.assertEqual(out[-1]["text"], "Shorter now. Two sentences.")
            verdicts = [e["payload"]["verdict"] for e in rig.events if e["type"] == "brain.critique.completed" and e["request_id"] == rid]
            self.assertEqual(verdicts, ["revise", "accept"])
            self.assertIn("revise-1", [e["payload"].get("step_id") for e in rig.events if e["type"] == "brain.step.started"])
        finally:
            rig.close()

    def test_critique_without_a_failed_check_must_accept(self):
        def script(body):
            if "STAGE: CRITIQUE" in body["messages"][0]["content"]:
                return json.dumps({"verdict": "revise", "checks": [{"name": "answers_the_question", "pass": True}],
                                   "revise_notes": "vibes"})
            return default_script(body)

        rig = Rig(script)
        try:
            rid, _ = rig.say("analyze the tradeoffs of SQLite here")
            verdicts = [e["payload"]["verdict"] for e in rig.events if e["type"] == "brain.critique.completed" and e["request_id"] == rid]
            self.assertEqual(verdicts, ["accept"])
        finally:
            rig.close()

    def test_fast_path_never_claims_an_action(self):
        # 2026-12-06: "Project renamed to Raw Audio." with no tool call. The claim never reaches Ian; the job goes
        # to the tool path. (Routed fast on purpose here: the message has no action words.)
        def script(body):
            sys_text = body["messages"][0]["content"]
            if "STAGE: REASON (fast)" in sys_text:
                return "Project renamed to Raw Audio. Anything else?"
            return default_script(body)

        rig = Rig(script, chunk_delay_s=0.002)
        try:
            rid, out = rig.say("can you sort out the name thing")
            said = " ".join(m.get("text", "") for m in out if m["type"] == "delta")
            self.assertNotIn("renamed", said)
            self.assertEqual(out[-1]["path"], "deliberate")
            esc = [e["payload"] for e in rig.events if e["type"] == "brain.route.escalated" and e.get("request_id") == rid]
            self.assertIn("claimed an action", esc[0]["reason"])
        finally:
            rig.close()

    def test_fast_path_escalates(self):
        def script(body):
            sys_text = body["messages"][0]["content"]
            if "STAGE: REASON (fast)" in sys_text:
                return '<escalate reason="needs a plan">'
            return default_script(body)

        rig = Rig(script, chunk_delay_s=0.002)
        try:
            rid, out = rig.say("what's 17 times 23")
            self.assertIn("escalate", [m.get("stage") for m in out if m["type"] == "status"])
            self.assertNotIn("<escalate", " ".join(m.get("text", "") for m in out if m["type"] == "delta"))
            self.assertEqual(out[-1]["path"], "deliberate")
            self.assertIn("brain.route.escalated", rig.types(rid))
        finally:
            rig.close()


class TestPersonaFeedback(unittest.TestCase):
    def test_feedback_becomes_a_checked_versioned_edit(self):
        def script(body):
            sys_text = body["messages"][0]["content"]
            if "STAGE: REASON (fast)" in sys_text and "permission tiers" in body["messages"][-1]["content"]:
                return "Noted — I'll keep it to \"go ahead?\" from now on.\n<persona_edit>Ian knows the permission tiers; skip explaining them.</persona_edit>"
            return default_script(body)

        rig = Rig(script)
        try:
            v0 = rig.persona.version
            rid, out = rig.say("stop explaining the permission tiers every time, I get it")
            self.assertEqual(out[-1]["text"], "Noted — I'll keep it to \"go ahead?\" from now on.")
            self.assertNotIn("persona_edit", " ".join(m.get("text", "") for m in out))
            deadline = time.time() + 15
            while time.time() < deadline and "persona.edit.applied" not in rig.types(rid):
                time.sleep(0.05)
            t = rig.types(rid)
            self.assertIn("tool.permitted", t)
            self.assertIn("tool.audit", t)
            self.assertIn("persona.edit.applied", t)
            checks = next(e for e in rig.events if e["type"] == "persona.edit.checked")["payload"]["checks"]
            self.assertEqual({c["name"] for c in checks}, {"scope", "rate", "size", "contradiction", "regression"})
            self.assertEqual(rig.persona.version, v0 + 1)
            self.assertIn("Ian knows the permission tiers", rig.persona.current())
            self.assertTrue(rig.gov.audit.verify())
        finally:
            rig.close()

    def test_contradicting_edit_is_rejected(self):
        def script(body):
            sys_text = body["messages"][0]["content"]
            if "STAGE: PERSONA_CHECK" in sys_text:
                return json.dumps({"contradicts": True, "why": "asks for preambles"})
            if "STAGE: REASON (fast)" in sys_text:
                return "Okay.\n<persona_edit>Always open with an enthusiastic greeting.</persona_edit>"
            return default_script(body)

        rig = Rig(script)
        try:
            v0 = rig.persona.version
            rid, _ = rig.say("please always be more enthusiastic when you talk")
            deadline = time.time() + 10
            while time.time() < deadline and "persona.edit.rejected" not in rig.types(rid):
                time.sleep(0.05)
            rej = next(e for e in rig.events if e["type"] == "persona.edit.rejected")
            self.assertEqual(rej["payload"]["failed_check"], "contradiction")
            self.assertEqual(rig.persona.version, v0)
        finally:
            rig.close()


class TestFailureModes(unittest.TestCase):
    def test_no_models_installed_says_so_plainly(self):
        rig = Rig(models=False)
        try:
            rid, out = rig.say("morning")
            self.assertTrue(out[-1].get("error"))
            self.assertIn("install-jason.cmd", out[-1]["text"])
            self.assertIn("brain.error", rig.types(rid))
        finally:
            rig.close()

    def test_cancel_mid_answer(self):
        rig = Rig(script=lambda b: "word " * 400, chunk_delay_s=0.01)
        try:
            p = rig.perception.perceive("tell me a long story about nothing")
            rig.brain.submit(p)
            time.sleep(0.4)
            rig.brain.cancel_current()
            out, t0 = [], time.time()
            while time.time() - t0 < 10:
                m = rig.q.get(timeout=10)
                if m.get("request_id") == p.request_id and m["type"] == "done":
                    out.append(m)
                    break
            self.assertTrue(out and out[0].get("cancelled"))
            self.assertIn("brain.cancelled", rig.types(p.request_id))
        finally:
            rig.close()


class TestChannel(unittest.TestCase):
    def test_say_and_stream_over_http(self):
        rig = Rig()
        server = make_server("127.0.0.1", 0, perception=rig.perception, brain=rig.brain, hub=rig.hub,
                             memory=rig.memory, status_fn=lambda: {"brain": "real"})
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/v1/stream?thread_id=main", headers={"Origin": "http://127.0.0.1:7341"})
            stream = conn.getresponse()
            self.assertEqual(stream.headers["Access-Control-Allow-Origin"], "http://127.0.0.1:7341")
            stream.readline(); stream.readline()
            c2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c2.request("POST", "/v1/say", body=json.dumps({"text": "morning"}), headers={"Content-Type": "application/json"})
            r = c2.getresponse()
            self.assertEqual(r.status, 202)
            rid = json.loads(r.read())["request_id"]
            got = []
            while True:
                line = stream.readline()
                if line.startswith(b"data: "):
                    m = json.loads(line[6:])
                    if m.get("request_id") == rid:
                        got.append(m["type"])
                        if m["type"] == "done":
                            break
            self.assertEqual(got[0], "user")
            self.assertIn("delta", got)
            c3 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c3.request("GET", "/v1/history?thread_id=main")
            hist = json.loads(c3.getresponse().read())
            self.assertEqual([h["role"] for h in hist[-2:]], ["user", "jason"])
            c4 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c4.request("GET", "/v1/stream", headers={"Origin": "http://evil.example"})
            self.assertIsNone(c4.getresponse().headers.get("Access-Control-Allow-Origin"))
        finally:
            server.shutdown()
            server.server_close()
            rig.close()


class TestCharacter(unittest.TestCase):
    """Guards from Ian's first real conversation (2026-10-21, voice-contract pairs 031-033)."""

    def test_settings_talk_counts_as_feedback(self):
        per = Perception(EventBus(None, strict=True))
        for text in ("new settingL wit, set to 75%", "be funnier", "can you be a bit more blunt", "more sarcasm please",
                     "from now on keep it short"):
            self.assertTrue(heuristic(per.perceive(text)).persona_feedback, text)
        for text in ("can you edit your memory?", "Have you seen Tron?", "I'll be more careful", "what about a pov or a heart"):
            self.assertFalse(heuristic(per.perceive(text)).persona_feedback, text)

    def test_prompt_says_who_he_is_and_what_he_can_do(self):
        rig = Rig()
        try:
            system, version = rig.brain.system("reason_fast")
        finally:
            rig.close()
        for must in ("not a generic assistant", "Edit your own notes", "no internet", "Never offer to search",
                     "say so the first time", "Never reuse a sentence", "wit at 75%"):
            self.assertIn(must, system)
        self.assertTrue(version.startswith("base@10+reason_fast@6"))

    def test_repeated_sentence_and_stock_disclaimer_never_reach_ian(self):
        replies = iter(["Tron is about a programmer pulled into a computer. It came out in 1982.",
                        "Not well. Tron is about a programmer pulled into a computer. "
                        "My responses are based on programming and data, not personality traits. Past that I'd be guessing."])
        rig = Rig(lambda body: next(replies))
        try:
            rig.say("Have you seen Tron?")
            rid, out = rig.say("Do you know the plot?")
            self.assertEqual(out[-1]["text"], "Not well. Past that I'd be guessing.")
            shaped = next(e for e in rig.events if e["type"] == "voice.shaping.completed" and e["request_id"] == rid)
            self.assertIn("no_repeat", shaped["payload"]["rules_applied"])
            self.assertIn("no_disclaimer", shaped["payload"]["rules_applied"])
        finally:
            rig.close()

    def test_tag_only_reply_gets_a_visible_retry_and_the_edit_still_lands(self):
        calls = {"n": 0}

        def script(body):
            calls["n"] += 1
            last = body["messages"][-1]["content"]
            if "didn't say anything visible" in last:
                return "No dials in here, but noted."
            if body["messages"][0]["content"].count("STAGE:") and "75%" in last:
                return "<persona_edit>Ian likes more wit from me.</persona_edit>"
            return default_script(body)
        rig = Rig(script)
        try:
            rid, out = rig.say("new setting: wit, set to 75%")
            self.assertEqual(out[-1]["text"], "No dials in here, but noted.")
            self.assertIn("tool.requested", rig.types(rid), "the persona edit still goes through L4")
        finally:
            rig.close()

    def test_prompt_knows_the_date_and_offers_of_help_are_stripped(self):
        rig = Rig()
        try:
            system, _ = rig.brain.system("reason_fast")
        finally:
            rig.close()
        self.assertIn("RIGHT NOW: ", system)
        self.assertIn(time.strftime("%Y"), system.rsplit("RIGHT NOW:", 1)[1])
        self.assertEqual(shape("Python. It's better at file work. What's on your mind?", "factual_q").text,
                         "Python. It's better at file work.")

    def test_unsure_route_does_not_wait_for_the_router_model(self):
        rig = Rig()
        try:
            rid, _ = rig.say("You are a Program. A special Program. I am a user")
            route = next(e for e in rig.events if e["type"] == "brain.route.decided" and e["request_id"] == rid)
            self.assertEqual(route["payload"]["source"], "heuristic")
            self.assertLess(route["payload"]["duration_ms"], 100)
            self.assertFalse(any("STAGE: ROUTE" in r["messages"][0]["content"] for r in rig.mock.requests))
        finally:
            rig.close()

    def test_working_memory_is_only_the_current_conversation(self):
        from jason.l2_memory import _current_session
        now = time.time()
        iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - s))
        rows = [{"at": iso(5)}, {"at": iso(60)}, {"at": iso(3 * 3600)}, {"at": iso(3 * 3600 + 30)}]  # newest first
        self.assertEqual(len(_current_session(rows, 7200)), 2, "a 3-hour pause ends the conversation")
        self.assertEqual(_current_session([{"at": iso(4 * 3600)}], 7200), [], "nothing replayed after a long break")


class TestUnits(unittest.TestCase):
    def test_router_heuristics(self):
        bus = EventBus(None, strict=True)
        per = Perception(bus)
        cases = {"morning": ("chit_chat", "fast"), "thanks!": ("chit_chat", "fast"),
                 "what's a ULID?": ("factual_q", "fast"),
                 "explain why sqlite beats postgres here, step by step": (None, "deliberate"),
                 "open the readme in the Jason folder": ("task_tool", "deliberate"),
                 "stop using emoji when you talk to me": ("chit_chat", "fast")}
        for text, (cls, path) in cases.items():
            r = heuristic(per.perceive(text))
            self.assertEqual(r.path, path, text)
            if cls:
                self.assertEqual(r.request_class, cls, text)
        self.assertTrue(heuristic(per.perceive("stop using emoji when you talk to me")).persona_feedback)

    def test_stream_shaper_releases_first_sentence_before_the_answer_ends(self):
        s = StreamShaper("factual_q")
        got = s.feed("Sure! ") + s.feed("It's in Documents. ") + s.feed("It has three")
        self.assertEqual(got, ["It's in Documents."])
        self.assertEqual(s.feed(" lines.") + s.finish(), ["It has three lines."])

    def test_shape_ceiling_and_structure(self):
        long = " ".join(f"Sentence number {i} is here." for i in range(40))
        r = shape(long, "chit_chat")
        self.assertTrue(r.trimmed)
        self.assertLessEqual(len(r.text.split()), 40)
        listy = "Steps:\n- one\n- two\n" + "- more words here\n" * 30
        self.assertFalse(shape(listy, "chit_chat").trimmed, "lists aren't cut mid-structure")

    def test_think_and_tag_filters_handle_split_tags(self):
        f = ThinkFilter()
        vis = "".join(f.feed(c)[0] for c in ["<thi", "nk>secret</th", "ink>\n\nHello"])
        self.assertEqual(vis, "Hello")
        t = TagFilter()
        out = "".join(t.feed(c) for c in ["Noted.\n<pers", "ona_edit>Ian likes", " it short</persona_e", "dit>"]) + t.finish()
        self.assertEqual(out.strip(), "Noted.")
        self.assertEqual(t.captured, ["Ian likes it short"])

    def test_persona_add_line_and_store_versions(self):
        proj = make_project()
        store = PersonaStore(proj, proj / "data")
        self.assertEqual(store.version, 1)
        new = add_line(store.current(), "Ian likes short answers.")
        self.assertIn("- Ian likes short answers.", new)
        store.apply(new, {"trigger": "feedback", "reason": "test", "diff": "+"})
        self.assertEqual(store.version, 2)
        store.revert(1, "test")
        self.assertEqual(store.version, 3)
        self.assertNotIn("Ian likes short answers.", store.current())

    def test_audit_chain_detects_tampering(self):
        log = AuditLog(Path(tempfile.mkdtemp()) / "audit.ndjson")
        for i in range(20):
            log.append({"kind": "test", "i": i})
        self.assertTrue(log.verify())
        lines = log.path.read_text().splitlines()
        lines[5] = lines[5].replace('"i": 5', '"i": 55')
        log.path.write_text("\n".join(lines) + "\n")
        self.assertFalse(log.verify())

    def test_policy_decisions(self):
        proj = make_project()
        gov = Governance(proj, proj / "data", load_policy(proj))
        self.assertEqual(gov.decide("jason.persona.edit", []).decision, "allow")
        self.assertEqual(gov.decide("fs.read", [("path", "C:/Users/iguth/.ssh/config", "look")]).decision, "deny")
        self.assertEqual(gov.decide("fs.read", [("path", "/elsewhere/x.txt", "look")]).decision, "ask")
        self.assertEqual(gov.decide("pc.open", [("app", "notepad", "look")]).decision, "allow")
        self.assertEqual(gov.decide("pc.open", [("app", "regedit", "look")]).decision, "ask")


class TestProviderAgainstMock(unittest.TestCase):
    def test_streaming_ttft_usage_and_cache(self):
        mock = MockLlama(lambda b: "one two three", chunk_delay_s=0.01, prefill_delay_s=0.05)
        try:
            p = LlamaCppProvider("brain", mock.port, "mock")
            self.assertTrue(p.health())
            res = ModelResult()
            pieces = list(p.stream([{"role": "user", "content": "hi"}], res, json_schema={"type": "object"}))
            self.assertEqual("".join(pieces), "one two three")
            self.assertGreaterEqual(res.ttft_ms, 40)
            self.assertEqual(res.input_tokens, 1200)
            self.assertEqual(res.cached_tokens, 1100)
            body = mock.requests[-1]
            self.assertTrue(body["cache_prompt"])
            self.assertEqual(body["response_format"]["type"], "json_object")
            self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])
        finally:
            mock.close()

    def test_unreachable_server_is_a_clean_error(self):
        from jason.l0_runtime.models import ModelUnavailable
        with self.assertRaises(ModelUnavailable):
            LlamaCppProvider("brain", 1, "none").complete([{"role": "user", "content": "x"}])


if __name__ == "__main__":
    unittest.main()
