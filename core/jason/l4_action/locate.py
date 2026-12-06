"""Finding what Truly means before any tool runs (ADR-0028).

Ian, 2026-12-06, after 1.0.33: "if told to interact with a file she will … put underscores between the words, search
for that exact folder and if it doesn't exist give up". So no tool trusts the exact path she typed. Before the
permission check, every file or folder argument that doesn't exist is looked up here, in code:

  1. fix each missing part of the path against what's really in its parent folder (capitals, spaces, dashes and
     underscores don't matter), where she may already look;
  2. otherwise search by name, widening: the nearest folder that exists → the places Ian lets her look → all of
     Home. Each search is a real fs.find call, so it is permission-checked, audited and visible (asking Ian once
     to look through Home if she may not already).
One match is used and noted. Several equally good matches is an error that lists them so she asks Ian. Nothing
anywhere is an error that says where she looked, so she tells Ian plainly — and never makes a stand-in.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from jason.l7_governance import canon, covers

from .base import Capability, ToolError, ToolResult
from .files import TIER_WORDS, name_tier

# capability -> [(arg, mode, want_dir)]
#   exists: must be a real thing     dest: a folder to go into, or a new full path     new: a new thing to make
LOCATE: dict[str, list[tuple[str, str, bool | None]]] = {
    "fs.list": [("path", "exists", True)],
    "fs.info": [("path", "exists", None)],
    "fs.read": [("path", "exists", False)],
    "fs.search": [("folder", "exists", True)],
    "fs.find": [("folder", "exists", True)],
    "fs.edit_file": [("path", "exists", False)],
    "fs.copy": [("path", "exists", None), ("to", "dest", True)],
    "fs.move": [("path", "exists", None), ("to", "dest", True)],
    "fs.rename": [("path", "exists", None)],
    "fs.remove_empty_folder": [("path", "exists", True)],
    "fs.recycle": [("path", "exists", None)],
    "fs.create_file": [("path", "new", False)],
    "fs.new_folder": [("path", "new", True)],
    "pc.open": [("target", "exists_if_path", None)],
}
PATHY_ARG = re.compile(r"(folder|file|path|dir|directory|location|source|target|destination)", re.I)


def _looks_like_path(v: str) -> bool:
    return "/" in v or "\\" in v or bool(re.match(r"^[A-Za-z]:", v)) or v.startswith("~")


def _ancestor(p: Path) -> tuple[Path, list[str]]:
    """The deepest folder of p that exists, and the parts below it that don't."""
    missing: list[str] = []
    cur = p
    while not cur.exists():
        if cur.parent == cur:
            break
        missing.insert(0, cur.name)
        cur = cur.parent
    return cur, missing


