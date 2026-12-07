"""Live listening (ADR-0023): Truly listens on the PC's own microphone in the background, even with her window
closed, and answers when someone says her name. Optionally she keeps the last few minutes of sound in memory
(never on disk), dropping the oldest as she goes, and writes them out as text when asked.

    LiveListening   on/off, the mic thread, the rolling buffer, transcribing it
    AudioRing       the last N minutes of 16 kHz 16-bit audio, in memory
    NativeLink      makes the PC's mic and speakers look like a dashboard tab to VoiceSession, so the
                    turn-taking, name filter, transcripts, events and replies are the same code as the window's
                    hands-free mode

Fully local: the speech recognizer is the same sherpa-onnx model the window uses; nothing touches the network.
"""
from __future__ import annotations

import json
import math
import queue
import struct
import threading
import time
from collections import deque
from datetime import datetime

from jason.l0_runtime.ids import ulid
from jason.voice import STT_RATE, pcm16_to_float
from jason.ws import Closed

BYTES_PER_S = STT_RATE * 2
FRAME = 512                       # the VAD's window
SEGMENT_GAP_S = 0.8               # a pause this long splits the transcript into a new line
SEGMENT_MAX_S = 45.0
PAD_S = 0.25


class AudioRing:
    """The last `seconds` of mic audio as 16-bit PCM chunks with the wall-clock time each one ended."""

    def __init__(self, seconds: float):
        self.cap = int(seconds * BYTES_PER_S)
        self.chunks: deque[tuple[float, bytes]] = deque()
        self.size = 0
        self._lock = threading.Lock()

    def add(self, pcm: bytes, at: float | None = None) -> None:
        if not pcm or self.cap <= 0:
            return
        with self._lock:
            self.chunks.append((time.time() if at is None else at, pcm))
            self.size += len(pcm)
            while self.size > self.cap and self.chunks:
                _, old = self.chunks.popleft()
                self.size -= len(old)

    def clear(self) -> None:
        with self._lock:
            self.chunks.clear()
            self.size = 0

    @property
    def seconds(self) -> float:
        return self.size / BYTES_PER_S

    def snapshot(self, seconds: float | None = None) -> tuple[bytes, float]:
        """(audio, wall-clock time its first sample was heard). Only the last `seconds` if given."""
        with self._lock:
            if not self.chunks:
                return b"", time.time()
            data = b"".join(c for _, c in self.chunks)
            end = self.chunks[-1][0]
        if seconds is not None and seconds > 0:
            data = data[-int(seconds * BYTES_PER_S) // 2 * 2:]
        return data, end - len(data) / BYTES_PER_S


def chime(rate: int = 24000) -> list[float]:
    """A soft two-note rise: 'I'm listening'. Generated, not a recording."""
    out: list[float] = []
    for freq, dur in ((660.0, 0.09), (880.0, 0.13)):
        n = int(rate * dur)
        for i in range(n):
            env = math.sin(math.pi * i / n)
            out.append(0.18 * env * math.sin(2 * math.pi * freq * i / rate))
    return out


class NativeLink:
    """The WebSocket VoiceSession expects, backed by the mic thread (in) and the PC speakers (out)."""

    def __init__(self, speaker, on_message=None):
        self.inbox: queue.Queue = queue.Queue(maxsize=400)       # ~40 s of 100 ms chunks
        self.speaker = speaker
        self.on_message = on_message or (lambda m: None)
        self.play_q: queue.Queue = queue.Queue()
        self._closed = threading.Event()
        threading.Thread(target=self._player, name="LivePlayer", daemon=True).start()

    # the side VoiceSession sees
    def recv(self):
        item = self.inbox.get()
        if item is None:
            raise Closed()
        return item

    def send_text(self, s: str) -> None:
        if self._closed.is_set():
            raise Closed()
        m = json.loads(s)
        if m.get("type") == "stop":
            self._flush()
            self.speaker.stop()
        elif m.get("type") == "heard" or (m.get("type") == "wake" and m.get("chime", True)):
            self.play_q.put(("chime", chime(), 24000))        # "I heard my name" (ADR-0031)
        self.on_message(m)

    def send_bytes(self, data: bytes) -> None:
        if self._closed.is_set():
            raise Closed()
        _seq, rate, _ = struct.unpack("<III", data[:12])
        import array
        a = array.array("f")
        a.frombytes(data[12:])
        self.play_q.put(("say", a, rate))

    # the mic side
    def feed(self, pcm: bytes) -> None:
        try:
            self.inbox.put_nowait(("binary", pcm))
        except queue.Full:        # the recognizer fell behind; drop the oldest rather than lag forever
            try:
                self.inbox.get_nowait()
                self.inbox.put_nowait(("binary", pcm))
            except (queue.Empty, queue.Full):
                pass

    def close(self) -> None:
        self._closed.set()
        self._flush()
        self.speaker.stop()
        self.play_q.put(None)
        try:
            self.inbox.put_nowait(None)
        except queue.Full:
            self._drain(self.inbox)
            self.inbox.put(None)

    @staticmethod
    def _drain(q: queue.Queue) -> None:
        try:
            while True:
                q.get_nowait()
        except queue.Empty:
            pass

    def _flush(self) -> None:
        self._drain(self.play_q)

    def _player(self) -> None:
        while True:
            item = self.play_q.get()
            if item is None:
                return
            _kind, samples, rate = item
            try:
                self.speaker.play(samples, rate)
            except Exception:  # noqa: BLE001 — a speaker problem never takes listening down
                pass


class LiveListening:
    """Truly's background ears. state: off | starting | on | error (reason says why, in plain words)."""

    def __init__(self, rt, out, perception, brain, bus, *, settings=None, keep_minutes: float = 10.0,
                 mic_factory=None, speaker_factory=None, thread: str = "main", notify=None):
        self.rt, self.out, self.perception, self.brain, self.bus = rt, out, perception, brain, bus
        self.settings = settings                        # AppSettings: remembers on/off and keep-audio
        self.keep_minutes = keep_minutes
        self.thread = thread
        self.notify = notify or (lambda text: None)    # tells Ian in the chat (transcripts)
        if mic_factory is None or speaker_factory is None:
            from jason.voice import winaudio
            mic_factory = mic_factory or winaudio.MicIn
            speaker_factory = speaker_factory or winaudio.SpeakerOut
        self.mic_factory, self.speaker_factory = mic_factory, speaker_factory
        self.state, self.reason = "off", ""
        self.since: float | None = None
        self.keep = bool(settings.get("keep_audio", True)) if settings else True
        self.ring = AudioRing(keep_minutes * 60 if self.keep else 0)
        self.heard = 0                                  # turns she answered while live
        self._lock = threading.Lock()
        self._tx_lock = threading.Lock()
        self._gen = 0
        self._mic = None
        self._link: NativeLink | None = None
        self._session = None
        self.transcribing = False

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        return {"on": self.state in ("on", "starting"), "state": self.state, "reason": self.reason,
                "since": datetime.fromtimestamp(self.since).isoformat(timespec="seconds") if self.since else None,
                "wake": "Truly", "keep_audio": self.keep, "keep_minutes": self.keep_minutes,
                "buffer_s": round(self.ring.seconds, 1), "transcribing": self.transcribing}

    # ---------------------------------------------------------------- on / off
    def resume(self) -> None:
        """At start-up: turn back on if Ian left it on. Waits for the voice models in the background."""
        if self.settings and self.settings.get("live_listening"):
            self.set(True, by="restart")

    def set(self, on: bool, by: str = "ian") -> dict:
        if on:
            self._start(by)
        else:
            self._stop(by, "turned off")
        if self.settings is not None and by != "restart" and self.state != "error":
            self.settings.update(live_listening=bool(on))
        return self.status()

    def set_keep(self, keep: bool) -> dict:
        self.keep = bool(keep)
        if not self.keep:
            self.ring.clear()
        self.ring.cap = int(self.keep_minutes * 60 * BYTES_PER_S) if self.keep else 0
        if self.settings is not None:
            self.settings.update(keep_audio=self.keep)
        return self.status()

    def _start(self, by: str) -> None:
        with self._lock:
            if self.state in ("on", "starting"):
                return
            self._gen += 1
            gen = self._gen
            self.state, self.reason = "starting", ""
        threading.Thread(target=self._run, args=(gen, by), name="LiveListening", daemon=True).start()

    def _stop(self, by: str, reason: str, level: str = "info") -> None:
        with self._lock:
            was = self.state
            self._gen += 1
            mic, link = self._mic, self._link
            self._mic = self._link = self._session = None
            self.state, self.reason, self.since = "off", "", None
        for f in (lambda: link and link.close(), lambda: mic and mic.close()):
            try:
                f()
            except Exception:  # noqa: BLE001
                pass
        if was in ("on", "starting"):
            self.bus.publish("voice.live.stopped", {"by": by, "reason": reason[:200]}, thread_id=self.thread,
                             level=level)

    def _fail(self, gen: int, why: str) -> None:
        if gen != self._gen:
            return
        self._stop("Truly", why, level="warn")
        self.state, self.reason = "error", why

    def _run(self, gen: int, by: str) -> None:
        from jason.voice.live import VoiceSession
        if getattr(self.rt, "state", "ready") == "loading" and hasattr(self.rt, "wait"):
            self.rt.wait(180)
        if gen != self._gen:
            return
        if getattr(self.rt, "state", "ready") != "ready":
            return self._fail(gen, getattr(self.rt, "reason", "") or "her voice isn't running, so she can't listen")
        try:
            mic = self.mic_factory().open()
        except Exception as exc:  # noqa: BLE001 — AudioUnavailable, or anything ctypes raises
            return self._fail(gen, f"couldn't use the microphone ({exc})")
        try:
            speaker = self.speaker_factory()
        except Exception:  # noqa: BLE001
            speaker = _Silent()
        link = NativeLink(speaker, on_message=self._on_session_message)
        s = VoiceSession(link, self.rt, self.out, self.perception, self.brain, self.bus, thread=self.thread)
        s.native, s.duplex = True, False
        s.mode, s.listen_for, s.speak = "open", "name", "voice"
        with self._lock:
            if gen != self._gen:
                mic.close()
                link.close()
                return
            self._mic, self._link, self._session = mic, link, s
            self.bus.publish("voice.live.started", {"by": by, "wake": "Truly",
                                                    "keep_minutes": self.keep_minutes if self.keep else 0},
                             thread_id=self.thread)
            self.state, self.since = "on", time.time()
        threading.Thread(target=s.run, name="LiveSession", daemon=True).start()
        while gen == self._gen:
            try:
                pcm = mic.read(0.5)
            except Exception as exc:  # noqa: BLE001 — unplugged, or Windows took the mic away
                return self._fail(gen, f"the microphone stopped ({exc})")
            if not pcm:
                continue
            if self.keep:
                self.ring.add(pcm)
            link.feed(pcm)

    def _on_session_message(self, m: dict) -> None:
        if m.get("type") == "final":
            self.heard += 1

    # ---------------------------------------------------------------- the rolling buffer
    def transcribe(self, minutes: float | None = None, *, by: str = "ian", tell: bool = False) -> dict:
        """Write out what the mic heard in the last `minutes` (all of the buffer if None). One line per stretch
        of speech, with the time it started. Slow-ish: about a tenth of real time on the CPU."""
        if self.rt is None or getattr(self.rt, "state", "") != "ready":
            raise RuntimeError("her voice isn't running, so she can't transcribe")
        if not self._tx_lock.acquire(blocking=False):
            raise RuntimeError("she's already transcribing; give it a moment")
        t0 = time.perf_counter()
        rid = ulid()
        try:
            self.transcribing = True
            secs = None if minutes is None else max(0.1, float(minutes)) * 60
            pcm, start = self.ring.snapshot(secs)
            audio_s = len(pcm) / BYTES_PER_S
            lines = []
            for a, b in self._segments(pcm):
                text = self._recognize(pcm[a * 2:b * 2])
                if text:
                    when = datetime.fromtimestamp(start + a / STT_RATE).strftime("%H:%M:%S")
                    lines.append(f"[{when}] {text[:1].upper() + text[1:]}")
            text = "\n".join(lines)
            dur = round((time.perf_counter() - t0) * 1000)
            mins = audio_s / 60
            if not pcm:
                summary = "Nothing kept to transcribe"
            elif lines:
                summary = f"Transcribed the last {mins:.1f} min: {len(lines)} line{'s' if len(lines) != 1 else ''}"
            else:
                summary = f"No speech in the last {mins:.1f} min"
            self.bus.publish("voice.live.transcript.completed", {
                "request_id": rid, "by": by, "audio_s": round(audio_s, 1), "lines": len(lines), "chars": len(text),
                "duration_ms": dur, "summary": summary}, request_id=rid, thread_id=self.thread)
            out = {"text": text, "lines": len(lines), "audio_s": round(audio_s, 1), "summary": summary,
                   "from": datetime.fromtimestamp(start).strftime("%H:%M:%S") if pcm else None}
            if tell:
                self.notify(f"{summary}.\n\n{text}" if text else f"{summary}.")
            return out
        finally:
            self.transcribing = False
            self._tx_lock.release()

    def _segments(self, pcm: bytes) -> list[tuple[int, int]]:
        """Sample ranges that hold speech, by the VAD, padded and split at long pauses."""
        samples = pcm16_to_float(pcm)
        vad = self.rt.new_vad()
        spans: list[list[int]] = []
        gap = int(SEGMENT_GAP_S * STT_RATE)
        for i in range(0, len(samples) - FRAME + 1, FRAME):
            if vad.feed(samples[i:i + FRAME]):
                if spans and i - spans[-1][1] <= gap and i - spans[-1][0] < SEGMENT_MAX_S * STT_RATE:
                    spans[-1][1] = i + FRAME
                else:
                    spans.append([i, i + FRAME])
        pad = int(PAD_S * STT_RATE)
        return [(max(0, a - pad), min(len(samples), b + pad)) for a, b in spans]

    def _recognize(self, pcm: bytes) -> str:
        samples = pcm16_to_float(pcm)
        tr = self.rt.recognizer.stream()
        step = STT_RATE                                  # a second at a time, so live turns can interleave
        for i in range(0, len(samples), step):
            tr.feed(samples[i:i + step])
        return tr.finish().strip()

    def stop(self) -> None:
        self._stop("shutdown", "Truly is stopping")


class _Silent:
    def play(self, samples, rate):
        return True

    def stop(self):
        pass
