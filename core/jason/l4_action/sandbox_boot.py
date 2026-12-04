"""Child side of proc.run_script (ADR-0011 §4). Runs as: python -I -X utf8 sandbox_boot.py <config.json>

Standard library only, and it imports nothing from Jason. Order matters:
  1. read the config and the script while nothing is restricted yet;
  2. wait for the parent to say "go" on stdin (by then it has put this process in a Windows Job Object:
     one process, capped memory, killed when the run ends);
  3. install an audit hook (it can't be removed once added) that refuses writes outside the scratch folder,
     reads outside the allowed folders, network, new processes, ctypes, sqlite, _winapi and the registry;
     its re-entrancy guard is per thread, so a second thread can't slip through while the first is being
     checked (ADR-0013 §2);
  4. run the script.
A refusal prints "JASON-SANDBOX-BLOCKED: <what>" to stderr and raises PermissionError inside the script.
"""
import fnmatch
import json
import os
import sys
import threading
import traceback

cfg_path = sys.argv[1]
with open(cfg_path, encoding="utf-8") as fh:
    CFG = json.load(fh)
with open(CFG["script"], encoding="utf-8") as fh:
    SOURCE = fh.read()
sys.dont_write_bytecode = True


def norm(p):
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    p = os.fspath(p)
    if p.replace("\\", "/").startswith("//"):
        block("network and device paths aren't allowed: " + p)   # before realpath, which would reach the network
    if len(p) > 1 and p[1] == ":" and p[0].upper() in NET_DRIVES:
        block("network drives aren't allowed: " + p)              # a mapped drive is the network under a letter
    if not os.path.isabs(p):
        p = os.path.join(os.getcwd(), p)
    return os.path.realpath(p).replace("\\", "/").lower().rstrip("/")


def norm_pat(p):
    return p.replace("\\", "/").lower()


NET_DRIVES = {d.upper() for d in CFG.get("network_drives", [])}
SCRATCH = norm(CFG["scratch"])
READ_ALLOW = [norm_pat(p) for p in CFG["read_allow"]]
DENY = [norm_pat(p) for p in CFG["deny"]]
LIBS = sorted({norm(p) for p in [sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__)]
               + [p for p in sys.path if p] + [os.path.dirname(os.path.abspath(__file__))]})


def under(p, folder):
    return p == folder or p.startswith(folder + "/")


def match_any(p, pats):
    return any(fnmatch.fnmatchcase(p, pat) or fnmatch.fnmatchcase(p + "/x", pat) for pat in pats)


def readable(p):
    if under(p, SCRATCH) or any(under(p, lib) for lib in LIBS):
        return True
    return match_any(p, READ_ALLOW) and not match_any(p, DENY)


WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
WRITE_EVENTS = {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.link", "os.symlink",
                "os.truncate", "os.utime", "os.chflags", "os.lchflags", "os.lchmod", "os.lchown", "os.replace",
                "shutil.rmtree", "shutil.move", "shutil.copyfile", "shutil.copymode", "shutil.copystat",
                "shutil.copytree", "shutil.chown", "shutil.make_archive", "shutil.unpack_archive"}
READ_EVENTS = {"os.listdir", "os.scandir", "glob.glob", "glob.glob/2", "os.chdir"}
BLOCKED_PREFIXES = ("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile",
                    "os.fork", "os.forkpty", "os.kill", "os.killpg", "ctypes.", "winreg.", "msvcrt.", "os.add_dll_directory",
                    "webbrowser.", "urllib.Request", "http.client.", "ftplib.", "smtplib.", "imaplib.", "poplib.",
                    "nntplib.", "telnetlib.", "_winapi.", "os.putenv", "os.unsetenv",
                    "sys._current_frames", "mmap.", "sqlite3.")
# sqlite opens and creates files (connect, ATTACH, VACUUM INTO) without the "open" audit event, so it's out entirely.
# _winapi stays importable (shutil and tempfile import it on Windows) but every audited call of it is refused:
# CreateJunction, CreateFile, CreateProcess, pipes.
BLOCKED_IMPORTS = {"ctypes", "_ctypes", "winreg", "_winreg", "sqlite3", "_sqlite3"}
_local = threading.local()   # re-entrancy guard, per thread: a shared flag let a racing thread skip every check


def block(msg):
    try:
        sys.__stderr__.write("JASON-SANDBOX-BLOCKED: " + msg + "\n")
        sys.__stderr__.flush()
    except Exception:  # noqa: BLE001
        pass
    raise PermissionError("Blocked by Truly's sandbox: " + msg)


def _paths(args):
    for a in args:
        if isinstance(a, (str, bytes, os.PathLike)):
            yield a


def hook(event, args):
    if getattr(_local, "busy", False):
        return
    _local.busy = True
    try:
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            if path is None or isinstance(path, int):
                return
            p = norm(path)
            write = bool(mode and any(c in str(mode) for c in "wax+")) or bool(isinstance(flags, int) and flags & WRITE_FLAGS)
            if write and not under(p, SCRATCH):
                block("tried to write outside its scratch folder: " + p)
            if not write and not readable(p):
                block("tried to read outside the allowed folders: " + p)
        elif event in WRITE_EVENTS:
            for a in _paths(args):
                p = norm(a)
                if not under(p, SCRATCH):
                    block(f"{event} outside its scratch folder: {p}")
        elif event in READ_EVENTS:
            for a in _paths(args):
                p = norm(a)
                if not readable(p):
                    block(f"{event} outside the allowed folders: {p}")
        elif event == "import":
            name = str(args[0]) if args else ""
            if name.split(".")[0] in BLOCKED_IMPORTS:
                block("import of " + name + " (direct system access) isn't allowed")
        elif event.startswith(BLOCKED_PREFIXES):
            block(event + " isn't allowed (no network, no other programs)")
    finally:
        _local.busy = False


sys.stdin.readline()          # parent: "go" (the Job Object is in place)
os.chdir(CFG["scratch"])
sys.addaudithook(hook)
del cfg_path, fh
code = compile(SOURCE, "script.py", "exec")
g = {"__name__": "__main__", "__file__": "script.py", "__builtins__": __builtins__}
del SOURCE, CFG
try:
    exec(code, g)
except SystemExit:
    raise
except BaseException as exc:  # noqa: BLE001  (show the script's frames, not this bootstrap's)
    traceback.print_exception(type(exc), exc, exc.__traceback__.tb_next)
    sys.exit(1)
