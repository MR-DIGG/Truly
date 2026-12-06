"""File basics (ADR-0017 §2): look, make, change, remove — on Ian's PC, inside the places he allows.

Every handler gets already-checked, canonical paths in ctx.paths and returns (summary, output):
the summary is one line for Ian and the trace (a template, never a model call), the output is what the
model reads. Every change goes in the journal with a way to undo it; nothing here deletes a file.
"""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from jason.l7_governance import canon, covers

from .base import Capability, ToolCtx, ToolError, human_size, plural

READ_CHARS = 12000
READ_MAX_BYTES = 2_000_000
WRITE_MAX_CHARS = 200_000
LIST_MAX = 200
SEARCH_MAX_RESULTS = 50
SEARCH_MAX_FILES = 20000
SEARCH_BUDGET_S = 8.0
COPY_MAX_FILES = 5000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "$RECYCLE.BIN", "System Volume Information"}
BAD_NAME_CHARS = set('<>:"/\\|?*') | {chr(i) for i in range(32)}
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _p(ctx: ToolCtx, key: str = "path") -> Path:
    return Path(ctx.paths[key])


def _journal(ctx: ToolCtx):
    return ctx.services.get("journal")


def _record(ctx: ToolCtx, action: str, summary: str, undo: dict | None) -> str:
    j = _journal(ctx)
    if j is None:
        return ""
    rec = j.record(action, summary, undo)
    return rec["id"]


def check_name(name: str) -> str:
    """A plain file or folder name, valid on Windows."""
    n = str(name).strip()
    if not n or n in (".", ".."):
        raise ToolError("the new name is empty")
    if any(c in BAD_NAME_CHARS for c in n):
        raise ToolError("a name can't contain any of  < > : \" / \\ | ? *  (give just the name, not a path)")
    if n.endswith((".", " ")):
        raise ToolError("Windows doesn't allow a name ending in a dot or a space")
    if n.split(".")[0].lower() in RESERVED_NAMES:
        raise ToolError(f"{n} is a name Windows reserves")
    return n


def destination(src: str, to: str, root: Path | None = None) -> str:
    """Where a move or copy lands: into `to` if it's an existing folder (or ends with a slash), else `to` itself."""
    raw = str(to).strip()
    t = canon(raw, root)
    if raw.endswith(("/", "\\")) or Path(t).is_dir():
        return canon(Path(t) / Path(src).name)
    return t


# ------------------------------------------------------------------ resolvers (targets that need two arguments)
def _resolve_copy(args, root, services=None):
    src = canon(args["path"], root)
    return [("path", src, "look", "path"), ("path", destination(src, args["to"], root), "make", "to")]


def _resolve_move(args, root, services=None):
    src = canon(args["path"], root)
    return [("path", src, "change", "path"), ("path", destination(src, args["to"], root), "make", "to")]


def _resolve_rename(args, root, services=None):
    src = canon(args["path"], root)
    new = check_name(args["new_name"])
    return [("path", src, "change", "path"), ("path", canon(Path(src).parent / new), "make", "to")]


def _resolve_undo(args, root, services=None):
    j = (services or {}).get("journal")
    e = j.get(args.get("change_id")) if j is not None else None
    if e is None:
        raise ToolError("there's no change of mine to undo" if not args.get("change_id")
                        else f"there's no change {args['change_id']} in my journal")
    if e["undone"]:
        raise ToolError(f"change {e['id']} was already undone")
    u = e["undo"]
    if not u:
        raise ToolError(f"change {e['id']} can't be undone by me ({e['summary']})")
    k = u["kind"]
    if k == "move_back":
        return [("path", u["now"], "change", "path"), ("path", u["was"], "make", "to")], e
    if k == "recreate_folder":
        return [("path", u["path"], "make", "path")], e
    return [("path", u["path"], "change", "path")], e


# ------------------------------------------------------------------ look
def _text(p: Path) -> tuple[str, bool]:
    size = p.stat().st_size
    with open(p, "rb") as fh:
        data = fh.read(READ_MAX_BYTES)
    if b"\x00" in data[:8192]:
        raise ToolError(f"{p.name} isn't a text file (I can only read text for now)")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc), size > READ_MAX_BYTES
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), size > READ_MAX_BYTES


