"""The live voice loop (ADR-0008 §5, ADR-0012).

VoiceSession   one dashboard tab: microphone in (16 kHz PCM over the WebSocket), VAD, streaming transcript,
               turn-taking, barge-in. A finished turn becomes a normal Percept on the "voice" channel, so the
               brain, memory and trace treat it exactly like typed text.
VoiceOut       listens to the brain's Hub like the chat does. Each sentence Jason streams is directed (L5
               Director), synthesized, and sent to every tab that has voice replies on, while the rest of the
               answer is still being written.
"""
from __future__ import annotations

import json
import queue
import re
import struct
import threading
import time
from collections import deque

from jason.l0_runtime.ids import ulid
from jason.l1_perception.turns import TurnDetector
from jason.l5_expression.director import Director
from jason.l5_expression.markup import strip_markup
from jason.voice import STT_RATE, floats_to_bytes, pcm16_to_float
from jason.ws import Closed

VOICE_WORD_CAP = 70        # spoken words per answer before "the rest is on screen"
PREROLL_S = 0.35           # audio kept from just before speech was detected
MAX_TURN_S = 40.0
BARGEIN_MIN_MS = 250       # speech must last this long while Jason talks before it counts as an interruption
NAME = re.compile(r"^\W*(hey|ok|okay|hi|yo)?\W*truly\b[\s,.!?]*", re.I)
ECHO_TAIL_S = 0.5          # live listening: the room still rings with her voice for a moment after she stops
FOLLOW_UP_S = 8.0          # after "Truly?" on its own, the next thing said counts as addressed to her
NAME_WITHIN_WORDS = 4      # listening for her name: a turn whose first words don't include it is let go early
WAKE_PREROLL_S = 1.6       # ADR-0031: sound kept from before the spotter heard "Truly", so the turn starts with it
ECHO_WINDOW_S = 2.5        # her name in what she said this recently means the spotter may have heard her own echo
# ADR-0031 (Ian, 2026-12-07): "Truly, stop" just makes her go quiet. These are whole turns, after her name.
HUSH = re.compile(r"^(ok(ay)?\s+)?(stop( talking)?|be quiet|quiet|hush|shh+|shush|enough|that'?s enough|"
                  r"never ?mind|cancel|stop it|stop that|pause)(\s+(please|now|thanks|thank you))?$", re.I)


def addressed(text: str) -> bool:
    """Does this (partial) transcript start by calling Truly? ("Truly, ...", "hey Truly ...", "so um Truly ...")"""
    words = re.findall(r"[a-z']+", text.lower())
    return "truly" in words[:NAME_WITHIN_WORDS]


def after_name(text: str, anywhere: bool = False) -> str | None:
    """What was said to her: the words after "Truly" when her name is among the first few words, else None.
    "so um Truly, what time is it" -> "what time is it"; "Truly" -> ""; "I truly think so" -> None.
    anywhere: the spotter heard her name, and the turn holds a moment of sound from before it, so her name may come
    later ("...and then. Truly, what time is it"). It still has to be her name: the start of a sentence, or after
    a filler, never "I truly think"."""
    m = NAME.match(text)
    if m:
        return text[m.end():].strip()
    words = list(re.finditer(r"[A-Za-z']+", text))
    for i, w in enumerate(words if anywhere else words[:NAME_WITHIN_WORDS]):
        if w.group(0).lower() != "truly":
            continue
        rest = re.sub(r"^[\s,.!?]+", "", text[w.end():]).strip()
        if all(x.group(0).lower() in FILLERS for x in words[:i]):
            return rest
        if anywhere:
            prev = words[i - 1]
            gap = text[prev.end():w.start()]
            if re.search(r"[.!?,;:]", gap) or prev.group(0).lower() in FILLERS:
                return rest
            continue
        return None                       # "I truly ..." / "it's truly ...": the word, not her name
    return None


FILLERS = {"so", "um", "uh", "er", "erm", "hmm", "hey", "hi", "ok", "okay", "yo", "oh", "and", "well", "right",
           "alright", "now", "ah"}


def hushed(rest: str) -> bool:
    """Is what he said after her name only "stop" (or "be quiet", "never mind" ...)?"""
    return bool(HUSH.match(re.sub(r"[^\w\s']", "", rest).strip()))


