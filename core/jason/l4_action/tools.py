"""L4 executors (ADR-0011 §3). Each returns (summary for Ian and the trace, output for the model).

Summaries are templates, not model calls (L4 §9). Expected failures raise ToolError with a plain message.
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from jason.l4_action import Capability, ToolCtx, ToolError, looks_like_path
from jason.l7_governance import canon, path_matches

READ_CHARS = 12000
READ_MAX_BYTES = 2_000_000
WRITE_MAX_CHARS = 200_000
LIST_MAX = 200
SEARCH_MAX_RESULTS = 50
SEARCH_MAX_FILES = 20000
SEARCH_BUDGET_S = 8.0
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "$RECYCLE.BIN", "System Volume Information"}
# Anything Windows would run, install, mount or hand to a script host when "opened" (ADR-0011 §3, ADR-0013 §5).
NOT_OPENABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".psd1", ".ps1xml", ".psc1", ".vbs", ".vbe", ".js", ".jse",
                ".wsf", ".wsh", ".ws", ".wsc", ".sct", ".msi", ".msp", ".mst", ".msix", ".msixbundle", ".appx",
                ".appxbundle", ".appinstaller", ".lnk", ".scr", ".reg", ".hta", ".cpl", ".msc", ".chm", ".pif", ".scf",
                ".inf", ".application", ".gadget", ".diagcab", ".settingcontent-ms", ".library-ms", ".search-ms",
                ".searchconnector-ms", ".website", ".xll", ".xlam", ".docm", ".dotm", ".xlsm", ".xltm", ".pptm", ".potm",
                ".ppam", ".iso", ".img", ".vhd", ".vhdx", ".py", ".pyw", ".pyz", ".jar", ".jnlp", ".url", ".appref-ms",
                ".sh", ".bash", ".dll", ".sys", ".drv", ".ocx"}


def run(cap: Capability, args: dict, ctx: ToolCtx) -> tuple[str, str]:
    fn = HANDLERS[cap.name]
    return fn(args, ctx)


def _human_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _is_denied(ctx: ToolCtx, path: str) -> bool:
    return path_matches(path, ctx.gov._paths("deny"), ctx.root)


# ---------------------------------------------------------------- clock
def clock_now(args, ctx):
    from jason.l3_brain import now_text  # the same wording the prompt uses
    s = now_text()
    return s, s


def set_reminder(args, ctx):
    if ctx.reminders is None:
        raise ToolError("reminders aren't running")
    r = ctx.reminders.add(args["text"], at=args.get("at"), in_minutes=args.get("in_minutes"))
    when = _when(r["due"])
    return f"Reminder set for {when}: {r['text']}", f"OK. Reminder {r['id']} set for {when} ({r['in_words']}): {r['text']}"


def list_reminders(args, ctx):
    if ctx.reminders is None:
        raise ToolError("reminders aren't running")
    items = ctx.reminders.upcoming()
    if not items:
        return "No reminders set", "No upcoming reminders."
    lines = [f"{r['id']}  {_when(r['due'])}  {r['text']}" for r in items]
    return f"{len(items)} upcoming reminder{'s' if len(items) != 1 else ''}", "\n".join(lines)


def cancel_reminder(args, ctx):
    if ctx.reminders is None:
        raise ToolError("reminders aren't running")
    r = ctx.reminders.cancel(args["id"])
    if not r:
        raise ToolError(f"no upcoming reminder with id {args['id']}")
    return f"Cancelled the reminder: {r['text']}", f"OK. Cancelled {r['id']}: {r['text']}"


# ---------------------------------------------------------------- files
def list_dir(args, ctx):
    p = Path(ctx.scope)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if not p.is_dir():
        raise ToolError(f"{p} is a file, not a folder")
    entries = []
    try:
        it = list(os.scandir(p))
    except PermissionError:
        raise ToolError(f"Windows won't let me read {p}") from None
    for e in it:
        full = canon(e.path)
        if _is_denied(ctx, full):
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        entries.append((not e.is_dir(), e.name.lower(), e.name, e.is_dir(), st.st_size, st.st_mtime))
    entries.sort()
    shown = entries[:LIST_MAX]
    lines = [f"{'[folder] ' if d else ''}{n}{'' if d else '  ' + _human_size(sz)}  {_when(mt)}"
             for _a, _b, n, d, sz, mt in shown]
    folders = sum(1 for e in entries if e[3])
    files = len(entries) - folders
    more = f"\n…and {len(entries) - LIST_MAX} more" if len(entries) > LIST_MAX else ""
    summary = f"Listed {p.name or p}: {files} file{'s' if files != 1 else ''}, {folders} folder{'s' if folders != 1 else ''}"
    return summary, f"{p}\n" + ("\n".join(lines) or "(empty)") + more


def _read_text(p: Path) -> tuple[str, bool]:
    size = p.stat().st_size
    with open(p, "rb") as fh:
        data = fh.read(READ_MAX_BYTES)
    if b"\x00" in data[:8192]:
        raise ToolError(f"{p.name} isn't a text file (I can only read text for now)")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return text, size > READ_MAX_BYTES


def read_file(args, ctx):
    p = Path(ctx.scope)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if p.is_dir():
        raise ToolError(f"{p} is a folder; list it instead")
    from jason.l4_action import media
    if p.suffix.lower() in media.MEDIA_EXT:
        raise ToolError(f"{p.name} is an audio or video file: use media.inspect to see what's in it, "
                        "or media.transcribe for the words")
    if p.suffix.lower() in (".docx", ".xlsx"):
        from jason.l4_action import office
        try:
            text = office.docx_text(p) if p.suffix.lower() == ".docx" else office.xlsx_text(p)
        except office.OfficeError as exc:
            raise ToolError(str(exc)) from None
        big = False
    else:
        text, big = _read_text(p)
    cut = len(text) > READ_CHARS or big
    shown = text[:READ_CHARS]
    lines = text.count("\n") + 1
    summary = f"Read {p.name} ({_human_size(p.stat().st_size)}, {lines} lines{', first part only' if cut else ''})"
    return summary, f"{p}\n---\n{shown}" + ("\n---\n(truncated: only the first part is shown)" if cut else "")


def search(args, ctx):
    root = Path(ctx.scope)
    if not root.is_dir():
        raise ToolError(f"{root} isn't a folder")
    pattern = (args.get("name") or "*").lower()
    needle = (args.get("text") or "").lower()
    found, scanned, t0 = [], 0, time.monotonic()
    stopped = ""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                       and not _is_denied(ctx, canon(os.path.join(dirpath, d)))]
        for fn in filenames:
            scanned += 1
            if scanned > SEARCH_MAX_FILES or time.monotonic() - t0 > SEARCH_BUDGET_S:
                stopped = "stopped early (too many files); narrow the folder"
                break
            if not fnmatch.fnmatch(fn.lower(), pattern):
                continue
            full = os.path.join(dirpath, fn)
            if _is_denied(ctx, canon(full)):
                continue
            hit = ""
            if needle:
                try:
                    if os.path.getsize(full) > READ_MAX_BYTES:
                        continue
                    with open(full, "rb") as fh:
                        data = fh.read()
                    if b"\x00" in data[:8192]:
                        continue
                    text = data.decode("utf-8", errors="replace")
                    i = text.lower().find(needle)
                    if i < 0:
                        continue
                    line = text[:i].count("\n") + 1
                    snippet = text[max(0, i - 40): i + len(needle) + 40].replace("\n", " ")
                    hit = f"  (line {line}: …{snippet}…)"
                except OSError:
                    continue
            found.append(f"{os.path.relpath(full, root)}{hit}")
            if len(found) >= SEARCH_MAX_RESULTS:
                stopped = f"showing the first {SEARCH_MAX_RESULTS}"
                break
        if stopped:
            break
    what = " and ".join(x for x in [f"named {args['name']}" if args.get("name") else "",
                                    f"containing \"{args['text']}\"" if args.get("text") else ""] if x) or "files"
    summary = f"Searched {root.name or root} for {what}: {len(found)} found"
    out = f"Under {root} ({scanned} files checked):\n" + ("\n".join(found) or "nothing found")
    return summary, out + (f"\n({stopped})" if stopped else "")


def write_file(args, ctx):
    p = Path(ctx.scope)
    content = args["content"]
    if len(content) > WRITE_MAX_CHARS:
        raise ToolError(f"that's over {WRITE_MAX_CHARS:,} characters; write it in parts")
    if p.exists():
        raise ToolError(f"{p.name} already exists; I don't overwrite with write_file (use fs.overwrite_file, which asks)")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "x", encoding="utf-8", newline="") as fh:
        fh.write(content)
    return f"Created {p} ({_human_size(p.stat().st_size)})", f"OK. Created {p}."


def overwrite_file(args, ctx):
    p = Path(ctx.scope)
    if not p.is_file():
        raise ToolError(f"{p} doesn't exist (use fs.write_file for a new file)")
    if len(args["content"]) > WRITE_MAX_CHARS:
        raise ToolError(f"that's over {WRITE_MAX_CHARS:,} characters")
    backup_dir = ctx.data_dir / "backups" / datetime.now().strftime("%Y-%m-%d")
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{ctx.tid}-{p.name}"
    shutil.copy2(p, backup)
    tmp = p.with_name(p.name + f".jason-{ctx.tid}.tmp")
    tmp.write_text(args["content"], encoding="utf-8", newline="")
    os.replace(tmp, p)
    return (f"Overwrote {p} (old version saved to {backup})",
            f"OK. Overwrote {p}. The previous version is backed up at {backup}.")


def move_to_trash(args, ctx):
    p = Path(ctx.scope)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if os.name == "nt":
        _windows_recycle(str(p))
        where = "the Recycle Bin"
    else:  # tests / non-Windows: a trash folder inside data/
        dest = ctx.data_dir / "trash" / ctx.tid
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest / p.name))
        where = str(dest)
    if p.exists():
        raise ToolError(f"{p.name} is still there; Windows didn't move it")
    return f"Moved {p.name} to {where}", f"OK. Moved {p} to {where}; Ian can restore it from there."


def _windows_recycle(path: str) -> None:
    """SHFileOperationW with FOF_ALLOWUNDO: the Recycle Bin, no dialogs."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    fo_delete, allow_undo, no_confirm, silent, no_error_ui, no_confirm_mkdir = 3, 0x40, 0x10, 0x4, 0x400, 0x200
    # Without this, FOF_NOCONFIRMATION makes Windows *permanently* delete anything too big for the Recycle Bin,
    # silently. With it, Windows asks Ian first (ADR-0013 §3).
    want_nuke_warning = 0x4000
    buf = ctypes.create_unicode_buffer(path + "\0")  # list of paths ends with a double NUL
    op = SHFILEOPSTRUCTW()
    op.wFunc = fo_delete
    op.pFrom = ctypes.addressof(buf)
    op.fFlags = allow_undo | no_confirm | silent | no_error_ui | no_confirm_mkdir | want_nuke_warning
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise ToolError(f"Windows couldn't move it to the Recycle Bin (code {rc})")


