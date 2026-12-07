"""Jason's voice runtime (ADR-0012): speech in and out, fully local, on the CPU.

sherpa-onnx (ONNX Runtime underneath) runs in-process:
  - Silero VAD             is someone speaking?
  - Nemotron streaming STT what are they saying (partials while they talk)
  - Kokoro / Pocket TTS    Jason's designed voice

Nothing here touches the network. The package and its DLLs live in runtime/pylib and the models in
models/voice; models/voice/installed.toml says what's there (written by install-jason.cmd stage 3).
"""
from __future__ import annotations

import array
import os
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

KOKORO_EN = ["af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
             "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
             "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel",
             "bm_fable", "bm_george", "bm_lewis"]          # Kokoro v1.0 speaker ids 0-27 (English)
VOICE_FLOATS = 510 * 256                                   # one Kokoro style table
STT_RATE = 16000


class VoiceUnavailable(Exception):
    """Voice can't run; the message says why in plain words (shown in the dashboard)."""


def load_sherpa(root: Path):
    """Import sherpa-onnx from Jason's own library folder (never a system-wide install)."""
    try:
        import sherpa_onnx  # noqa: F401  (tests and dev machines may have it installed)
        return sys.modules["sherpa_onnx"]
    except ImportError:
        pass
    pylib = Path(root) / "runtime" / "pylib"
    if not (pylib / "sherpa_onnx").is_dir():
        raise VoiceUnavailable("Voice isn't installed yet. Run install-jason.cmd to install Truly's voice.")
    if str(pylib) not in sys.path:
        sys.path.insert(0, str(pylib))
    if os.name == "nt":
        try:
            os.add_dll_directory(str(pylib / "sherpa_onnx" / "lib"))
        except (OSError, AttributeError):
            pass
    try:
        import sherpa_onnx
    except ImportError as exc:
        hint = " The Microsoft Visual C++ runtime may be missing." if "DLL" in str(exc) else ""
        raise VoiceUnavailable(f"Voice is installed but won't load: {exc}.{hint}") from None
    return sherpa_onnx


@dataclass
class VoiceModels:
    root: Path
    vad: Path | None = None
    stt: Path | None = None
    kokoro: Path | None = None
    pocket: Path | None = None
    supertonic: Path | None = None
    kws: Path | None = None                       # the "Truly" keyword spotter (ADR-0031); optional
    qwen: dict = field(default_factory=dict)     # {"dir", "python", "model"} when installer stage 4 ran
    missing: list[str] = field(default_factory=list)

    @classmethod
    def find(cls, root: Path) -> "VoiceModels":
        root = Path(root)
        m = cls(root)
        f = root / "models" / "voice" / "installed.toml"
        data = {}
        if f.exists():
            try:
                data = tomllib.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                data = {}
        def dir_of(*keys) -> Path | None:
            d = data
            for k in keys:
                d = d.get(k, {}) if isinstance(d, dict) else {}
            p = root / d["dir"] if isinstance(d, dict) and d.get("dir") else None
            return p if p and p.is_dir() else None
        m.vad = dir_of("vad")
        m.stt = dir_of("stt")
        m.kokoro = dir_of("tts", "kokoro")
        m.pocket = dir_of("tts", "pocket")
        m.supertonic = dir_of("tts", "supertonic")
        m.kws = dir_of("kws")
        q = data.get("tts", {}).get("qwen", {}) if isinstance(data.get("tts"), dict) else {}
        if q.get("dir") and (root / q["dir"]).is_dir() and q.get("python") and (root / q["python"]).exists():
            m.qwen = {"dir": root / q["dir"], "python": root / q["python"], "model": q.get("model", "")}
        for name, val in (("voice activity detector", m.vad), ("speech recognizer", m.stt), ("Kokoro voice", m.kokoro)):
            if val is None:
                m.missing.append(name)
        return m