class VoiceOut:
    def __init__(self, rt, bus, hub, thread: str = "main", persona=None):
        self.rt, self.bus, self.hub, self.thread = rt, bus, hub, thread
        self.persona = persona                     # for the Delivery section of the living persona
        self.sessions: list["VoiceSession"] = []
        self._lock = threading.Lock()
        self.q: queue.Queue = queue.Queue()
        self.req: dict[str, dict] = {}            # request id -> {"channel", "words", "muted", "seq", ...}
        self.speaking_until = 0.0
        self.current: str | None = None
        self.gen = 0                               # bumped on interrupt: queued work from before is dropped
        self._stop = threading.Event()
        self.speakers: dict[str, object] = {}     # request id -> Speaker, fixed for one sentence run
        self.spoken: deque = deque(maxlen=40)      # (starts, ends, text) of what she said aloud, for echo checks
        self.answer_hook = None                    # set by the chat channel: a spoken "yes"/"no" answers her question

    # ---------------------------------------------------------------- sessions
    def add(self, s: "VoiceSession") -> None:
        with self._lock:
            self.sessions.append(s)

    def remove(self, s: "VoiceSession") -> None:
        with self._lock:
            if s in self.sessions:
                self.sessions.remove(s)

    def listeners(self, channel: str | None) -> list["VoiceSession"]:
        with self._lock:
            # Live listening (ADR-0023) speaks through the PC's own speakers. While it's on, spoken answers go
            # there only, so a window that also has voice replies on doesn't play them a second time.
            native = [s for s in self.sessions if getattr(s, "native", False)]
            if native and channel == "voice":
                return native
            return [s for s in self.sessions if s.speak == "all" or (s.speak == "voice" and channel == "voice")]

    @property
    def native_live(self) -> bool:
        with self._lock:
            return any(getattr(s, "native", False) for s in self.sessions)

    def _span(self, rid: str | None) -> str | None:
        """All of one answer's speech events share a span: one "speak" station on the dashboard."""
        r = self.req.get(rid or "")
        return r.get("span") if r else None

    def _delivery_notes(self) -> str:
        """The Delivery section of Jason's living persona (ADR-0008): his own notes on how he sounds."""
        if self.persona is None:
            return ""
        try:
            text = self.persona.current()
        except Exception:  # noqa: BLE001
            return ""
        m = re.search(r"^##\s*Delivery[^\n]*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S)
        lines = [ln.strip(" -*\t") for ln in (m.group(1) if m else "").splitlines() if ln.strip(" -*\t")]
        return "; ".join(lines)[:300]

    @property
    def speaking(self) -> bool:
        return time.monotonic() < self.speaking_until or not self.q.empty()

    def said_name_recently(self, window_s: float = ECHO_WINDOW_S) -> bool:
        """ADR-0031: did she herself say "Truly" in the last moment? Then a spotter hit may be her own echo."""
        now = time.monotonic()
        for start, end, text in list(self.spoken):
            if start <= now and end >= now - window_s and re.search(r"\btruly\b", text, re.I):
                return True
        return False

    # ---------------------------------------------------------------- run
    def start(self) -> None:
        threading.Thread(target=self._listen, name="VoiceOutListen", daemon=True).start()
        threading.Thread(target=self._speak_loop, name="VoiceOut", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.q.put(None)

    def _listen(self) -> None:
        q = self.hub.subscribe(self.thread)
        while not self._stop.is_set():
            try:
                m = q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.on_hub(m)
            except Exception:  # noqa: BLE001 — voice must never take the chat down
                pass

    def on_hub(self, m: dict) -> None:
        t, rid = m.get("type"), m.get("request_id")
        if t == "user":
            if self.speaking and m.get("channel") != "voice":
                self.interrupt(by="new message")     # a new typed message ends the old answer
            self.req[rid] = {"channel": m.get("channel", "text_ui"), "words": 0, "muted": False, "capped": False,
                             "t0": time.monotonic(), "first_audio": None, "seq": 0, "started": False, "span": ulid()}
            if len(self.req) > 50:
                self.req.pop(next(iter(self.req)))
        elif t == "delta":
            self.say(rid, m.get("speech") or m.get("text", ""), "reply")   # speech keeps Jason's <tone>/<laugh> cues
        elif t == "voice_change" and m.get("scope") != "reply":
            self.speakers.clear()                  # the next sentence is spoken in the new voice
        elif t == "status" and m.get("stage") == "escalate" and m.get("text"):
            self.say(rid, m["text"], "thinking")
        elif t == "ask":
            # ADR-0031: spoken short ("Can I ...? Yes or no?"); the full question stays on screen. Spoken only when
            # Ian talked to her, the same rule as her replies.
            self.say(rid, m.get("spoken") or m.get("prompt", ""), "ask")
        elif t == "reminder":
            self.say(m.get("reminder_id") or ulid(), m.get("text", ""), "reminder", force=True)
        elif t == "done":
            r = self.req.get(rid)
            if r and (m.get("error") or m.get("cancelled")) and not r["words"] and m.get("text"):
                self.say(rid, m["text"], "error")
            if r:
                self.q.put(("end", rid, self.gen))

    def say(self, rid: str | None, text: str, kind: str, force: bool = False) -> None:
        text = (text or "").strip()
        if not text or not rid:
            return
        r = self.req.setdefault(rid, {"channel": "voice" if force else "text_ui", "words": 0, "muted": False,
                                      "capped": False, "t0": time.monotonic(), "first_audio": None, "seq": 0,
                                      "started": False, "span": ulid()})
        if r["muted"] or r["capped"]:
            return
        channel = "voice" if force else r["channel"]
        if not self.listeners(channel):
            return
        n = len(strip_markup(text).split())
        if kind == "reply" and r["words"] and r["words"] + n > VOICE_WORD_CAP:
            r["capped"] = True
            text, kind = "The rest is on screen.", "system"
        r["words"] += n
        self.q.put(("say", rid, self.gen, text, kind, channel))

    def interrupt(self, by: str, session: "VoiceSession | None" = None) -> None:
        """Stop talking now (barge-in or a new message). Queued sentences for the current answer are dropped."""
        t0 = time.perf_counter()
        rid = self.current
        self.gen += 1
        if rid in self.req:
            self.req[rid]["muted"] = True
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass
        self.speaking_until = 0.0
        with self._lock:
            sessions = list(self.sessions)
        played = 0
        for s in sessions:
            s.send({"type": "stop", "by": by})
            played = max(played, s.played_ms.get(rid or "", 0))
        if rid:
            self.bus.publish("voice.bargein", {"request_id": rid, "at_seq": self.req.get(rid, {}).get("seq", 0),
                                               "audio_ms_played": played, "by": by,
                                               "stop_latency_ms": round((time.perf_counter() - t0) * 1000, 2)},
                             request_id=rid, thread_id=self.thread, span_id=self._span(rid))

    def _speak_loop(self) -> None:
        directors: dict[str, Director] = {}
        while not self._stop.is_set():
            item = self.q.get()
            if item is None:
                return
            if item[0] == "end":
                _, rid, gen = item
                r = self.req.get(rid)
                if r and r["started"] and gen == self.gen:
                    self.bus.publish("voice.engine.completed", {
                        "request_id": rid, "first_audio_ms": r["first_audio"] or 0,
                        "total_audio_ms": round(r.get("audio_ms", 0)),
                        "summary": f"{r['seq']} sentence{'s' if r['seq'] != 1 else ''} spoken"},
                        request_id=rid, thread_id=self.thread, span_id=self._span(rid))
                directors.pop(rid, None)
                self.speakers.pop(rid, None)
                continue
            _, rid, gen, text, kind, channel = item
            if gen != self.gen or self.req.get(rid, {}).get("muted"):
                continue
            if getattr(self.rt, "state", "ready") != "ready":
                continue
            eng = self.speakers.get(rid)
            if eng is None:
                try:
                    eng = self.speakers[rid] = self.rt.speaker(rid)
                except Exception:  # noqa: BLE001
                    continue
                d = directors.get(rid)
                if d is not None:                  # the voice changed mid-answer: keep the cue, new engine
                    d.caps, d.voice = eng.caps, eng.description
            r = self.req[rid]
            d = directors.get(rid)
            if d is None:
                d = directors[rid] = Director(eng.caps, 1.0, voice=eng.description,
                                              delivery_notes=self._delivery_notes())
            note = d.note(text, kind=kind)
            if not note.text:
                continue
            self.current = rid
            if not r["started"]:
                r["started"] = True
                self.bus.publish("voice.engine.started", {"request_id": rid, "mode": "sentence",
                                                          "provider": eng.name, "voice_id": eng.label},
                                 request_id=rid, thread_id=self.thread, span_id=self._span(rid))
            self.bus.publish("voice.direction.created", {
                "request_id": rid, "seq": note.seq, "emotion": note.emotion, "energy": note.energy, "pace": note.pace,
                "emphasis": note.emphasis, "nonverbal": note.nonverbal, "pause_before_ms": note.pause_before_ms,
                "speed": note.speed, "unrendered": note.unrendered, "text": note.text[:200],
                "tone": note.tone, "sounds": note.sounds, "instruct": note.instruct[:600],
                "engine": eng.name, "voice_source": eng.source},
                request_id=rid, thread_id=self.thread, span_id=self._span(rid))
            t0 = time.perf_counter()
            try:
                samples = eng.synth(note.tagged if eng.caps.get("tags") and note.tagged else note.text, note.speed,
                                    note.instruct)
            except Exception as exc:  # noqa: BLE001
                self.bus.publish("voice.engine.fallback", {"request_id": rid, "from_provider": eng.name,
                                                           "to_provider": "text only", "reason": str(exc)[:200]},
                                 request_id=rid, thread_id=self.thread, span_id=self._span(rid), level="warn")
                continue
            if gen != self.gen or r["muted"]:
                continue                                   # interrupted while synthesizing
            if note.pause_before_ms and eng.caps.get("pauses"):
                samples = [0.0] * int(eng.rate * note.pause_before_ms / 1000) + samples
            audio_ms = len(samples) * 1000 / eng.rate
            synth_ms = (time.perf_counter() - t0) * 1000
            header = struct.pack("<III", note.seq, eng.rate, 0)
            payload = floats_to_bytes(samples)
            sent = 0
            for s in self.listeners(channel):
                if s.send({"type": "say", "request_id": rid, "seq": note.seq, "text": note.text, "kind": kind,
                           "emotion": note.emotion, "pace": note.pace, "ms": round(audio_ms)}) and \
                        s.send_audio(header + payload, rid):
                    sent += 1
            if not sent:
                continue
            now = time.monotonic()
            starts = max(self.speaking_until, now)
            self.speaking_until = starts + audio_ms / 1000
            self.spoken.append((starts, self.speaking_until, note.text))
            if r["first_audio"] is None:
                r["first_audio"] = round((now - r["t0"]) * 1000)
            r["audio_ms"] = r.get("audio_ms", 0) + audio_ms
            r["seq"] = note.seq + 1
            self.bus.publish("voice.engine.chunk", {"request_id": rid, "seq": note.seq, "chars": len(note.text),
                                                    "audio_ms": round(audio_ms), "synth_ms": round(synth_ms)},
                             request_id=rid, thread_id=self.thread, span_id=self._span(rid))


class VoiceSession:
    """One browser tab's microphone and speaker. Runs on the WebSocket's thread."""

    def __init__(self, ws, rt, out: VoiceOut, perception, brain, bus, *, thread: str = "main"):
        self.ws, self.rt, self.out, self.perception, self.brain, self.bus = ws, rt, out, perception, brain, bus
        self.thread = thread
        self.mode = "ptt"            # ptt | open
        self.listen_for = "all"      # all | name   (open mic only)
        self.speak = "voice"         # voice | all | off
        self.ptt = False
        self.vad = rt.new_vad()
        self.turns = TurnDetector()
        self.preroll: deque = deque(maxlen=int(STT_RATE * PREROLL_S / 512) + 1)
        self.tr = None               # Transcriber for the current turn
        self.rid: str | None = None
        self.in_speech = False
        self.speech_ms = 0.0
        self.silence_ms = 0.0
        self.partial = ""
        self._last_partial_sent = 0.0
        self._last_partial_event = 0.0
        self._bargein_done = False
        self.turn_span: str | None = None
        self.played_ms: dict[str, int] = {}
        self._buf: list[float] = []
        self.native = False          # True for live listening on the PC's own mic and speakers (ADR-0023)
        self.duplex = True           # False: no echo cancelling, so her own voice must not interrupt her
        self.ignoring = False        # listening for her name, and this stretch of talk isn't for her
        self.follow_until = 0.0      # "Truly?" on its own opens a short window for the actual question
        self.wake = None             # ADR-0031: the "Truly" spotter's stream (made when first needed)
        self.wake_buf: deque = deque(maxlen=int(STT_RATE * WAKE_PREROLL_S / 512) + 1)
        self.woke = False            # this turn was opened by the spotter hearing her name

    # ---------------------------------------------------------------- I/O
    def send(self, obj: dict) -> bool:
        try:
            self.ws.send_text(json.dumps(obj, ensure_ascii=False))
            return True
        except Closed:
            return False

    def send_audio(self, data: bytes, rid: str) -> bool:
        try:
            self.ws.send_bytes(data)
            return True
        except Closed:
            return False

    def run(self) -> None:
        self.out.add(self)
        self.send({"type": "hello", "voice": self.rt.status(), "mode": self.mode, "speak": self.speak})
        try:
            while True:
                kind, data = self.ws.recv()
                if kind == "text":
                    self.on_control(json.loads(data.decode("utf-8") or "{}"))
                else:
                    self.on_audio(pcm16_to_float(data))
        except (Closed, ConnectionError, OSError, ValueError):
            pass
        finally:
            self.out.remove(self)

    def on_control(self, m: dict) -> None:
        t = m.get("type")
        if t == "settings":
            if m.get("mode") in ("ptt", "open"):
                self.mode = m["mode"]
                if self.mode == "ptt" and self.tr is not None and not self.ptt:
                    self._drop("switched to push-to-talk")
            if m.get("speak") in ("voice", "all", "off"):
                self.speak = m["speak"]
            if m.get("listen_for") in ("all", "name"):
                self.listen_for = m["listen_for"]
            self.send({"type": "settings", "mode": self.mode, "speak": self.speak, "listen_for": self.listen_for})
        elif t == "ptt":
            down = bool(m.get("down"))
            if down and not self.ptt:
                self.ptt = True
                if self.out.speaking:
                    self.out.interrupt(by="push-to-talk", session=self)
                self._start_turn(preroll=True)
            elif not down and self.ptt:
                self.ptt = False
                self._buf_flush()
                self._finish("released")
        elif t == "played":
            rid = str(m.get("request_id", ""))
            self.played_ms[rid] = int(m.get("ms", 0))
            if len(self.played_ms) > 50:
                self.played_ms.pop(next(iter(self.played_ms)))
        elif t == "stop":
            if self.out.speaking:
                self.out.interrupt(by="stop button", session=self)

    # ---------------------------------------------------------------- audio in
    def on_audio(self, samples: list[float]) -> None:
        self._buf.extend(samples)
        while len(self._buf) >= 512:
            frame, self._buf = self._buf[:512], self._buf[512:]
            self._frame(frame)

    def _buf_flush(self) -> None:
        if self._buf and self.tr is not None:
            self._feed(self._buf)
        self._buf = []

    def _frame(self, frame: list[float]) -> None:
        ms = 512 * 1000 / STT_RATE
        speech = self.vad.feed(frame)
        if self.mode == "ptt":
            if self.ptt and self.tr is not None:
                self._feed(frame)
            else:
                self.preroll.append(frame)
            return
        # open mic; a browser tab's open mic stands aside while the PC's own mic is listening (ADR-0023)
        if not self.native and self.out.native_live:
            if self.tr is not None:
                self._drop("live listening is on")
            return
        if speech:
            self.speech_ms += ms
            self.silence_ms = 0.0
        else:
            self.silence_ms += ms
            if self.silence_ms > 300:
                self.speech_ms = 0.0
        if self.tr is None and self.listen_for == "name" and time.monotonic() > self.follow_until and \
                self._spotter() is not None:
            self._spot(frame)
            return
        if self.ignoring:
            if self.silence_ms > 500:
                self.ignoring = False
            self.preroll.append(frame)
            return
        if self.tr is None:
            self.preroll.append(frame)
            if speech:
                if not self.duplex and (self.out.speaking or time.monotonic() < self.out.speaking_until + ECHO_TAIL_S):
                    return                         # her own voice from the speakers, or talk over her
                if self.out.speaking:
                    # don't let a cough or the speakers' echo cut him off: needs a moment of real speech
                    if self.speech_ms >= BARGEIN_MIN_MS:
                        self.out.interrupt(by="voice", session=self)
                        self.bus.publish("percept.bargein", {"thread_id": self.thread,
                                                             "during_request_id": self.out.current or "-"},
                                         thread_id=self.thread)
                        self._start_turn(preroll=True)
                else:
                    self._start_turn(preroll=True)
            return
        self._feed(frame)
        if self.tr is None:                        # let go early: not for her
            return
        if self.tr.seconds > MAX_TURN_S:
            self._finish("too long")
            return
        if not speech:
            done, _ = self.turns.ended(self.partial, self.silence_ms)
            if done:
                self._finish("end of turn")

    def _span(self, rid=None) -> str | None:
        """One turn's listening events share a span: one "listen" station on the dashboard."""
        return self.turn_span

    # ---------------------------------------------------------------- her name (ADR-0031)
    def _spotter(self):
        if self.wake is None and getattr(self.rt, "state", "ready") == "ready" and hasattr(self.rt, "new_wake"):
            try:
                self.wake = self.rt.new_wake()
            except Exception:  # noqa: BLE001 — no spotter: the name is found in the transcript instead
                self.wake = None
        return self.wake

    def _spot(self, frame: list[float]) -> None:
        """Idle and listening for her name: only the small spotter runs. Also while she talks, so "Truly" stops her."""
        self.wake_buf.append(frame)
        if not self.wake.feed(frame):
            return
        talking = self.out.speaking or time.monotonic() < self.out.speaking_until + ECHO_TAIL_S
        rid = ulid()
        if talking and self.out.said_name_recently():
            self.bus.publish("voice.wake.heard", {"request_id": rid, "outcome": "echo", "while_speaking": True,
                                                  "summary": "Heard \"Truly\", but she had just said it herself"},
                             request_id=rid, thread_id=self.thread)
            return
        interrupted = self.out.current if talking else None
        if talking:
            self.out.interrupt(by="name", session=self)
            self.bus.publish("percept.bargein", {"thread_id": self.thread, "during_request_id": interrupted or "-"},
                             thread_id=self.thread)
        self.bus.publish("voice.wake.heard", {"request_id": rid, "outcome": "interrupted" if talking else "listening",
                                              "while_speaking": talking,
                                              "summary": "Stopped talking: heard \"Truly\"" if talking
                                              else "Heard \"Truly\": listening"},
                         request_id=rid, thread_id=self.thread)
        self.send({"type": "heard", "request_id": rid})
        self.preroll.clear()
        self.preroll.extend(self.wake_buf)
        self.wake_buf.clear()
        self.speech_ms, self.silence_ms = BARGEIN_MIN_MS, 0.0
        self.ignoring = False
        self._start_turn(preroll=True, rid=rid)
        self.woke = True

    def _start_turn(self, preroll: bool, rid: str | None = None) -> None:
        self.woke = False
        self.rid = rid or ulid()
        self.turn_span = ulid()
        self.tr = self.rt.recognizer.stream()
        self.partial = ""
        self._t_start = time.monotonic()
        if preroll:
            for f in self.preroll:
                self.tr.feed(f)
        self.preroll.clear()
        self.send({"type": "listening", "request_id": self.rid})

    def _feed(self, frame: list[float]) -> None:
        text = self.tr.feed(frame)
        now = time.monotonic()
        if text and text != self.partial:
            self.partial = text
            if now - self._last_partial_sent > 0.15:
                self._last_partial_sent = now
                self.send({"type": "partial", "request_id": self.rid, "text": text})
            if self.mode == "open" and self.listen_for == "name" and time.monotonic() > self.follow_until and \
                    not self.woke and len(re.findall(r"[a-z']+", text.lower())) >= NAME_WITHIN_WORDS and \
                    not addressed(text):
                # Not for her: stop transcribing until the talking pauses (saves the CPU on a long conversation)
                rid = self.rid
                self.tr, self.rid, self.partial, self.ignoring = None, None, "", True
                self.bus.publish("percept.rejected", {"channel": "voice", "reason": "not addressed to Truly"},
                                 request_id=rid, thread_id=self.thread, span_id=self.turn_span)
                self.send({"type": "dropped", "request_id": rid, "reason": "not addressed to Truly"})
                return
            if now - self._last_partial_event > 0.8:
                self._last_partial_event = now
                self.bus.publish("percept.transcript.partial", {"request_id": self.rid, "text": text[:300],
                                                                "confidence": 0.0},
                                 request_id=self.rid, thread_id=self.thread, span_id=self.turn_span)

    def _hush(self, rid: str, text: str) -> None:
        """ "Truly, stop": she goes quiet, and it isn't a new message for her to answer (Ian, 2026-12-07)."""
        if self.out.speaking:
            self.out.interrupt(by="voice", session=self)
        self.bus.publish("voice.hushed", {"request_id": rid, "text": text[:200], "summary": "Went quiet: " + text[:80]},
                         request_id=rid, thread_id=self.thread, span_id=self._span(rid))
        self.send({"type": "hushed", "request_id": rid, "text": text})

    def _drop(self, why: str) -> None:
        self.tr, self.rid, self.partial = None, None, ""
        self.send({"type": "dropped", "reason": why})

    def _finish(self, why: str) -> None:
        if self.tr is None:
            return
        tr, rid = self.tr, self.rid
        self.tr = None
        text = tr.finish()
        dur = round(tr.seconds * 1000)
        _, conf = self.turns.wait_ms(text)
        silence = round(self.silence_ms)
        self.silence_ms = self.speech_ms = 0.0
        self.vad.reset()
        if not text:
            self.send({"type": "dropped", "request_id": rid, "reason": "didn't catch anything"})
            return
        self.bus.publish("percept.transcript.final", {"request_id": rid, "text": text[:2000], "confidence": 0.0,
                                                      "duration_ms": dur}, request_id=rid, thread_id=self.thread, span_id=self._span(rid))
        self.bus.publish("percept.turn.ended", {"request_id": rid, "silence_ms": silence,
                                                "semantic_confidence": conf if why == "end of turn" else 1.0,
                                                "reason": why}, request_id=rid, thread_id=self.thread, span_id=self._span(rid))
        woke, self.woke = self.woke, False
        if self.wake is not None:
            self.wake.reset()                      # listen for her name afresh after every turn
        if self.mode == "open" and self.listen_for == "name":
            followed = time.monotonic() <= self.follow_until
            self.follow_until = 0.0
            rest = after_name(text, anywhere=woke)
            if rest is not None and rest and hushed(rest):
                return self._hush(rid, text)
            if rest is not None and not rest.strip(" ,.!?"):
                # Just her name: she's listening now, and the next thing said is for her
                self.follow_until = time.monotonic() + FOLLOW_UP_S
                self.bus.publish("voice.live.wake", {"request_id": rid, "text": text[:200],
                                                     "follow_up_s": FOLLOW_UP_S},
                                 request_id=rid, thread_id=self.thread, span_id=self._span(rid))
                self.send({"type": "wake", "request_id": rid, "text": text, "chime": not woke})  # one chime
                return
            if rest is None and not followed:
                self.bus.publish("percept.rejected", {"channel": "voice", "reason": "not addressed to Truly"},
                                 request_id=rid, thread_id=self.thread, span_id=self._span(rid))
                self.send({"type": "dropped", "request_id": rid, "reason": "not addressed to Truly", "text": text})
                return
            if followed and rest is None and hushed(text):
                return self._hush(rid, text)
            text = rest or text
        text = text[:1].upper() + text[1:]
        self.send({"type": "final", "request_id": rid, "text": text})
        hook = self.out.answer_hook
        if hook is not None:
            try:
                if hook(text):                     # "yes" / "no" to the question she's waiting on
                    return
            except Exception:  # noqa: BLE001 — never lose what he said
                pass
        p = self.perception.perceive(text, thread_id=self.thread, channel="voice", request_id=rid)
        if p is not None:
            self.brain.submit(p)
