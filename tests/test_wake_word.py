"""ADR-0031: the "Truly" wake word, talking over her by name, "Truly, stop", and short spoken permission questions.

Stand-in spotter, mic, speakers and speech models; runs anywhere. The spotter fires on a marker level in the sound
(NAME_LEVEL), the way the real one fires on the word.
"""
from __future__ import annotations

import array
import time
import unittest
from types import SimpleNamespace

import _paths  # noqa: F401
from test_live_listening import LiveRig
from test_voice import FakeTranscriber, FakeWS

from jason.l4_action import ask_spoken
from jason.voice.live import VoiceOut, VoiceSession, after_name, hushed

NAME_LEVEL = 7000          # "Truly" in the stand-in sound
TALK_LEVEL = 3000          # any other talk


class FakeWake:
    def __init__(self, rt):
        self.rt, self.prev = rt, False

    def feed(self, frame):
        self.rt.wake_fed += 1
        name = any(abs(x - NAME_LEVEL / 32768) < 1e-3 for x in frame)
        hit, self.prev = name and not self.prev, name
        return hit

    def reset(self):
        self.prev = False


def with_spotter(L: LiveRig) -> LiveRig:
    """Give the stand-in runtime a spotter, and count how often the full recognizer starts."""
    rt = L.rt
    rt.wake_fed, rt.streams = 0, 0
    rt.new_wake = lambda: FakeWake(rt)
    said = lambda n: rt.said  # noqa: E731

    def stream(_self=None):
        rt.streams += 1
        return FakeTranscriber(said)
    rt.recognizer = SimpleNamespace(stream=stream)
    return L


def put(L: LiveRig, level: int, secs: float) -> None:
    pcm = array.array("h", [level] * int(16000 * secs)).tobytes()
    for i in range(0, len(pcm), 3200):
        L.mic.q.put(pcm[i:i + 3200])


def say_to_her(L: LiveRig, after: float = 0.6) -> None:
    put(L, NAME_LEVEL, 0.3)
    put(L, TALK_LEVEL, after)
    put(L, 0, 1.0)


class TestNameInWords(unittest.TestCase):
    def test_after_name(self):
        self.assertEqual(after_name("Truly, what time is it?"), "what time is it?")
        self.assertEqual(after_name("hey Truly what time is it"), "what time is it")
        self.assertEqual(after_name("so um Truly, open my notes"), "open my notes")
        self.assertEqual(after_name("Truly?"), "")
        self.assertIsNone(after_name("I truly think so"))
        self.assertIsNone(after_name("the game last night was great"))
        # the spotter heard her name, and the turn starts a moment earlier
        self.assertEqual(after_name("and then he left. Truly, what time is it", anywhere=True), "what time is it")
        self.assertIsNone(after_name("and then I truly think so", anywhere=True))

    def test_hushed(self):
        for t in ("stop", "Stop.", "stop talking", "be quiet please", "never mind", "nevermind", "okay stop", "shh"):
            self.assertTrue(hushed(t), t)
        for t in ("stop the timer", "what time is it", "never mind the files, open notes", ""):
            self.assertFalse(hushed(t), t)


class TestSpokenQuestions(unittest.TestCase):
    def test_short_and_never_reads_his_message_back(self):
        cap = SimpleNamespace(name="files.make_folder", ask_words="make the folder {path}")
        targets = [("path", "C:/Users/someone/Documents/Garden/Seed Photos", "make", "path")]
        self.assertEqual(ask_spoken(cap, targets), "Can I make the folder Seed Photos in Garden? Yes or no?")
        cap = SimpleNamespace(name="files.search", ask_words="search {folder}")
        self.assertEqual(ask_spoken(cap, [("path", "C:/Users", "look", "folder")]),
                         "Can I search Users in the C drive? Yes or no?")
        app = SimpleNamespace(name="sample_app.remove_files", ask_words="use Sample App to remove files")
        self.assertEqual(ask_spoken(app, []), "Can I use Sample App to remove files? Yes or no?")

    def _out(self, channel):
        L = LiveRig()
        ws = FakeWS()
        s = VoiceSession(ws, L.rt, L.out, L.rig.perception, L.rig.brain, L.rig.bus)
        L.out.add(s)
        L.out.on_hub({"type": "user", "request_id": "r1", "channel": channel})
        L.out.on_hub({"type": "ask", "request_id": "r1", "prompt": "I'd like to make the folder X in C:/A/B. "
                      "It's for: my whole long message. Go ahead?", "spoken": "Can I make the folder X in B? Yes or no?"})
        return L, ws

    def test_spoken_when_he_talked_short_version(self):
        L, ws = self._out("voice")
        try:
            self.assertTrue(L.wait_for(lambda: [t for t in ws.texts if t["type"] == "say"]))
            said = [t for t in ws.texts if t["type"] == "say"][0]
            self.assertEqual(said["text"], "Can I make the folder X in B? Yes or no?")
            self.assertEqual(said["kind"], "ask")
        finally:
            L.close()

    def test_silent_when_he_typed(self):
        L, ws = self._out("text_ui")
        try:
            time.sleep(0.3)
            self.assertEqual([t for t in ws.texts if t["type"] == "say"], [], "a typed request's question isn't read out")
        finally:
            L.close()

    def test_full_question_still_reaches_the_chat(self):
        # the brain sends both: the chat and dashboard show "prompt", the voice uses "spoken"
        import inspect

        from jason.l3_brain import Brain
        self.assertIn('"spoken"', inspect.getsource(Brain._ask_ian))
        self.assertIn('"prompt"', inspect.getsource(Brain._ask_ian))


