"""ADR-0014 tests: Jason directs and changes his own voice.

Markup (<tone>, <laugh>), the Director's notes for each engine, the shaper keeping cues for the voice while Ian
sees clean text, the <voice> tag changing the voice mid-reply through L4, the profile layers and Ian's lock,
the no-real-people guard, the CPU mapping, the Voice tab endpoints, and the GPU engine client against a fake
worker. A real-model test checks that Supertonic performs the sounds when the models are installed.
"""
from __future__ import annotations

import array
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import _paths  # noqa: F401
from mock_llama import default_script
from test_brain import Rig
from test_voice import HAVE_MODELS, HAVE_SHERPA, VOICE_ROOT, FakeEngine, FakeRuntime

from jason.l3_brain import TagFilter
from jason.l5_expression.director import Director
from jason.l5_expression.markup import has_markup, parse_line, strip_markup
from jason.l5_expression.shaper import StreamShaper
from jason.voice import VoiceRuntime
from jason.voice.control import VoiceControl
from jason.voice.live import VoiceOut
from jason.voice.profile import (DEFAULT_DESCRIPTION, VoiceLayers, VoiceRejected, VoiceStore, check_description,
                                 load_baseline, map_to_cpu, write_baseline)
from jason.voice.qwen import QwenEngine

TAGS = {"speed": True, "pauses": True, "tags": True}
GPU = {"speed": False, "pauses": True, "tags": False, "nl_direction": True}


class TestMarkup(unittest.TestCase):
    def test_parse_and_strip(self):
        ln = parse_line("<tone>dry, deadpan</tone> Well, [laughs] that's one way to do it.")
        self.assertEqual(ln.tone, "dry, deadpan")
        self.assertEqual(ln.sounds, ["laugh"])
        self.assertEqual(ln.text, "Well, that's one way to do it.")
        self.assertIn("<laugh>", ln.tagged)
        for raw in ("*sighs* Fine.", "<sigh> Fine.", "(sighs) Fine.", "<tone: tired> Fine.", "<whisper>Fine.</whisper>"):
            self.assertEqual(strip_markup(raw), "Fine.", raw)
        self.assertEqual(strip_markup("Line one.\n<tone>warm</tone> Line two."), "Line one.\nLine two.")
        self.assertFalse(has_markup("Plain (with a note) and [a link]."))
        self.assertEqual(strip_markup("Plain (with a note) and [a link]."), "Plain (with a note) and [a link].")

    def test_tagged_keep_limits_sounds(self):
        ln = parse_line("<laugh> Ha. <laugh> Again <cough>.")
        self.assertEqual(ln.tagged_keep({"laugh"}), "<laugh> Ha. Again.")


class TestDirectorCues(unittest.TestCase):
    def test_tone_carries_but_yields_to_bad_news(self):
        d = Director(GPU, voice="A man in his late thirties")
        a = d.note("<tone>amused</tone> Oh, that's good.")
        b = d.note("Anyway, here's the list.")
        c = d.note("I could not find the file.")
        self.assertEqual((a.emotion, b.tone), ("amused", "amused"))
        self.assertEqual(c.emotion, "concerned")
        self.assertTrue(a.instruct.startswith("A man in his late thirties. Delivery: amused"))
        self.assertEqual(a.unrendered, [])

    def test_sounds_by_engine(self):
        t = Director(TAGS).note("Well, <laugh> that's one way to do it.")
        self.assertEqual(t.sounds, ["laugh"])
        self.assertIn("<laugh>", t.tagged)
        self.assertNotIn("<", t.text)
        g = Director(GPU, voice="v").note("Well, <laugh> that's one way to do it.")
        self.assertNotIn("<laugh>", g.tagged)
        self.assertIn("laugh", g.instruct)
        k = Director({"speed": True}).note("Well, <laugh> that's it.")
        self.assertIn("sounds", k.unrendered)

    def test_no_sounds_on_permission_questions_and_a_cap_per_reply(self):
        self.assertEqual(Director(TAGS).note("<laugh> Can I delete it?", kind="ask").sounds, [])
        d = Director(TAGS)
        n = [d.note(f"<laugh> Line {i}.").sounds for i in range(4)]
        self.assertEqual(sum(len(s) for s in n), 2)

    def test_delivery_notes_reach_the_instruction(self):
        n = Director(GPU, voice="v", delivery_notes="drop the pitch at the end of jokes").note("Sure.")
        self.assertIn("drop the pitch at the end of jokes", n.instruct)


