"""ADR-0017 tests: look-only drives, drive listing, media files, transcription jobs, Spark Catcher songs, Office files."""
from __future__ import annotations

import array
import json
import math
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
from test_tools import ToolRig, act_script

from jason.l4_action import REGISTRY, media, song, tools
from jason.l7_governance import Governance, canon, load_policy, odd_path, path_matches


# ------------------------------------------------------------------ helpers
def write_wav(path: Path, rate: int, channels: int, bits: int, seconds: float, freq: float = 440.0,
              fmt: str = "pcm", amp: float = 0.5, extensible: bool = False) -> Path:
    n = int(rate * seconds)
    vals = [amp * math.sin(2 * math.pi * freq * i / rate) for i in range(n)]
    frames = []
    for v in vals:
        for c in range(channels):
            x = v * (1.0 if c == 0 else 0.5)
            if fmt == "float":
                frames.append(struct.pack("<f", x))
            elif bits == 8:
                frames.append(struct.pack("<B", int(round(x * 127)) + 128))
            elif bits == 16:
                frames.append(struct.pack("<h", int(round(x * 32767))))
            elif bits == 24:
                frames.append(int(round(x * 8388607)).to_bytes(3, "little", signed=True))
            else:
                frames.append(struct.pack("<i", int(round(x * 2147483647))))
    data = b"".join(frames)
    tag = 3 if fmt == "float" else 1
    align = channels * bits // 8
    if extensible:
        fmt_body = struct.pack("<HHIIHH", 0xFFFE, channels, rate, rate * align, align, bits) + \
            struct.pack("<HHI", 22, bits, 0) + struct.pack("<H", tag) + b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
    else:
        fmt_body = struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    junk = b"LIST" + struct.pack("<I", 5) + b"abcde\x00"           # an odd-sized chunk, padded, before the audio
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body + junk + \
        b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def crossings(samples: list[float]) -> int:
    return sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b)


class FakeEngine:
    """Stands in for Nemotron + Silero: one 'segment' per 10 s of audio, text says which."""

    def __init__(self, fail_on: int | None = None):
        self.calls = 0
        self.fail_on = fail_on

    def segments(self, chunks):
        buf, start = [], 0.0
        for c in chunks:
            buf.extend(c)
            while len(buf) >= media.RATE * 10:
                yield start, buf[: media.RATE * 10]
                del buf[: media.RATE * 10]
                start += 10
        if buf:
            yield start, buf

    def recognize(self, samples):
        self.calls += 1
        if self.fail_on == self.calls:
            raise RuntimeError("model fell over")
        return f"part {self.calls} " + ("loud" if max(map(abs, samples), default=0) > 0.1 else "quiet")


def jobs_rig(tmp: Path, engine=None, events=None, done=None):
    return media.Transcriptions(tmp, tmp / "transcripts", lambda: engine or FakeEngine(),
                                publish=lambda t, p, level="info": events.append((t, p)) if events is not None else None,
                                on_done=done)


