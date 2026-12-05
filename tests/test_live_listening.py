"""ADR-0023: live listening on the PC's own mic, the rolling buffer, and the tray-side settings.

Stand-in mic, speakers and speech models; runs anywhere. The Windows audio test at the bottom only checks that
winmm can be called (CI machines have no microphone, so "no microphone" is a pass too).
"""
from __future__ import annotations

import array
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401
from test_brain import Rig
from test_voice import FakeEngine, FakeRuntime, FakeWS, frames

from jason.l0_runtime.appsettings import AppSettings
from jason.voice.listening import BYTES_PER_S, AudioRing, LiveListening
from jason.voice.live import VoiceOut, VoiceSession


class FakeMic:
    def __init__(self, fail_open=False):
        self.q: queue.Queue = queue.Queue()
        self.fail_open = fail_open
        self.closed = False

    def open(self):
        if self.fail_open:
            raise OSError("no microphone was found")
        return self

    def read(self, timeout_s=0.5):
        try:
            item = self.q.get(timeout=timeout_s)
        except queue.Empty:
            return b""
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


class FakeSpeaker:
    def __init__(self):
        self.played: list[tuple[int, int]] = []    # (samples, rate)

    def play(self, samples, rate):
        self.played.append((len(samples), rate))
        return True

    def stop(self):
        pass


class LiveRig:
    def __init__(self, said="hey truly what time is it", fail_open=False, keep_minutes=10.0):
        self.rig = Rig(lambda b: "It's 10:46 at night.")
        self.engine = FakeEngine()
        self.rt = FakeRuntime(self.engine, said)
        self.out = VoiceOut(self.rt, self.rig.bus, self.rig.hub)
        self.out.start()
        self.mic = FakeMic(fail_open)
        self.speaker = FakeSpeaker()
        self.tmp = Path(tempfile.mkdtemp())
        self.settings = AppSettings(self.tmp / "app-settings.json")
        self.told: list[str] = []
        self.live = LiveListening(self.rt, self.out, self.rig.perception, self.rig.brain, self.rig.bus,
                                  settings=self.settings, keep_minutes=keep_minutes, mic_factory=lambda: self.mic,
                                  speaker_factory=lambda: self.speaker, notify=self.told.append)
        self.rig.brain.actions.services["live"] = self.live

    def speak(self, speech_s=0.8, silence_s=0.9):
        for chunk in frames(speech_s=speech_s, silence_s=silence_s):
            for i in range(0, len(chunk), 3200):
                self.mic.q.put(chunk[i:i + 3200])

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
        self.live.stop()
        self.out.stop()


class TestLiveListening(unittest.TestCase):
    def test_answers_when_called_by_name_through_the_pc_speakers(self):
        L = LiveRig()
        try:
            # a window open with voice replies on must not play the same answer a second time
            ws = FakeWS()
            tab = VoiceSession(ws, L.rt, L.out, L.rig.perception, L.rig.brain, L.rig.bus)
            threading.Thread(target=tab.run, daemon=True).start()
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            started = L.events("voice.live.started")[0]["payload"]
            self.assertEqual((started["by"], started["wake"], started["keep_minutes"]), ("ian", "Truly", 10.0))
            self.assertTrue(L.settings.get("live_listening"), "remembered for the next start")
            L.speak()
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")), "heard and passed to the brain")
            pr = L.events("percept.received")[0]["payload"]
            self.assertEqual(pr["channel"], "voice")
            self.assertTrue(L.wait_for(lambda: L.speaker.played), "answered out loud")
            self.assertEqual(L.speaker.played[0][1], 24000)
            self.assertTrue(L.wait_for(lambda: L.events("voice.engine.completed")))
            self.assertEqual(ws.audio, [], "the window stays quiet while the PC speakers answer")
            self.assertGreater(L.live.ring.seconds, 1.5, "the sound is kept")
            L.live.set(False)
            self.assertEqual(L.live.state, "off")
            self.assertTrue(L.mic.closed)
            self.assertEqual(L.events("voice.live.stopped")[0]["payload"]["by"], "ian")
            self.assertFalse(L.settings.get("live_listening"))
            ws.inbox.put(None)
        finally:
            L.close()

    def test_talk_not_for_her_is_let_go(self):
        L = LiveRig(said="so anyway the game last night was great")
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            L.speak(speech_s=1.2)
            self.assertTrue(L.wait_for(lambda: L.events("percept.rejected")))
            self.assertEqual(L.events("percept.rejected")[0]["payload"]["reason"], "not addressed to Truly")
            time.sleep(0.3)
            self.assertEqual(L.events("percept.received"), [])
            self.assertEqual(L.speaker.played, [])
        finally:
            L.close()

    def test_her_name_alone_opens_a_moment_for_the_question(self):
        L = LiveRig(said="truly")
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            L.speak(speech_s=0.6)
            self.assertTrue(L.wait_for(lambda: L.events("voice.live.wake")))
            self.assertEqual(L.events("voice.live.wake")[0]["payload"]["follow_up_s"], 8.0)
            self.assertTrue(L.wait_for(lambda: L.speaker.played), "a chime says she's listening")
            self.assertEqual(L.events("percept.received"), [])
            L.rt.said = "what time is it"
            L.speak()
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")), "the follow-up counts without her name")
        finally:
            L.close()

    def test_mic_trouble_is_reported_not_raised(self):
        L = LiveRig(fail_open=True)
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "error"))
            self.assertIn("microphone", L.live.status()["reason"])
            ev = L.events("voice.live.stopped")[0]
            self.assertEqual(ev["level"], "warn")
        finally:
            L.close()

    def test_restart_turns_it_back_on(self):
        L = LiveRig()
        try:
            L.settings.update(live_listening=True)
            L.live.resume()
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            self.assertEqual(L.events("voice.live.started")[0]["payload"]["by"], "restart")
        finally:
            L.close()


