"""Truly.exe — the one-file launcher for Truly (formerly Jason) (built by packaging/truly.spec).

Double-click Truly.exe and it does what start-jason.cmd used to do:
  - starts the dashboard backend (L6) as a second, windowless copy of itself;
  - opens Truly's own window (ADR-0019; the web browser only if this PC has no window engine);
  - runs the core (L0-L5, L7) in the background, with her icon in the tray (ADR-0023). Closing the window hides
    it; "Exit Truly" in the tray menu (or the window's Stop button) stops her.
Started from a terminal, it keeps printing there and Ctrl+C stops it too.

Everything it reads and writes lives in the folder Truly.exe sits in (ADR-0009): config/, persona/, models/,
runtime/, data/, workspace/. The program code itself is inside the exe. On first run it writes the default
config and persona files if they're missing; it never overwrites one that exists.

    Truly.exe              start Truly (the normal double-click); opens her window, or only the tray icon if
                           "Start Truly in the tray" is ticked. If she's already running, shows her window.
    Truly.exe --tray       start Truly with only the tray icon (no window until you click it)
    Truly.exe --chat       talk to a running Jason from this terminal
    Truly.exe --stop       clean stop of a running Jason
    Truly.exe --kill       emergency stop (L7 kill switch; the dashboard stays open)
    Truly.exe --window     open another Truly window on a running Truly
    Truly.exe --selfcheck  check the exe and this folder, then exit (used by the build's start-up test)
    Truly.exe --version
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
HERE = Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HERE.parent))          # where the bundled code and assets are
ROOT = Path(sys.executable).resolve().parent if FROZEN else HERE.parent   # the app folder

if not FROZEN:  # running from source: python packaging/truly_main.py
    for sub in ("core", "observe"):
        if str(HERE.parent / sub) not in sys.path:
            sys.path.insert(0, str(HERE.parent / sub))

os.environ["JASON_ROOT"] = str(ROOT)
os.environ.setdefault("PYTHONUTF8", "1")

DEFAULTS = {  # app-folder file -> bundled default (source layout paths when not frozen)
    "config/jason.toml": "defaults/config/jason.toml" if FROZEN else "config/jason.toml",
    "config/policy.toml": "defaults/config/policy.toml" if FROZEN else "config/policy.toml",
    "persona/living.md": "defaults/persona/living.md" if FROZEN else "persona/living.md",
}


def version() -> str:
    try:
        from truly_version import VERSION  # written by the build
        return VERSION
    except ImportError:
        return "dev"


def say(msg: str) -> None:
    print(msg, flush=True)


def _toml_version(path: Path) -> int:
    import tomllib
    try:
        return int(tomllib.loads(path.read_text(encoding="utf-8")).get("version", 0))
    except (OSError, ValueError):
        return 0


def seed_defaults() -> list[str]:
    """Write missing defaults. A policy.toml older than the bundled one is replaced (its rules changed shape,
    ADR-0017); the old file is moved to old-source/config-backups/, never deleted."""
    written = []
    for rel, src in DEFAULTS.items():
        dest, source = ROOT / rel, BUNDLE / src
        if not source.exists():
            continue
        if dest.exists() and rel == "config/policy.toml" and _toml_version(dest) < _toml_version(source):
            keep = ROOT / "old-source" / "config-backups" / f"policy-v{_toml_version(dest)}.toml"
            keep.parent.mkdir(parents=True, exist_ok=True)
            n = 1
            while keep.exists():
                n += 1
                keep = keep.with_name(f"policy-v{_toml_version(dest)}-{n}.toml")
            shutil.move(str(dest), str(keep))
            written.append(f"{rel} (the old one is in old-source/config-backups)")
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
            if rel not in " ".join(written):
                written.append(rel)
    return written


def self_cmd(*args: str) -> list[str]:
    return [sys.executable, *args] if FROZEN else [sys.executable, str(Path(__file__).resolve()), *args]


def observe_port() -> int:
    from jason.l0_runtime.config import load
    return load().observe_port


def already_running(port: int) -> bool:
    import http.client
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        conn.request("GET", "/api/status")
        ok = conn.getresponse().status == 200
        conn.close()
        return ok
    except OSError:
        return False


def set_title(title: str) -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(title)
        except Exception:  # noqa: BLE001  (cosmetic only)
            pass


NO_WINDOW = 0x08000000          # CREATE_NO_WINDOW
DETACHED = 0x00000008           # DETACHED_PROCESS


def owns_console() -> bool:
    """True when Truly.exe was double-clicked (its console exists only for it), False when run from a terminal."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        buf = (ctypes.c_uint32 * 8)()
        n = ctypes.windll.kernel32.GetConsoleProcessList(buf, 8)
        return 0 < n <= (2 if FROZEN else 1)     # the one-file exe's bootloader shares the console with us
    except Exception:  # noqa: BLE001
        return False