# ---------------------------------------------------------------- designed voices (Kokoro style blends)
def parse_mix(mix) -> list[tuple[str, float]]:
    """[("am_michael", 0.6), ("bm_george", 0.4)] from a list or "am_michael 0.6, bm_george 0.4"."""
    if isinstance(mix, str):
        out = []
        for part in mix.split(","):
            bits = part.split()
            if bits:
                out.append((bits[0], float(bits[1]) if len(bits) > 1 else 1.0))
        mix = out
    clean = [(str(n), float(w)) for n, w in mix if str(n) in KOKORO_EN and float(w) > 0]
    if not clean:
        raise ValueError("a voice mix needs at least one English Kokoro voice with a weight above 0")
    total = sum(w for _, w in clean)
    return [(n, w / total) for n, w in clean]


def mix_label(mix) -> str:
    return " + ".join(f"{n} {w:.0%}" for n, w in parse_mix(mix))


def blend_voices_file(kokoro_dir: Path, mixes: list, out: Path) -> list[int]:
    """Write a copy of Kokoro's voices.bin with blended style tables in place of unused (non-English) slots,
    and return their speaker ids. The model checks the file holds exactly its own number of voices, so blends
    replace slots rather than being appended.

    A blend is a weighted average of style tables: an original voice that isn't any single stock speaker
    (ADR-0008: designed, not cloned from a person)."""
    raw = bytearray((Path(kokoro_dir) / "voices.bin").read_bytes())
    per = VOICE_FLOATS * 4
    n = len(raw) // per
    if len(raw) != n * per or n <= len(KOKORO_EN) + len(mixes):
        raise VoiceUnavailable("Kokoro's voices.bin isn't the expected size; reinstall the voice")
    ids = []
    for i, mix in enumerate(mixes):
        acc = array.array("f", bytes(per))
        for name, w in parse_mix(mix):
            k = KOKORO_EN.index(name)
            src = array.array("f")
            src.frombytes(raw[k * per:(k + 1) * per])
            for j in range(VOICE_FLOATS):
                acc[j] += src[j] * w
        slot = n - 1 - i                       # last slots are non-English voices Jason never uses
        raw[slot * per:(slot + 1) * per] = acc.tobytes()
        ids.append(slot)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(bytes(raw))
    os.replace(tmp, out)
    return ids


