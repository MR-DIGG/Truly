"""Phase 4a tests (ADR-0012): Director, turn-taking, WebSocket, voice design, the live loop.

Most tests use stand-in engines and run anywhere. The end-to-end tests at the bottom use the real models
when they're installed (models/voice/installed.toml in the project, or JASON_TEST_VOICE_ROOT pointing at
a folder laid out the same way) and are skipped otherwise.
"""
from __future__ import annotations

import array
import json
import os
import queue
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401
from mock_llama import default_script
from test_brain import Rig

from jason import ws as wsmod
from jason.l0_runtime.bus import EventBus
from jason.l1_perception.turns import TurnDetector
from jason.l5_expression.director import Director, speech_text
from jason.voice import KOKORO_EN, VOICE_FLOATS, blend_voices_file, mix_label, parse_mix, pcm16_to_float
from jason.voice.live import VOICE_WORD_CAP, VoiceOut, VoiceSession

ROOT = Path(__file__).resolve().parent.parent
VOICE_ROOT = Path(os.environ.get("JASON_TEST_VOICE_ROOT", str(ROOT)))
HAVE_MODELS = (VOICE_ROOT / "models" / "voice" / "installed.toml").exists()
try:
    from jason.voice import load_sherpa
    load_sherpa(VOICE_ROOT)
    HAVE_SHERPA = True
except Exception:  # noqa: BLE001
    HAVE_SHERPA = False


# ---------------------------------------------------------------- stand-ins
class FakeWS:
    def __init__(self):
        self.inbox: queue.Queue = queue.Queue()
        self.texts: list[dict] = []
        self.audio: list[bytes] = []
        self.closed = False

    def send_text(self, s):
        self.texts.append(json.loads(s))

    def send_bytes(self, b):
        self.audio.append(b)

    def recv(self):
        item = self.inbox.get(timeout=10)
        if item is None:
            raise wsmod.Closed()
        return item

    def types(self):
        return [t["type"] for t in self.texts]


class FakeEngine:
    name, rate, label = "fake", 24000, "fake voice"
    caps = {"speed": True, "pauses": True, "tags": False}

    def __init__(self, delay=0.0):
        self.calls: list[tuple[str, float]] = []
        self.delay = delay

    def synth(self, text, speed=1.0, instruct=""):
        self.calls.append((text, speed))
        self.instructs = getattr(self, "instructs", []) + [instruct]
        time.sleep(self.delay)
        return [0.1] * int(self.rate * 0.05 * max(1, len(text.split())))   # 50 ms per word


class FakeVad:
    """Speech = any frame with non-zero samples in it."""
    def feed(self, frame):
        return any(frame)

    def reset(self):
        pass


class FakeTranscriber:
    def __init__(self, script):
        self.script, self.samples = script, 0

    def feed(self, frame):
        self.samples += len(frame)
        return self.script(self.samples)

    def finish(self):
        return self.script(10 ** 9)

    @property
    def seconds(self):
        return self.samples / 16000


class FakeRuntime:
    def __init__(self, engine, said="what time is it"):
        self.engine = engine
        self.voice = {"speed": 1.0}
        self.said = said
        self.state = "ready"
        self.recognizer = type("R", (), {"stream": lambda _self: FakeTranscriber(
            lambda n: (self.said.split()[0] if n < 8000 else self.said) if n < 10 ** 9 else self.said)})()

    def new_vad(self):
        return FakeVad()

    def speaker(self, request_id=None, **_):
        e = self.engine
        e.description, e.source, e.approximate = getattr(e, "description", "a test voice"), "home", []
        return e

    def status(self):
        return {"state": "ready"}


def frames(speech_s=0.0, silence_s=0.0):
    """16-bit PCM frames as the browser sends them: 'speech' is a constant non-zero signal."""
    out = []
    for secs, val in ((speech_s, 3000), (silence_s, 0)):
        n = int(16000 * secs)
        if n:
            out.append(array.array("h", [val] * n).tobytes())
    return out


