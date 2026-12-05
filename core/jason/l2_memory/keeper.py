"""The memory keeper (ADR-0022 §3): Truly's background note-taker.

When she's idle (not answering, nothing typed for a little while) it uses her own brain model, through the L0
adapter, to:
1. fold the older turns of a long conversation into a running summary, so she keeps its start in mind;
2. give each finished conversation a title and a short summary;
3. pick out lasting facts about Ian from what it read.
Never on the request path: one small job at a time, and only between conversations. If the model isn't running,
it waits. A conversation it can't sum up after three tries is skipped.
"""
from __future__ import annotations

import json
import threading
import time

from jason.l0_runtime.ids import ulid

DIGEST_VERSION = "1"
DIGEST_PROMPT = """STAGE: MEMORY_DIGEST
You are Truly's memory. You read part of a conversation between Ian and Truly (his local assistant) and write down
what is worth keeping. Write in plain English, in the third person ("Ian…", "Truly…"). Never invent anything that
isn't in the conversation.

Return JSON with:
- "title": 3 to 7 words naming what the conversation was about, like "Planning the garden shed".
- "summary": at most 4 short sentences. What Ian wanted, what was decided or done, anything left open.
  If an EARLIER SUMMARY is given, fold it in so the summary covers the whole conversation so far.
- "facts": lasting facts about Ian that will still be true next month: people in his life, his projects, his
  preferences, his routines, his hardware, things he asked Truly to keep in mind. One fact per item, short, about Ian
  ("Ian's sister is called Ana"). Skip small talk, one-off tasks, the weather, and anything Truly said about herself.
  Most conversations have no new facts: an empty list is normal.
  If a new fact updates one in KNOWN FACTS (Ian moved, changed jobs, changed his mind), put that fact's id in
  "replaces". Skip facts that are already known."""

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "facts": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "replaces": {"type": "string"}}, "required": ["text"]}},
    },
    "required": ["title", "summary", "facts"],
}

ROLL_BATCH = 6          # fold older turns into the running summary this many at a time
SHORT_CHARS = 240       # a conversation shorter than this is summed up without the model
TRANSCRIPT_CHARS = 12000
MAX_FACTS_PER_DIGEST = 6


def _parse(text: str) -> dict | None:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    try:
        d = json.loads(t[t.find("{"): t.rfind("}") + 1]) if "{" in t else None
    except json.JSONDecodeError:
        return None
    if not isinstance(d, dict) or not isinstance(d.get("summary"), str):
        return None
    return d


def transcript(turns: list[dict], limit: int = TRANSCRIPT_CHARS) -> str:
    lines = [("Ian" if t["role"] == "user" else "Truly") + ": " + " ".join(t["text"].split())[:600] for t in turns]
    out, used = [], 0
    for line in reversed(lines):          # keep the newest if it's too long
        if used + len(line) > limit:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(reversed(out))