class TestShaperMarkup(unittest.TestCase):
    def test_voice_keeps_cues_screen_does_not(self):
        sh = StreamShaper("chit_chat")
        out = sh.feed("<tone>dry</tone> Right then. <laugh> Better? ") + sh.finish()
        self.assertTrue(any("<tone>dry</tone>" in s for s in out), out)
        self.assertEqual(sh.plain.strip(), "Right then. Better?")

    def test_dropped_preamble_keeps_its_cue(self):
        sh = StreamShaper("question")
        out = sh.feed("<tone>warm</tone> Great question! It's 4 GB. ") + sh.finish()
        self.assertTrue(out and "<tone>warm</tone>" in out[0], out)
        self.assertNotIn("Great question", sh.plain)


class TestTagFilter(unittest.TestCase):
    def test_voice_tag_captured_across_chunks_and_applied_when_it_closes(self):
        seen = []
        f = TagFilter(on_capture=lambda k, o, b: seen.append((k, o, b)))
        vis = ""
        for piece in ('<vo', 'ice scope="session">A deep, slow ', 'voice</voi', 'ce> Like this?'):
            vis += f.feed(piece)
            if piece.startswith("ice"):
                self.assertEqual(seen, [])
        self.assertEqual(seen[0][0], "voice")
        self.assertEqual(f.voice, [("session", "A deep, slow voice")])
        self.assertEqual(vis.strip(), "Like this?")


def project() -> tuple[Path, Path]:
    root = Path(tempfile.mkdtemp())
    (root / "persona").mkdir()
    return root, root / "data"


class TestProfile(unittest.TestCase):
    def test_no_real_people(self):
        for bad in ("sound like Morgan Freeman", "do an impression of David Attenborough", "clone my dad",
                    "the voice of Patrick Stewart"):
            with self.assertRaises(VoiceRejected, msg=bad):
                check_description(bad)
        for ok in ("sound like a pirate", "a deep voice like a radio host", "London accent, dry"):
            check_description(ok)
        with self.assertRaises(VoiceRejected):
            check_description("x" * 400)

    def test_layers_store_and_lock(self):
        root, data = project()
        store = VoiceStore(root, data)
        layers = VoiceLayers(store)
        self.assertEqual(layers.resolve().source, "home")
        self.assertEqual(layers.resolve().description, DEFAULT_DESCRIPTION)
        layers.set("always", "A calm man, London accent", by="jason")
        layers.set("session", "A whispery storyteller", by="jason")
        layers.set("reply", "A pirate", request_id="r1", by="jason")
        self.assertEqual(layers.resolve("r1").source, "reply")
        self.assertEqual(layers.resolve("r2").source, "session")
        layers.set("session", "default", by="jason")
        self.assertEqual(layers.resolve().description, "A calm man, London accent")
        self.assertEqual(VoiceStore(root, data).current["description"], "A calm man, London accent", "persisted")
        store.revert(0)
        self.assertEqual(layers.resolve().source, "home")
        write_baseline(root, "A warm low voice", locked=True)
        self.assertTrue(load_baseline(root)["locked"])
        with self.assertRaises(VoiceRejected):
            layers.set("session", "A pirate", by="jason")
        layers.set("session", "A pirate", by="ian")            # Ian isn't locked out
        self.assertEqual(layers.resolve().description, "A pirate")

    def test_cpu_mapping(self):
        self.assertEqual(map_to_cpu(DEFAULT_DESCRIPTION).sid, 2)       # Truly: the mid female voice
        self.assertEqual(map_to_cpu("A man in his late thirties, relaxed, mid-low").sid, 7)
        self.assertEqual(map_to_cpu("A deep gravelly voice").sid, 6)
        self.assertEqual(map_to_cpu("an older man, booming bass").sid, 9)
        self.assertEqual(map_to_cpu("a woman, bright and young").sid, 3)
        uk = map_to_cpu("relaxed, London accent")
        self.assertEqual((uk.engine, uk.mix.startswith("bm_")), ("kokoro", True))
        self.assertIn("australian", [a.lower() for a in map_to_cpu("Australian bloke").approximate])
        self.assertLess(map_to_cpu("slow and unhurried").speed, 1.0)


class FakeHub:
    def __init__(self):
        self.sent = []

    def send(self, thread, m):
        self.sent.append(m)

    def subscribe(self, thread):
        import queue
        return queue.Queue()


class FakeBus:
    def __init__(self):
        self.events = []

    def publish(self, t, p, **kw):
        self.events.append((t, p))