# ---------------------------------------------------------------- units
class TestDirector(unittest.TestCase):
    def test_speech_text_never_reads_markdown_or_full_paths(self):
        self.assertEqual(speech_text("Created **notes.md** in `C:/Users/iguth/Documents/notes.md`."),
                         "Created notes.md in notes.md in Documents.")
        self.assertEqual(speech_text("See [the docs](http://x/y)."), "See the docs.")
        self.assertEqual(speech_text("Run this:\n```py\nprint(1)\n```"), "Run this: The code's on screen.")
        self.assertEqual(speech_text("- one\n- two"), "one two")

    def test_notes_follow_content_and_guardrails(self):
        d = Director({"tags": False})
        n0 = d.note("Morning.", request_class="chit_chat")
        self.assertEqual((n0.emotion, n0.pace, n0.pause_before_ms), ("warm", "brisk", 0))
        n1 = d.note("But I couldn't find the file you meant.")
        self.assertEqual(n1.emotion, "concerned")
        self.assertEqual(n1.pause_before_ms, 260, "a turn in the thought gets a beat")
        self.assertIn("emotion", n1.unrendered, "the trace shows what this engine can't perform")
        ask = Director({"tags": True}).note("I need to overwrite todo.md. Go ahead?", kind="ask")
        self.assertEqual((ask.emotion, ask.nonverbal), ("focused", "none"), "no nonverbals on permission questions")
        slow = Director().note("There are 14 files in Downloads, 9 of them over a hundred megabytes, mostly installers.")
        self.assertEqual(slow.pace, "slow")
        self.assertLess(slow.speed, 1.0)


class TestTurns(unittest.TestCase):
    def test_semantic_end_of_turn(self):
        t = TurnDetector()
        self.assertEqual(t.ended("what time is it", 700)[0], True)
        self.assertEqual(t.ended("so the thing is", 700)[0], False, "trailing 'is' means he isn't done")
        self.assertEqual(t.ended("open the file and", 1000)[0], False)
        self.assertEqual(t.ended("open the file and", 1800)[0], True, "but not forever")
        self.assertEqual(t.ended("", 900)[0], False)


