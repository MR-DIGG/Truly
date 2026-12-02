"""Qwen3-TTS VoiceDesign worker (ADR-0014). Runs in Jason's GPU Python (runtime/voicegpu), never in the core.

    python qwen_worker.py --model <dir> --port 7353 [--min-free-mb 4500]

Loopback HTTP, one request at a time:
    GET  /health                       {"state": "ready", "rate", "model", "device", "free_mb"}
    POST /synth {"text", "instruct", "language", "seed"}   → float32 little-endian samples, X-Sample-Rate header

Offline by construction: Hugging Face offline mode, and every socket that isn't loopback is refused.
Exit codes: 2 = no usable GPU, 3 = not enough free video memory, 4 = model failed to load.
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

_real_connect = socket.socket.connect


def _loopback_only(self, address):  # ADR-0009: this process never reaches the network
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, str) and host not in ("127.0.0.1", "localhost", "::1"):
        raise OSError(f"network access is disabled for Truly's voice worker ({host})")
    return _real_connect(self, address)


socket.socket.connect = _loopback_only


def log(msg: str) -> None:
    sys.stdout.write(time.strftime("%H:%M:%S ") + msg + "\n")
    sys.stdout.flush()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--port", type=int, default=7353)
    ap.add_argument("--min-free-mb", type=int, default=4500)
    ap.add_argument("--device", default="cuda:0")
    args = ap.parse_args()

    import torch
    if args.device.startswith("cuda") and not torch.cuda.is_available():
        log("no CUDA device available")
        return 2
    free_mb = 0
    if args.device.startswith("cuda"):
        free, total = torch.cuda.mem_get_info()
        free_mb = free // (1024 * 1024)
        log(f"GPU {torch.cuda.get_device_name(0)}: {free_mb} MB free of {total // (1024 * 1024)} MB")
        if free_mb < args.min_free_mb:
            log(f"not enough free video memory: {free_mb} MB, need {args.min_free_mb} MB")
            return 3
    try:
        from qwen_tts import Qwen3TTSModel
        t0 = time.time()
        model = Qwen3TTSModel.from_pretrained(args.model, device_map=args.device, dtype=torch.bfloat16,
                                              attn_implementation="sdpa")
        log(f"loaded {args.model} in {time.time() - t0:.1f} s")
        wavs, rate = model.generate_voice_design(text="Hello.", instruct="A calm adult voice.", language="English")
        log(f"warm-up done, {rate} Hz")
    except Exception as exc:  # noqa: BLE001
        log(f"model failed to load: {type(exc).__name__}: {exc}")
        return 4
    lock = threading.Lock()
    state = {"rate": int(rate), "model": os.path.basename(os.path.normpath(args.model)), "device": args.device}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path != "/health":
                return self._json({"error": "not found"}, 404)
            fm = torch.cuda.mem_get_info()[0] // (1024 * 1024) if args.device.startswith("cuda") else 0
            return self._json({"state": "ready", "free_mb": fm, **state})

        def do_POST(self):  # noqa: N802
            if self.path != "/synth":
                return self._json({"error": "not found"}, 404)
            n = min(int(self.headers.get("Content-Length") or 0), 64 * 1024)
            try:
                req = json.loads(self.rfile.read(n) or b"{}")
                text = str(req["text"])[:1000]
                instruct = str(req.get("instruct", ""))[:600]
                seed = int(req.get("seed", 0)) & 0x7FFFFFFF
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "bad request"}, 400)
            t0 = time.time()
            try:
                with lock, torch.inference_mode():
                    torch.manual_seed(seed)                 # same description + seed → the same voice each line
                    wavs, sr = model.generate_voice_design(text=text, instruct=instruct,
                                                           language=str(req.get("language", "English")),
                                                           temperature=float(req.get("temperature", 0.8)))
            except Exception as exc:  # noqa: BLE001
                log(f"synth failed: {type(exc).__name__}: {exc}")
                return self._json({"error": f"{type(exc).__name__}: {exc}"[:300]}, 500)
            import numpy as np
            audio = np.asarray(wavs[0], dtype="<f4").reshape(-1)
            body = audio.tobytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Sample-Rate", str(int(sr)))
            self.send_header("X-Synth-Ms", str(round((time.time() - t0) * 1000)))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", args.port), H)
    log(f"listening on 127.0.0.1:{args.port}")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