def list_folder(args, ctx):
    p = _p(ctx)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if not p.is_dir():
        raise ToolError(f"{p} is a file, not a folder")
    try:
        found = list(os.scandir(p))
    except PermissionError:
        raise ToolError(f"Windows won't let me look in {p}") from None
    except OSError as exc:   # e.g. [Errno 22] on a device backup folder Windows can't open (Ian's TP-7, 2026-12-06)
        raise ToolError(f"Windows can't open {p} ({exc.strerror or exc}). It can't be looked in; don't try it "
                        "again. Use what you found elsewhere.") from None
    rows = []
    for e in found:
        full = canon(e.path)
        if ctx.gov.off_limits(full):
            continue
        try:
            st = e.stat()
            is_dir = e.is_dir()
        except OSError:
            continue
        rows.append((not is_dir, e.name.lower(), e.name, is_dir, st.st_size, st.st_mtime))
    rows.sort()
    lines = [f"{'[folder] ' if d else ''}{n}{'' if d else '  ' + human_size(sz)}  {_when(mt)}"
             for _a, _b, n, d, sz, mt in rows[:LIST_MAX]]
    folders = sum(1 for r in rows if r[3])
    more = f"\n…and {len(rows) - LIST_MAX} more" if len(rows) > LIST_MAX else ""
    summary = f"Looked in {p.name or p}: {plural(len(rows) - folders, 'file')}, {plural(folders, 'folder')}"
    return summary, f"{p}\n" + ("\n".join(lines) or "(empty)") + more


def info(args, ctx):
    p = _p(ctx)
    if not p.exists():
        return f"{p.name or p} doesn't exist", f"{p} doesn't exist."
    st = p.stat()
    if p.is_dir():
        try:
            n = sum(1 for _ in os.scandir(p))
        except OSError:
            n = -1
        kind = f"folder with {plural(n, 'item')}" if n >= 0 else "folder (can't look inside)"
    else:
        kind = f"file, {human_size(st.st_size)}"
    out = f"{p}\n{kind}\nchanged {_when(st.st_mtime)}\ncreated {_when(getattr(st, 'st_birthtime', st.st_ctime))}"
    return f"Checked {p.name or p}: {kind}", out


def read(args, ctx):
    p = _p(ctx)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if p.is_dir():
        raise ToolError(f"{p} is a folder; look in it instead")
    text, big = _text(p)
    cut = big or len(text) > READ_CHARS
    summary = f"Read {p.name} ({human_size(p.stat().st_size)}, {plural(text.count(chr(10)) + 1, 'line')}" \
              f"{', first part only' if cut else ''})"
    return summary, f"{p}\n---\n{text[:READ_CHARS]}" + ("\n---\n(cut: only the first part is shown)" if cut else "")


def _squash(name: str) -> str:
    return re.sub(r"[\s_\-]+", "", name)


# ------------------------------------------------------------------ finding things by name (ADR-0028)
FIND_MAX_RESULTS = 12
FIND_MAX_ITEMS = 400_000
FIND_BUDGET_S = 25.0
TIER_WORDS = {4: "same name", 3: "same name, other extension", 2: "name contains it", 1: "close match"}


def _words(name: str) -> list[str]:
    return [w for w in re.split(r"[\s_\-.]+", name.lower()) if w]


def name_tier(want: str, have: str) -> int:
    """How well a real file or folder name matches what Ian or Truly called it. Capitals, spaces, dashes and
    underscores never matter ("recording_data" is "Recording Data"). 4 same name, 3 same name but another
    extension, 2 one contains the other, 1 close (all the words, or a small typo), 0 no."""
    w, h = _squash(want.lower()), _squash(have.lower())
    if not w or not h:
        return 0
    if w == h:
        return 4
    ws, hs = _squash(Path(want.lower()).stem), _squash(Path(have.lower()).stem)
    if ws and ws == hs:
        return 3
    if len(w) >= 4 and w in h:
        return 2        # (a shorter name inside what she asked for never counts: that's how parents matched)
    words = _words(Path(want).stem) or _words(want)
    if len(words) > 1 and all(x in h for x in words):
        return 1
    if len(w) >= 5 and difflib.SequenceMatcher(None, w, h).ratio() >= 0.85:
        return 1
    return 0