class TestWakeWord(unittest.TestCase):
    def test_only_the_spotter_runs_until_she_hears_her_name(self):
        L = with_spotter(LiveRig(said="truly what time is it"))
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            put(L, TALK_LEVEL, 1.5)
            put(L, 0, 1.0)
            self.assertTrue(L.wait_for(lambda: L.rt.wake_fed > 40))
            time.sleep(0.2)
            self.assertEqual(L.rt.streams, 0, "talk without her name never starts the full recognizer")
            self.assertEqual(L.events("percept.received"), [])
            say_to_her(L)
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")), "heard and passed to the brain")
            heard = L.events("voice.wake.heard")[0]["payload"]
            self.assertEqual((heard["outcome"], heard["while_speaking"]), ("listening", False))
            self.assertEqual(L.rt.streams, 1)
            final = [e for e in L.events("percept.transcript.final")][0]["payload"]
            self.assertEqual(final["request_id"], heard["request_id"], "one id from her name to the answer")
            self.assertTrue(L.speaker.played, "a chime when she hears her name")
        finally:
            L.close()

    def test_name_alone_chimes_once_then_takes_the_question(self):
        L = with_spotter(LiveRig(said="truly"))
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            put(L, NAME_LEVEL, 0.3)
            put(L, 0, 1.0)
            self.assertTrue(L.wait_for(lambda: L.events("voice.live.wake")))
            time.sleep(0.2)
            self.assertEqual(len(L.speaker.played), 1, "one chime, not two")
            L.rt.said = "what time is it"
            put(L, TALK_LEVEL, 0.8)
            put(L, 0, 1.0)
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")), "the follow-up counts without her name")
        finally:
            L.close()

    def test_truly_stop_just_goes_quiet(self):
        L = with_spotter(LiveRig(said="truly stop"))
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            say_to_her(L, after=0.3)
            self.assertTrue(L.wait_for(lambda: L.events("voice.hushed")))
            self.assertEqual(L.events("voice.hushed")[0]["payload"]["text"], "truly stop")
            time.sleep(0.2)
            self.assertEqual(L.events("percept.received"), [], "not a new message for her to answer")
        finally:
            L.close()

    def test_her_name_stops_her_mid_sentence(self):
        L = with_spotter(LiveRig(said="truly what time is it"))
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            L.out.req["r0"] = {"muted": False, "seq": 3}
            L.out.current = "r0"
            now = time.monotonic()
            L.out.speaking_until = now + 30
            L.out.spoken.append((now - 1, now + 30, "Here are the files in Downloads."))
            say_to_her(L)
            self.assertTrue(L.wait_for(lambda: L.events("voice.bargein")))
            self.assertEqual(L.events("voice.bargein")[0]["payload"]["by"], "name")
            heard = L.events("voice.wake.heard")[0]["payload"]
            self.assertEqual((heard["outcome"], heard["while_speaking"]), ("interrupted", True))
            self.assertTrue(L.events("percept.bargein"))
            self.assertTrue(L.out.req["r0"]["muted"], "the rest of that answer is dropped")
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")), "and she takes the new question")
        finally:
            L.close()

    def test_her_own_name_from_the_speakers_is_ignored(self):
        L = with_spotter(LiveRig(said="truly what time is it"))
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            L.out.current = "r0"
            now = time.monotonic()
            L.out.speaking_until = now + 30
            L.out.spoken.append((now - 0.5, now + 30, "Hi, I'm Truly."))
            say_to_her(L)
            self.assertTrue(L.wait_for(lambda: L.events("voice.wake.heard")))
            self.assertEqual(L.events("voice.wake.heard")[0]["payload"]["outcome"], "echo")
            time.sleep(0.3)
            self.assertEqual(L.events("voice.bargein"), [])
            self.assertEqual(L.rt.streams, 0)
        finally:
            L.close()

    def test_without_the_spotter_the_name_is_found_in_the_transcript(self):
        L = LiveRig(said="so um truly what time is it")      # no new_wake: older installs
        try:
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            L.speak()
            self.assertTrue(L.wait_for(lambda: L.events("percept.received")))
            self.assertEqual(L.events("voice.wake.heard"), [])
        finally:
            L.close()


class TestSpokenAnswer(unittest.TestCase):
    def test_yes_out_loud_answers_her_question(self):
        L = with_spotter(LiveRig(said="truly yes go ahead"))
        try:
            answered = []
            L.out.answer_hook = lambda text: answered.append(text) or True
            L.live.set(True)
            self.assertTrue(L.wait_for(lambda: L.live.state == "on"))
            say_to_her(L)
            self.assertTrue(L.wait_for(lambda: answered))
            self.assertEqual(answered, ["Yes go ahead"])
            time.sleep(0.2)
            self.assertEqual(L.events("percept.received"), [], "an answer, not a new message")
        finally:
            L.close()

    def test_the_channel_wires_it(self):
        import inspect

        from jason import channels
        src = inspect.getsource(channels.make_server)
        self.assertIn("voice.out.answer_hook = spoken_answer", src)
        self.assertIsInstance(VoiceOut.__init__, object)


if __name__ == "__main__":
    unittest.main()