def relaunch_windowless(extra: tuple[str, ...] = ()) -> int:
    """Double-click: start the real Truly without a console box, and let this console close at once."""
    logs = ROOT / "data" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    out = open(logs / "truly.log", "ab")
    # This process exits right away, and a one-file exe deletes its unpacked files when it exits. Without
    # PYINSTALLER_RESET_ENVIRONMENT the child would reuse (and lose) them: "No module named '_sqlite3'" (1.0.15).
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    env.pop("TRULY_RELAUNCH", None)
    subprocess.Popen(self_cmd("--run", *extra), cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                     env=env, creationflags=(NO_WINDOW | 0x00000200) if os.name == "nt" else 0)  # + NEW_PROCESS_GROUP
    return 0


class Window:
    """Truly's window process (packaging/truly_window.py). Closing it stops Truly; no engine means the browser."""

    def __init__(self, port: int, job=None, stop_on_close: bool = True, hidden: bool = False):
        self.hidden = hidden
        self.stop_on_close = stop_on_close
        self.url = f"http://127.0.0.1:{port}/"
        self.proc: subprocess.Popen | None = None
        self.job = job
        self.closed_by_ian = False

    def open(self) -> None:
        if os.environ.get("TRULY_NO_BROWSER") == "1":
            return
        args = ("--window", self.url, "--hidden") if self.hidden else ("--window", self.url)
        logs = ROOT / "data" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        log = open(logs / "window.log", "ab")          # tray or window problems end up here, not nowhere
        self.proc = subprocess.Popen(self_cmd(*args), cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=NO_WINDOW if os.name == "nt" else 0)
        if self.job is not None:
            from jason.l0_runtime import winjob
            winjob.assign(self.job, self.proc)
        import threading
        threading.Thread(target=self._watch, name="window", daemon=True).start()

    def _watch(self) -> None:
        from truly_window import NO_WINDOW as NO_ENGINE
        code = self.proc.wait()
        if code == NO_ENGINE:
            import webbrowser
            say("No window engine on this PC; opening the dashboard in the browser instead.")
            webbrowser.open(self.url)
            return
        self.closed_by_ian = True
        if not self.stop_on_close:
            return
        stop = ROOT / "data" / "STOP"
        if not (ROOT / "data" / "KILL").exists():
            stop.parent.mkdir(parents=True, exist_ok=True)
            stop.write_text("window closed", encoding="utf-8")   # the core's normal clean stop (host.py)

    def linger(self) -> None:
        """After a crash or an emergency stop, keep the window up until Ian closes it."""
        if self.proc is not None and self.proc.poll() is None:
            say("The window stays open so you can see what was happening. Close it when you're done.")
            ask_running_window_to_show(2.0)      # it may have been hidden in the tray
            self.proc.wait()
        elif self.proc is None or self.proc.returncode == 3:
            wait_for_enter()


def window_cmd(argv: list[str]) -> int:
    from truly_window import run
    hidden = "--hidden" in argv
    argv = [a for a in argv if a != "--hidden"]
    url = argv[0] if argv else f"http://127.0.0.1:{observe_port()}/"
    return run(url, ROOT, hidden=hidden)


def start_hidden(tray_flag: bool) -> bool:
    """ADR-0023: tray only when asked (--tray) or when Ian ticked "Start Truly in the tray"."""
    if tray_flag:
        return True
    from jason.l0_runtime.appsettings import for_root
    return for_root(ROOT).get("start_in") == "tray"


def ask_running_window_to_show(timeout: float = 4.0) -> bool:
    """The running Truly's window process checks for data/SHOW every second and shows itself."""
    show = ROOT / "data" / "SHOW"
    show.parent.mkdir(parents=True, exist_ok=True)
    show.write_text("Truly.exe", encoding="utf-8")
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if not show.exists():
            return True
        time.sleep(0.2)
    try:
        show.unlink()
    except OSError:
        pass
    return False