def find_named(name: str, roots: list[str], gov, *, want_dir: bool | None = None,
               min_tier: int = 1) -> tuple[list[tuple[int, str]], int, bool]:
    """Every file/folder under `roots` whose name matches `name` (name_tier >= min_tier), best first, then
    shallowest. Returns (matches, items checked, stopped early). Off-limits and hidden folders are skipped."""
    target = Path(name.replace("\\", "/").rstrip("/")).name
    if not _squash(target):
        return [], 0, False
    # "manifest studio backups" may be a path said as one name: Manifest Studio/Backups. So a candidate is also
    # judged by its name joined with its parent's and grandparent's names (2026-12-06, Ian's log).
    many_words = len(_words(target)) > 1
    hits: dict[str, int] = {}
    scanned, t0, stopped = 0, time.monotonic(), False
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                           and not gov.off_limits(canon(os.path.join(dirpath, d)))]
            names = ([] if want_dir is True else filenames) + ([] if want_dir is False else dirnames)
            above = Path(dirpath).parts[-2:] if many_words else ()
            for fn in names:
                scanned += 1
                t = name_tier(target, fn)
                if many_words and t < 4:
                    for k in (1, 2):
                        if len(above) >= k:
                            joined = "".join(above[-k:]) + fn
                            if _squash(joined.lower()) == _squash(target.lower()):
                                t = 4
                                break
                if t >= min_tier:
                    full = canon(os.path.join(dirpath, fn))
                    if not gov.off_limits(full) and t > hits.get(full, 0):
                        hits[full] = t
            if scanned > FIND_MAX_ITEMS or time.monotonic() - t0 > FIND_BUDGET_S:
                stopped = True
                break
        if stopped:
            break
    ranked = sorted(hits.items(), key=lambda kv: (-kv[1], kv[0].count("/"), kv[0].lower()))
    return [(t, p) for p, t in ranked], scanned, stopped


def _resolve_find(args, root, services=None):
    folder = args.get("folder") or str((services or {}).get("home") or Path.home())
    return [("path", canon(folder, root), "look", "folder")]


def find(args, ctx):
    """fs.find: look for something by name under a folder (Home if none given), close matches included."""
    root = _p(ctx, "folder")
    if not root.is_dir():
        raise ToolError(f"{root} isn't a folder")
    kind = str(args.get("kind") or "").lower()
    want_dir = True if kind.startswith("folder") else False if kind.startswith("file") else None
    matches, scanned, stopped = find_named(args["name"], [str(root)], ctx.gov, want_dir=want_dir)
    best = matches[0][0] if matches else 0
    top = [(t, p) for t, p in matches if t == best]
    rows = [f"{p}{'/' if os.path.isdir(p) else ''}  ({TIER_WORDS[t]})" for t, p in matches[:FIND_MAX_RESULTS]]
    note = "\n(stopped early: very many files; a smaller folder may find more)" if stopped else ""
    if not matches:
        summary = f"Looked for '{args['name']}' in {root.name or root}: nothing found"
    elif len(top) == 1:
        summary = f"Found '{args['name']}': {top[0][1]}"
    else:
        summary = f"Found {len(top)} things called '{args['name']}' in {root.name or root}"
        note += ("\n(Several fit equally. Look inside each one yourself (fs.list) to see which is the one Ian means, "
                 "then carry on. Only ask Ian if you still can't tell.)")
    out = (f"Looked under {root} for anything named like '{args['name']}' ({plural(scanned, 'item')} checked):\n"
           + ("\n".join(rows) or "nothing found") + note)
    return summary, out, {"matches": matches, "scanned": scanned, "stopped": stopped, "root": str(root)}


