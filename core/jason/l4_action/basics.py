"""The clock, reminders, opening things (ADR-0017 §5) and her live-listening controls (ADR-0023).

Reminders are Truly's own data (no target, always allowed). Opening a file or folder needs 'look' on it;
opening an app by name needs it on the apps list, or Ian's yes.
"""
from __future__ import annotations

import os
import time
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


WAIT_MAX_MIN = 60.0


def _app_id(name: str, ctx) -> str | None:
    """'TP Transcriber', 'tp_transcriber' or 'transcriber' -> the connection id; None for any app."""
    conns = ctx.services.get("connections")
    key = "".join(ch for ch in str(name).lower() if ch.isalnum())
    if not key:
        return None
    apps = conns.listing()["apps"] if conns is not None else []
    for exact in (True, False):
        for a in apps:
            for n in (a["id"], a["name"]):
                k = "".join(ch for ch in n.lower() if ch.isalnum())
                if (k == key) if exact else (key in k or k in key):
                    return a["id"]
    raise ToolError(f"no connected app called {name}")


def wait_for_work(args, ctx):
    """ADR-0032: a long job waits for an app to finish instead of ending. Wakes early on the app's notice,
    on any notice if no app is named, or when Ian writes or presses stop."""
    inbox = ctx.services.get("inbox")
    if inbox is None:
        raise ToolError("waiting isn't available")
    try:
        minutes = float(args.get("minutes") or 5)
    except (TypeError, ValueError):
        raise ToolError("'minutes' must be a number") from None
    minutes = min(max(minutes, 0.1), WAIT_MAX_MIN)
    source = _app_id(args["app"], ctx) if args.get("app") else None
    seen = ctx.services.setdefault("inbox_seen", {})
    since = seen.get(ctx.request_id, inbox.last_seq)
    ctx.progress(f"waiting up to {minutes:g} min" + (f" for {args['app']}" if source else ""))
    t0 = time.monotonic()
    found, poke = inbox.wait(minutes * 60, since, source, cancel=ctx.services.get("cancel"))
    took = time.monotonic() - t0
    if found:
        seen[ctx.request_id] = max(i["seq"] for i in found)
    took_words = f"{took / 60:.1f} min" if took >= 60 else f"{took:.0f} s"
    if found:
        lines = "\n".join(f"- {i['source_name']} ({i['name']}): {i['message']}" for i in found)
        return (f"Waited {took_words}; {len(found)} note{'s' if len(found) != 1 else ''} from apps",
                f"Waited {took_words}. Notes that arrived:\n{lines}\nCarry on with the rest of Ian's request.",
                {"heard_from": sorted({i["source"] for i in found})})
    if poke == "stopped":
        raise ToolError("stopped while waiting")
    if poke is not None:
        return (f"Waited {took_words}; Ian wrote",
                f"Waited {took_words}. Ian just sent a new message"
                + (f": \"{poke[:300]}\"" if poke else "") + ". It's answered after this job. If it changes "
                "what he wants, finish up now with \"done\"; otherwise check on the work and carry on.")
    return (f"Waited {took_words}", f"Waited {took_words}; no note arrived. Check how the work is going "
            "(the app's status, or the files) and carry on, or wait again if it's still running.")


def _live(ctx):
    live = ctx.services.get("live")
    if live is None:
        raise ToolError("live listening isn't available (her voice is off)")
    return live


def transcribe_recent(args, ctx):
    """ADR-0023: the sound kept from live listening, as text with times."""
    live = _live(ctx)
    if not live.keep:
        raise ToolError("Ian has keeping recent sound turned off, so there's nothing to transcribe")
    if live.ring.seconds < 0.5:
        raise ToolError("nothing kept yet: the last minutes are only kept while live listening is on")
    minutes = args.get("minutes")
    try:
        r = live.transcribe(None if minutes in (None, "") else float(minutes), by="Truly")
    except RuntimeError as exc:
        raise ToolError(str(exc)) from None
    return r["summary"], (r["text"] or "(no speech in that stretch)") + \
        f"\n\n(from {r['from']}, {r['audio_s'] / 60:.1f} minutes of sound)"


def stop_listening(args, ctx):
    live = _live(ctx)
    was = live.status()["on"]
    live.set(False, by="Truly")
    return ("Stopped live listening" if was else "Live listening was already off"), \
        "OK. The microphone is off. Ian can turn it back on from the tray icon or the window."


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
        C("clock.wait", "look", int((WAIT_MAX_MIN + 1) * 60000),
          "Wait while an app finishes work you started (a transcription, a render…), then carry on with the job. "
          "Wakes early when that app says it's done, or when Ian writes. Waiting is part of the job, not the end.",
          {"minutes": ("num", False, f"longest to wait, up to {WAIT_MAX_MIN:.0f} (default 5)"),
           "app": ("str", False, "the app you're waiting for; leave out for any")}, handler=wait_for_work),
        C("clock.list_reminders", "look", 1000, "List upcoming reminders.", handler=list_reminders),
        C("clock.cancel_reminder", "change", 1000, "Cancel a reminder by id.", {"id": ("str", True, "reminder id")},
          handler=cancel_reminder),
        C("pc.open", "look", 5000, "Open a file or folder in its usual app, or start an app by name "
          "(notepad, calc, explorer, mspaint…).", {"target": ("str", True, "path, or app name")}, [], open_thing,
          _resolve_open, executor="os", ask_words="open {target}"),
        C("listen.transcribe", "look", 300000, "Write out what the microphone heard in the last few minutes "
          "(kept only while live listening is on, up to 10 minutes). Use when Ian asks what was said a moment ago.",
          {"minutes": ("num", False, "how many recent minutes (default: all that's kept)")},
          handler=transcribe_recent),
        C("listen.stop", "change", 2000, "Turn live listening (the background microphone) off, when Ian asks.",
          handler=stop_listening),
    ]
