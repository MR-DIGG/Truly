"""Starting programs (ADR-0031). Ian, 2026-12-07: "can truly not open exes?" — he chose "Yes, asking me first".

She may start a program (.exe, or a shortcut to one). Each new program asks Ian first, naming the real program
(a shortcut is read to find what it really starts). "Always" remembers that exact file: path and SHA-256, so a
changed or swapped file asks again. Scripts, installers and anything else Windows would hand to a script host
stay refused. She never starts anything from her own folder. No command-line arguments: the program starts as if
Ian double-clicked it.
"""
from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

from jason.l7_governance import canon

from .base import Capability, ToolError

RUNNABLE = {".exe"}
SHORTCUT = ".lnk"
SHA_MAX_BYTES = 2 * 1024 ** 3


def lnk_target(path: str) -> str:
    """What a Windows shortcut (.lnk, MS-SHLLINK) points at: LinkInfo's local base path + common suffix.
    Standard library only; raises ToolError for a shortcut that doesn't point at a file on this PC."""
    data = Path(path).read_bytes()
    if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
        raise ToolError(f"{Path(path).name} isn't a shortcut Windows made")
    flags = struct.unpack_from("<I", data, 0x14)[0]
    off = 0x4C
    if flags & 0x01:                                   # HasLinkTargetIDList
        off += 2 + struct.unpack_from("<H", data, off)[0]
    if not flags & 0x02:                               # HasLinkInfo
        raise ToolError(f"{Path(path).name} doesn't point at a program on this PC")
    li = off
    li_header = struct.unpack_from("<I", data, li + 4)[0]
    li_flags = struct.unpack_from("<I", data, li + 8)[0]
    if not li_flags & 0x01:                            # VolumeIDAndLocalBasePath
        raise ToolError(f"{Path(path).name} points at a network place, which she doesn't start")

    def cstr(at: int, wide: bool) -> str:
        if wide:
            end = at
            while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
                end += 2
            return data[at:end].decode("utf-16-le", "replace")
        end = data.index(b"\0", at)
        return data[at:end].decode("mbcs" if os.name == "nt" else "latin-1", "replace")

    if li_header >= 0x24:
        base_off = struct.unpack_from("<I", data, li + 0x1C)[0]
        suffix_off = struct.unpack_from("<I", data, li + 0x20)[0]
        base, suffix = cstr(li + base_off, True), cstr(li + suffix_off, True)
    else:
        base_off = struct.unpack_from("<I", data, li + 0x10)[0]
        suffix_off = struct.unpack_from("<I", data, li + 0x18)[0]
        base, suffix = cstr(li + base_off, False), cstr(li + suffix_off, False)
    target = base + suffix
    if not target:
        raise ToolError(f"{Path(path).name} doesn't say what it starts")
    return target


def program_of(given: str, root: Path | None = None) -> str:
    """The real program behind what she named: an .exe as it is, a shortcut read to its .exe."""
    p = canon(given, root)
    suffix = Path(p).suffix.lower()
    if suffix == SHORTCUT:
        if not os.path.isfile(p):
            raise ToolError(f"{p} doesn't exist")
        p = canon(lnk_target(p))
        suffix = Path(p).suffix.lower()
    if suffix not in RUNNABLE:
        raise ToolError(f"{Path(p).name} isn't a program she can start (only .exe programs and shortcuts to them; "
                        "scripts and installers stay off)")
    if not os.path.isfile(p):
        raise ToolError(f"{p} doesn't exist")
    return p


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        n = 0
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
            if n > SHA_MAX_BYTES:
                break
    return h.hexdigest()


def _resolve_run(args, root, services=None):
    exe = program_of(str(args["program"]).strip(), root)
    return [("program", f"{exe}|{sha256_of(exe)}", "change", "program")]


def run_program(args, ctx):
    exe = ctx.paths["program"].partition("|")[0]
    runner = ctx.services.get("runner") or default_runner
    runner(exe)
    return f"Started {Path(exe).name}", f"OK. Started {exe} on Ian's PC (its own window, as if he double-clicked it)."


def default_runner(exe: str) -> None:
    if os.name != "nt":
        raise ToolError("starting programs only works on Windows")
    os.startfile(exe.replace("/", "\\"))  # noqa: S606 — Ian's yes (or his Always for this exact file) came first


def capabilities() -> list[Capability]:
    return [Capability(
        "pc.run", "change", 10000, "Start a program on Ian's PC (an .exe, or a shortcut to one), as if he "
        "double-clicked it. Give its path, or Ian's words for it (\"tp transcriber\"). Asks Ian before a program "
        "he hasn't allowed. It opens the program's window; it can't press its buttons.",
        {"program": ("str", True, "the program's path or Ian's words for it")}, [], run_program, _resolve_run,
        executor="os", ask_words="start the program {program}")]
