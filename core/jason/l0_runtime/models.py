"""L0 model runtime (ADR-0004, ADR-0009): local llama-server adapter + process supervisor.

- LlamaCppProvider talks to a llama-server child process on 127.0.0.1 over its OpenAI-compatible
  HTTP API. Streaming, JSON-schema-constrained output, and timing come back in one ModelResult.
- ModelSupervisor reads models/installed.toml (written by the installer), starts one llama-server
  per role (brain on the GPU, router/critic on the CPU), waits for health, restarts on failure,
  and reports everything as runtime.model.* events.

Stdlib only: http.client to loopback, subprocess for the servers.
"""
from __future__ import annotations

import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator


class ModelUnavailable(RuntimeError):
    pass


@dataclass
class ModelResult:
    text: str = ""
    reasoning: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    ttft_ms: float | None = None
    duration_ms: float = 0.0
    finish_reason: str = ""
    model: str = ""
    provider: str = "local.llamacpp"
    params: dict = field(default_factory=dict)


class LlamaCppProvider:
    """One llama-server instance. `stream()` yields text deltas; the result object fills in as it goes."""

    def __init__(self, name: str, port: int, model_label: str, host: str = "127.0.0.1", timeout_s: float = 180.0):
        self.name, self.port, self.model_label, self.host, self.timeout_s = name, port, model_label, host, timeout_s

    # ------------------------------------------------------------------ health
    def health(self) -> bool:
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=2.0)
            conn.request("GET", "/health")
            r = conn.getresponse()
            body = r.read()
            conn.close()
            return r.status == 200 and b"ok" in body.lower()
        except OSError:
            return False

    # ------------------------------------------------------------------ calls
    def _body(self, messages: list[dict], *, max_tokens: int, temperature: float, json_schema: dict | None,
              stream: bool, stop: list[str] | None, thinking: bool) -> dict:
        body = {
            "model": self.model_label, "messages": messages, "stream": stream,
            "max_tokens": max_tokens, "temperature": temperature, "top_p": 0.9,
            "cache_prompt": True,                                   # keep the static prompt prefix warm
            "chat_template_kwargs": {"enable_thinking": thinking},  # Qwen3-style thinking toggle; ignored by others
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
            body["timings_per_token"] = False
        if stop:
            body["stop"] = stop
        if json_schema is not None:
            body["response_format"] = {"type": "json_object", "schema": json_schema}
        return body

    def stream(self, messages: list[dict], result: ModelResult, *, max_tokens: int = 512, temperature: float = 0.5,
               json_schema: dict | None = None, stop: list[str] | None = None, thinking: bool = False,
               cancel: threading.Event | None = None) -> Iterator[str]:
        body = self._body(messages, max_tokens=max_tokens, temperature=temperature, json_schema=json_schema,
                          stream=True, stop=stop, thinking=thinking)
        result.model, result.params = self.model_label, {"temperature": temperature, "max_tokens": max_tokens,
                                                         "json": json_schema is not None, "thinking": thinking}
        t0 = time.perf_counter()
        think = ThinkFilter()
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout_s)
            conn.request("POST", "/v1/chat/completions", body=json.dumps(body),
                         headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
            resp = conn.getresponse()
        except OSError as exc:
            raise ModelUnavailable(f"{self.name}: can't reach llama-server on port {self.port} ({exc})") from exc
        if resp.status != 200:
            detail = resp.read()[:300].decode("utf-8", "replace")
            conn.close()
            raise ModelUnavailable(f"{self.name}: llama-server returned {resp.status}: {detail}")
        try:
            while True:
                if cancel is not None and cancel.is_set():
                    result.finish_reason = "cancelled"
                    break
                line = resp.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning_content"):
                        result.reasoning += delta["reasoning_content"]
                    piece = delta.get("content")
                    if piece:
                        result.text += piece
                        visible, hidden = think.feed(piece)
                        result.reasoning += hidden
                        if visible:
                            if result.ttft_ms is None:
                                result.ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                            yield visible
                    if choice.get("finish_reason"):
                        result.finish_reason = choice["finish_reason"]
                usage = chunk.get("usage")
                if usage:
                    result.input_tokens = int(usage.get("prompt_tokens", 0))
                    result.output_tokens = int(usage.get("completion_tokens", 0))
                timings = chunk.get("timings")
                if timings:
                    result.cached_tokens = int(timings.get("cache_n", 0) or 0)
        finally:
            conn.close()
            result.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
            result.text = strip_think(result.text)

    def complete(self, messages: list[dict], **kw) -> ModelResult:
        result = ModelResult()
        for _ in self.stream(messages, result, **kw):
            pass
        return result


def strip_think(text: str) -> str:
    """Models with a thinking mode can leak <think>…</think>; the answer is what follows it."""
    if "</think>" in text:
        return text.split("</think>", 1)[1].lstrip()
    if text.lstrip().startswith("<think>"):
        return ""  # never finished thinking: there is no answer text
    return text


class ThinkFilter:
    """Streaming version of strip_think: tags may arrive split across chunks."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False
        self.started = False

    def feed(self, piece: str) -> tuple[str, str]:
        self.buf += piece
        visible, hidden = "", ""
        while True:
            if self.inside:
                i = self.buf.find(self.CLOSE)
                if i < 0:
                    keep = len(self.CLOSE) - 1
                    hidden += self.buf[:-keep] if len(self.buf) > keep else ""
                    self.buf = self.buf[-keep:] if len(self.buf) > keep else self.buf
                    return visible, hidden
                hidden += self.buf[:i]
                self.buf = self.buf[i + len(self.CLOSE):].lstrip("\n")
                self.inside = False
                continue
            if not self.started:
                stripped = self.buf.lstrip()
                if len(stripped) < len(self.OPEN) and self.OPEN.startswith(stripped):
                    return visible, hidden  # might be the start of <think>; wait
                self.started = True
                if stripped.startswith(self.OPEN):
                    self.buf = stripped[len(self.OPEN):]
                    self.inside = True
                    continue
            visible += self.buf
            self.buf = ""
            return visible, hidden


def parse_json(text: str) -> dict | None:
    """Best-effort JSON extraction (the server constrains output, but be forgiving)."""
    text = strip_think(text).strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


# ====================================================================== supervisor
@dataclass
class RoleSpec:
    role: str            # brain | router
    model_file: Path
    port: int
    gpu_layers: int      # 99 = all on GPU, 0 = CPU only
    context: int
    label: str
    threads: int | None = None
    kv_cache: str | None = None   # "q8_0" frees ~1.3 GB of VRAM for the GPU voice (ADR-0014)


class ModelSupervisor:
    """Starts and watches llama-server processes. Emits runtime.model.* events through `publish`."""

    def __init__(self, root: Path, publish: Callable[..., None], log_dir: Path):
        self.root = Path(root)
        self.publish = publish
        self.log_dir = Path(log_dir)
        self.installed_file = self.root / "models" / "installed.toml"
        self.server_exe: Path | None = None
        self.specs: dict[str, RoleSpec] = {}
        self.procs: dict[str, subprocess.Popen] = {}
        self.providers: dict[str, LlamaCppProvider] = {}
        self.status: dict[str, str] = {}
        self._stop = threading.Event()
        self._restarts: dict[str, int] = {}
        self._healthy_since: dict[str, float] = {}
        self._logs: dict[str, object] = {}
        from . import winjob
        self._winjob = winjob
        self._job = winjob.make_job()   # Windows: the model servers die with the core, however it exits

    # --------------------------------------------------------------- config
    def load_installed(self) -> bool:
        if not self.installed_file.exists():
            return False
        # utf-8-sig: Windows PowerShell 5 writes a byte-order mark that tomllib would reject
        data = tomllib.loads(self.installed_file.read_text(encoding="utf-8-sig"))
        exe = data.get("runtime", {}).get("llama_server")
        if not exe:
            return False
        self.server_exe = (self.root / exe).resolve()
        # Only the brain loads. The small router model is no longer used (ADR-0027: one path, no router call),
        # so installed.toml's [models.router] entry is ignored and its RAM stays free.
        for role, port, ngl, ctx in (("brain", 7350, 99, 16384),):
            m = data.get("models", {}).get(role)
            if not m:
                continue
            self.specs[role] = RoleSpec(role=role, model_file=(self.root / m["file"]).resolve(), port=int(m.get("port", port)),
                                        gpu_layers=int(m.get("gpu_layers", ngl)), context=int(m.get("context", ctx)),
                                        label=m.get("label", Path(m["file"]).stem), threads=m.get("threads"),
                                        kv_cache=m.get("kv_cache") if m.get("kv_cache") in ("q8_0", "q4_0", "f16") else None)
        return bool(self.server_exe and self.server_exe.exists() and "brain" in self.specs)

    def missing(self) -> list[str]:
        out = []
        if not self.installed_file.exists():
            return ["models/installed.toml (run install-jason.cmd, stage 2)"]
        if not self.server_exe or not self.server_exe.exists():
            out.append(f"llama-server ({self.server_exe})")
        for spec in self.specs.values():
            if not spec.model_file.exists():
                out.append(str(spec.model_file.relative_to(self.root)))
        if "brain" not in self.specs:
            out.append("brain model entry")
        return out

    # --------------------------------------------------------------- lifecycle
    def _cmd(self, spec: RoleSpec) -> list[str]:
        exe = [sys.executable, str(self.server_exe)] if self.server_exe.suffix == ".py" else [str(self.server_exe)]  # .py: tests
        cmd = [*exe, "-m", str(spec.model_file), "--host", "127.0.0.1", "--port", str(spec.port),
               "-c", str(spec.context), "-ngl", str(spec.gpu_layers), "--jinja"]
        if spec.threads:
            cmd += ["-t", str(spec.threads)]
        if spec.kv_cache:
            cmd += ["-ctk", spec.kv_cache, "-ctv", spec.kv_cache, "-fa", "on"]   # quantized V cache needs flash attention
        return cmd

    def start_role(self, role: str, wait_s: float = 240.0) -> bool:
        spec = self.specs[role]
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._close_log(role)
        log = open(self.log_dir / f"llama-{role}.log", "ab")
        self._logs[role] = log
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        t0 = time.perf_counter()
        self.status[role] = "loading"
        self._kill_leftover(role)
        try:
            proc = subprocess.Popen(self._cmd(spec), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=str(self.server_exe.parent), creationflags=flags)
        except OSError as exc:
            self.status[role] = "failed"
            self.publish("runtime.model.unhealthy", {"role": role, "model": spec.label, "reason": f"couldn't start: {exc}"},
                         level="error")
            return False
        self.procs[role] = proc
        self._winjob.assign(self._job, proc)
        try:
            (self.log_dir / f"llama-{role}.pid").write_text(str(proc.pid), encoding="ascii")
        except OSError:
            pass
        provider = LlamaCppProvider(role, spec.port, spec.label)
        while time.perf_counter() - t0 < wait_s and not self._stop.is_set():
            if proc.poll() is not None:
                break
            if provider.health():
                self.providers[role] = provider
                self.status[role] = "ready"
                self._healthy_since[role] = time.monotonic()
                self.publish("runtime.model.loaded", {
                    "role": role, "model": spec.label, "file": str(spec.model_file.relative_to(self.root)),
                    "bytes": spec.model_file.stat().st_size, "device": "gpu" if spec.gpu_layers else "cpu",
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1), "port": spec.port})
                return True
            time.sleep(0.5)
        self.status[role] = "failed"
        tail = self._log_tail(role)
        self.publish("runtime.model.unhealthy", {"role": role, "model": spec.label,
                                                 "reason": f"didn't become healthy (exit={proc.poll()}): {tail}"}, level="error")
        return False

    def _kill_leftover(self, role: str) -> None:
        """A model server left over from a run that didn't shut down cleanly holds the port and the GPU.
        Stop it, but only if that pid is still a llama-server (pids get reused)."""
        pidfile = self.log_dir / f"llama-{role}.pid"
        try:
            pid = int(pidfile.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return
        name = Path(str(self.server_exe)).name if self.server_exe else "llama-server"
        if name.endswith(".py"):  # tests: a Python stand-in, which Windows lists by its interpreter's name
            name = Path(sys.executable).name
        if pid != os.getpid() and self._winjob.process_matches(pid, name):
            try:
                os.kill(pid, signal.SIGTERM)
                self.publish("runtime.model.restarted", {"role": role, "model": self.specs[role].label, "attempt": 0,
                                                         "reason": f"stopped a leftover model server (pid {pid})"},
                             level="warn")
                time.sleep(1.0)
            except OSError:
                pass
        try:
            pidfile.unlink()
        except OSError:
            pass

    def _log_tail(self, role: str) -> str:
        try:
            data = (self.log_dir / f"llama-{role}.log").read_bytes()[-600:]
            return data.decode("utf-8", "replace").strip().splitlines()[-1][:200]
        except (OSError, IndexError):
            return ""

    def start_all(self) -> dict[str, bool]:
        results = {}
        # every loaded role starts in parallel (only the brain since ADR-0027)
        threads = []
        for role in self.specs:
            t = threading.Thread(target=lambda r=role: results.__setitem__(r, self.start_role(r)), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        threading.Thread(target=self._watch, name="ModelWatch", daemon=True).start()
        return results

    MAX_RESTARTS = 3
    STABLE_S = 600.0   # this long healthy and the restart count starts over

    def _watch(self, interval_s: float = 5.0) -> None:
        while not self._stop.wait(interval_s):
            self.watch_once()

    def watch_once(self) -> None:
        """One supervision pass (ADR-0013 §6): restart a dead or unresponsive server; after MAX_RESTARTS in a row,
        report it failed once and stop watching it, instead of re-reporting it every pass forever."""
        for role, proc in list(self.procs.items()):
            if self._stop.is_set():
                return
            dead = proc.poll() is not None
            provider = self.providers.get(role)
            if not dead and self.status.get(role) == "ready" and provider is not None and provider.health():
                if time.monotonic() - self._healthy_since.get(role, time.monotonic()) > self.STABLE_S:
                    self._restarts[role] = 0
                continue
            if not dead and self.status.get(role) in ("loading", "restarting"):
                continue  # still loading
            n = self._restarts.get(role, 0) + 1
            self._restarts[role] = n
            reason = "process exited" if dead else "health check failed"
            if n > self.MAX_RESTARTS:
                self.status[role] = "failed"
                self.procs.pop(role, None)
                self.providers.pop(role, None)
                if not dead:
                    proc.terminate()
                self.publish("runtime.model.unhealthy", {"role": role, "model": self.specs[role].label,
                                                         "reason": f"{reason}; gave up after {self.MAX_RESTARTS} restarts "
                                                                   "(restart Truly to try again)"}, level="error")
                continue
            self.status[role] = "restarting"
            self.publish("runtime.model.unhealthy", {"role": role, "model": self.specs[role].label, "reason": reason},
                         level="warn")
            if not dead:
                proc.terminate()
            self.publish("runtime.model.restarted", {"role": role, "model": self.specs[role].label, "attempt": n})
            self.start_role(role)

    def _close_log(self, role: str) -> None:
        fh = self._logs.pop(role, None)
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def provider(self, role: str) -> LlamaCppProvider | None:
        p = self.providers.get(role)
        if p is None and role == "router":
            return self.providers.get("brain")  # fall back to the brain if there's no router model
        return p

    def stop(self) -> None:
        self._stop.set()
        for proc in self.procs.values():
            if proc.poll() is None:
                proc.terminate()
        for proc in self.procs.values():
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for role in list(self.procs):
            try:
                (self.log_dir / f"llama-{role}.pid").unlink()
            except OSError:
                pass
        for role in list(self._logs):
            self._close_log(role)