class TestControl(unittest.TestCase):
    def test_change_publishes_and_tells_the_hub(self):
        root, data = project()
        rt = VoiceRuntime(root, data)
        bus, hub = FakeBus(), FakeHub()
        ctl = VoiceControl(rt, bus, hub)
        msg = ctl.change("always", "A man with a London accent", request_id="r1")
        self.assertIn("from now on", msg)
        self.assertEqual(bus.events[-1][0], "persona.voice.changed")
        self.assertEqual(hub.sent[-1]["type"], "voice_change")
        self.assertEqual(ctl.describe()["locked"], False)
        from jason.l4_action import ToolError
        with self.assertRaises(ToolError):
            ctl.change("session", "sound like Morgan Freeman")
        self.assertEqual(bus.events[-1][0], "persona.voice.rejected")
        ctl.set_home("A warm low voice", locked=True)
        self.assertTrue(ctl.describe()["locked"])


class TestBrainVoiceTag(unittest.TestCase):
    def test_british_accent_request_changes_the_voice_and_hides_the_tag(self):
        reply = ('<voice scope="always">A man in his late thirties, relaxed mid-low voice, London accent, dry and '
                 'unhurried</voice><tone>dry</tone> Right then. Better?')
        rig = Rig(lambda b: reply if "STAGE: REASON (fast)" in b["messages"][0]["content"] else default_script(b))
        try:
            rt = VoiceRuntime(rig.proj, rig.data)
            rig.brain.voice_ctl = VoiceControl(rt, rig.bus, rig.hub)
            rid, msgs = rig.say("can you talk with a british accent?")
            done = msgs[-1]
            self.assertEqual(done["text"].strip(), "Right then. Better?")
            deltas = [m for m in msgs if m["type"] == "delta"]
            self.assertTrue(all("<" not in m["text"] for m in deltas))
            self.assertTrue(any("<tone>dry</tone>" in m.get("speech", "") for m in deltas))
            self.assertTrue(any(m["type"] == "voice_change" for m in msgs))
            self.assertIn("London accent", rt.layers.resolve().description)
            types = rig.types(rid)
            self.assertIn("persona.voice.changed", types)
            self.assertIn("tool.permitted", types)
            self.assertLess(types.index("persona.voice.changed"), types.index("voice.delivered"))
            hist = rig.memory.history("main", 5)
            self.assertFalse(any("<voice" in (h.get("text") or "") for h in hist))
        finally:
            rig.close()

    def test_permission_is_tier_2_allowed(self):
        rig = Rig()
        try:
            self.assertEqual(rig.gov.decide("jason.voice.edit", "voice/always", 2, "reversible").decision, "allow")
        finally:
            rig.close()

    def test_prompt_tells_him_about_his_voice(self):
        rig = Rig()
        try:
            rt = VoiceRuntime(rig.proj, rig.data)
            rig.brain.voice_ctl = VoiceControl(rt, rig.bus, rig.hub)
            block = rig.brain._voice_block()
            self.assertIn(DEFAULT_DESCRIPTION[:30], block)
        finally:
            rig.close()


class TestVoiceOutUsesSpeech(unittest.TestCase):
    def test_cues_reach_the_engine_and_a_voice_change_switches_speaker(self):
        eng = FakeEngine()
        eng.caps = dict(GPU)
        rt = FakeRuntime(eng)
        hub, bus = FakeHub(), FakeBus()
        out = VoiceOut(rt, bus, hub)

        class S:
            speak = "all"
            played_ms = {}

            def send(self, m):
                return True

            def send_audio(self, d, rid):
                return True
        out.add(S())
        out.start()
        try:
            out.on_hub({"type": "user", "request_id": "r1", "channel": "voice"})
            out.on_hub({"type": "delta", "request_id": "r1", "text": "Right then.",
                        "speech": "<tone>dry</tone> Right then."})
            out.on_hub({"type": "done", "request_id": "r1"})
            t0 = time.time()
            while time.time() - t0 < 5 and not any(t == "voice.engine.completed" for t, _ in bus.events):
                time.sleep(0.02)
            self.assertEqual(eng.calls[0][0], "Right then.")
            self.assertIn("Delivery: dry", eng.instructs[0])
            d = next(p for t, p in bus.events if t == "voice.direction.created")
            self.assertEqual(d["tone"], "dry")
        finally:
            out.stop()


