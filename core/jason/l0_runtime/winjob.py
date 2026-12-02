"""Windows Job Objects (standard library ctypes only).

Used for two things:
  - llama-server processes: KILL_ON_JOB_CLOSE, so if Jason's core dies in any way (console closed, crash),
    Windows kills the model servers too, and they never hold the GPU or their port afterwards;
  - the script sandbox (ADR-0011 §4): one process, capped memory, killed when the run ends.
Every function is a no-op that returns None off Windows, or if the call fails (best effort).
"""
from __future__ import annotations

import os


def make_job(*, max_processes: int | None = None, memory_mb: int | None = None):
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = EXTENDED()
        flags = 0x2000 | 0x400  # KILL_ON_JOB_CLOSE | DIE_ON_UNHANDLED_EXCEPTION
        if max_processes:
            flags |= 0x8        # ACTIVE_PROCESS
            info.Basic.ActiveProcessLimit = max_processes
        if memory_mb:
            flags |= 0x100      # PROCESS_MEMORY
            info.ProcessMemoryLimit = memory_mb * 1024 * 1024
        info.Basic.LimitFlags = flags
        if not k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(wintypes.HANDLE(job))
            return None
        return job
    except Exception:  # noqa: BLE001
        return None


def assign(job, proc) -> bool:
    """Put a subprocess.Popen into the job."""
    if job is None or os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        return bool(ctypes.windll.kernel32.AssignProcessToJobObject(wintypes.HANDLE(job),
                                                                    wintypes.HANDLE(int(proc._handle))))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return False


def close(job) -> None:
    if job is None or os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(job))
    except Exception:  # noqa: BLE001
        pass


def process_matches(pid: int, needle: str) -> bool:
    """Is `pid` a running process whose image/command line contains `needle`? (Guards pid reuse.)"""
    needle = needle.lower()
    if os.name == "nt":
        try:
            import subprocess
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=5, creationflags=0x08000000).stdout.lower()
            return needle in out
        except Exception:  # noqa: BLE001
            return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return needle in fh.read().decode("utf-8", "replace").lower()
    except OSError:
        return False
