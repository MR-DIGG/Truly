"""Parent side of proc.run_script (ADR-0011 §4): scratch folder, Windows Job Object, time limit, output cap."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from jason.l0_runtime import winjob
from jason.l4_action import ToolCtx, ToolError
from jason.l7_governance import expand_pattern
from jason.l4_action.drives import network_drives

BOOT = Path(__file__).with_name("sandbox_boot.py")
BLOCK_MARK = "JASON-SANDBOX-BLOCKED: "


def python_exe(root: Path) -> str:
    """Jason's portable Python on Windows (ADR-0009); whatever runs the core otherwise (tests)."""
    portable = Path(root) / "runtime" / "python" / "python.exe"
    if os.name == "nt" and portable.exists():
        return str(portable)
    if getattr(sys, "frozen", False):  # inside Truly.exe, sys.executable is Truly.exe itself, not a Python
        raise ToolError("scripts need Truly's portable Python in runtime/python; run install-jason.cmd")
    return sys.executable


def run_sandboxed(code: str, ctx: ToolCtx, timeout_s=None) -> tuple[str, str]:
    cfg = ctx.gov.policy.get("sandbox", {})
    limit = float(cfg.get("max_timeout_s", 120))
    timeout = min(limit, max(1.0, float(timeout_s or cfg.get("timeout_s", 20))))
    max_out = int(cfg.get("max_output_chars", 20000))
    mem_mb = int(cfg.get("memory_mb", 1024))
    if len(code) > 100_000:
        raise ToolError("that script is over 100,000 characters")

    scratch = ctx.root / "workspace" / "scripts" / f"{datetime.now():%Y-%m-%d-%H%M%S}-{ctx.tid[-6:].lower()}"
    scratch.mkdir(parents=True, exist_ok=True)
    script = scratch / "script.py"
    script.write_text(code, encoding="utf-8")
    run_dir = ctx.data_dir / "sandbox"
    run_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = run_dir / f"{ctx.tid}.json"
    paths = ctx.gov.policy.get("scopes", {}).get("paths", {})
    cfg_file.write_text(json.dumps({
        "scratch": str(scratch), "script": str(script),
        "read_allow": [expand_pattern(p, ctx.root) for p in paths.get("allow", []) + ctx.gov._paths("read")],
        "deny": [expand_pattern(p, ctx.root) for p in paths.get("deny", [])],
        "network_drives": network_drives(),   # mapped drives reach the network: refused (ADR-0017 §2)
    }), encoding="utf-8")

    env = {"PYTHONIOENCODING": "utf-8", "TEMP": str(scratch), "TMP": str(scratch), "TMPDIR": str(scratch)}
    for k in ("SYSTEMROOT", "SystemRoot", "WINDIR"):
        if k in os.environ:
            env[k] = os.environ[k]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    t0 = time.perf_counter()
    proc = subprocess.Popen([python_exe(ctx.root), "-I", "-X", "utf8", str(BOOT), str(cfg_file)], cwd=str(scratch),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                            creationflags=flags)
    job = winjob.make_job(max_processes=1, memory_mb=mem_mb)
    if job is not None and not winjob.assign(job, proc):
        winjob.close(job)
        job = None
    timed_out = False
    try:
        out, err = proc.communicate(input=b"go\n", timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        out, err = proc.communicate()
    finally:
        winjob.close(job)
        try:
            cfg_file.unlink()
        except OSError:
            pass
    secs = time.perf_counter() - t0
    stdout = out.decode("utf-8", errors="replace")
    stderr = err.decode("utf-8", errors="replace")
    blocked = [line[len(BLOCK_MARK):].strip() for line in stderr.splitlines() if line.startswith(BLOCK_MARK)]
    stderr = "\n".join(line for line in stderr.splitlines() if not line.startswith(BLOCK_MARK))
    made = sorted(str(p.relative_to(scratch)) for p in scratch.rglob("*") if p.is_file() and p.name != "script.py")
    files_note = (f"\nFiles it wrote (in {scratch}): " + ", ".join(made[:20])) if made else ""

    def cap(s: str) -> str:
        return s if len(s) <= max_out else s[:max_out] + f"\n…(cut at {max_out:,} characters)"

    if timed_out:
        raise ToolError(f"the script ran past {timeout:.0f} s and was stopped. Output so far:\n{cap(stdout)[-3000:]}")
    if blocked:
        raise ToolError("the sandbox blocked it: " + "; ".join(dict.fromkeys(blocked))[:500]
                        + (f"\n{cap(stderr)[-2000:]}" if stderr else ""))
    if proc.returncode != 0:
        tail = (stderr or stdout).strip()[-3000:]
        raise ToolError(f"the script failed (exit {proc.returncode}):\n{tail}")
    body = cap(stdout) or "(it printed nothing)"
    if stderr.strip():
        body += "\n[stderr]\n" + cap(stderr)[-2000:]
    return (f"Ran a script ({secs:.1f} s{', wrote ' + str(len(made)) + ' file' + ('s' if len(made) != 1 else '') if made else ''})",
            body + files_note)
