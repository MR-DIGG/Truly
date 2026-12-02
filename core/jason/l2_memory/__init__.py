"""L2 Memory, Phase 2 scope (L2 spec): working memory + episodic memory in data/memory.sqlite.

- Working: the turns of the current thread (who said what), loaded in full up to a budget.
- Episodic: every exchange as a record; recalled by keyword (SQLite FTS5 when available,
  LIKE otherwise) plus recency, excluding turns already in working memory.
Semantic and procedural stores arrive in Phase 3; recall reports them as misses so the trace is honest.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid, utc_now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, thread_id TEXT, request_id TEXT, role TEXT, text TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_turns_thread ON turns(thread_id, id);
CREATE TABLE IF NOT EXISTS episodic (record_id TEXT PRIMARY KEY, request_id TEXT, thread_id TEXT, percept TEXT,
  response TEXT, salience REAL, at TEXT);
"""
_STOP = set("""a an the and or but if then so to of in on at for with by from up about into over after is are was were be
been being am i you he she it we they me him her us them my your our their this that these those what which who whom
whose do does did done have has had can could should would will just not no yes ok okay please hey hi""".split())


@dataclass
class Context:
    working: list[dict] = field(default_factory=list)
    episodic: list[dict] = field(default_factory=list)
    provenance: list[str] = field(default_factory=list)
    partial: bool = False


SESSION_GAP_S = 2 * 3600  # a pause this long ends a conversation; older turns are recalled by search, not replayed


def _ts(at: str) -> float:
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _current_session(rows_newest_first: list, gap_s: float) -> list:
    """Keep only the turns of the current conversation: stop at the first pause longer than gap_s
    (including the pause between the newest turn and now)."""
    kept, later = [], time.time()
    for r in rows_newest_first:
        t = _ts(r["at"])
        if later - t > gap_s:
            break
        kept.append(r)
        later = t
    return kept


class Memory:
    def __init__(self, path: Path, bus: EventBus):
        self.bus = bus
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.fts = True
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS episodic_fts USING fts5(record_id UNINDEXED, body)")
        except sqlite3.OperationalError:
            self.fts = False
        self.db.commit()

    # ----------------------------------------------------------------- write
    def add_turn(self, thread_id: str, request_id: str, role: str, text: str) -> None:
        with self._lock:
            self.db.execute("INSERT INTO turns VALUES (?,?,?,?,?,?)", (ulid(), thread_id, request_id, role, text, utc_now_iso()))
            self.db.commit()

    def remember(self, *, request_id: str, thread_id: str, percept: str, response: str, salience: float,
                 span: str, root: str) -> str:
        rid = ulid()
        with self._lock:
            self.db.execute("INSERT INTO episodic VALUES (?,?,?,?,?,?,?)",
                            (rid, request_id, thread_id, percept, response, salience, utc_now_iso()))
            if self.fts:
                self.db.execute("INSERT INTO episodic_fts(record_id, body) VALUES (?,?)", (rid, f"{percept}\n{response}"))
            self.db.commit()
        self.bus.publish("memory.write.episodic", {"request_id": request_id, "record_id": rid, "salience": salience},
                         request_id=request_id, thread_id=thread_id, span_id=span, parent_span_id=root)
        return rid

    # ------------------------------------------------------------------ read
    def recall(self, text: str, *, request_id: str, thread_id: str, root: str, deliberate: bool,
               working_turns: int = 12, session_gap_s: float = SESSION_GAP_S) -> Context:
        span = ulid()
        t0 = time.perf_counter()
        pub = lambda t, p, level="info": self.bus.publish(t, {"request_id": request_id, **p}, request_id=request_id,
                                                         thread_id=thread_id, span_id=span, parent_span_id=root, level=level)
        pub("memory.recall.started", {"budget_tokens": 3000 if deliberate else 1200})
        ctx = Context()
        with self._lock:
            # The request being answered is not "earlier conversation": the brain adds Ian's message itself.
            # (Including it here sent every message to the model twice; ADR-0013 §4.)
            rows = self.db.execute("SELECT * FROM turns WHERE thread_id=? AND request_id IS NOT ? ORDER BY id DESC LIMIT ?",
                                   (thread_id, request_id, working_turns)).fetchall()
        rows = _current_session(rows, session_gap_s)
        ctx.working = [{"role": r["role"], "text": r["text"], "request_id": r["request_id"]} for r in reversed(rows)]
        if ctx.working:
            pub("memory.store.hit", {"store": "working", "item_id": rows[0]["id"], "score": 1.0, "count": len(rows)})
        else:
            pub("memory.store.miss", {"store": "working"})
        in_working = {r["request_id"] for r in rows}
        hits = self._search(text, limit=4 if deliberate else 2, exclude=in_working)
        for h in hits:
            ctx.episodic.append(h)
            ctx.provenance.append(h["record_id"])
            pub("memory.store.hit", {"store": "episodic", "item_id": h["record_id"], "score": h["score"]})
        if not hits:
            pub("memory.store.miss", {"store": "episodic"})
        for store in ("semantic", "procedural"):
            pub("memory.store.miss", {"store": store, "reason": "arrives in Phase 3"})
        dur = round((time.perf_counter() - t0) * 1000, 1)
        pub("memory.recall.completed", {
            "counts": {"working": len(ctx.working), "episodic": len(ctx.episodic), "semantic": 0, "procedural": 0},
            "duration_ms": dur, "provenance_ids": ctx.provenance,
            "summary": f"{len(ctx.working)} recent turns, {len(ctx.episodic)} earlier exchange{'s' if len(ctx.episodic) != 1 else ''}"})
        return ctx

    def _search(self, text: str, limit: int, exclude: set[str]) -> list[dict]:
        words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP][:8]
        if not words:
            return []
        with self._lock:
            if self.fts:
                q = " OR ".join(f'"{w}"' for w in words)
                rows = self.db.execute(
                    "SELECT e.*, bm25(episodic_fts) AS rank FROM episodic_fts JOIN episodic e USING(record_id) "
                    "WHERE episodic_fts MATCH ? ORDER BY rank LIMIT ?", (q, limit * 3)).fetchall()
            else:
                like = " OR ".join("(percept LIKE ? OR response LIKE ?)" for _ in words)
                args = [a for w in words for a in (f"%{w}%", f"%{w}%")]
                rows = self.db.execute(f"SELECT *, 0 AS rank FROM episodic WHERE {like} ORDER BY at DESC LIMIT ?",
                                       (*args, limit * 3)).fetchall()
        out = []
        for r in rows:
            if r["request_id"] in exclude:
                continue
            out.append({"record_id": r["record_id"], "percept": r["percept"], "response": r["response"], "at": r["at"],
                        "score": round(1.0 / (1.0 + abs(float(r["rank"] or 0))), 2)})
            if len(out) >= limit:
                break
        return out

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def history(self, thread_id: str, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM turns WHERE thread_id=? ORDER BY id DESC LIMIT ?", (thread_id, limit)).fetchall()
        return [{"role": r["role"], "text": r["text"], "request_id": r["request_id"], "at": r["at"]} for r in reversed(rows)]