# ------------------------------------------------------------------ the read scope (ADR-0017 §1-§2)
class TestReadScope(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "Truly"
        (self.root / "config").mkdir(parents=True)
        src = Path(__file__).resolve().parent.parent / "config" / "policy.toml"
        (self.root / "config" / "policy.toml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        self.gov = Governance(self.root, self.root / "data", load_policy(self.root))
        self.drive = Path(tempfile.mkdtemp()) / "FilmArchive"
        self.drive.mkdir()
        self.gov.policy["scopes"]["paths"]["read"] = [str(self.drive).replace("\\", "/") + "/**"]

    def d(self, cap, path):
        c = REGISTRY[cap]
        return self.gov.decide(cap, canon(path), c.tier, c.side_effects).decision

    def test_look_only_tools_run_and_changes_still_ask(self):
        f = self.drive / "film.mkv"
        for cap in ("fs.list_dir", "fs.read_file", "fs.search", "media.inspect", "media.transcribe"):
            self.assertEqual(self.d(cap, f if cap != "fs.list_dir" else self.drive), "allow", cap)
        self.assertEqual(self.d("fs.write_file", self.drive / "new.txt"), "ask")
        self.assertEqual(self.d("fs.move_to_trash", f), "ask")
        self.assertEqual(self.d("fs.overwrite_file", f), "ask")
        self.assertEqual(self.d("music.new_song", self.drive), "ask", "writing a song file there still asks")
        self.assertEqual(self.d("app.open", f), "ask", "opening is an action, not a look")

    def test_deny_list_still_wins(self):
        (self.drive / ".ssh").mkdir()
        self.assertEqual(self.d("fs.read_file", self.drive / ".ssh" / "id_rsa"), "deny")
        self.assertEqual(self.d("media.inspect", self.drive / "AppData" / "x.wav"), "deny")

    def test_scope_free_look_only_tools(self):
        c = REGISTRY["fs.list_drives"]
        self.assertEqual(self.gov.decide(c.name, "-", c.tier, c.side_effects).decision, "allow")
        c = REGISTRY["media.jobs"]
        self.assertEqual(self.gov.decide(c.name, "-", c.tier, c.side_effects).decision, "allow")

    def test_default_pattern_is_local_drives_only(self):
        pats = ["?:/**"]
        self.assertTrue(path_matches("E:/Film Archive/x.mkv", pats, self.root))
        self.assertTrue(path_matches("e:", pats, self.root))
        self.assertFalse(path_matches("/tmp/x", pats, self.root))
        self.assertFalse(path_matches("//server/share/x", pats, self.root))

    def test_network_drives_are_refused(self):
        with mock.patch("jason.l7_governance.drive_type", side_effect=lambda l: "network" if l.upper() == "Z" else "fixed"):
            self.assertIn("network drive", odd_path("Z:/movies/a.mkv"))
            self.assertIsNone(odd_path("E:/movies/a.mkv"))
            c = REGISTRY["fs.read_file"]
            self.gov.policy["scopes"]["paths"]["read"] = ["?:/**"]
            self.assertEqual(self.gov.decide(c.name, "Z:/movies/a.txt", c.tier, c.side_effects).decision, "deny")
            self.assertEqual(self.gov.decide(c.name, "E:/movies/a.txt", c.tier, c.side_effects).decision, "allow")

    def test_sandbox_reads_the_read_scope(self):
        self.assertTrue(self.gov.path_allowed(canon(self.drive / "a.csv"), write=False)[0])
        self.assertFalse(self.gov.path_allowed(canon(self.drive / "a.csv"), write=True)[0])


class TestReadScopeEndToEnd(unittest.TestCase):
    def setUp(self):
        self.rig = ToolRig(lambda b: "")
        self.drive = Path(tempfile.mkdtemp()) / "Recorder"
        self.drive.mkdir()
        self.rig.gov.policy["scopes"]["paths"]["read"] = [str(self.drive).replace("\\", "/") + "/**"]

    def tearDown(self):
        self.rig.close()

    def inv(self, cap, args):
        return self.rig.brain.actions.invoke(cap, args, goal="test", request_id="r-" + cap, thread_id="main",
                                             step_id="s1", step_span="sp")

    def test_reading_a_drive_never_asks(self):
        (self.drive / "notes.txt").write_text("take 3 was the good one", encoding="utf-8")
        write_wav(self.drive / "take3.wav", 16000, 1, 16, 1.0)
        self.assertTrue(self.inv("fs.list_dir", {"path": str(self.drive)}).ok)
        self.assertIn("good one", self.inv("fs.read_file", {"path": str(self.drive / "notes.txt")}).output)
        with mock.patch.object(media, "find_ffmpeg", return_value=(None, None)):
            r = self.inv("media.inspect", {"path": str(self.drive / "take3.wav")})
        self.assertTrue(r.ok, r.error)
        self.assertNotIn("tool.confirm.needed", [e["type"] for e in self.rig.events])
        self.rig.gov.policy.setdefault("escalation", {})["ask_timeout_s"] = 0.3
        r = self.inv("fs.write_file", {"path": str(self.drive / "x.txt"), "content": "x"})   # nobody answers: no
        self.assertFalse(r.ok)
        self.assertTrue(r.denied)
        self.assertIn("tool.confirm.needed", [e["type"] for e in self.rig.events], "writing there asked")
        self.assertFalse((self.drive / "x.txt").exists())

    def test_script_can_read_the_drive(self):
        (self.drive / "data.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
        code = f"import csv\nrows=list(csv.reader(open(r'{self.drive / 'data.csv'}')))\nprint(sum(int(r[1]) for r in rows[1:]))"
        r = self.inv("proc.run_script", {"code": code})
        self.assertTrue(r.ok, r.error)
        self.assertIn("6", r.output)


# ------------------------------------------------------------------ drives
class TestDrives(unittest.TestCase):
    def test_list_drives_tool(self):
        rig = ToolRig(lambda b: "")
        try:
            r = rig.brain.actions.invoke("fs.list_drives", {}, goal="t", request_id="r1", thread_id="main",
                                         step_id="s", step_span="sp")
            self.assertTrue(r.ok, r.error)
            self.assertIn("free", r.output)
            self.assertIn("Found", r.summary)
            types = [e["type"] for e in rig.events]
            self.assertIn("tool.completed", types)
            self.assertNotIn("tool.confirm.needed", types)
        finally:
            rig.close()

    def test_wording_for_each_kind(self):
        from jason.l4_action.drives import Drive
        ds = [Drive("C", "fixed", "Windows", "NTFS", 1000 * 2**30, 250 * 2**30),
              Drive("E", "fixed", "Film Archive", "NTFS", 8000 * 2**30, 100 * 2**30),
              Drive("G", "removable", "TP-7", "exFAT", 128 * 2**30, 100 * 2**30),
              Drive("D", "cd", ready=False), Drive("Z", "network", ready=False)]
        with mock.patch("jason.l4_action.drives.list_drives", return_value=ds):
            summary, out = tools.list_drives({}, None)
        self.assertEqual(summary, "Found 5 drives: C:, E:, G:")
        self.assertIn('E: "Film Archive"  drive, 7.8 GB'.split(" drive")[0], out)
        self.assertIn("removable (USB stick, card or recorder)", out)
        self.assertIn("D:  CD/DVD, nothing in it", out)
        self.assertIn("Z:  network drive (Truly doesn't use these)", out)
        self.assertIn("99% full", out)


# ------------------------------------------------------------------ WAV decoding and resampling
class TestWav(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def check(self, name, rate, ch, bits, fmt="pcm", ext=False, freq=440.0):
        p = write_wav(self.tmp / name, rate, ch, bits, 2.0, freq=freq, fmt=fmt, extensible=ext)
        info = media.wav_info(p)
        self.assertEqual((info.rate, info.channels, info.bits, info.fmt), (rate, ch, bits, fmt))
        self.assertAlmostEqual(info.seconds, 2.0, places=2)
        out = [x for c in media.wav_chunks(p) for x in c]
        self.assertAlmostEqual(len(out) / media.RATE, 2.0, delta=0.01)
        self.assertAlmostEqual(crossings(out) / 2.0, freq, delta=freq * 0.02 + 2, msg=name)   # pitch survives
        peak = max(abs(x) for x in out)
        want = 0.5 * (1 + 0.5 * (ch - 1)) / ch if ch > 1 else 0.5                            # channels averaged
        self.assertAlmostEqual(peak, want, delta=0.06, msg=name)

    def test_tp7_style_24bit_96k_stereo(self):
        self.check("tp7.wav", 96000, 2, 24)

    def test_other_formats(self):
        self.check("cd.wav", 44100, 2, 16)
        self.check("float.wav", 48000, 1, 32, fmt="float")
        self.check("ext.wav", 48000, 2, 24, ext=True)
        self.check("int32.wav", 32000, 1, 32)
        self.check("phone.wav", 8000, 1, 8, freq=300.0)
        self.check("same.wav", 16000, 1, 16)

    def test_chunking_doesnt_change_the_result(self):
        p = write_wav(self.tmp / "a.wav", 44100, 2, 16, 3.0)
        info = media.wav_info(p)
        raw = p.read_bytes()[info.data_offset:info.data_offset + info.data_bytes]
        a, scale = media._samples(raw, info)
        whole = media.Resampler(44100, 2, scale)
        one = whole.feed(a) + whole.flush()
        r = media.Resampler(44100, 2, scale)
        parts = []
        step = 2 * 997                               # odd-sized pieces
        for i in range(0, len(a), step):
            parts += r.feed(a[i:i + step])
        parts += r.flush()
        self.assertEqual(len(one), len(parts))
        self.assertLess(max(abs(x - y) for x, y in zip(one, parts)), 1e-9)

    def test_bad_files(self):
        (self.tmp / "x.wav").write_bytes(b"not a wav at all")
        with self.assertRaises(media.MediaError):
            media.wav_info(self.tmp / "x.wav")
        p = self.tmp / "adpcm.wav"
        body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + struct.pack("<HHIIHH", 2, 1, 8000, 4000, 256, 4) + \
            b"data" + struct.pack("<I", 4) + b"\x00" * 4
        p.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        with self.assertRaisesRegex(media.MediaError, "encoding I can't read"):
            media.wav_info(p)

    def test_describe_without_ffmpeg(self):
        p = write_wav(self.tmp / "take.wav", 96000, 2, 24, 1.5)
        with mock.patch.object(media, "find_ffmpeg", return_value=(None, None)):
            summary, out = media.describe(self.tmp, p)
            self.assertEqual(summary, "take.wav: audio, 0:02")
            self.assertIn("24-bit PCM", out)
            self.assertIn("96 kHz", out)
            (self.tmp / "song.m4a").write_bytes(b"x" * 10)
            summary, out = media.describe(self.tmp, self.tmp / "song.m4a")
            self.assertIn("stage 5", out)
            with self.assertRaisesRegex(media.MediaError, "needs ffmpeg"):
                media.audio_chunks(self.tmp, self.tmp / "song.m4a")
        with self.assertRaisesRegex(media.MediaError, "isn't an audio or video file"):
            media.describe(self.tmp, self.tmp / "take.txt")

    def test_ffmpeg_only_reads_the_local_file(self):
        args = media._local_input(Path("E:/rec/take 1.wav"))
        self.assertEqual(args[:2], ["-protocol_whitelist", "file"])
        self.assertTrue(args[-1].startswith("file:"))
        for bad in ("list.m3u8", "x.m3u", "y.sdp", "z.ffconcat", "page.html", "a.txt"):
            with self.assertRaises(media.MediaError, msg=bad):
                media._local_input(Path(bad))

    def test_own_ffmpeg_comes_first(self):
        exe = ".exe" if sys.platform == "win32" else ""
        (self.tmp / "runtime" / "ffmpeg").mkdir(parents=True)
        for n in ("ffmpeg", "ffprobe"):
            (self.tmp / "runtime" / "ffmpeg" / f"{n}{exe}").write_bytes(b"")
        ff, fp = media.find_ffmpeg(self.tmp)
        self.assertTrue(ff.endswith(f"ffmpeg{exe}") and str(self.tmp) in ff)
        self.assertTrue(fp.endswith(f"ffprobe{exe}") and str(self.tmp) in fp)


# ------------------------------------------------------------------ transcription jobs
class TestTranscriptions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_job_runs_saves_and_reports_every_event(self):
        p = write_wav(self.tmp / "long take.wav", 8000, 1, 8, 130.0, freq=200.0)
        events, done = [], []
        t = jobs_rig(self.tmp, events=events, done=done.append)
        job = t.start(p)
        self.assertAlmostEqual(job.seconds, 130.0, places=1)
        self.assertIs(t.start(p), job, "the same file isn't queued twice")
        self.assertTrue(t.wait(job, 30))
        self.assertEqual(job.state, "done", job.error)
        self.assertEqual(done, [job])
        text = Path(job.out).read_text(encoding="utf-8")
        self.assertIn("Transcript of", text)
        self.assertIn("[0:00] part 1 loud", text)
        self.assertIn("[2:00] part 13 loud", text)          # 130 s = 13 ten-second segments
        self.assertEqual(job.words, 13 * 3)
        types = [e[0] for e in events]
        self.assertEqual(types[0], "media.transcribe.started")
        self.assertEqual(types[-1], "media.transcribe.completed")
        self.assertGreaterEqual(types.count("media.transcribe.progress"), 2)
        last = events[-1][1]
        self.assertEqual((last["words"], last["transcript"]), (39, job.out))

    def test_failures_are_reported(self):
        events, done = [], []
        t = jobs_rig(self.tmp, engine=FakeEngine(fail_on=1), events=events, done=done.append)
        job = t.start(write_wav(self.tmp / "a.wav", 16000, 1, 16, 3.0))
        t.wait(job, 10)
        self.assertEqual(job.state, "failed")
        self.assertIn("model fell over", job.error)
        self.assertEqual(events[-1][0], "media.transcribe.failed")
        self.assertEqual(done, [job])
        with self.assertRaisesRegex(media.MediaError, "isn't an audio or video"):
            t.start(self.tmp / "a.wav.txt" if (self.tmp / "a.wav.txt").write_text("x") else None)
        with self.assertRaisesRegex(media.MediaError, "doesn't exist"):
            t.start(self.tmp / "missing.wav")

    def test_cancel(self):
        gate = threading.Event()

        class Slow(FakeEngine):
            def recognize(self, samples):
                gate.wait(5)
                return "x"

        events = []
        t = jobs_rig(self.tmp, engine=Slow(), events=events)
        job = t.start(write_wav(self.tmp / "b.wav", 8000, 1, 8, 40.0))
        time.sleep(0.2)
        t.cancel(job.id)
        gate.set()
        t.wait(job, 10)
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(events[-1], ("media.transcribe.failed", {"job_id": job.id, "file": job.path,
                                                                   "reason": "cancelled"}))

    def test_tools_short_inline_long_in_background(self):
        rig = ToolRig(lambda b: "")
        try:
            gate = threading.Event()

            class Gated(FakeEngine):
                def recognize(self, samples):
                    gate.wait(10)
                    return super().recognize(samples)

            eng = FakeEngine()
            a = rig.brain.actions
            a.media = media.Transcriptions(rig.proj, rig.proj / "workspace" / "transcripts", lambda: eng,
                                           publish=lambda t, p, level="info": rig.bus.publish(t, p, level=level))
            short = write_wav(rig.home / "memo.wav", 16000, 1, 16, 4.0)

            def inv(cap, args):
                return a.invoke(cap, args, goal="t", request_id="r" + str(time.time()), thread_id="main",
                                step_id="s", step_span="sp")

            r = inv("media.transcribe", {"path": str(short)})
            self.assertTrue(r.ok, r.error)
            self.assertIn("part 1 loud", r.output)
            self.assertIn("Transcribed memo.wav", r.summary)
            self.assertIn("media.transcribe.completed", [e["type"] for e in rig.events], "schema-valid on the bus")
            eng = Gated()
            a.media.engine = lambda: eng
            long = write_wav(rig.home / "lecture.wav", 8000, 1, 8, 200.0)
            r = inv("media.transcribe", {"path": str(long)})
            self.assertTrue(r.ok, r.error)
            self.assertIn("STARTED", r.output)
            self.assertIn("in the background", r.summary)
            r = inv("media.jobs", {})
            self.assertIn("running", r.output)
            gate.set()
            job = a.media.recent(1)[0]
            a.media.wait(job, 20)
            r = inv("media.jobs", {})
            self.assertIn("done, ", r.output)
            a.media = None
            r = inv("media.transcribe", {"path": str(short)})
            self.assertFalse(r.ok)
            self.assertIn("isn't running", r.error)
            r = inv("fs.read_file", {"path": str(short)})
            self.assertIn("media.transcribe", r.error, "reading audio as text points at the right tool")
        finally:
            rig.close()


# ------------------------------------------------------------------ Spark Catcher songs
class TestSongs(unittest.TestCase):
    LYRICS = """[Intro]
mm mm

Box truck rolling down the ferry line
Rain on the windshield, coffee and time

Hold on, hold on to the island light
Hold on, hold on

Saltwater morning, gulls on the post
I keep the radio low like a ghost

Hold on, hold on to the island light
Hold on, hold on

Bridge:
And if the tide comes in
"""

    def test_sections_and_form(self):
        s = song.new_song("Island Light", self.LYRICS, key="am", tempo=92, genre="Folk")
        names = [x["name"] for x in s["sections"]]
        self.assertEqual(names, ["Intro", "Verse 1", "Chorus", "Verse 2", "Bridge"])
        self.assertEqual([x["type"] for x in s["sections"]], ["intro", "verse", "chorus", "verse", "bridge"])
        ids = {x["name"]: x["id"] for x in s["sections"]}
        self.assertEqual(s["form"], [ids["Intro"], ids["Verse 1"], ids["Chorus"], ids["Verse 2"], ids["Chorus"],
                                     ids["Bridge"]], "the repeated chorus is one section played twice")
        self.assertEqual(s["meta"], {"tempo": 92.0, "timeSignature": [4, 4], "key": "A minor", "genre": "folk"})
        self.assertEqual(s["sections"][1]["lyrics"][0], "Box truck rolling down the ferry line")
        song.check(s)

    def test_keys_and_names(self):
        self.assertEqual(song.normalize_key("F#"), "F# major")
        self.assertEqual(song.normalize_key("Bb minor"), "Bb minor")
        self.assertEqual(song.normalize_key("c"), "C major")
        self.assertEqual(song.normalize_key("C#"), "Db major")      # spelled the way Spark Catcher lists keys
        self.assertEqual(song.normalize_key("d#m"), "Eb minor")
        self.assertEqual(song.normalize_key("Gb minor"), "F# minor")
        self.assertEqual(song.normalize_key("Dorian on D"), "Dorian on D")
        self.assertEqual(song.file_base("  Hold On (Demo #2)! "), "hold-on-demo-2")   # Spark Catcher's own test
        self.assertEqual(song.file_base("???"), "song")
        self.assertEqual(song.section_type("Pre-Chorus 2"), "prechorus")
        self.assertEqual(song.section_type("She said"), "other")

    def test_empty_song_matches_spark_catchers_starting_point(self):
        s = song.new_song("")
        self.assertEqual(s["title"], "Untitled song")
        self.assertEqual([x["type"] for x in s["sections"]], ["verse", "chorus"])
        self.assertEqual(s["meta"]["tempo"], 100)
        self.assertEqual(s["schemaVersion"], 1)

    def test_lines_that_end_in_a_colon_are_lyrics(self):
        s = song.new_song("x", "She said:\nwhere are you going")
        self.assertEqual(s["sections"][0]["lyrics"], ["She said:", "where are you going"])

    def test_tool_writes_a_file_and_never_overwrites(self):
        rig = ToolRig(lambda b: "")
        try:
            folder = rig.home / "Spark Catcher"

            def inv(args):
                return rig.brain.actions.invoke("music.new_song", args, goal="t", request_id="r" + str(time.time()),
                                                thread_id="main", step_id="s", step_span="sp")

            r = inv({"title": "Island Light", "lyrics": self.LYRICS, "key": "A minor", "tempo": 92, "folder": str(folder)})
            self.assertTrue(r.ok, r.error)
            f = folder / "island-light.musicality.json"
            data = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(data["title"], "Island Light")
            r = inv({"title": "Island Light", "folder": str(folder)})
            self.assertTrue(r.ok, r.error)
            self.assertTrue((folder / "island-light-2.musicality.json").exists())
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["meta"]["tempo"], 92, "first file untouched")
            r = inv({"title": "Fast", "tempo": 900, "folder": str(folder)})
            self.assertFalse(r.ok)
            self.assertIn("20 and 400", r.error)
            self.assertEqual(REGISTRY["music.new_song"].defaults, {"folder": "~/Music/Spark Catcher"})
        finally:
            rig.close()


class TestThroughTheBrain(unittest.TestCase):
    def test_recording_to_song_in_one_request(self):
        """Ian: 'turn the memo on my desktop into a song'. The brain transcribes, then starts the song."""
        rig = ToolRig(lambda b: "")
        try:
            memo = write_wav(rig.home / "memo.wav", 16000, 1, 16, 4.0)
            folder = rig.home / "Spark Catcher"
            eng = FakeEngine()
            rig.brain.actions.media = media.Transcriptions(
                rig.proj, rig.proj / "workspace" / "transcripts", lambda: eng,
                publish=lambda t, p, level="info": rig.bus.publish(t, p, level=level))
            rig.mock.script = act_script([("media.transcribe", {"path": str(memo)}),
                                          ("music.new_song", {"title": "Memo Song", "lyrics": "part one loud",
                                                              "folder": str(folder)})])
            rid, out = rig.say("transcribe the recording memo.wav and start a song from it")
            self.assertTrue(out and out[-1]["type"] == "done", out[-3:])
            done = [e["payload"] for e in rig.events if e["type"] == "tool.completed" and e["request_id"] == rid]
            self.assertEqual(len(done), 2, [e["type"] for e in rig.events if e["request_id"] == rid][-20:])
            self.assertTrue((folder / "memo-song.musicality.json").exists())
            self.assertEqual(len(list((rig.proj / "workspace" / "transcripts").glob("memo*.txt"))), 1)
            self.assertNotIn("tool.confirm.needed", rig.types(rid))
        finally:
            rig.close()


# ------------------------------------------------------------------ Office files (ADR-0017 §6)
def make_docx(path: Path, paragraphs: list[str]) -> Path:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>' for t in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document xmlns:w="{w}"><w:body>{body}'
                                        f'<w:p><w:r><w:t>a</w:t><w:tab/><w:t>b</w:t></w:r></w:p></w:body></w:document>')
    return path


def make_xlsx(path: Path) -> Path:
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{s}" xmlns:r="{r}"><sheets>'
                                      f'<sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{s}"><si><t>Item</t></si><si><t>Cost</t></si>'
                                           f'<si><t>Propane</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{s}"><sheetData>'
                   '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                   '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>42.5</v></c></row>'
                   '</sheetData></worksheet>')
    return path


class TestOffice(unittest.TestCase):
    def test_read_word_and_excel(self):
        rig = ToolRig(lambda b: "")
        try:
            d = make_docx(rig.home / "plan.docx", ["Truck build plan", "Solar first, then the bed."])
            x = make_xlsx(rig.home / "budget.xlsx")

            def inv(p):
                return rig.brain.actions.invoke("fs.read_file", {"path": str(p)}, goal="t", request_id="r" + p.name,
                                                thread_id="main", step_id="s", step_span="sp")

            r = inv(d)
            self.assertTrue(r.ok, r.error)
            self.assertIn("Truck build plan\nSolar first, then the bed.\na\tb", r.output)
            r = inv(x)
            self.assertTrue(r.ok, r.error)
            self.assertIn("## Sheet: Budget\nItem\tCost\nPropane\t\t42.5", r.output)
            (rig.home / "bad.docx").write_bytes(b"not a zip")
            r = inv(rig.home / "bad.docx")
            self.assertIn("isn't a valid DOCX", r.error)
            with zipfile.ZipFile(rig.home / "evil.docx", "w") as z:
                z.writestr("word/document.xml", '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
            r = inv(rig.home / "evil.docx")
            self.assertIn("XML features", r.error)
        finally:
            rig.close()


# ------------------------------------------------------------------ the real recognizer (Ian's PC)
@unittest.skipUnless((Path(__file__).resolve().parent.parent / "models" / "voice" / "installed.toml").exists(),
                     "voice models aren't installed here")
class TestRealTranscription(unittest.TestCase):
    def test_a_sentence(self):
        from jason.voice import Recognizer, VoiceModels, load_sherpa
        root = Path(__file__).resolve().parent.parent
        models = VoiceModels.find(root)
        sherpa = load_sherpa(root)
        eng = media.Engine(sherpa, Recognizer(sherpa, models.stt), models.vad)
        wav = next((models.stt / "test_wavs").glob("0.wav"), None)
        if wav is None:
            self.skipTest("no test recording shipped with the model")
        text = " ".join(eng.recognize(s) for _st, s in eng.segments(media.wav_chunks(wav)))
        self.assertIn("nightfall", text.lower())


if __name__ == "__main__":
    unittest.main()