# ---------------------------------------------------------------- drives (ADR-0017 §2)
def list_drives(args, ctx):
    from jason.l4_action.drives import list_drives as drives
    ds = drives()
    lines = []
    for d in ds:
        name = f"{d.letter}:" if len(d.letter) == 1 else d.letter
        kind = {"fixed": "drive", "removable": "removable (USB stick, card or recorder)", "cd": "CD/DVD",
                "network": "network drive (Truly doesn't use these)", "ramdisk": "RAM disk"}.get(d.kind, d.kind)
        if not d.ready:
            lines.append(f"{name}  {kind}" + ("" if d.kind == "network" else ", nothing in it"))
            continue
        label = f" \"{d.label}\"" if d.label else ""
        used = 100 - round(d.free * 100 / d.total) if d.total else 0
        lines.append(f"{name}{label}  {kind}, {_human_size(d.total)}, {_human_size(d.free)} free ({used}% full)"
                     + (f", {d.filesystem}" if d.filesystem else ""))
    ready = [d for d in ds if d.ready]
    summary = f"Found {len(ds)} drive{'s' if len(ds) != 1 else ''}" + \
        (f": {', '.join((d.letter + ':') if len(d.letter) == 1 else d.letter for d in ready)}" if ready else "")
    return summary, "\n".join(lines) or "No drives found."