def search(args, ctx):
    root = _p(ctx, "folder")
    if not root.is_dir():
        raise ToolError(f"{root} isn't a folder")
    pattern = (args.get("name") or "*").lower()
    loose = not any(c in pattern for c in "*?[")
    if loose:  # "recording_data" finds "Recording Data": capitals, spaces, dashes and underscores don't matter
        pattern = f"*{_squash(pattern)}*"
    needle = (args.get("text") or "").lower()
    found, scanned, t0, stopped = [], 0, time.monotonic(), ""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                       and not ctx.gov.off_limits(canon(os.path.join(dirpath, d)))]
        for fn in filenames + ([] if needle else dirnames):
            scanned += 1
            if scanned > SEARCH_MAX_FILES or time.monotonic() - t0 > SEARCH_BUDGET_S:
                stopped = "stopped early (too many files); try a smaller folder"
                break
            if not fnmatch.fnmatch(_squash(fn.lower()) if loose else fn.lower(), pattern):
                continue
            full = os.path.join(dirpath, fn)
            if ctx.gov.off_limits(canon(full)):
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
                    snippet = text[max(0, i - 40): i + len(needle) + 40].replace("\n", " ")
                    hit = f"  (line {text[:i].count(chr(10)) + 1}: …{snippet}…)"
                except OSError:
                    continue
            found.append(os.path.relpath(full, root) + ("/" if fn in dirnames else "") + hit)
            if len(found) >= SEARCH_MAX_RESULTS:
                stopped = f"showing the first {SEARCH_MAX_RESULTS}"
                break
        if stopped:
            break
    what = " and ".join(x for x in [f"named {args['name']}" if args.get("name") else "",
                                    f"containing \"{args['text']}\"" if args.get("text") else ""] if x) or "everything"
    summary = f"Searched {root.name or root} for {what}: {len(found)} found"
    empty = "nothing found" + (" here. Use fs.find to look everywhere in Home, close matches included."
                               if args.get("name") and loose else "")
    out = f"Under {root} ({plural(scanned, 'item')} checked):\n" + ("\n".join(found) or empty)
    return summary, out + (f"\n({stopped})" if stopped else "")


# ------------------------------------------------------------------ make
def create_file(args, ctx):
    p = _p(ctx)
    content = args["content"]
    if len(content) > WRITE_MAX_CHARS:
        raise ToolError(f"that's over {WRITE_MAX_CHARS:,} characters; write it in parts")
    if p.exists():
        raise ToolError(f"{p.name} already exists; use fs.edit_file to change it")
    made = _missing_parents(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "x", encoding="utf-8", newline="") as fh:
        fh.write(content)
    cid = _record(ctx, "fs.create_file", f"Created {p}", {"kind": "set_aside", "path": str(p).replace("\\", "/"),
                                                         "sha256": _sha(p), "folders": made})
    return f"Created {p} ({human_size(p.stat().st_size)})", f"OK. Created {p}. (change {cid})"


def _missing_parents(p: Path) -> list[str]:
    out, cur = [], p.parent
    while not cur.exists() and cur != cur.parent:
        out.append(str(cur).replace("\\", "/"))
        cur = cur.parent
    return out


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def new_folder(args, ctx):
    p = _p(ctx)
    if p.exists():
        if p.is_dir():
            return f"{p.name} already exists", f"OK. {p} already exists; nothing to do."
        raise ToolError(f"there's a file called {p.name} there already")
    check_name(p.name)
    made = _missing_parents(p / "x")
    p.mkdir(parents=True)
    top = made[-1] if made else str(p).replace("\\", "/")
    cid = _record(ctx, "fs.new_folder", f"Made the folder {p}", {"kind": "remove_folder", "path": top})
    return f"Made the folder {p}", f"OK. Made the folder {p}. (change {cid})"


def copy(args, ctx):
    src, dest = _p(ctx), _p(ctx, "to")
    if not src.exists():
        raise ToolError(f"{src} doesn't exist")
    if dest.exists():
        raise ToolError(f"{dest} already exists; I don't copy over things")
    if _inside(dest, src):
        raise ToolError("I can't copy a folder into itself")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        n = sum(len(f) for _d, _s, f in os.walk(src))
        if n > COPY_MAX_FILES:
            raise ToolError(f"that folder has over {COPY_MAX_FILES:,} files; copy smaller parts")
        shutil.copytree(src, dest)
        what = f"the folder {src.name} ({plural(n, 'file')})"
    else:
        shutil.copy2(src, dest)
        what = src.name
    cid = _record(ctx, "fs.copy", f"Copied {src} to {dest}", {"kind": "set_aside", "path": str(dest).replace("\\", "/")})
    return f"Copied {what} to {dest.parent}", f"OK. Copied {src} to {dest}. (change {cid})"