class Keeper:
    def __init__(self, memory, models, *, idle=lambda: True, quiet_s: float = 20.0, every_s: float = 15.0,
                 working_turns: int | None = None):
        from . import WORKING_TURNS
        self.memory, self.models, self.idle = memory, models, idle
        self.quiet_s, self.every_s = quiet_s, every_s
        self.working_turns = working_turns or WORKING_TURNS
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._busy = False
        self._last_activity = time.time()
        self._thread: threading.Thread | None = None
        self._roll_fails: dict[str, int] = {}

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="MemoryKeeper", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def nudge(self) -> None:
        self._last_activity = time.time()
        self._wake.set()

    def state(self) -> str:
        return "working" if self._busy else "idle"

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.every_s)
            self._wake.clear()
            if self._stop.is_set():
                return
            # Wait for a quiet moment: a job never competes with an answer Ian is waiting for.
            if time.time() - self._last_activity < self.quiet_s:
                time.sleep(min(self.quiet_s, 2.0))
                self._wake.set()
                continue
            try:
                while not self._stop.is_set() and self.idle() and self.tick():
                    pass
            except Exception as exc:  # noqa: BLE001 — the keeper must never take Truly down
                self.memory._pub("memory.extract.completed", {"record_id": "keeper", "facts_written": 0,
                                 "facts_queued": 0, "summary": f"keeper error: {type(exc).__name__}"[:140],
                                 "error": str(exc)[:300]}, level="error")

    # ------------------------------------------------------------ the work
    def tick(self) -> bool:
        """Do one job. True if it did something (so there may be more), False when there's nothing to do."""
        self.memory.close_stale()
        provider = self.models.provider("brain") if self.models is not None else None
        for s in self.memory.open_sessions():
            turns = self.memory.session_turns(s["id"], after=s["rolled_upto"])
            older = turns[:-self.working_turns] if len(turns) > self.working_turns else []
            if len(older) >= ROLL_BATCH and provider is not None and self._roll_fails.get(s["id"], 0) < 3:
                return self._digest(s, older, provider, kind="rolling")
        for s in self.memory.sessions_to_digest(limit=1):
            turns = self.memory.session_turns(s["id"], after=s["rolled_upto"])
            if not turns and not s["rolling"]:
                self.memory.set_summary(s["id"], "", "")
                return True
            if not s["rolling"] and sum(len(t["text"]) for t in turns) < SHORT_CHARS:
                first = next((t["text"] for t in turns if t["role"] == "user"), turns[0]["text"])
                self.memory.set_summary(s["id"], " ".join(first.split())[:60], "Ian said: " + " ".join(first.split())[:200])
                return True
            if provider is None:
                return False
            return self._digest(s, turns, provider, kind="final")
        return False

    def _digest(self, s: dict, turns: list[dict], provider, *, kind: str) -> bool:
        mem = self.memory
        span = ulid()
        t0 = time.perf_counter()
        self._busy = True
        mem._pub("memory.extract.started", {"record_id": s["id"], "kind": kind, "turns": len(turns)},
                 thread_id=s["thread_id"], span=span)
        known = mem.facts()[-40:]
        user = []
        if known:
            user.append("KNOWN FACTS:\n" + "\n".join(f"[{f['id']}] {f['text']}" for f in known))
        if s.get("rolling"):
            user.append("EARLIER SUMMARY:\n" + s["rolling"])
        user.append(("CONVERSATION (continues)" if kind == "rolling" else "CONVERSATION") + ":\n" + transcript(turns))
        msgs = [{"role": "system", "content": DIGEST_PROMPT}, {"role": "user", "content": "\n\n".join(user)}]
        try:
            res = provider.complete(msgs, max_tokens=500, temperature=0.1, json_schema=DIGEST_SCHEMA)
            d = _parse(res.text)
        except Exception as exc:  # noqa: BLE001 — model down or timed out: try again later
            d, res = None, None
            err = f"{type(exc).__name__}: {exc}"[:300]
        else:
            err = "" if d else "the model's answer wasn't the JSON I asked for"
        finally:
            self._busy = False
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if d is None:
            if kind == "final":
                mem.digest_failed(s["id"])
            else:
                self._roll_fails[s["id"]] = self._roll_fails.get(s["id"], 0) + 1
            mem._pub("memory.extract.completed", {"record_id": s["id"], "kind": kind, "facts_written": 0,
                     "facts_queued": 0, "duration_ms": ms, "error": err,
                     "summary": "couldn't sum this conversation up; will try again"}, thread_id=s["thread_id"],
                     span=span, level="warn")
            return False
        known_ids = {f["id"] for f in known}
        written = 0
        for f in (d.get("facts") or [])[:MAX_FACTS_PER_DIGEST]:
            if not isinstance(f, dict) or not str(f.get("text") or "").strip():
                continue
            rep = f.get("replaces") if f.get("replaces") in known_ids else None
            mem.save_fact(str(f["text"]), source="truly", session_id=s["id"], replaces=rep, thread_id=s["thread_id"],
                          root=span)
            written += 1
        summary = " ".join(str(d.get("summary") or "").split())[:900]
        title = " ".join(str(d.get("title") or "").split())[:80]
        if kind == "rolling":
            mem.set_rolling(s["id"], summary, turns[-1]["id"])
        else:
            mem.set_summary(s["id"], title, summary)
        mem._pub("memory.extract.completed", {
            "record_id": s["id"], "kind": kind, "facts_written": written, "facts_queued": 0, "duration_ms": ms,
            "model": getattr(res, "model", ""), "prompt_version": f"memory_digest@{DIGEST_VERSION}",
            "summary": (f"{'summed up earlier turns' if kind == 'rolling' else 'summed up: ' + title}; "
                        f"{written} fact{'s' if written != 1 else ''}")[:140]},
            thread_id=s["thread_id"], span=span)
        return True