def start(windowless: bool = False, tray: bool = False) -> int:
    forced = os.environ.get("TRULY_RELAUNCH") == "1"      # the build's start-up test takes this path too
    if not windowless and (forced or (owns_console() and os.environ.get("TRULY_NO_BROWSER") != "1")):
        return relaunch_windowless(("--tray",) if tray else ())
    set_title("Truly")
    say(f"Truly {version()}  -  folder: {ROOT}")
    for rel in seed_defaults():
        say(f"  wrote default {rel}")
    port = observe_port()
    if already_running(port):
        say("Truly is already running. Opening her window.")
        if os.environ.get("TRULY_NO_BROWSER") != "1" and ask_running_window_to_show():
            return 0
        extra = Window(port, stop_on_close=False)
        extra.open()
        if extra.proc is not None:
            extra.proc.wait()
            time.sleep(0.5)          # let the watcher open the browser if there was no window engine
        return 0

    from jason.l0_runtime import winjob
    logs = ROOT / "data" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    obs_log = open(logs / "observe.log", "ab")
    flags = NO_WINDOW if os.name == "nt" else 0
    observe = subprocess.Popen(self_cmd("--observe"), cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=obs_log,
                               stderr=subprocess.STDOUT, creationflags=flags)
    job = winjob.make_job()          # kill-on-close: the dashboard and the window never outlive Truly
    winjob.assign(job, observe)
    window = Window(port, job, hidden=start_hidden(tray))
    window.open()

    from jason.l0_runtime.host import Host
    kill = ROOT / "data" / "KILL"
    code = 0
    try:
        host = Host().boot()
        say(f"Truly is running (brain: {host.brain_mode}). Dashboard: http://127.0.0.1:{port}/")
        say("To stop: \"Exit Truly\" in the tray icon's menu, the window's Stop button, or Ctrl+C here.")
        host.run_until_stopped()
    except Exception:  # noqa: BLE001
        code = 1
        text = traceback.format_exc()
        (logs / "truly-crash.log").open("a", encoding="utf-8").write(time.strftime("%Y-%m-%d %H:%M:%S\n") + text + "\n")
        say(text)
        say("Truly stopped because of an error (saved in data/logs/truly-crash.log).")
        window.linger()
    else:
        if kill.exists():
            say("Emergency stop.")
            window.linger()
    finally:
        if observe.poll() is None:
            observe.terminate()
            try:
                observe.wait(timeout=5)
            except subprocess.TimeoutExpired:
                observe.kill()
        winjob.close(job) if job is not None else None
        obs_log.close()
    say("Truly stopped.")
    return code


def wait_for_enter() -> None:
    if not sys.stdin or not sys.stdin.isatty():
        return
    try:
        input("Press Enter to close. ")
    except (EOFError, KeyboardInterrupt):
        pass


def sentinel(name: str) -> int:
    data = ROOT / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / name).write_text("Truly.exe", encoding="utf-8")
    say("Emergency stop sent." if name == "KILL" else "Stop sent. Truly will close in a moment.")
    return 0


def selfcheck() -> int:
    """Checks that everything inside the exe is where the code expects it, and that this folder works."""
    problems: list[str] = []
    say(f"Truly {version()} on Python {sys.version.split()[0]}")
    say(f"app folder: {ROOT}")
    import jason.l3_brain as brain
    import jason_observe.api as api
    from jason.l0_runtime.config import load
    from jason.l5_expression.persona import core_persona
    from jason.voice import qwen
    checks = {
        "brain prompts": brain.PROMPTS / "base.md",
        "dashboard": api.STATIC / "index.html",
        "dashboard script": api.STATIC / "js" / "main.js",
        "GPU voice worker": Path(qwen.__file__).with_name("qwen_worker.py"),
    }
    if FROZEN:                                # the tray icons (ADR-0023)
        checks["tray icon"] = BUNDLE / "assets" / "truly.ico"
        checks["tray icon (mic on)"] = BUNDLE / "assets" / "truly-listening.ico"
    for label, path in checks.items():
        ok = path.exists()
        say(f"  {'ok ' if ok else 'BAD'} {label}: {path}")
        if not ok:
            problems.append(label)
    if os.name == "nt":                       # Truly's window (ADR-0019)
        try:
            import webview  # noqa: F401
            import clr  # noqa: F401  (pythonnet: how the window reaches WebView2)
            say("  ok  window engine")
        except Exception as exc:  # noqa: BLE001
            problems.append("window engine")
            say(f"  BAD window engine: {exc}")
    if not core_persona(ROOT):
        problems.append("core persona")
        say("  BAD core persona (voice-contract.md §1a) is empty")
    else:
        say("  ok  core persona")
    cfg = load()
    if cfg.root != ROOT:
        problems.append("app folder")
        say(f"  BAD config root is {cfg.root}")
    else:
        say(f"  ok  config ({', '.join(cfg.sources)})")
    if (ROOT / "runtime" / "pylib" / "sherpa_onnx").is_dir():
        try:
            from jason.voice import load_sherpa
            mod = load_sherpa(ROOT)
            say(f"  ok  voice library {getattr(mod, '__version__', '')}".rstrip())
        except Exception as exc:  # noqa: BLE001
            problems.append("voice library")
            say(f"  BAD voice library: {exc}")
    else:
        say("  --  voice library not installed in this folder (skipped)")
    say("All good." if not problems else "Problems: " + ", ".join(problems))
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "--observe":
        from jason_observe.__main__ import main as observe_main
        sys.argv = ["jason_observe", *argv[1:]]
        observe_main()
        return 0
    if cmd == "--chat":
        from jason.chat import main as chat_main
        sys.argv = ["jason.chat", *argv[1:]]
        return chat_main() or 0
    if cmd == "--window":
        return window_cmd(argv[1:])
    if cmd == "--run":
        return start(windowless=True, tray="--tray" in argv[1:])
    if cmd == "--tray":
        return start(tray=True)
    if cmd == "--stop":
        return sentinel("STOP")
    if cmd == "--kill":
        return sentinel("KILL")
    if cmd == "--selfcheck":
        return selfcheck()
    if cmd == "--version":
        say(version())
        return 0
    if cmd in ("-h", "--help", "/?"):
        say(__doc__)
        return 0
    return start()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
