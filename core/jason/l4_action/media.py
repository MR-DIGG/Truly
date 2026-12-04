"""Media files (ADR-0017 §3-§4): what's in an audio or video file, and turning recordings into text.

WAV is read here with the standard library, which covers the TP-7 and most recorders (16/24/32-bit, float,
any sample rate, any number of channels). Everything else goes through ffmpeg/ffprobe when they're available
(runtime/ffmpeg, installer stage 5, or on PATH), and those are only ever pointed at a local file with the `file`
protocol allowed and nothing else, so they can't reach the network (ADR-0009).

Transcription uses Truly's own speech recognizer (Nemotron, English, CPU; ADR-0012) on the same model the live
voice uses. It runs as a background job: long recordings don't block the conversation, and Truly posts the result
in the chat when it's done. Transcripts are saved as text in workspace/transcripts/.
"""
from __future__ import annotations

import array
import itertools
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

RATE = 16000                       # what the recognizer and VAD expect
AUDIO_EXT = {".wav", ".wave", ".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff",
             ".aifc", ".amr", ".ac3", ".mka", ".caf", ".w64"}
VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts",
             ".3gp", ".ogv", ".vob"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT
WAV_EXT = {".wav", ".wave"}
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FFPROBE_TIMEOUT_S = 20


class MediaError(Exception):
    """A plain-words problem with a file (not a media file, needs ffmpeg, damaged...)."""


# ===================================================================== WAV
@dataclass
class WavInfo:
    rate: int
    channels: int
    bits: int
    fmt: str                     # pcm | float
    frames: int
    data_offset: int
    data_bytes: int

    @property
    def seconds(self) -> float:
        return self.frames / self.rate if self.rate else 0.0