# ---------------------------------------------------------------- media (ADR-0017 §3-§4)
def media_inspect(args, ctx):
    from jason.l4_action import media
    p = Path(ctx.scope)
    if not p.is_file():
        raise ToolError(f"{p} doesn't exist" if not p.exists() else f"{p} is a folder, not a file")
    try:
        return media.describe(ctx.root, p)
    except (media.MediaError, ValueError) as exc:
        raise ToolError(str(exc)) from None


TRANSCRIBE_WAIT_S = 40


def media_transcribe(args, ctx):
    from jason.l4_action import media
    if ctx.media is None:
        raise ToolError("transcription isn't running (Truly's voice models aren't installed or loaded)")
    p = Path(ctx.scope)
    try:
        job = ctx.media.start(p)
    except media.MediaError as exc:
        raise ToolError(str(exc)) from None
    length = f" ({media.clock(job.seconds)} of audio)" if job.seconds else ""
    ctx.progress(f"transcribing {p.name}{length}")
    if ctx.media.wait(job, TRANSCRIBE_WAIT_S if (job.seconds or 0) < 120 else 3):
        if job.state != "done":
            raise ToolError(job.error or f"the transcription {job.state}")
        text = Path(job.out).read_text(encoding="utf-8")
        cut = len(text) > READ_CHARS
        return (f"Transcribed {p.name}: {job.words} words, saved as {Path(job.out).name}",
                f"Saved to {job.out}\n---\n{text[:READ_CHARS]}" + ("\n(truncated)" if cut else ""))
    eta = ""
    if job.seconds:
        eta = f" It's {media.clock(job.seconds)} long, so it may take about {max(1, round(job.seconds / 120))} min."
    return (f"Transcribing {p.name} in the background{length}",
            f"STARTED (job {job.id}). The transcript isn't ready yet.{eta} Truly will post it in the chat when it's "
            f"done; media.jobs shows progress. Tell Ian it's underway; don't wait for it.")