# ---------------------------------------------------------------- audio helpers
def pcm16_to_float(data: bytes) -> list[float]:
    a = array.array("h")
    a.frombytes(data[: len(data) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    return [x / 32768.0 for x in a]


def floats_to_bytes(samples) -> bytes:
    a = array.array("f", samples)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def wav_bytes(samples, rate: int) -> bytes:
    """16-bit mono WAV, for previews in the dashboard."""
    import io
    import wave
    a = array.array("h", (max(-32768, min(32767, int(x * 32767))) for x in samples))
    if sys.byteorder == "big":
        a.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(a.tobytes())
    return buf.getvalue()


def read_wav(path: Path) -> tuple[list[float], int]:
    import wave
    with wave.open(str(path), "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("reference must be 16-bit WAV")
    s = pcm16_to_float(data)
    return (s[::ch] if ch > 1 else s), rate


def _need(*paths: Path) -> None:
    """sherpa-onnx exits the whole process on a bad config instead of raising, so check files first."""
    missing = [str(p) for p in paths if not Path(p).exists()]
    if missing:
        raise VoiceUnavailable("Voice model files are missing: " + ", ".join(missing[:3]))


def _checked(cfg):
    if hasattr(cfg, "validate") and not cfg.validate():
        raise VoiceUnavailable("Voice model configuration didn't validate; reinstall the voice")
    return cfg


# ---------------------------------------------------------------- engines
class KokoroEngine:
    """Kokoro-82M via sherpa-onnx. Capabilities: speed, pauses. No inline emotion or nonverbal tags."""

    name = "kokoro"
    caps = {"speed": True, "pauses": True, "tags": False, "nl_direction": False, "custom_voice": True}

    def __init__(self, sherpa, kokoro_dir: Path, voices_file: Path, sid: int, threads: int = 4, label: str = ""):
        k = Path(kokoro_dir)
        _need(k / "model.onnx", voices_file, k / "tokens.txt", k / "espeak-ng-data", k / "lexicon-us-en.txt")
        cfg = sherpa.OfflineTtsConfig(model=sherpa.OfflineTtsModelConfig(kokoro=sherpa.OfflineTtsKokoroModelConfig(
            model=str(k / "model.onnx"), voices=str(voices_file), tokens=str(k / "tokens.txt"),
            data_dir=str(k / "espeak-ng-data"), lexicon=str(k / "lexicon-us-en.txt"),
            lang="en-us"), num_threads=threads))
        self.tts = sherpa.OfflineTts(_checked(cfg))
        self.sid = sid
        self.rate = self.tts.sample_rate
        self.label = label
        self._lock = threading.Lock()

    def synth(self, text: str, speed: float = 1.0) -> list[float]:
        with self._lock:
            return list(self.tts.generate(text, sid=self.sid, speed=speed).samples)


class PocketEngine:
    """Kyutai Pocket TTS via sherpa-onnx, speaking in the voice of a reference clip (Jason's designed voice,
    rendered by Kokoro). More natural phrasing, slower than Kokoro. ONNX export is non-commercial (personal use)."""

    name = "pocket"
    caps = {"speed": True, "pauses": True, "tags": False, "nl_direction": False, "custom_voice": True}

    def __init__(self, sherpa, pocket_dir: Path, reference: list[float], ref_rate: int, threads: int = 4, label: str = ""):
        p = Path(pocket_dir)
        _need(*(p / f for f in ("lm_flow.int8.onnx", "lm_main.int8.onnx", "encoder.onnx", "decoder.int8.onnx",
                                "text_conditioner.onnx", "vocab.json", "token_scores.json")))
        cfg = sherpa.OfflineTtsConfig(model=sherpa.OfflineTtsModelConfig(pocket=sherpa.OfflineTtsPocketModelConfig(
            lm_flow=str(p / "lm_flow.int8.onnx"), lm_main=str(p / "lm_main.int8.onnx"), encoder=str(p / "encoder.onnx"),
            decoder=str(p / "decoder.int8.onnx"), text_conditioner=str(p / "text_conditioner.onnx"),
            vocab_json=str(p / "vocab.json"), token_scores_json=str(p / "token_scores.json")), num_threads=threads))
        self.sherpa = sherpa
        self.tts = sherpa.OfflineTts(_checked(cfg))
        self.rate = self.tts.sample_rate
        self.reference, self.ref_rate = reference, ref_rate
        self.label = label
        self._lock = threading.Lock()

    def synth(self, text: str, speed: float = 1.0) -> list[float]:
        g = self.sherpa.GenerationConfig()
        g.reference_audio = self.reference
        g.reference_sample_rate = self.ref_rate
        g.speed = speed
        with self._lock:
            return list(self.tts.generate(text, g).samples)


# ---------------------------------------------------------------- speech in
class Vad:
    def __init__(self, sherpa, vad_dir: Path, threshold: float = 0.5, min_silence_s: float = 0.25,
                 min_speech_s: float = 0.15):
        _need(Path(vad_dir) / "silero_vad.onnx")
        cfg = sherpa.VadModelConfig()
        cfg.silero_vad.model = str(Path(vad_dir) / "silero_vad.onnx")
        cfg.silero_vad.threshold = threshold
        cfg.silero_vad.min_silence_duration = min_silence_s
        cfg.silero_vad.min_speech_duration = min_speech_s
        cfg.silero_vad.window_size = 512
        cfg.sample_rate = STT_RATE
        cfg.num_threads = 1
        self.vad = sherpa.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)

    def feed(self, samples: list[float]) -> bool:
        """Feed 16 kHz audio; returns whether speech is currently detected."""
        self.vad.accept_waveform(samples)
        while not self.vad.empty():
            self.vad.pop()
        return bool(self.vad.is_speech_detected())

    def reset(self) -> None:
        self.vad.reset()


WAKE_TOKENS = "▁T RU LY"          # "TRULY" in the spotter's own word pieces (its bpe.model, checked 2026-12-07)
KWS_FILES = ("tokens.txt", "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
             "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx", "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx")


class WakeSpotter:
    """ADR-0031: a small keyword spotter (sherpa-onnx's 3.3M-parameter zipformer) that listens for one word,
    "Truly". It costs a few percent of one CPU core, so it can run all day; the full speech recognizer only starts
    once it hears her name. One shared model, one stream per listener."""

    def __init__(self, sherpa, kws_dir: Path, keywords_file: Path, threshold: float = 0.3, score: float = 1.0):
        d = Path(kws_dir)
        _need(*(d / f for f in KWS_FILES))
        keywords_file = Path(keywords_file)
        keywords_file.parent.mkdir(parents=True, exist_ok=True)
        keywords_file.write_text(f"{WAKE_TOKENS} @TRULY\n", encoding="utf-8")
        self.kws = sherpa.KeywordSpotter(tokens=str(d / KWS_FILES[0]), encoder=str(d / KWS_FILES[1]),
                                         decoder=str(d / KWS_FILES[2]), joiner=str(d / KWS_FILES[3]),
                                         keywords_file=str(keywords_file), num_threads=1,
                                         keywords_score=score, keywords_threshold=threshold)
        self._lock = threading.Lock()

    def stream(self) -> "WakeStream":
        return WakeStream(self)


class WakeStream:
    def __init__(self, w: WakeSpotter):
        self.w = w
        self.s = w.kws.create_stream()

    def feed(self, samples: list[float]) -> bool:
        """Feed 16 kHz audio; True the moment "Truly" is heard (the stream starts afresh after a hit)."""
        hit = False
        with self.w._lock:
            self.s.accept_waveform(STT_RATE, samples)
            while self.w.kws.is_ready(self.s):
                self.w.kws.decode_stream(self.s)
                if self.w.kws.get_result(self.s):
                    hit = True
                    self.w.kws.reset_stream(self.s)
        return hit

    def reset(self) -> None:
        with self.w._lock:
            self.s = self.w.kws.create_stream()


class Recognizer:
    """Nemotron Speech Streaming EN 0.6B (160 ms chunks). One shared model, one stream per turn."""

    def __init__(self, sherpa, stt_dir: Path, threads: int = 4):
        d = Path(stt_dir)
        _need(*(d / f for f in ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")))
        self.rec = sherpa.OnlineRecognizer.from_transducer(
            tokens=str(d / "tokens.txt"), encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"), num_threads=threads, model_type="nemo_transducer")
        self._lock = threading.Lock()

    def stream(self) -> "Transcriber":
        return Transcriber(self)


class Transcriber:
    def __init__(self, r: Recognizer):
        self.r = r
        self.s = r.rec.create_stream()
        self.samples = 0

    def feed(self, samples: list[float]) -> str:
        with self.r._lock:
            self.s.accept_waveform(STT_RATE, samples)
            while self.r.rec.is_ready(self.s):
                self.r.rec.decode_stream(self.s)
            self.samples += len(samples)
            return self.r.rec.get_result(self.s).strip()

    def finish(self) -> str:
        with self.r._lock:
            self.s.accept_waveform(STT_RATE, [0.0] * int(STT_RATE * 0.6))  # flush the last chunk
            self.s.input_finished()
            while self.r.rec.is_ready(self.s):
                self.r.rec.decode_stream(self.s)
            return self.r.rec.get_result(self.s).strip()

    @property
    def seconds(self) -> float:
        return self.samples / STT_RATE


# ---------------------------------------------------------------- the runtime
SUPERTONIC_TAGS = ("laugh", "sigh", "breath", "cough", "hmm", "yawn", "um")   # performed, not read (ADR-0014 §3)


class SupertonicEngine:
    """Supertonic 3 via sherpa-onnx: ten voices (five male, five female), 44.1 kHz, and inline sounds
    (<laugh> <sigh> <breath> <cough> <hmm> <yawn> <um>). CPU."""

    name = "supertonic"
    caps = {"speed": True, "pauses": True, "tags": True, "nl_direction": False, "custom_voice": False}

    def __init__(self, sherpa, d: Path, threads: int = 4):
        d = Path(d)
        files = ("duration_predictor.int8.onnx", "text_encoder.int8.onnx", "vector_estimator.int8.onnx",
                 "vocoder.int8.onnx", "tts.json", "unicode_indexer.bin", "voice.bin")
        _need(*(d / f for f in files))
        cfg = sherpa.OfflineTtsConfig(model=sherpa.OfflineTtsModelConfig(supertonic=sherpa.OfflineTtsSupertonicModelConfig(
            duration_predictor=str(d / files[0]), text_encoder=str(d / files[1]), vector_estimator=str(d / files[2]),
            vocoder=str(d / files[3]), tts_json=str(d / files[4]), unicode_indexer=str(d / files[5]),
            voice_style=str(d / files[6])), num_threads=threads))
        self.sherpa = sherpa
        self.tts = sherpa.OfflineTts(_checked(cfg))
        self.rate = self.tts.sample_rate
        self._lock = threading.Lock()

    def synth(self, text: str, speed: float = 1.0, *, sid: int = 7) -> list[float]:
        g = self.sherpa.GenerationConfig()
        g.sid, g.speed, g.extra = sid, speed, {"lang": "en"}
        with self._lock:
            return list(self.tts.generate(text, g).samples)


class Speaker:
    """One voice, ready to talk: an engine plus whatever picks the voice inside it. VoiceOut only sees this."""

    def __init__(self, name: str, label: str, rate: int, caps: dict, synth, description: str, source: str,
                 approximate: list[str] | None = None):
        self.name, self.label, self.rate, self.caps = name, label, rate, caps
        self._synth = synth
        self.description, self.source = description, source
        self.approximate = approximate or []

    def synth(self, text: str, speed: float = 1.0, instruct: str = "") -> list[float]:
        return self._synth(text, speed, instruct)


# ---------------------------------------------------------------- the runtime
class VoiceRuntime:
    """Loads everything in the background at boot; `state` is loading | ready | unavailable.

    The voice Jason speaks in is resolved per request (ADR-0014): reply override > session > his living voice >
    Ian's home voice. GPU engine (Qwen3-TTS, if installed and healthy) performs the description itself; otherwise
    the nearest CPU voice is used, and what it can't do is reported."""

    def __init__(self, root: Path, data_dir: Path, publish=None, threads: int | None = None):
        from jason.voice.profile import VoiceLayers, VoiceStore
        self.root, self.data_dir = Path(root), Path(data_dir)
        self.publish = publish or (lambda *a, **k: None)
        self.threads = threads or max(2, min(4, (os.cpu_count() or 4) // 3))
        self.state, self.reason = "loading", ""
        self.sherpa = None
        self.models = VoiceModels.find(self.root)
        self.recognizer: Recognizer | None = None
        self.wake: WakeSpotter | None = None               # None: not installed, so the name is found in the transcript
        self.supertonic: SupertonicEngine | None = None
        self.qwen = None                                   # QwenEngine when the GPU worker is up
        self.qwen_state, self.qwen_reason = ("not installed", "") if not self.models.qwen else ("loading", "")
        self.store = VoiceStore(self.root, self.data_dir)
        self.layers = VoiceLayers(self.store)
        self._kokoro: dict[str, KokoroEngine] = {}
        self._kslot = 0
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self.voice: dict = {"speed": 1.0}                  # base speed (Phase 4a compatibility)

    @property
    def engine(self):
        """The speaker for "no particular request" (status, previews of the current voice)."""
        return self.speaker() if self.state == "ready" else None

    def start(self) -> None:
        threading.Thread(target=self._load, name="VoiceLoad", daemon=True).start()

    def wait(self, timeout: float = 60.0) -> bool:
        return self._ready.wait(timeout)

    def _load(self) -> None:
        t0 = time.perf_counter()
        try:
            if self.models.missing:
                raise VoiceUnavailable("Voice isn't installed yet (missing: " + ", ".join(self.models.missing)
                                       + "). Run install-jason.cmd to install Truly's voice.")
            self.sherpa = load_sherpa(self.root)
            self.recognizer = Recognizer(self.sherpa, self.models.stt, self.threads)
            if self.models.kws is not None:
                try:
                    self.wake = WakeSpotter(self.sherpa, self.models.kws, self.data_dir / "voice" / "wake-words.txt")
                except VoiceUnavailable:
                    self.wake = None
            if self.models.supertonic is not None:
                try:
                    self.supertonic = SupertonicEngine(self.sherpa, self.models.supertonic, self.threads)
                except VoiceUnavailable:
                    self.supertonic = None
            self.speaker()                                 # build the current voice once, so the first reply is quick
            self.state = "ready"
            self.publish("runtime.component.healthy", {"component": "Voice"})
        except VoiceUnavailable as exc:
            self.state, self.reason = "unavailable", str(exc)
        except Exception as exc:  # noqa: BLE001
            self.state, self.reason = "unavailable", f"Voice failed to load: {type(exc).__name__}: {exc}"
            self.publish("runtime.component.unhealthy", {"component": "Voice", "reason": self.reason[:300]}, level="error")
        finally:
            self.load_ms = round((time.perf_counter() - t0) * 1000)
            self._ready.set()
        if self.models.qwen and self.state == "ready":
            threading.Thread(target=self._start_qwen, name="QwenTTS", daemon=True).start()

    def _start_qwen(self) -> None:
        from jason.voice.qwen import QwenEngine
        try:
            eng = QwenEngine(self.root, self.data_dir, self.models.qwen, publish=self.publish)
            eng.start()
            self.qwen, self.qwen_state, self.qwen_reason = eng, "ready", ""
            self.publish("runtime.component.healthy", {"component": "VoiceGPU"})
        except Exception as exc:  # noqa: BLE001 — the CPU voice keeps working
            self.qwen, self.qwen_state, self.qwen_reason = None, "failed", str(exc)[:300]
            self.publish("runtime.component.unhealthy", {"component": "VoiceGPU", "reason": self.qwen_reason},
                         level="warn")

    def stop(self) -> None:
        if self.qwen is not None:
            self.qwen.stop()

    def new_vad(self) -> Vad:
        return Vad(self.sherpa, self.models.vad)

    def new_wake(self) -> "WakeStream | None":
        """A listener for her name, or None when the spotter isn't installed (ADR-0031)."""
        return self.wake.stream() if self.wake is not None else None

    # ------------------------------------------------------------ voices
    def kokoro(self, mix) -> KokoroEngine:
        """A Kokoro engine for a blend; the last three are kept (each reads its own voices file once)."""
        key = mix_label(mix)
        with self._lock:
            eng = self._kokoro.get(key)
            if eng is None:
                self._kslot = (self._kslot + 1) % 3
                voices = self.data_dir / "voice" / f"kokoro-voices-{self._kslot}.bin"
                sid = blend_voices_file(self.models.kokoro, [parse_mix(mix)], voices)[0]
                eng = KokoroEngine(self.sherpa, self.models.kokoro, voices, sid, self.threads, key)
                if len(self._kokoro) >= 3:
                    self._kokoro.pop(next(iter(self._kokoro)))
                self._kokoro[key] = eng
            return eng

    def speaker(self, request_id: str | None = None, *, description: str | None = None,
                prefer: str = "auto") -> Speaker:
        """prefer: auto | gpu | cpu. A description overrides the layered voice (previews)."""
        from jason.voice.profile import VoiceState, load_baseline, map_to_cpu
        st = VoiceState(description, "preview") if description else self.layers.resolve(request_id)
        desc = st.description
        if prefer != "cpu" and self.qwen is not None and self.qwen.healthy:
            q = self.qwen
            return Speaker("qwen3-tts", f"Qwen3-TTS: {desc[:60]}", q.rate, q.caps,
                           lambda text, speed, instruct: q.synth(text, instruct or desc, speed, voice=desc),
                           desc, st.source)
        base = load_baseline(self.root)
        cpu = map_to_cpu(desc, have_supertonic=self.supertonic is not None, have_kokoro=self.models.kokoro is not None)
        # Ian pinned a CPU voice for his home voice in Phase 4a (engine/mix/speed lines in persona/voice.md)
        if st.source == "home" and base.get("mix") and base.get("engine") in ("kokoro", "pocket"):
            cpu.engine, cpu.mix = "kokoro", base["mix"]
            try:
                cpu.speed = float(base.get("speed", 1.0))
            except ValueError:
                pass
        if cpu.engine == "supertonic" and self.supertonic is not None:
            s, sid = self.supertonic, cpu.sid
            return Speaker("supertonic", cpu.label, s.rate, SupertonicEngine.caps,
                           lambda text, speed, instruct: s.synth(text, speed * cpu.speed, sid=sid),
                           desc, st.source, cpu.approximate)
        k = self.kokoro(cpu.mix or "am_michael 0.5, am_fenrir 0.5")
        return Speaker("kokoro", cpu.label, k.rate, KokoroEngine.caps,
                       lambda text, speed, instruct: k.synth(text, speed * cpu.speed), desc, st.source,
                       cpu.approximate)

    def describe(self, request_id: str | None = None) -> dict:
        """For Jason's prompt: what his voice is and what the engine can do with it."""
        if self.state != "ready":
            return {"available": False, "description": self.store.description(), "engine": "none",
                    "note": "Your voice isn't running right now (text only)."}
        sp = self.speaker(request_id)
        if sp.name == "qwen3-tts":
            note = ("Your voice engine is Qwen3-TTS on the GPU: it performs any voice you describe, any accent, and "
                    "follows your <tone> directions closely.")
        else:
            can = "deeper or lighter, older or younger, male or female, American or southern-English accent, speed"
            note = (f"Your voice engine right now is a CPU one ({sp.label}). It can do: {can}"
                    + ("; and the sounds <laugh> <sigh> <breath> <hmm>" if sp.caps.get("tags") else "")
                    + ". Other accents and fine acting come with the GPU voice, which isn't running"
                    + (" (" + self.qwen_reason + ")" if self.qwen_reason else "") + ".")
            if sp.approximate:
                note += " Right now it can't do: " + ", ".join(dict.fromkeys(sp.approximate)) + "."
        return {"available": True, "description": sp.description, "source": sp.source, "engine": sp.name,
                "label": sp.label, "note": note}

    def status(self) -> dict:
        from jason.voice.profile import load_baseline
        out = {"state": self.state, "reason": self.reason, "threads": self.threads,
               "gpu": {"state": self.qwen_state, "reason": self.qwen_reason},
               "supertonic": self.supertonic is not None, "pocket_available": self.models.pocket is not None,
               "wake_spotter": self.wake is not None}
        base = load_baseline(self.root)
        out.update({"home": base["description"], "locked": base["locked"], "chosen": base["chosen"],
                    "session": self.layers.session, "living": self.store.current})
        if self.state == "ready":
            sp = self.speaker()
            out.update({"engine": sp.name, "voice": sp.label, "description": sp.description, "source": sp.source,
                        "approximate": sp.approximate})
        return out
