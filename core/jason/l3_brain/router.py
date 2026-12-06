"""L3 Router (ADR-0003): cheap request classification. Heuristics first; the small CPU model only
when the heuristics aren't sure, with a hard time limit. Never the big model."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

from jason.l0_runtime.models import parse_json
from jason.l1_perception import Percept

DELIBERATE_WORDS = re.compile(
    r"\b(explain (why|how)|in detail|compare|trade.?offs?|pros and cons|design|plan (out|for)|step by step|walk me through|"
    r"analy[sz]e|figure out|work out|reason about|think (about|through)|what would happen|should i|which is better|"
    r"write (me )?(a|an) (plan|outline|spec|essay|story|summary|letter|email))\b", re.I)
TOOLISH = re.compile(
    r"\b(open|read|list|find|search|delete|move|rename|copy|write to|save|run|launch|create a file|edit the file|look in|"
    r"what('|’)?s in|show me|trash|bin|recycle|tidy|clean up|remove|empty)\b.{0,40}(file|folder|directory|readme|document|app|program|script|desktop|downloads|"
    r"documents|pictures|\.\w{2,4}\b)|"
    r"\b(new|usb|external|plugged|which) drives?\b|\bdrives? (are|is) (plugged|connected)|\bundo (that|it|the|my|your)\b|"
    r"\bwhat (did you|have you) change\b|\bnew folder\b|"
    r"\b(remind me|set (a|an|me a) (timer|reminder|alarm)|timer for|wake me|my reminders|cancel (the|my) reminder)\b|"
    r"\b(open|launch|start|pull up) (up )?(notepad|calc|calculator|explorer|file explorer|paint|mspaint|settings|task manager|"
    r"wordpad|snipping tool)\b", re.I)


FILE_VERBS = re.compile(r"\b(update|edit|change|summari[sz]e|fix|rewrite|clean up|tidy|rename|make|create|write|add|append|"
                        r"read|open|list|find|look|check|count|sort|organi[sz]e|move|delete|copy|save|put)\b", re.I)


# "rename it to Raw Audio", "add that folder to the project": asking her to do something to a thing (2026-12-06)
DO_IT = re.compile(r"\b(rename|move|delete|remove|add|copy|create|make|put|open|start|close|bin|trash|export|import|"
                   r"render|send|upload|tag|sort|organi[sz]e)\b.{0,60}\b(it|that|this|them|those|these|project|projects|"
                   r"folder|file|files|track|clip|song|video|photo|image|note|notes|idea|ideas|list|playlist|album)\b",
                   re.I)


@dataclass
class Route:
    request_class: str
    path: str
    confidence: float
    reason: str
    source: str = "heuristic"
    persona_feedback: bool = False


def heuristic(p: Percept) -> Route:
    words = next((h["value"] for h in p.hints if h["name"] == "words"), len(p.text.split()))
    if p.hint("persona_feedback"):
        return Route("chit_chat", "fast", 0.9, "feedback about how I talk", persona_feedback=True)
    if p.hint("greeting") or p.hint("thanks"):
        return Route("chit_chat", "fast", 0.97, "greeting or thanks")
    if TOOLISH.search(p.text) or (p.hint("mentions_path") and FILE_VERBS.search(p.text)) or DO_IT.search(p.text):
        return Route("task_tool", "deliberate", 0.85, "needs a tool (files, apps, reminders, scripts)")
    if DELIBERATE_WORDS.search(p.text) or p.hint("multi_step"):
        return Route("task_multi" if p.hint("multi_step") else "factual_q", "deliberate", 0.8, "asks for careful reasoning")
    if words > 60:
        return Route("task_multi", "deliberate", 0.7, "long, detailed message")
    if p.hint("follow_up") and words <= 12:
        return Route("follow_up", "fast", 0.8, "short follow-up")
    if p.hint("has_question") and words <= 30:
        return Route("factual_q", "fast", 0.8, "short question")
    if words <= 8:
        return Route("chit_chat", "fast", 0.7, "short message")
    return Route("factual_q", "fast", 0.55, "no strong signal")


def route(p: Percept, model_call=None, timeout_s: float = 1.2, app_names: list[str] | None = None) -> Route:
    """model_call(system_suffix, user) -> text, used only when heuristics are under 0.6 confident.
    app_names: Ian's connected apps (ADR-0018); naming one means a tool request."""
    low = p.text.lower()
    if app_names and any(n and n.lower() in low for n in app_names):
        return Route("task_tool", "deliberate", 0.85, "mentions a connected app")
    r = heuristic(p)
    if r.confidence >= 0.6 or model_call is None:
        return r
    box: dict = {}

    def ask() -> None:
        try:
            box["out"] = model_call(p.text)
        except Exception:  # noqa: BLE001
            box["out"] = None

    t = threading.Thread(target=ask, daemon=True)
    t0 = time.perf_counter()
    t.start()
    t.join(timeout_s)
    data = parse_json(box.get("out") or "") if "out" in box else None
    if not data or data.get("path") not in ("fast", "deliberate"):
        r.reason += f"; router model {'timed out' if t.is_alive() else 'unclear'} after {int((time.perf_counter() - t0) * 1000)} ms"
        return r
    return Route(str(data.get("request_class", r.request_class)), data["path"], float(data.get("confidence", 0.6)),
                 str(data.get("reason", "router model"))[:120], source="model")
