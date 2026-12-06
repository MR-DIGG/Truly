"""L4 building blocks (ADR-0017): what a capability is, what a tool returns, and how it fails.

Kept apart from the pipeline (__init__.py) so the tool modules (files, basics, connections) can import them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

EFFECT_WORDS = {"look": "looks", "make": "adds new things", "change": "changes things (undoable)",
                "remove": "removes things (always asks)"}


class ToolError(Exception):
    """An expected failure with a plain-words message (file not found, not a text file, …)."""


@dataclass
class Capability:
    """One thing Truly can do. Declared, never discovered (L4 §4).

    effect:   look | make | change | remove — the most it does, for the catalog and the dashboard.
    targets:  what the permission check looks at: (kind, arg, effect) with kind path | app | connection.
              A capability with no targets acts only on Truly's own things (the clock, her reminders).
    resolve:  optional fn(args, root) -> list of (kind, value, effect, key) for targets that depend on
              more than one argument (move's destination, rename's new name, undo's entry).
    """
    name: str
    effect: str
    timeout_ms: int
    description: str
    args: dict = field(default_factory=dict)   # name -> (type, required, help)
    targets: list = field(default_factory=list)
    handler: Callable | None = None
    resolve: Callable | None = None
    executor: str = "inprocess"
    source: str = "built in"                    # "built in", or the app's name for a connection action
    ask_words: str = ""                         # "I'd like to {ask_words}" — filled with resolved targets


@dataclass
class ToolResult:
    ok: bool
    output: str = ""          # what the model reads
    summary: str = ""         # one line for Ian and the trace
    error: str = ""
    denied: bool = False
    tool_request_id: str = ""
    data: object = None       # structured result for code (fs.find's matches), never shown to the model


@dataclass
class ToolCtx:
    root: Path
    data_dir: Path
    gov: object
    tid: str
    paths: dict                       # argument name -> resolved canonical path (or app name)
    progress: Callable[[str], None]
    services: dict                    # reminders, opener, journal, drives, connections
    request_id: str = ""


def human_size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"