class TestVoiceTabEndpoints(unittest.TestCase):
    def test_home_lock_set_revert_and_profile(self):
        from types import SimpleNamespace

        from test_audit_fixes import _req

        from jason.channels import make_server
        from jason.voice.design import Designer
        rig = Rig()
        rt = VoiceRuntime(rig.proj, rig.data)
        ctl = VoiceControl(rt, rig.bus, rig.hub)
        voice = SimpleNamespace(rt=rt, ctl=ctl, designer=Designer(rt, ctl), out=None)
        srv = make_server("127.0.0.1", 0, perception=rig.perception, brain=rig.brain, hub=rig.hub, memory=rig.memory,
                          status_fn=lambda: {}, voice=voice)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        h = {"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"}

        def post(path, body):
            st, data = _req(port, "POST", path, json.dumps(body).encode(), h)
            return st, json.loads(data or b"{}")
        try:
            st, d = post("/v1/voice/home", {"description": "A warm low voice, unhurried"})
            self.assertEqual((st, d["description"]), (200, "A warm low voice, unhurried"))
            self.assertIn("A warm low voice", (rig.proj / "persona" / "voice.md").read_text(encoding="utf-8"))
            self.assertEqual(post("/v1/voice/home", {"description": "sound like Morgan Freeman"})[0], 400)
            ctl.change("always", "A London man, dry", request_id="r1")
            st, prof = _req(port, "GET", "/v1/voice/profile", None, {"Host": f"127.0.0.1:{port}"})
            prof = json.loads(prof)
            self.assertEqual(prof["history"][0]["description"], "A London man, dry")
            self.assertEqual(len(prof["presets"]) >= 5, True)
            self.assertEqual(post("/v1/voice/revert", {"version": 0})[0], 200)
            self.assertEqual(rt.layers.resolve().source, "home")
            self.assertTrue(post("/v1/voice/lock", {"locked": True})[1]["locked"])
            from jason.l4_action import ToolError
            with self.assertRaises(ToolError):
                ctl.change("always", "A pirate")
            self.assertEqual(post("/v1/voice/set", {"scope": "session", "description": "A pirate"})[0], 200)
            self.assertEqual(post("/v1/voice/preview", {"description": "x"})[0], 409, "voice not loaded yet")
            types = [e["type"] for e in rig.events]
            for t in ("persona.voice.chosen", "persona.voice.changed", "persona.voice.reverted", "persona.voice.locked",
                      "persona.voice.rejected"):
                self.assertIn(t, types)
        finally:
            srv.shutdown()
            rig.close()


class FakeWorker(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        body = json.dumps({"state": "ready", "rate": 24000}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        n = int(self.headers["Content-Length"])
        FakeWorker.seen.append(json.loads(self.rfile.read(n)))
        data = array.array("f", [0.25] * 2400).tobytes()
        self.send_response(200)
        self.send_header("X-Sample-Rate", "24000")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TestQwenClient(unittest.TestCase):
    def test_synth_against_a_fake_worker(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        srv = HTTPServer(("127.0.0.1", port), FakeWorker)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            q = QwenEngine(Path("."), Path(tempfile.mkdtemp()), {}, port=port)
            self.assertEqual(q.health()["state"], "ready")
            out = q.synth("Hello.", "A London man. Delivery: dry.", voice="A London man")
            self.assertEqual(len(out), 2400)
            self.assertAlmostEqual(out[0], 0.25)
            q.synth("Again.", "A London man. Delivery: warm.", voice="A London man")
            a, b = FakeWorker.seen[-2:]
            self.assertEqual(a["seed"], b["seed"], "same voice description → same seed → same person")
            self.assertNotEqual(a["seed"], QwenEngine.seed_for("Someone else"))
            self.assertEqual(b["instruct"], "A London man. Delivery: warm.")
        finally:
            srv.shutdown()


@unittest.skipUnless(HAVE_MODELS and HAVE_SHERPA, "voice models not installed")
class TestRealSupertonic(unittest.TestCase):
    def test_description_picks_supertonic_and_sounds_are_performed(self):
        rt = VoiceRuntime(VOICE_ROOT, Path(tempfile.mkdtemp()), threads=2)
        rt.start()
        self.assertTrue(rt.wait(300))
        if rt.supertonic is None:
            self.skipTest("Supertonic not installed")
        sp = rt.speaker(description="A deep, gravelly man")
        self.assertEqual((sp.name, sp.label.split()[-1] if sp.label else ""), ("supertonic", sp.label.split()[-1]))
        plain = sp.synth("Well, that's one way to do it.", 1.0)
        tagged = sp.synth("Well, <laugh> that's one way to do it.", 1.0)
        self.assertGreater(len(tagged) - len(plain), sp.rate * 0.15, "the laugh adds audible time")
        uk = rt.speaker(description="A relaxed man with a London accent")
        self.assertEqual(uk.name, "kokoro")


if __name__ == "__main__":
    unittest.main()