class TestWebSocket(unittest.TestCase):
    def test_roundtrip_masked_frames_ping_and_close(self):
        a, b = socket.socketpair()
        server = wsmod.WebSocket(a.makefile("rb"), a.makefile("wb"))

        def client_frame(op, payload, fin=True):
            mask = os.urandom(4)
            n = len(payload)
            head = bytes([(0x80 if fin else 0) | op])
            head += bytes([0x80 | n]) if n < 126 else (bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                                                         else bytes([0x80 | 127]) + struct.pack(">Q", n))
            return head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        big = os.urandom(70000)
        b.sendall(client_frame(0x1, b'{"type":"hi"}') + client_frame(0x9, b"p") + client_frame(0x2, big[:40000], False)
                  + client_frame(0x0, big[40000:]) + client_frame(0x8, b""))
        self.assertEqual(server.recv(), ("text", b'{"type":"hi"}'))
        self.assertEqual(server.recv(), ("binary", big), "fragments reassemble; ping answered in between")
        with self.assertRaises(wsmod.Closed):
            server.recv()
        self.assertEqual(b.recv(2), bytes([0x8A, 1]), "pong")
        self.assertEqual(wsmod.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")


class TestDesign(unittest.TestCase):
    def test_mix_parsing(self):
        self.assertEqual(parse_mix("am_michael 3, bm_george 1"), [("am_michael", 0.75), ("bm_george", 0.25)])
        with self.assertRaises(ValueError):
            parse_mix("zm_yunxi 1")
        self.assertEqual(mix_label([("am_onyx", 1)]), "am_onyx 100%")

    def test_blend_replaces_unused_slots_and_keeps_the_file_size(self):
        d = Path(tempfile.mkdtemp())
        n = 54
        vals = array.array("f")
        for i in range(n):
            vals.extend([float(i)] * VOICE_FLOATS)
        (d / "voices.bin").write_bytes(vals.tobytes())
        ids = blend_voices_file(d, [[("am_michael", 0.5), ("am_onyx", 0.5)]], d / "out.bin")
        self.assertEqual(ids, [53])
        out = array.array("f")
        out.frombytes((d / "out.bin").read_bytes())
        self.assertEqual(len(out), n * VOICE_FLOATS, "sherpa-onnx rejects a file with a different voice count")
        m, o = KOKORO_EN.index("am_michael"), KOKORO_EN.index("am_onyx")
        self.assertAlmostEqual(out[53 * VOICE_FLOATS + 7], (m + o) / 2)
        self.assertEqual(out[0], 0.0, "English voices untouched")


# ---------------------------------------------------------------- the live loop with stand-ins
class LoopRig:
    def __init__(self, said="what time is it", script=None, engine_delay=0.0):
        self.rig = Rig(script or (lambda b: "It's 10:46 at night. Late enough to stop." if "STAGE: REASON (fast)"
                                  in b["messages"][0]["content"] else default_script(b)))
        self.engine = FakeEngine(engine_delay)
        self.rt = FakeRuntime(self.engine, said)
        self.out = VoiceOut(self.rt, self.rig.bus, self.rig.hub)
        self.out.start()
        self.ws = FakeWS()
        self.s = VoiceSession(self.ws, self.rt, self.out, self.rig.perception, self.rig.brain, self.rig.bus)
        self.t = threading.Thread(target=self.s.run, daemon=True)
        self.t.start()

    def control(self, **m):
        self.ws.inbox.put(("text", json.dumps(m).encode()))

    def audio(self, chunks):
        for c in chunks:
            for i in range(0, len(c), 3200):
                self.ws.inbox.put(("binary", c[i:i + 3200]))

    def wait_for(self, pred, timeout=10):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if pred():
                return True
            time.sleep(0.02)
        return False

    def events(self, t):
        return [e for e in self.rig.events if e["type"] == t]

    def close(self):
        self.ws.inbox.put(None)
        self.out.stop()
        self.rig.close()


class TestLiveLoop(unittest.TestCase):
    def test_push_to_talk_round_trip(self):
        L = LoopRig()
        try:
            L.control(type="ptt", down=True)
            L.audio(frames(speech_s=1.2))
            L.control(type="ptt", down=False)
            self.assertTrue(L.wait_for(lambda: "final" in L.ws.types()))
            final = next(t for t in L.ws.texts if t["type"] == "final")
            self.assertEqual(final["text"], "What time is it")
            self.assertTrue(L.wait_for(lambda: len(L.ws.audio) >= 2), L.ws.types())
            says = [t for t in L.ws.texts if t["type"] == "say"]
            self.assertEqual([s["text"] for s in says], ["It's 10:46 at night.", "Late enough to stop."])
            seq, rate, _ = struct.unpack("<III", L.ws.audio[0][:12])
            self.assertEqual((seq, rate), (0, 24000))
            rid = final["request_id"]
            for t in ("percept.transcript.final", "percept.turn.ended", "percept.received", "brain.commit",
                      "voice.engine.started", "voice.direction.created", "voice.engine.chunk"):
                self.assertTrue(any(e["request_id"] == rid for e in L.events(t)), t)
            pr = next(e for e in L.events("percept.received") if e["request_id"] == rid)["payload"]
            self.assertEqual((pr["channel"], pr["modality"]), ("voice", "speech"))
            self.assertTrue(L.wait_for(lambda: L.events("voice.engine.completed")))
        finally:
            L.close()

    def test_open_mic_waits_for_the_end_of_the_thought(self):
        L = LoopRig(said="so the thing is")
        try:
            L.control(type="settings", mode="open")
            L.audio(frames(speech_s=0.8, silence_s=1.0))   # trails off on "is": 1 s isn't enough
            L.wait_for(lambda: L.ws.inbox.empty())
            time.sleep(0.3)
            self.assertNotIn("final", L.ws.types())
            L.rt.said = "so the thing is the folder is a mess"
            L.audio(frames(speech_s=0.6, silence_s=0.9))
            self.assertTrue(L.wait_for(lambda: "final" in L.ws.types()))
            self.assertEqual(next(t for t in L.ws.texts if t["type"] == "final")["text"],
                             "So the thing is the folder is a mess")
            self.assertEqual(L.ws.types().count("final"), 1, "one turn, not two")
        finally:
            L.close()

    def test_barge_in_stops_him_mid_answer(self):
        long_reply = " ".join(f"Sentence number {i} goes on for a while." for i in range(8))
        L = LoopRig(script=lambda b: long_reply if "STAGE: REASON (fast)" in b["messages"][0]["content"]
                    else default_script(b), engine_delay=0.15)
        try:
            L.control(type="settings", mode="open")
            L.audio(frames(speech_s=0.8, silence_s=0.9))
            self.assertTrue(L.wait_for(lambda: len(L.ws.audio) >= 1))
            self.assertTrue(L.out.speaking)
            L.audio(frames(speech_s=0.4))                     # Ian starts talking over him
            self.assertTrue(L.wait_for(lambda: "stop" in L.ws.types()))
            b = L.events("voice.bargein")[0]["payload"]
            self.assertLess(b["stop_latency_ms"], 150)
            self.assertTrue(L.events("percept.bargein"))
            n = len(L.ws.audio)
            time.sleep(0.6)
            self.assertEqual(len(L.ws.audio), n, "nothing more of the old answer is sent")
            self.assertLess(n, 8)
        finally:
            L.close()

    def test_long_answers_are_capped_for_the_ear(self):
        long_reply = " ".join(f"This is sentence {i} with several more words in it." for i in range(14))
        L = LoopRig(said="talk to me for a bit about old science fiction films you know well",
                    script=lambda b: long_reply if "STAGE: REASON (fast)" in b["messages"][0]["content"]
                    else default_script(b))
        try:
            L.control(type="ptt", down=True)
            L.audio(frames(speech_s=0.8))
            L.control(type="ptt", down=False)
            self.assertTrue(L.wait_for(lambda: any(t.get("text") == "The rest is on screen." for t in L.ws.texts)))
            spoken = sum(len(t["text"].split()) for t in L.ws.texts if t["type"] == "say")
            self.assertLessEqual(spoken, VOICE_WORD_CAP + 10)
        finally:
            L.close()

    def test_name_filter_and_typed_messages_stay_silent(self):
        L = LoopRig(said="turn the music down")
        try:
            L.control(type="settings", mode="open", listen_for="name")
            L.audio(frames(speech_s=0.8, silence_s=0.9))
            self.assertTrue(L.wait_for(lambda: "dropped" in L.ws.types()))
            self.assertTrue(any(e["payload"]["reason"] == "not addressed to Truly" for e in L.events("percept.rejected")))
            L.rt.said = "hey truly what time is it"
            L.audio(frames(speech_s=0.8, silence_s=0.9))
            self.assertTrue(L.wait_for(lambda: "final" in L.ws.types()))
            self.assertEqual(next(t for t in L.ws.texts if t["type"] == "final")["text"], "What time is it")
            # a typed message isn't read aloud unless he asked for everything
            L.wait_for(lambda: len(L.ws.audio) >= 1)
            n = len(L.ws.audio)
            L.rig.say("thanks")
            time.sleep(0.4)
            self.assertEqual(len(L.ws.audio), n)
        finally:
            L.close()


# ---------------------------------------------------------------- the real models
@unittest.skipUnless(HAVE_MODELS and HAVE_SHERPA, "voice models not installed")
class TestRealVoice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from jason.voice import VoiceRuntime
        cls.data = Path(tempfile.mkdtemp())
        cls.rt = VoiceRuntime(VOICE_ROOT, cls.data, threads=2)
        cls.rt.start()
        cls.rt.wait(300)

    def test_loaded(self):
        self.assertEqual(self.rt.state, "ready", self.rt.reason)

    def test_spoken_question_round_trip_with_real_models(self):
        """Kokoro says a question → resampled to 16 kHz → the real VAD + Nemotron hear it → the brain answers →
        Kokoro speaks the answer. The transcript must match what was said."""
        eng = self.rt.speaker()
        q = eng.synth("What time is it?", 1.0)
        r = eng.rate / 16000
        q16 = [q[min(len(q) - 1, int(i * r))] for i in range(int(len(q) / r))]
        pcm = array.array("h", [0] * 8000 + [max(-32768, min(32767, int(v * 32767))) for v in q16] + [0] * 16000)
        rig = Rig(lambda b: "Quarter to eleven. Late." if "STAGE: REASON (fast)" in b["messages"][0]["content"]
                  else default_script(b))
        out = VoiceOut(self.rt, rig.bus, rig.hub)
        out.start()
        ws = FakeWS()
        s = VoiceSession(ws, self.rt, out, rig.perception, rig.brain, rig.bus)
        threading.Thread(target=s.run, daemon=True).start()
        try:
            ws.inbox.put(("text", json.dumps({"type": "settings", "mode": "open"}).encode()))
            data = pcm.tobytes()
            for i in range(0, len(data), 3200):
                ws.inbox.put(("binary", data[i:i + 3200]))
            t0 = time.time()
            while time.time() - t0 < 120 and not any(t["type"] == "final" for t in ws.texts):
                time.sleep(0.05)
            final = next(t["text"] for t in ws.texts if t["type"] == "final")
            self.assertEqual(final.lower().strip(" ?."), "what time is it")
            t0 = time.time()
            while time.time() - t0 < 120 and len(ws.audio) < 2:
                time.sleep(0.05)
            self.assertGreaterEqual(len(ws.audio), 2)
            samples = (len(ws.audio[0]) - 12) // 4
            self.assertGreater(samples, eng.rate * 0.3, "real audio, not a stub")
            self.assertEqual(pcm16_to_float(b"\x00\x40")[0], 0.5)
        finally:
            ws.inbox.put(None)
            out.stop()
            rig.close()


if __name__ == "__main__":
    unittest.main()
