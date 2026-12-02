"""L0 HardwareProbe (ADR-0009 §4 + addendum).

Detects GPU vendor/VRAM/compute capability, RAM and free disk, then picks a hardware profile.
Uses only local commands (nvidia-smi, PowerShell CIM) and stdlib — no network.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROFILES = [  # (profile, min VRAM GB) — first match from the top wins
    ("gpu-24", 24.0),
    ("gpu-16", 15.0),   # 16 GB cards report ~15.9 GB
    ("gpu-12", 11.5),
    ("gpu-8", 7.5),
]
BLACKWELL_MIN_CUDA = "12.8"


@dataclass
class HardwareInfo:
    profile: str = "cpu"
    gpu_vendor: str = "none"
    gpu_name: str = ""
    vram_gb: float = 0.0
    compute_cap: str = ""
    driver: str = ""
    min_cuda: str = ""
    ram_gb: float = 0.0
    cpu_threads: int = 0
    disk_free_gb: float = 0.0
    disk_total_gb: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _probe_nvidia(info: HardwareInfo) -> bool:
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(candidate) if candidate.exists() else None
    if not exe:
        return False
    out = _run([exe, "--query-gpu=name,memory.total,driver_version,compute_cap",
                "--format=csv,noheader,nounits"])
    if not out.strip():
        return False
    first = out.strip().splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    if len(parts) < 3:
        return False
    info.gpu_vendor = "nvidia"
    info.gpu_name = parts[0]
    try:
        info.vram_gb = round(float(parts[1]) / 1024, 1)
    except ValueError:
        pass
    info.driver = parts[2]
    info.compute_cap = parts[3] if len(parts) > 3 else ""
    try:
        if info.compute_cap and float(info.compute_cap) >= 12.0:
            info.min_cuda = BLACKWELL_MIN_CUDA
            info.notes.append("Blackwell GPU: GPU runtimes must be CUDA 12.8+ builds.")
    except ValueError:
        pass
    return True


def _probe_windows_cim(info: HardwareInfo) -> bool:
    if sys.platform != "win32":
        return False
    ps = ("Get-CimInstance Win32_VideoController | "
          "Select-Object Name,AdapterRAM,AdapterCompatibility | ConvertTo-Json -Compress")
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps])
    if not out.strip():
        return False
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return False
    rows = data if isinstance(data, list) else [data]
    best = max(rows, key=lambda r: r.get("AdapterRAM") or 0, default=None)
    if not best:
        return False
    name = (best.get("Name") or "").strip()
    vendor = (best.get("AdapterCompatibility") or "").lower()
    info.gpu_name = name
    info.gpu_vendor = "nvidia" if "nvidia" in vendor else "amd" if ("amd" in vendor or "advanced micro" in vendor) else "intel" if "intel" in vendor else vendor or "unknown"
    # AdapterRAM is a 32-bit field and caps at 4 GB — only a lower bound.
    ram = best.get("AdapterRAM") or 0
    info.vram_gb = round(ram / (1024 ** 3), 1)
    if info.vram_gb <= 4.0:
        info.notes.append("VRAM from Windows CIM is capped at 4 GB; install vendor tools for an exact figure.")
    return True


def _probe_ram(info: HardwareInfo) -> None:
    if sys.platform == "win32":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
            info.ram_gb = round(stat.ullTotalPhys / (1024 ** 3), 1)
        return
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                info.ram_gb = round(int(line.split()[1]) / (1024 ** 2), 1)
                return
    except OSError:
        pass


def probe(project_root: Path) -> HardwareInfo:
    info = HardwareInfo()
    info.cpu_threads = os.cpu_count() or 0
    if not _probe_nvidia(info):
        _probe_windows_cim(info)
    _probe_ram(info)
    usage = shutil.disk_usage(project_root)
    info.disk_free_gb = round(usage.free / (1024 ** 3), 1)
    info.disk_total_gb = round(usage.total / (1024 ** 3), 1)
    info.profile = profile_for(info.gpu_vendor, info.vram_gb)
    return info


def profile_for(gpu_vendor: str, vram_gb: float) -> str:
    if gpu_vendor in ("nvidia", "amd", "intel"):
        for name, min_gb in PROFILES:
            if vram_gb >= min_gb:
                return name
    return "cpu"
