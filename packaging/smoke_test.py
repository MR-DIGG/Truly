"""Start-up test for a built Truly.exe (run by the build on Windows).

Puts the exe alone in an empty folder (like a fresh install with no models), then checks that:
  1. --selfcheck passes (bundled code and assets are where the code looks for them; the voice library loads
     if a runtime/pylib was placed next to the exe);
  2. a normal start writes the default config, boots the core (fake brain, since there are no models),
     serves the dashboard and the chat channel, and logs runtime.boot.completed;
  3. --stop shuts everything down cleanly, dashboard included.

    python packaging/smoke_test.py dist/Truly.exe [--pylib <folder with sherpa_onnx>]
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def get(port: int, path: str) -> tuple[int, bytes]:
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.read()
    except OSError:
        return 0, b""


def wait_for(fn, timeout: float, what: str):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(0.5)
    raise SystemExit(f"FAILED: {what} (waited {timeout:.0f} s)")


def main() -> int:
    exe = Path(sys.argv[1]).resolve()
    pylib = Path(sys.argv[sys.argv.index("--pylib") + 1]).resolve() if "--pylib" in sys.argv else None
    app = Path(tempfile.mkdtemp(prefix="truly-smoke-"))
    shutil.copy2(exe, app / "Truly.exe")
    if pylib:
        shutil.copytree(pylib, app / "runtime" / "pylib")
    env = dict(os.environ, TRULY_NO_BROWSER="1")
    env.pop("JASON_ROOT", None)

    print("== selfcheck", flush=True)
    r = subprocess.run([str(app / "Truly.exe"), "--selfcheck"], cwd=app, env=env, capture_output=True, text=True,
                       timeout=180)
    print(r.stdout, r.stderr, flush=True)
    if r.returncode != 0:
        raise SystemExit("FAILED: selfcheck")
    if pylib and "ok  voice library" not in r.stdout:
        raise SystemExit("FAILED: voice library didn't load inside the exe")

    print("== start", flush=True)
    log = open(app / "console.txt", "w+", encoding="utf-8", errors="replace")
    proc = subprocess.Popen([str(app / "Truly.exe")], cwd=str(Path.home()), env=env, stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        wait_for(lambda: proc.poll() is None and get(7341, "/api/status")[0] == 200, 120, "dashboard answers")
        wait_for(lambda: get(7342, "/v1/status")[0] == 200, 60, "chat channel answers")
        status, body = get(7341, "/")
        assert status == 200 and b"<title>" in body, "dashboard page"
        status, body = get(7341, "/js/main.js")
        assert status == 200 and len(body) > 1000, "dashboard script"
        st = json.loads(get(7342, "/v1/status")[1])
        print("core status:", json.dumps(st)[:400], flush=True)
        assert st.get("brain") == "fake", f"expected the fake brain with no models, got {st.get('brain')}"
        for rel in ("config/jason.toml", "config/policy.toml", "persona/living.md"):
            assert (app / rel).exists(), f"default {rel} not written"

        def booted():
            for f in (app / "data" / "eventlog").glob("*.ndjson"):
                if '"runtime.boot.completed"' in f.read_text(encoding="utf-8", errors="replace"):
                    return True
            return False
        wait_for(booted, 30, "runtime.boot.completed in the event log")
        print("== stop", flush=True)
        subprocess.run([str(app / "Truly.exe"), "--stop"], cwd=app, env=env, timeout=60, check=True)
        code = proc.wait(timeout=60)
        assert code == 0, f"exit code {code}"
        wait_for(lambda: get(7341, "/api/status")[0] == 0, 20, "dashboard closes after stop")
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        raise
    finally:
        log.seek(0)
        print("---- console ----\n" + log.read(), flush=True)
        obs = app / "data" / "logs" / "observe.log"
        if obs.exists():
            print("---- observe.log ----\n" + obs.read_text(encoding="utf-8", errors="replace")[-3000:], flush=True)
    relaunched(app, env)
    print("PASSED: Truly.exe starts, serves the dashboard and chat, and stops cleanly; also after a double-click relaunch.")
    return 0


def relaunched(app: Path, env: dict) -> None:
    """A double-click relaunches Truly.exe without a console and exits (ADR-0019). The relaunched copy must keep
    working after the first copy is gone: 1.0.15 lost its unpacked files and failed on "No module named '_sqlite3'"."""
    print("== start as after a double-click (relaunch)", flush=True)
    r = subprocess.run([str(app / "Truly.exe")], cwd=str(Path.home()), env=dict(env, TRULY_RELAUNCH="1"),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"launcher exit code {r.returncode}: {r.stdout} {r.stderr}"
    time.sleep(5)                       # the first copy is gone and its unpacked files with it
    try:
        wait_for(lambda: get(7341, "/api/status")[0] == 200, 120, "dashboard answers after relaunch")
        wait_for(lambda: get(7342, "/v1/status")[0] == 200, 60, "chat channel answers after relaunch")

        def booted_again():
            n = 0
            for f in (app / "data" / "eventlog").glob("*.ndjson"):
                n += f.read_text(encoding="utf-8", errors="replace").count('"runtime.boot.completed"')
            return n >= 2
        wait_for(booted_again, 60, "second runtime.boot.completed (memory and all) after relaunch")
        print("== stop", flush=True)
        subprocess.run([str(app / "Truly.exe"), "--stop"], cwd=app, env=env, timeout=60, check=True)
        wait_for(lambda: get(7341, "/api/status")[0] == 0, 40, "dashboard closes after stop")
    finally:
        log = app / "data" / "logs" / "truly.log"
        if log.exists():
            print("---- truly.log ----\n" + log.read_text(encoding="utf-8", errors="replace")[-3000:], flush=True)


if __name__ == "__main__":
    sys.exit(main())