def _inside(child: Path, parent: Path) -> bool:
    c, p = str(child).replace("\\", "/").lower(), str(parent).replace("\\", "/").lower().rstrip("/")
    return c == p or c.startswith(p + "/")


# ------------------------------------------------------------------ change
def edit_file(args, ctx):
    p = _p(ctx)
    if not p.is_file():
        raise ToolError(f"{p} doesn't exist (use fs.create_file for a new file)")
    _text(p)  # refuses binary files
    content = args["content"]
    if args.get("add_to_end") in (True, "true", "yes", 1):
        old, _ = _text(p)
        content = old + ("" if old.endswith("\n") or not old else "\n") + content
    if len(content) > WRITE_MAX_CHARS:
        raise ToolError(f"that's over {WRITE_MAX_CHARS:,} characters")
    backup = _backup(p, ctx)
    tmp = p.with_name(p.name + f".truly-{ctx.tid}.tmp")
    tmp.write_text(content, encoding="utf-8", newline="")
    os.replace(tmp, p)
    cid = _record(ctx, "fs.edit_file", f"Edited {p}", {"kind": "restore", "path": str(p).replace("\\", "/"),
                                                       "backup": str(backup).replace("\\", "/")})
    return f"Edited {p.name} (the old version is saved)", f"OK. Edited {p}. Old version kept at {backup}. (change {cid})"


def _backup(p: Path, ctx: ToolCtx) -> Path:
    d = ctx.data_dir / "backups" / datetime.now().strftime("%Y-%m-%d")
    d.mkdir(parents=True, exist_ok=True)
    b = d / f"{ctx.tid}-{p.name}"
    shutil.copy2(p, b)
    return b


def move(args, ctx, verb="Moved", action="fs.move"):
    src, dest = _p(ctx), _p(ctx, "to")
    if not src.exists():
        raise ToolError(f"{src} doesn't exist")
    if str(src).lower() == str(dest).lower() and str(src) != str(dest):
        pass  # only the capitals change: Windows allows this in place
    elif dest.exists():
        raise ToolError(f"there's already something called {dest.name} in {dest.parent}; I don't replace things")
    if src.is_dir() and _inside(dest, src):
        raise ToolError("I can't move a folder into itself")
    if not dest.parent.exists():
        raise ToolError(f"{dest.parent} doesn't exist (make the folder first)")
    shutil.move(str(src), str(dest))
    cid = _record(ctx, action, f"{verb} {src} to {dest}", {"kind": "move_back", "now": str(dest).replace("\\", "/"),
                                                         "was": str(src).replace("\\", "/")})
    where = f"to {dest.name}" if verb == "Renamed" else f"to {dest.parent}"
    return f"{verb} {src.name} {where}", f"OK. {verb} {src} to {dest}. (change {cid})"


def rename(args, ctx):
    return move(args, ctx, verb="Renamed", action="fs.rename")


def remove_empty_folder(args, ctx):
    p = _p(ctx)
    if not p.is_dir():
        raise ToolError(f"{p} isn't a folder")
    try:
        next(os.scandir(p))
        raise ToolError(f"{p.name} isn't empty, so I'm leaving it (I only remove empty folders)")
    except StopIteration:
        pass
    os.rmdir(p)
    cid = _record(ctx, "fs.remove_empty_folder", f"Removed the empty folder {p}",
                  {"kind": "recreate_folder", "path": str(p).replace("\\", "/")})
    return f"Removed the empty folder {p.name}", f"OK. Removed the empty folder {p}. (change {cid})"


# ------------------------------------------------------------------ remove
def recycle(args, ctx):
    p = _p(ctx)
    if not p.exists():
        raise ToolError(f"{p} doesn't exist")
    if os.name == "nt":
        windows_recycle(str(p))
        where = "the Recycle Bin"
    else:  # tests / not Windows: a bin inside data/
        dest = ctx.data_dir / "trash" / ctx.tid
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest / p.name))
        where = str(dest)
    if p.exists():
        raise ToolError(f"{p.name} is still there; Windows didn't move it")
    _record(ctx, "fs.recycle", f"Put {p} in {where}", None)
    return f"Put {p.name} in {where}", f"OK. Put {p} in {where}; Ian can restore it from there."


