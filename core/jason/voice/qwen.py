"""Client and supervisor for the Qwen3-TTS GPU worker (ADR-0014).

The worker is a separate process in a separate Python (PyTorch lives there, not in the core). It's held in a
kill-on-close Job Object like the model servers, so it never outlives Jason. If it can't start (no room on the
GPU, missing files), the core keeps using the CPU voice and the dashboard says why.
"""
from __future__ import annotations

import array
import http.client
import json
import subprocess
import sys
import time
import zlib
from pathlib import Path

PORT = 7353
EXIT_REASONS = {2: "no usable GPU", 3: "not enough free video memory next to the brain",
                4: "the voice model failed to load"}


class QwenEngine:
    name = "qwen3-tts"
    caps = {"speed": False, "pauses": True, "tags": False, "nl_direction": True, "custom_voice": True}

    def __init__(self, root: Path, data_dir: Path, info: dict, *, publish=None, port: int = PORT,
                 min_free_mb: int = 4500):
        self.root, self.data_dir, self.info = Path(root), Path(data_dir), info
        self.publish = publish or (lambda *a, **k: None)
        self.port, self.min_free_mb = port, min_free_mb
        self.proc: subprocess.Popen | None = None
        self.rate = 24000
        self.failures = 0
        self._log = None
        self._job = None

    # ------------------------------------------------------------ process
    def start(self, wait_s: float = 300.0) -> None:
        from jason.l0_runtime import winjob
        log_dir = self.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log = open(log_dir / "voice-gpu.log", "ab")
        worker = Path(__file__).with_name("qwen_worker.py")
        cmd = [str(self.info["python"]), str(worker), "--model", str(self.info["dir"]), "--port", str(self.port),
               "--min-free-mb", str(self.min_free_mb)]
        flags = 0x08000000 if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(cmd, stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=str(self.root), creationflags=flags)
        self._job = winjob.make_job()
        winjob.assign(self._job, self.proc)
        t0 = time.monotonic()
        while time.monotonic() - t0 < wait_s:
            code = self.proc.poll()
            if code is not None:
                raise RuntimeError(EXIT_REASONS.get(code, f"the voice worker stopped (exit {code})")
                                   + f"; see data/logs/voice-gpu.log")
            h = self.health()
            if h:
                self.rate = int(h.get("rate", 24000))
                return
            time.sleep(1.0)
        self.stop()
        raise RuntimeError("the GPU voice took too long to load")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._log:
            self._log.close()
            self._log = None

    @property
    def healthy(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.failures < 3

    def health(self) -> dict | None:
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
            c.request("GET", "/health")
            r = c.getresponse()
            return json.loads(r.read()) if r.status == 200 else None
        except (OSError, ValueError):
            return None

    # ------------------------------------------------------------ speech
    @staticmethod
    def seed_for(description: str) -> int:
        """The same description always gets the same seed, so the voice stays the same person line to line."""
        return zlib.crc32(description.strip().lower().encode("utf-8")) & 0x7FFFFFFF

    def synth(self, text: str, instruct: str, speed: float = 1.0, *, voice: str | None = None) -> list[float]:
        voice = voice or instruct.split(" Delivery:")[0]
        body = json.dumps({"text": text, "instruct": instruct, "language": "English",
                           "seed": self.seed_for(voice)}).encode()
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            c.request("POST", "/synth", body=body, headers={"Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read()
            if r.status != 200:
                raise RuntimeError(json.loads(data or b"{}").get("error", f"HTTP {r.status}"))
            self.rate = int(r.getheader("X-Sample-Rate") or self.rate)
        except Exception:
            self.failures += 1
            raise
        self.failures = 0
        a = array.array("f")
        a.frombytes(data[: len(data) // 4 * 4])
        if sys.byteorder == "big":
            a.byteswap()
        return a.tolist()