def wav_info(path: Path) -> WavInfo:
    """Parse a RIFF/WAVE header (PCM, IEEE float, or WAVE_FORMAT_EXTENSIBLE)."""
    with open(path, "rb") as fh:
        head = fh.read(12)
        if len(head) < 12 or head[:4] not in (b"RIFF", b"RIFX") or head[8:12] != b"WAVE":
            raise MediaError(f"{Path(path).name} isn't a WAV file")
        if head[:4] == b"RIFX":
            raise MediaError(f"{Path(path).name} is a big-endian WAV, which I can't read")
        fmt = None
        size = os.fstat(fh.fileno()).st_size
        while True:
            ch = fh.read(8)
            if len(ch) < 8:
                break
            cid, clen = ch[:4], struct.unpack("<I", ch[4:])[0]
            if cid == b"fmt ":
                body = fh.read(clen)
                tag, channels, rate, _bps, _align, bits = struct.unpack("<HHIIHH", body[:16])
                if tag == 0xFFFE and len(body) >= 26:
                    tag = struct.unpack("<H", body[24:26])[0]     # the sub-format GUID starts with the real tag
                fmt = (tag, channels, rate, bits)
                if clen % 2:
                    fh.read(1)
            elif cid == b"data":
                if fmt is None:
                    raise MediaError(f"{Path(path).name} is a damaged WAV (no format before the audio)")
                start = fh.tell()
                tag, channels, rate, bits = fmt
                if tag == 1 and bits in (8, 16, 24, 32):
                    kind = "pcm"
                elif tag == 3 and bits in (32, 64):
                    kind = "float"
                else:
                    raise MediaError(f"{Path(path).name} uses a WAV encoding I can't read (format {tag}, {bits}-bit)")
                if not channels or not rate:
                    raise MediaError(f"{Path(path).name} is a damaged WAV")
                avail = min(clen, size - start) if clen not in (0, 0xFFFFFFFF) else size - start
                frame = channels * bits // 8
                return WavInfo(rate, channels, bits, kind, avail // frame, start, avail // frame * frame)
            else:
                fh.seek(clen + (clen % 2), 1)
        raise MediaError(f"{Path(path).name} has no audio in it")


def _samples(raw: bytes, info: WavInfo):
    """Interleaved samples as an array, plus the value of full scale."""
    b = info.bits
    if info.fmt == "float":
        a = array.array("f" if b == 32 else "d")
        a.frombytes(raw)
        scale = 1.0
    elif b == 8:
        a = array.array("b", raw.translate(bytes(i ^ 0x80 for i in range(256))))   # unsigned → signed
        scale = 128.0
    elif b == 16:
        a = array.array("h")
        a.frombytes(raw)
        scale = 32768.0
    elif b == 24:
        n = len(raw) // 3
        buf = bytearray(n * 4)                     # widen each 3-byte sample to 4 bytes, low byte zero
        buf[1::4], buf[2::4], buf[3::4] = raw[0::3], raw[1::3], raw[2::3]
        a = array.array("i")
        a.frombytes(bytes(buf))
        scale = 2147483648.0
    else:
        a = array.array("i")
        a.frombytes(raw)
        scale = 2147483648.0
    if sys.byteorder == "big" and a.itemsize > 1:
        a.byteswap()
    return a, scale


class Resampler:
    """Interleaved samples at any rate → mono floats at 16 kHz, streamed chunk by chunk.

    Downmix and anti-alias come from one running sum: averaging all channels over a short window (one 16 kHz
    sample period) is a box low-pass, good enough for speech recognition and cheap in pure Python because the
    sums are built in C (itertools.accumulate) and only read once per output sample."""

    def __init__(self, rate: int, channels: int, scale: float):
        self.rate, self.ch = rate, channels
        self.step = rate / RATE                    # input frames per output sample
        self.k = max(1, int(self.step))            # box width in frames
        self.norm = 1.0 / (channels * scale)
        self.S: list = [0]                         # running sums: S[i] = sum of frames before base+i
        self.base = 0
        self.t = 0.0                               # next output position, in input frames

    def feed(self, a) -> list[float]:
        last = self.S[-1]
        s = list(itertools.accumulate(a, initial=last))[:: self.ch]
        self.S.extend(s[1:])
        return self._drain(final=False)

    def flush(self) -> list[float]:
        return self._drain(final=True)

    def _drain(self, final: bool) -> list[float]:
        out = []
        S, base, k = self.S, self.base, self.k
        end = base + len(S) - 1                    # frames available: [base, end)
        t = self.t
        norm = self.norm
        if k > 1:
            half = k // 2
            while True:
                a = int(t) - half
                b = a + k
                if b > end:
                    if not final:
                        break
                    b = end
                    if b - max(a, base) <= 0:
                        break
                a = max(a, base)
                out.append((S[b - base] - S[a - base]) * norm / (b - a))
                t += self.step
        else:                                       # 16 kHz or less: linear interpolation between frames
            while True:
                i = int(t)
                if i + 2 > end:
                    if not final or i + 1 > end:
                        break
                    out.append((S[i + 1 - base] - S[i - base]) * norm)
                    t += self.step
                    continue
                f = t - i
                v0 = S[i + 1 - base] - S[i - base]
                v1 = S[i + 2 - base] - S[i + 1 - base]
                out.append((v0 + (v1 - v0) * f) * norm)
                t += self.step
        self.t = t
        keep_from = max(base, int(t) - k - 1)       # drop sums nothing will read again
        if keep_from > base:
            del S[: keep_from - base]
            self.base = keep_from
        return out


def wav_chunks(path: Path, chunk_s: float = 5.0) -> Iterator[list[float]]:
    """A WAV file as 16 kHz mono float chunks."""
    info = wav_info(path)
    r = Resampler(info.rate, info.channels, _samples(b"", info)[1])
    frame = info.channels * info.bits // 8
    per = max(1, int(info.rate * chunk_s)) * frame
    left = info.data_bytes
    with open(path, "rb") as fh:
        fh.seek(info.data_offset)
        while left > 0:
            raw = fh.read(min(per, left))
            if not raw:
                break
            raw = raw[: len(raw) // frame * frame]
            left -= len(raw)
            out = r.feed(_samples(raw, info)[0])
            if out:
                yield out
    tail = r.flush()
    if tail:
        yield tail


# ===================================================================== ffmpeg / ffprobe
def find_ffmpeg(root: Path) -> tuple[str | None, str | None]:
    """(ffmpeg, ffprobe): Truly's own copy (installer stage 5) first, then whatever is on PATH."""
    exe = ".exe" if os.name == "nt" else ""
    own = Path(root) / "runtime" / "ffmpeg"
    ff = own / f"ffmpeg{exe}"
    fp = own / f"ffprobe{exe}"
    return (str(ff) if ff.exists() else shutil.which("ffmpeg"),
            str(fp) if fp.exists() else shutil.which("ffprobe"))


def _local_input(path: Path) -> list[str]:
    """Arguments that point ffmpeg at exactly this local file and nothing else (no network, no playlists)."""
    if Path(path).suffix.lower() not in MEDIA_EXT:
        raise MediaError(f"{Path(path).name} isn't an audio or video file I know")
    return ["-protocol_whitelist", "file", "-i", "file:" + str(path)]


def ffprobe(probe: str, path: Path) -> dict:
    args = [probe, "-v", "error", "-hide_banner", "-print_format", "json", "-show_format", "-show_streams"]
    args += _local_input(path)
    try:
        r = subprocess.run(args, capture_output=True, timeout=FFPROBE_TIMEOUT_S, stdin=subprocess.DEVNULL,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise MediaError(f"ffprobe took too long on {Path(path).name}") from None
    if r.returncode != 0:
        msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MediaError(f"ffprobe couldn't read {Path(path).name}" + (f": {msg[-1][:160]}" if msg else ""))
    return json.loads(r.stdout.decode("utf-8", "replace") or "{}")


def ffmpeg_chunks(ff: str, path: Path, chunk_s: float = 5.0, cancel: threading.Event | None = None) -> Iterator[list[float]]:
    """Any audio/video file's (first) audio track as 16 kHz mono float chunks, decoded by ffmpeg."""
    args = [ff, "-nostdin", "-v", "error", "-hide_banner"] + _local_input(path) + \
        ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         creationflags=NO_WINDOW)
    err: list[bytes] = []
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()
    per = int(RATE * chunk_s) * 2
    try:
        while True:
            if cancel is not None and cancel.is_set():
                break
            raw = p.stdout.read(per)
            if not raw:
                break
            a = array.array("h")
            a.frombytes(raw[: len(raw) // 2 * 2])
            if sys.byteorder == "big":
                a.byteswap()
            yield [x / 32768.0 for x in a]
    finally:
        if p.poll() is None:
            p.kill()
        p.wait(10)
    if p.returncode not in (0, None) and not (cancel is not None and cancel.is_set()):
        msg = b"".join(err).decode("utf-8", "replace").strip().splitlines()
        if "matches no streams" in " ".join(msg):
            raise MediaError(f"{Path(path).name} has no sound in it")
        raise MediaError(f"ffmpeg couldn't decode {Path(path).name}" + (f": {msg[-1][:160]}" if msg else ""))


def audio_chunks(root: Path, path: Path, cancel: threading.Event | None = None) -> Iterator[list[float]]:
    """The right decoder for the file: WAV natively, everything else through ffmpeg (if there is one)."""
    ext = Path(path).suffix.lower()
    if ext in WAV_EXT:
        try:
            wav_info(path)
            return wav_chunks(path)
        except MediaError:
            pass                                    # an odd WAV: let ffmpeg try
    ff, _ = find_ffmpeg(root)
    if not ff:
        raise MediaError(f"I can read WAV files on my own, but {ext or 'this kind of file'} needs ffmpeg. "
                         "Run install-jason.cmd and say yes to stage 5 (ffmpeg), then ask me again")
    return ffmpeg_chunks(ff, path, cancel=cancel)


def duration_of(root: Path, path: Path) -> float | None:
    if Path(path).suffix.lower() in WAV_EXT:
        try:
            return wav_info(path).seconds
        except MediaError:
            pass
    _, fp = find_ffmpeg(root)
    if fp:
        try:
            d = ffprobe(fp, path).get("format", {}).get("duration")
            return float(d) if d else None
        except (MediaError, ValueError):
            return None
    return None


# ===================================================================== describing a file
def clock(seconds: float) -> str:
    s = int(round(seconds))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def describe(root: Path, path: Path) -> tuple[str, str]:
    """(one-line summary, details for the model)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in MEDIA_EXT:
        raise MediaError(f"{p.name} isn't an audio or video file I know")
    size = p.stat().st_size
    lines = [str(p), f"Size: {size / 1048576:.1f} MB"]
    _, fp = find_ffmpeg(root)
    if fp:
        data = ffprobe(fp, p)
        fmt = data.get("format", {})
        dur = float(fmt.get("duration") or 0)
        lines.append(f"Container: {fmt.get('format_long_name') or fmt.get('format_name', '?')}")
        if dur:
            lines.append(f"Length: {clock(dur)}")
        if fmt.get("bit_rate"):
            lines.append(f"Overall bitrate: {int(fmt['bit_rate']) // 1000} kb/s")
        kinds = {"video": 0, "audio": 0, "subtitle": 0}
        for s in data.get("streams", []):
            t = s.get("codec_type", "?")
            kinds[t] = kinds.get(t, 0) + 1
            lang = (s.get("tags") or {}).get("language", "")
            if t == "video":
                if (s.get("disposition") or {}).get("attached_pic"):
                    lines.append("Cover art: yes")
                    kinds["video"] -= 1
                    continue
                fps = s.get("avg_frame_rate", "0/1")
                try:
                    n, d = fps.split("/")
                    fps_v = f", {float(n) / float(d):.3g} fps" if float(d) else ""
                except (ValueError, ZeroDivisionError):
                    fps_v = ""
                lines.append(f"Video: {s.get('codec_name', '?')}, {s.get('width')}×{s.get('height')}{fps_v}")
            elif t == "audio":
                lay = s.get("channel_layout") or f"{s.get('channels', '?')} ch"
                rate = s.get("sample_rate")
                lines.append(f"Audio: {s.get('codec_name', '?')}, {lay}" + (f", {int(rate) / 1000:g} kHz" if rate else "")
                             + (f", {lang}" if lang and lang != "und" else ""))
            elif t == "subtitle":
                lines.append(f"Subtitles: {s.get('codec_name', '?')}" + (f", {lang}" if lang else ""))
        tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
        for k in ("title", "artist", "album", "date", "comment", "encoder"):
            if tags.get(k):
                lines.append(f"{k.capitalize()}: {str(tags[k])[:160]}")
        what = "video" if kinds["video"] else "audio"
        summary = f"{p.name}: {what}, {clock(dur) if dur else 'length unknown'}"
        return summary, "\n".join(lines)
    if ext in WAV_EXT:
        i = wav_info(p)
        lines += [f"Format: WAV, {i.bits}-bit {'float' if i.fmt == 'float' else 'PCM'}",
                  f"Sample rate: {i.rate / 1000:g} kHz", f"Channels: {i.channels}", f"Length: {clock(i.seconds)}"]
        return f"{p.name}: audio, {clock(i.seconds)}", "\n".join(lines)
    lines.append("(Only basic details: ffmpeg isn't installed, so I can't look inside this kind of file. "
                 "Installer stage 5 adds it.)")
    return f"{p.name}: {size / 1048576:.1f} MB", "\n".join(lines)


# ===================================================================== transcription
@dataclass
class Job:
    id: str
    path: str
    state: str = "queued"              # queued | running | done | failed | cancelled
    seconds: float | None = None       # audio length, if known
    done_s: float = 0.0
    out: str = ""
    words: int = 0
    error: str = ""
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    text: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict:
        return {"id": self.id, "file": self.path, "state": self.state, "seconds": self.seconds,
                "done_s": round(self.done_s, 1), "transcript": self.out, "words": self.words, "error": self.error}


class Engine:
    """What transcription needs from the voice runtime: sherpa, the recognizer, the VAD model folder."""

    def __init__(self, sherpa, recognizer, vad_dir: Path):
        self.sherpa, self.rec, self.vad_dir = sherpa, recognizer, Path(vad_dir)

    def segments(self, chunks: Iterator[list[float]], max_speech_s: float = 20.0) -> Iterator[tuple[float, list[float]]]:
        """(start seconds, samples) for each stretch of speech, using the Silero VAD."""
        cfg = self.sherpa.VadModelConfig()
        cfg.silero_vad.model = str(self.vad_dir / "silero_vad.onnx")
        cfg.silero_vad.threshold = 0.5
        cfg.silero_vad.min_silence_duration = 0.5
        cfg.silero_vad.min_speech_duration = 0.25
        cfg.silero_vad.max_speech_duration = max_speech_s
        cfg.silero_vad.window_size = 512
        cfg.sample_rate = RATE
        cfg.num_threads = 1
        vad = self.sherpa.VoiceActivityDetector(cfg, buffer_size_in_seconds=max_speech_s * 3)
        win = 512
        pad = int(RATE * 0.4)                           # the VAD starts a beat late; keep the first word whole
        hist: list[float] = []                          # recent audio, so a segment can be padded at the front
        hist_at = 0                                     # absolute sample index of hist[0]
        pending: list[float] = []

        def take(seg) -> tuple[float, list[float]]:
            start = int(seg.start)
            s0 = max(start - pad, hist_at)
            lead = hist[s0 - hist_at: start - hist_at] if start > s0 else []
            return s0 / RATE, lead + list(seg.samples)

        for chunk in chunks:
            hist.extend(chunk)
            pending.extend(chunk)
            n = len(pending) // win * win
            for i in range(0, n, win):                  # fed one window at a time, as the VAD expects
                vad.accept_waveform(pending[i:i + win])
                while not vad.empty():
                    yield take(vad.front)
                    vad.pop()
            del pending[:n]
            keep = int(RATE * max_speech_s * 3)
            if len(hist) > keep:
                drop = len(hist) - keep
                del hist[:drop]
                hist_at += drop
        if pending:
            vad.accept_waveform(pending + [0.0] * (win - len(pending)))
        vad.flush()
        while not vad.empty():
            yield take(vad.front)
            vad.pop()

    def recognize(self, samples: list[float]) -> str:
        """One stretch of speech → text. The model is shared with the live voice, so it's locked one second at a
        time: Ian talking to Truly while a transcript runs waits at most a moment."""
        lock = getattr(self.rec, "_lock", None) or threading.Lock()
        rec = self.rec.rec
        with lock:
            s = rec.create_stream()
        for i in range(0, len(samples), RATE):
            with lock:
                s.accept_waveform(RATE, samples[i:i + RATE])
                while rec.is_ready(s):
                    rec.decode_stream(s)
        with lock:
            s.accept_waveform(RATE, [0.0] * int(RATE * 0.6))   # flush the last chunk
            s.input_finished()
            while rec.is_ready(s):
                rec.decode_stream(s)
            return rec.get_result(s).strip()


class Transcriptions:
    """Background transcription jobs, one at a time (they share the CPU with Truly's voice)."""

    def __init__(self, root: Path, out_dir: Path, engine: Callable[[], Engine], *,
                 publish: Callable | None = None, on_done: Callable[[Job], None] | None = None):
        self.root, self.out_dir = Path(root), Path(out_dir)
        self.engine = engine
        self.publish = publish or (lambda *a, **k: None)
        self.on_done = on_done
        self.jobs: dict[str, Job] = {}
        self._q: queue.Queue[Job] = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._n = 0

    def start(self, path: Path) -> Job:
        path = Path(path)
        if not path.is_file():
            raise MediaError(f"{path} doesn't exist")
        if path.suffix.lower() not in MEDIA_EXT:
            raise MediaError(f"{path.name} isn't an audio or video file I know")
        with self._lock:
            for j in self.jobs.values():
                if j.path == str(path) and j.state in ("queued", "running"):
                    return j
            self._n += 1
            job = Job(f"t{self._n}-{int(time.time())}", str(path))
            self.jobs[job.id] = job
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="Transcriptions", daemon=True)
                self._worker.start()
        job.seconds = duration_of(self.root, path)
        self._q.put(job)
        return job

    def wait(self, job: Job, timeout_s: float) -> bool:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            if job.state in ("done", "failed", "cancelled"):
                return True
            time.sleep(0.1)
        return job.state in ("done", "failed", "cancelled")

    def cancel(self, job_id: str) -> Job | None:
        j = self.jobs.get(job_id)
        if j and j.state in ("queued", "running"):
            j.cancel.set()
        return j

    def recent(self, n: int = 10) -> list[Job]:
        return sorted(self.jobs.values(), key=lambda j: j.started, reverse=True)[:n]

    def _run(self) -> None:
        while True:
            try:
                job = self._q.get(timeout=30)
            except queue.Empty:
                return
            if job.cancel.is_set():
                job.state = "cancelled"
                continue
            self._transcribe(job)

    def _transcribe(self, job: Job) -> None:
        job.state = "running"
        self.publish("media.transcribe.started", {"job_id": job.id, "file": job.path, "audio_s": job.seconds})
        t0 = time.perf_counter()
        lines: list[str] = []
        last_note = 0.0
        try:
            eng = self.engine()
            chunks = audio_chunks(self.root, Path(job.path), cancel=job.cancel)

            def counted():
                for c in chunks:
                    job.done_s += len(c) / RATE
                    yield c

            for start, samples in eng.segments(counted()):
                if job.cancel.is_set():
                    break
                text = eng.recognize(samples)
                if text:
                    lines.append(f"[{clock(start)}] {text}")
                    job.text += (" " if job.text else "") + text
                if job.seconds and job.done_s - last_note >= max(60.0, job.seconds / 10):
                    last_note = job.done_s
                    self.publish("media.transcribe.progress", {"job_id": job.id, "done_s": round(job.done_s, 1),
                                                               "audio_s": job.seconds})
            if job.cancel.is_set():
                job.state, job.error = "cancelled", "stopped"
                self.publish("media.transcribe.failed", {"job_id": job.id, "file": job.path, "reason": "cancelled"},
                             level="warn")
                return
            job.words = len(job.text.split())
            job.out = str(self._save(job, lines))
            job.state = "done"
            ms = round((time.perf_counter() - t0) * 1000)
            self.publish("media.transcribe.completed", {"job_id": job.id, "file": job.path, "transcript": job.out,
                                                        "words": job.words, "audio_s": round(job.done_s, 1),
                                                        "duration_ms": ms})
        except Exception as exc:  # noqa: BLE001 — every failure is reported, none is silent
            job.state = "failed"
            job.error = str(exc) if isinstance(exc, MediaError) else f"{type(exc).__name__}: {exc}"
            self.publish("media.transcribe.failed", {"job_id": job.id, "file": job.path, "reason": job.error[:300]},
                         level="warn")
        finally:
            job.finished = time.time()
            if self.on_done is not None:
                try:
                    self.on_done(job)
                except Exception:  # noqa: BLE001
                    pass

    def _save(self, job: Job, lines: list[str]) -> Path:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        src = Path(job.path)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M")
        out = self.out_dir / f"{src.stem} ({stamp}).txt"
        n = 2
        while out.exists():
            out = self.out_dir / f"{src.stem} ({stamp}) {n}.txt"
            n += 1
        head = [f"Transcript of {src}", f"Made by Truly on {datetime.now():%Y-%m-%d %H:%M}, "
                f"{clock(job.done_s)} of audio, {job.words} words.", ""]
        body = lines or ["(No speech found.)"]
        out.write_text("\n".join(head + body) + "\n", encoding="utf-8")
        return out