def windows_recycle(path: str) -> None:
    """SHFileOperationW with FOF_ALLOWUNDO: the Recycle Bin, no dialogs (except Windows' own warning when
    something is too big for the bin, ADR-0013 §3)."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    fo_delete, allow_undo, no_confirm, silent, no_error_ui, no_confirm_mkdir = 3, 0x40, 0x10, 0x4, 0x400, 0x200
    want_nuke_warning = 0x4000
    buf = ctypes.create_unicode_buffer(path.replace("/", "\\") + "\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = fo_delete
    op.pFrom = ctypes.addressof(buf)
    op.fFlags = allow_undo | no_confirm | silent | no_error_ui | no_confirm_mkdir | want_nuke_warning
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise ToolError(f"Windows couldn't move it to the Recycle Bin (code {rc})")


# ------------------------------------------------------------------ journal: recent changes and undo
def recent_changes(args, ctx):
    j = _journal(ctx)
    items = j.recent(15) if j is not None else []
    if not items:
        return "No changes yet", "I haven't changed any files yet."
    lines = [f"{r['id']}  {r['at'][:16].replace('T', ' ')}  {r['summary']}"
             f"{'  (undone)' if r['undone'] else '' if r['undo'] else '  (can’t undo)'}" for r in items]
    return f"Listed my last {plural(len(items), 'change')}", "\n".join(lines)


def undo(args, ctx):
    j = _journal(ctx)
    e = ctx.paths.get("_entry")
    u = e["undo"]
    k = u["kind"]
    p = Path(u.get("path") or u.get("now"))
    if k == "move_back":
        was = Path(u["was"])
        if not p.exists():
            raise ToolError(f"{p} isn't there any more, so I can't move it back")
        if was.exists() and str(was).lower() != str(p).lower():
            raise ToolError(f"something new is at {was} now, so I can't put it back")
        if not was.parent.exists():
            was.parent.mkdir(parents=True)
        shutil.move(str(p), str(was))
        done = f"Put {was.name} back in {was.parent}"
    elif k == "restore":
        if not Path(u["backup"]).exists():
            raise ToolError("the saved old version is gone")
        if p.exists():
            _backup(p, ctx)
        shutil.copy2(u["backup"], p)
        done = f"Put back the earlier version of {p.name}"
    elif k == "set_aside":
        if not p.exists():
            raise ToolError(f"{p} isn't there any more")
        if p.is_file() and u.get("sha256") and _sha(p) != u["sha256"]:
            raise ToolError(f"{p.name} has changed since I made it, so I'm leaving it alone")
        aside = ctx.data_dir / "undone" / e["id"]
        aside.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(aside / p.name))
        for f in u.get("folders", []):
            try:
                os.rmdir(f)          # only folders she made for it, and only if empty
            except OSError:
                break
        done = f"Took away {p.name} (it's set aside in Truly's data/undone, not deleted)"
    elif k == "remove_folder":
        if not p.is_dir():
            raise ToolError(f"{p} isn't there any more")
        try:
            os.rmdir(p)
        except OSError:
            raise ToolError(f"{p.name} isn't empty any more, so I'm leaving it") from None
        done = f"Removed the folder {p.name} again"
    elif k == "recreate_folder":
        p.mkdir(parents=True, exist_ok=True)
        done = f"Made the folder {p.name} again"
    else:
        raise ToolError("I don't know how to undo that")
    j.mark_undone(e["id"], done)
    return done, f"OK. {done}. (undid change {e['id']})"


def list_drives(args, ctx):
    d = ctx.services.get("drives")
    drives = d.current() if d is not None else []
    if not drives:
        return "No drives found", "I can't see any drives."
    lines = []
    for x in drives:
        lvl, _ = ctx.gov.places.level_of(x["path"])
        access = {"change": "I can look and change things", "look": "I can look", "off": "off for me"}.get(
            lvl or "", "I'd have to ask")
        free = f", {human_size(x['free'])} free of {human_size(x['total'])}" if x.get("total") else ""
        lines.append(f"{x['path']}  {x['label'] or '(no name)'}  {x['kind']}{free}  — {access}")
    return f"Listed {plural(len(drives), 'drive')}", "\n".join(lines)


# ------------------------------------------------------------------ the catalog (L4 §4: every capability is in the table first)
P = ("str", True, "full path")


def capabilities() -> list[Capability]:
    C = Capability
    return [
        C("fs.list_drives", "look", 5000, "The drives on this PC (C:, USB sticks, …) with free space and whether you "
          "may use them.", handler=list_drives),
        C("fs.list", "look", 5000, "Look in a folder: names, sizes, dates. Folders first.",
          {"path": ("str", True, "folder path")}, [("path", "path", "look")], list_folder, ask_words="look in {path}"),
        C("fs.info", "look", 3000, "Size, dates and type of one file or folder (or whether it exists).",
          {"path": P}, [("path", "path", "look")], info, ask_words="check {path}"),
        C("fs.read", "look", 5000, "Read a text file (the first 12,000 characters).",
          {"path": P}, [("path", "path", "look")], read, ask_words="read {path}"),
        C("fs.search", "look", 12000, "Find files and folders under a folder by name and/or by text inside files.",
          {"folder": ("str", True, "where to look"), "name": ("str", False, "part of the name, or a pattern like *.pdf"),
           "text": ("str", False, "text a file must contain")}, [("path", "folder", "look")], search,
          ask_words="search {folder}"),
        C("fs.find", "look", 60000, "Find a file or folder by name anywhere under a folder (Home if you leave folder "
          "out). Capitals, spaces, dashes and underscores don't matter, and close matches count. Best matches first.",
          {"name": ("str", True, "what it's called, as Ian said it"), "folder": ("str", False, "where to start; "
           "default Home"), "kind": ("str", False, "file or folder, if you know")}, [], find, _resolve_find,
          ask_words="look through {folder} to find something"),
        C("fs.create_file", "make", 5000, "Make a NEW text file. Refuses if it already exists.",
          {"path": ("str", True, "new file path"), "content": ("str", True, "the full text")},
          [("path", "path", "make")], create_file, ask_words="create {path}"),
        C("fs.new_folder", "make", 3000, "Make a new folder (and any missing folders above it).",
          {"path": ("str", True, "new folder path")}, [("path", "path", "make")], new_folder,
          ask_words="make the folder {path}"),
        C("fs.copy", "make", 60000, "Copy a file or folder. 'to' is a folder to copy into, or the full new path.",
          {"path": P, "to": ("str", True, "folder, or full new path")}, [], copy, _resolve_copy,
          ask_words="copy {path} from {path_dir} to {to_dir}"),
        C("fs.edit_file", "change", 5000, "Change an existing text file: give the full new text, or set add_to_end "
          "to add text at the end. The old version is saved first.",
          {"path": P, "content": ("str", True, "full new text, or the text to add"),
           "add_to_end": ("bool", False, "true = add to the end instead of replacing")},
          [("path", "path", "change")], edit_file, ask_words="change {path}"),
        C("fs.move", "change", 60000, "Move a file or folder. 'to' is a folder to move it into, or the full new path. "
          "Never replaces anything.", {"path": P, "to": ("str", True, "folder, or full new path")}, [], move,
          _resolve_move, ask_words="move {path} from {path_dir} to {to_dir}"),
        C("fs.rename", "change", 5000, "Rename a file or folder in place. new_name is just the name, like 'Taxes 2026.pdf'.",
          {"path": P, "new_name": ("str", True, "the new name only")}, [], rename, _resolve_rename,
          ask_words="rename {path} to {to} in {path_dir}"),
        C("fs.remove_empty_folder", "change", 3000, "Remove a folder, only if it's completely empty.",
          {"path": ("str", True, "folder path")}, [("path", "path", "change")], remove_empty_folder,
          ask_words="remove the empty folder {path}"),
        C("fs.recycle", "remove", 15000, "Put a file or folder in the Recycle Bin. Always asks Ian first.",
          {"path": P}, [("path", "path", "remove")], recycle, ask_words="put {path} in the Recycle Bin"),
        C("fs.recent_changes", "look", 2000, "The last changes you made to Ian's files, with their change ids.",
          handler=recent_changes),
        C("fs.undo", "change", 60000, "Undo one of your changes: the latest one, or the one with this change_id.",
          {"change_id": ("str", False, "from fs.recent_changes; leave out for the latest")}, [], undo, _resolve_undo,
          ask_words="undo my change to {path}"),
    ]