class TestRollingBuffer(unittest.TestCase):
    def test_keeps_only_the_last_minutes(self):
        ring = AudioRing(3.0)
        for _ in range(50):
            ring.add(b"\x01\x00" * 1600)            # 0.1 s each, 5 s in all
        self.assertAlmostEqual(ring.seconds, 3.0, delta=0.11)
        data, start = ring.snapshot(1.0)
        self.assertEqual(len(data), BYTES_PER_S)
        self.assertLess(start, time.time())

    def test_transcribe_and_turning_keeping_off(self):
        L = LiveRig(said="the blue folder is on the desk")
        try:
            silence = array.array("h", [0] * 8000).tobytes()
            speech = array.array("h", [3000] * 16000).tobytes()
            for part in (silence, speech, silence, silence, silence, speech, silence):
                L.live.ring.add(part)
            r = L.live.transcribe(tell=True)
            self.assertEqual(r["lines"], 2, r)
            self.assertIn("The blue folder is on the desk", r["text"])
            self.assertRegex(r["text"].splitlines()[0], r"^\[\d\d:\d\d:\d\d\] ")
            ev = L.events("voice.live.transcript.completed")[0]["payload"]
            self.assertEqual((ev["lines"], ev["by"]), (2, "ian"))
            self.assertTrue(ev["summary"].startswith("Transcribed the last"))
            self.assertTrue(L.told and "blue folder" in L.told[0], "the transcript is posted in the chat")
            L.live.set_keep(False)
            self.assertEqual(L.live.ring.seconds, 0)
            self.assertFalse(L.settings.get("keep_audio"))
        finally:
            L.close()

    def test_her_tools_go_through_the_permission_gate(self):
        L = LiveRig(said="the blue folder is on the desk")
        try:
            gov = L.rig.gov
            self.assertEqual(gov.decide("listen.transcribe", []).decision, "allow")
            self.assertEqual(gov.decide("listen.stop", []).decision, "allow")
            inv = lambda cap, args: L.rig.brain.actions.invoke(cap, args, goal="test", request_id="r-" + cap,  # noqa: E731
                                                              thread_id="main", step_id="s1", step_span="sp")
            r = inv("listen.transcribe", {})
            self.assertFalse(r.ok)
            self.assertIn("nothing kept yet", r.error)
            L.live.ring.add(array.array("h", [3000] * 16000).tobytes())
            r = inv("listen.transcribe", {"minutes": 5})
            self.assertTrue(r.ok, r.error)
            self.assertIn("blue folder", r.output)
            self.assertEqual(L.events("voice.live.transcript.completed")[-1]["payload"]["by"], "Truly")
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            r = inv("listen.stop", {})
            self.assertTrue(r.ok, r.error)
            self.assertEqual(L.live.state, "off")
            self.assertEqual(L.events("voice.live.stopped")[-1]["payload"]["by"], "Truly")
            for t in ("tool.requested", "tool.permitted", "tool.completed"):
                self.assertTrue([e for e in L.rig.events if e["type"] == t], t)
        finally:
            L.close()


class TestAppSettings(unittest.TestCase):
    def test_defaults_and_updates(self):
        s = AppSettings(Path(tempfile.mkdtemp()) / "app-settings.json")
        self.assertEqual(s.load(), {"start_in": "window", "live_listening": False, "keep_audio": True})
        s.update(start_in="tray")
        self.assertEqual(s.get("start_in"), "tray")
        s.path.write_text("{broken", encoding="utf-8")
        self.assertEqual(s.get("start_in"), "window", "a broken file falls back to the defaults")


@unittest.skipUnless(os.name == "nt", "Windows audio")
class TestWindowsAudio(unittest.TestCase):
    def test_mic_opens_or_says_why(self):
        from jason.voice.winaudio import AudioUnavailable, MicIn
        try:
            mic = MicIn().open()
        except AudioUnavailable as exc:
            self.assertTrue(str(exc))
            return
        try:
            mic.read(0.5)
        finally:
            mic.close()


if __name__ == "__main__":
    unittest.main()