class Locator:
    """One per tool call. `find` runs fs.find through the full pipeline (permission, audit, events)."""

    def __init__(self, gov, root: Path, home: Path, find: Callable[[dict], ToolResult]):
        self.gov, self.root, self.home, self._find = gov, Path(root), Path(home), find
        self.notes: list[str] = []

    # ----------------------------------------------------------------- entry point
    def fix_args(self, cap: Capability, args: dict) -> None:
        """Replace, in place, every file/folder arg that doesn't exist with what she meant (or raise ToolError)."""
        if cap.name in LOCATE:
            plan = LOCATE[cap.name]
        elif cap.source != "built in":        # a connected app's file/folder args (ADR-0026 §3)
            plan = [(k, "app", None) for k, spec in cap.args.items() if PATHY_ARG.search(k)]
        else:
            return
        for key, mode, want_dir in plan:
            v = args.get(key)
            if not isinstance(v, str) or not v.strip():
                continue
            v = v.strip()
            if self.gov.protected(canon(v, self.root)):
                continue                       # Home, Documents, a drive…: the gate answers those as they are
            if mode == "exists_if_path" and not _looks_like_path(v):
                continue                       # pc.open "notepad"
            if mode == "app":
                new = self._app_arg(v, cap.effect)
            elif mode == "dest":
                new = self._dest(v)
            elif mode == "new":
                new = self._new(v, want_dir)
            else:
                new = self.locate(v, want_dir=want_dir, effect=cap.effect)
            if new != v and canon(new, self.root) != canon(v, self.root):
                args[key] = new

    # ----------------------------------------------------------------- modes
    def _app_arg(self, v: str, effect: str) -> str:
        p = canon(v, self.root) if _looks_like_path(v) else None
        if p and os.path.exists(p):
            return v
        if not p and len(v) > 120:
            return v
        try:
            return self.locate(v, want_dir=None, effect="app")   # apps get only same-name matches on their own
        except ToolError:
            if p:
                raise
            return v   # a bare name nothing matches may be a new name for the app to make: leave it as she gave it

    def _dest(self, v: str) -> str:
        """Where something goes: a real folder, or a new path. Missing parts are matched against what's really in
        the folder above ("Downloads/recording_data" → the real "Recording Data"); the rest is left as given."""
        fixed = self._fix_parts(Path(canon(v, self.root)))
        return fixed or v

    def _new(self, v: str, want_dir: bool | None) -> str:
        p = Path(canon(v, self.root))
        if p.exists():
            return v
        parent = Path(self._fix_parts(p.parent) or p.parent)
        twin = self._twin(parent, p.name, want_dir=want_dir) if parent.exists() else None
        if twin:
            raise ToolError(f"'{p.name}' already exists here as {twin}. Use that one; don't make another.")
        return str(parent / p.name).replace("\\", "/") if parent != p.parent else v

    def _fix_parts(self, p: Path) -> str | None:
        """p with each missing part swapped for the real thing of the same name in the folder above, as far as
        that goes; None if nothing changed."""
        if p.exists():
            return None
        anc, missing = _ancestor(p)
        cur, changed = anc, False
        for part in missing:
            twin = self._twin(cur, part) if cur.exists() else None
            if twin:
                cur, changed = Path(twin), True
            else:
                cur = cur / part
        if changed:
            self.notes.append(f"(found '{p.name}' as {canon(cur)})")
            return canon(cur)
        return None

    # ----------------------------------------------------------------- the search
    def _twin(self, folder: Path, name: str, want_dir: bool | None = None) -> str | None:
        """The one thing in `folder` with the same name as `name` give or take capitals, spaces, dashes and
        underscores. Only where she may already look (no new permission needed)."""
        if not self.gov.readable(canon(folder)):
            return None
        try:
            kids = [e for e in os.scandir(folder) if want_dir is None or e.is_dir() == want_dir]
        except OSError:
            return None
        same = [canon(e.path) for e in kids if name_tier(name, e.name) == 4 and not self.gov.off_limits(canon(e.path))]
        return same[0] if len(same) == 1 else None

    def locate(self, value: str, *, want_dir: bool | None, effect: str) -> str:
        if not _looks_like_path(value):        # a bare name ("recording data"): search for it, starting in Home
            return self._search(value.strip(), None, want_dir, effect)
        p = Path(canon(value, self.root))
        if p.exists():
            return str(value)
        anc, missing = _ancestor(p)
        # 1. fix the path part by part, against what's really there
        cur, ok = anc, True
        for i, part in enumerate(missing):
            twin = self._twin(cur, part, want_dir=None if i < len(missing) - 1 else want_dir)
            if not twin:
                ok = False
                break
            cur = Path(twin)
        if ok and missing:
            found = canon(cur)
            self.notes.append(f"(found '{p.name}' at {found})")
            return found
        # 2. search by name, widening until something turns up
        return self._search(p.name or str(value), anc, want_dir, effect)

    def _search(self, name: str, anc: Path | None, want_dir: bool | None, effect: str) -> str:
        home = canon(self.home)
        roots: list[str] = []
        a = canon(anc) if anc is not None else ""
        if anc is not None and anc.parent != anc and a != home and self.gov.readable(a):
            roots.append(a)                    # the nearest folder that exists, if she may already look there
        # the folders Ian already lets her look in (no question needed), then all of Home (asks once if needed)
        for pl in self.gov.places.listing():
            if pl.get("level") in ("look", "change") and not self.gov.own_folder_locked(canon(pl["path"])) \
                    and not any(covers(r, pl["path"]) for r in roots):
                roots.append(pl["path"])
        if not any(covers(r, home) for r in roots):
            roots.append(home)
        looked, denied, checked = [], [], 0
        kind = "folder" if want_dir is True else "file" if want_dir is False else ""
        for r in roots:
            if any(covers(x, r) for x in looked):
                continue
            res = self._find({"name": name, "folder": r, **({"kind": kind} if kind else {})})
            if res.denied:
                denied.append(f"{r} ({res.error})")
                continue
            if not res.ok or not isinstance(res.data, dict):
                continue
            looked.append(r)
            checked += int(res.data.get("scanned", 0))
            matches = res.data.get("matches") or []
            if not matches:
                continue
            best = matches[0][0]
            top = [m for t, m in matches if t == best]
            if len(top) > 1:
                raise ToolError(f"there's more than one '{name}': " + "; ".join(top[:6])
                                + ". Look inside each (fs.list) to see which fits the job and use its full path; "
                                "ask Ian only if you still can't tell.")
            if best < 3 and effect in ("change", "remove", "app"):
                raise ToolError(f"there's nothing called exactly '{name}'. The closest is {top[0]} "
                                f"({TIER_WORDS[best]}). If that's the one, use that full path.")
            self.notes.append(f"(found '{name}' at {top[0]}" + ("" if best == 4 else f", {TIER_WORDS[best]}") + ")")
            return top[0]
        where = ", ".join(looked) or "nowhere"
        no = f" I couldn't look in {', '.join(denied)}." if denied else ""
        raise ToolError(f"I looked for anything named like '{name}' in {where} ({checked} items checked) and found "
                        f"nothing.{no} Tell Ian plainly and ask where it is. Don't make it.")