def media_jobs(args, ctx):
    from jason.l4_action import media
    if ctx.media is None:
        return "Transcription isn't running", "Transcription isn't available (voice models not installed or loaded)."
    jobs = ctx.media.recent(10)
    if not jobs:
        return "No transcriptions yet", "No transcriptions since Truly started."
    lines = []
    for j in jobs:
        name = Path(j.path).name
        if j.state == "running":
            pct = f" {round(j.done_s * 100 / j.seconds)}%" if j.seconds else f" {media.clock(j.done_s)} done"
            lines.append(f"{j.id}  running{pct}  {name}")
        elif j.state == "done":
            lines.append(f"{j.id}  done, {j.words} words  {name} -> {j.out}")
        else:
            lines.append(f"{j.id}  {j.state}{': ' + j.error if j.error else ''}  {name}")
    running = sum(1 for j in jobs if j.state in ("running", "queued"))
    return f"{len(jobs)} transcription{'s' if len(jobs) != 1 else ''}, {running} in progress", "\n".join(lines)


# ---------------------------------------------------------------- music (ADR-0017 §5)
def new_song(args, ctx):
    from jason.l4_action import song
    folder = Path(ctx.scope)
    if folder.exists() and not folder.is_dir():
        raise ToolError(f"{folder} is a file, not a folder")
    tempo = args.get("tempo")
    try:
        tempo = float(tempo) if tempo not in (None, "") else None
    except (TypeError, ValueError):
        raise ToolError("tempo must be a number of beats per minute") from None
    if tempo is not None and not 20 <= tempo <= 400:
        raise ToolError("tempo must be between 20 and 400 BPM")
    try:
        data = song.new_song(args["title"], args.get("lyrics") or "", args.get("key") or "", tempo, args.get("genre") or "")
    except song.SongError as exc:
        raise ToolError(str(exc)) from None
    folder.mkdir(parents=True, exist_ok=True)
    base = song.file_base(data["title"])
    out, n = folder / f"{base}{song.EXTENSION}", 2
    while out.exists():
        out, n = folder / f"{base}-{n}{song.EXTENSION}", n + 1
    with open(out, "x", encoding="utf-8", newline="") as fh:
        fh.write(song.to_text(data))
    parts = ", ".join(s["name"] for s in data["sections"])
    lines = sum(len(s["lyrics"]) for s in data["sections"])
    meta = data["meta"]
    detail = ", ".join(x for x in [meta["key"], f"{meta['tempo']:g} BPM", meta["genre"]] if x)
    return (f"Started the song \"{data['title']}\" ({len(data['sections'])} sections) in {out.name}",
            f"OK. Saved {out}\nSections: {parts}\nLyric lines: {lines}\nSettings: {detail}\n"
            "Ian opens it in Spark Catcher with Open (song file). Melody and chords are his to add there.")


# ---------------------------------------------------------------- apps
def open_app(args, ctx):
    target = ctx.scope
    if looks_like_path(str(args["target"]).strip()):
        p = Path(target)
        if not p.exists():
            raise ToolError(f"{p} doesn't exist")
        if p.suffix.lower() in NOT_OPENABLE:
            raise ToolError(f"I don't open {p.suffix} files: that would run a program. Scripts go through the sandbox")
        label = p.name or str(p)
    else:
        label = target
    opener = ctx.opener or _default_opener
    opener(target)
    return f"Opened {label}", f"OK. Opened {label} on Ian's screen."


def _default_opener(target: str) -> None:
    if os.name != "nt":
        raise ToolError("opening things only works on Windows")
    os.startfile(target.replace("/", "\\") if (":" in target[:3] or target.startswith("/")) else target)  # noqa: S606


# ---------------------------------------------------------------- scripts
def run_script(args, ctx):
    from jason.l4_action.sandbox import run_sandboxed
    return run_sandboxed(args["code"], ctx, timeout_s=args.get("timeout_s"))


HANDLERS = {
    "clock.now": clock_now,
    "clock.set_reminder": set_reminder,
    "clock.list_reminders": list_reminders,
    "clock.cancel_reminder": cancel_reminder,
    "fs.list_dir": list_dir,
    "fs.read_file": read_file,
    "fs.search": search,
    "fs.write_file": write_file,
    "fs.overwrite_file": overwrite_file,
    "fs.move_to_trash": move_to_trash,
    "fs.list_drives": list_drives,
    "media.inspect": media_inspect,
    "media.transcribe": media_transcribe,
    "media.jobs": media_jobs,
    "music.new_song": new_song,
    "app.open": open_app,
    "proc.run_script": run_script,
}
