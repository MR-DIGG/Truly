"""The clock, reminders and opening things (ADR-0017 §5): rebuilt on the places model.

Reminders are Truly's own data (no target, always allowed). Opening a file or folder needs 'look' on it;
opening an app by name needs it on the apps list, or Ian's yes.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from jason.l7_governance import canon

from .base import Capability, ToolError, plural

# Anything Windows would run, install, mount or hand to a script host when "opened" (ADR-0013 §5).
NOT_OPENABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".psd1", ".ps1xml", ".psc1", ".vbs", ".vbe", ".js", ".jse",
                ".wsf", ".wsh", ".ws", ".wsc", ".sct", ".msi", ".msp", ".mst", ".msix", ".msixbundle", ".appx",
                ".appxbundle", ".appinstaller", ".lnk", ".scr", ".reg", ".hta", ".cpl", ".msc", ".chm", ".pif", ".scf",
                ".inf", ".application", ".gadget", ".diagcab", ".settingcontent-ms", ".library-ms", ".search-ms",
                ".searchconnector-ms", ".website", ".xll", ".xlam", ".docm", ".dotm", ".xlsm", ".xltm", ".pptm", ".potm",
                ".ppam", ".iso", ".img", ".vhd", ".vhdx", ".py", ".pyw", ".pyz", ".jar", ".jnlp", ".url", ".appref-ms",
                ".sh", ".bash", ".dll", ".sys", ".drv", ".ocx"}


def looks_like_path(t: str) -> bool:
    return any(ch in t for ch in "/\\") or (len(t) > 1 and t[1] == ":" and len(t) > 2) or t.startswith("~") or \
        ("." in t and not t.endswith(":") and " " not in t)


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _reminders(ctx):
    r = ctx.services.get("reminders")
    if r is None:
        raise ToolError("reminders aren't running")
    return r


def clock_now(args, ctx):
    from jason.l3_brain import now_text  # the same wording the prompt uses
    s = now_text()
    return s, s


def set_reminder(args, ctx):
    r = _reminders(ctx).add(args["text"], at=args.get("at"), in_minutes=args.get("in_minutes"))
    when = _when(r["due"])
    return f"Reminder set for {when}: {r['text']}", f"OK. Reminder {r['id']} set for {when} ({r['in_words']}): {r['text']}"


def list_reminders(args, ctx):
    items = _reminders(ctx).upcoming()
    if not items:
        return "No reminders set", "No upcoming reminders."
    return f"{plural(len(items), 'upcoming reminder')}", "\n".join(f"{r['id']}  {_when(r['due'])}  {r['text']}" for r in items)


def cancel_reminder(args, ctx):
    r = _reminders(ctx).cancel(args["id"])
    if not r:
        raise ToolError(f"no upcoming reminder with id {args['id']}")
    return f"Cancelled the reminder: {r['text']}", f"OK. Cancelled {r['id']}: {r['text']}"


def _resolve_open(args, root, services=None):
    t = str(args["target"]).strip()
    if looks_like_path(t):
        return [("path", canon(t, root), "look", "target")]
    return [("app", t.lower(), "look", "target")]


def open_thing(args, ctx):
    target = ctx.paths["target"]
    if looks_like_path(str(args["target"]).strip()):
        p = Path(target)
        if not p.exists():
            raise ToolError(f"{p} doesn't exist")
        if p.suffix.lower() in NOT_OPENABLE:
            raise ToolError(f"I don't open {p.suffix} files: that would run a program")
        label = p.name or str(p)
    else:
        label = target
    opener = ctx.services.get("opener") or default_opener
    opener(target)
    return f"Opened {label}", f"OK. Opened {label} on Ian's screen."


def default_opener(target: str) -> None:
    if os.name != "nt":
        raise ToolError("opening things only works on Windows")
    os.startfile(target.replace("/", "\\") if (":" in target[:3] or target.startswith("/")) else target)  # noqa: S606


def capabilities() -> list[Capability]:
    C = Capability
    return [
        C("clock.now", "look", 500, "The current local date and time.", handler=clock_now),
        C("clock.set_reminder", "make", 2000, "Remind Ian later: a pop-up and a chat message. Give 'at' "
          "(YYYY-MM-DD HH:MM or HH:MM, local) or 'in_minutes'.",
          {"text": ("str", True, "what to remind him"), "at": ("str", False, "local time"),
           "in_minutes": ("num", False, "minutes from now")}, handler=set_reminder),
        C("clock.list_reminders", "look", 1000, "List upcoming reminders.", handler=list_reminders),
        C("clock.cancel_reminder", "change", 1000, "Cancel a reminder by id.", {"id": ("str", True, "reminder id")},
          handler=cancel_reminder),
        C("pc.open", "look", 5000, "Open a file or folder in its usual app, or start an app by name "
          "(notepad, calc, explorer, mspaint…).", {"target": ("str", True, "path, or app name")}, [], open_thing,
          _resolve_open, executor="os", ask_words="open {target}"),
    ]
