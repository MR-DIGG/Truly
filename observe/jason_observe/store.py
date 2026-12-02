"""L6 trace store (L6 §4): SQLite events + per-trace metrics; spans derived on read.

Spans are rebuilt from events on demand (they're a pure function of the events), so the store
can never disagree with the log.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, seq INTEGER, ts TEXT, type TEXT, layer TEXT, request_id TEXT,
  thread_id TEXT, span_id TEXT, parent_span_id TEXT, level TEXT, source TEXT, body TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_request ON events(request_id, id);
CREATE INDEX IF NOT EXISTS ix_events_type ON events(type);
CREATE TABLE IF NOT EXISTS traces (
  request_id TEXT PRIMARY KEY, thread_id TEXT, started_at TEXT, ended_at TEXT, path TEXT,
  request_class TEXT, outcome TEXT, percept TEXT, preview TEXT, metrics TEXT, event_count INTEGER
);
CREATE INDEX IF NOT EXISTS ix_traces_started ON traces(started_at);
CREATE TABLE IF NOT EXISTS ingest_state (file TEXT PRIMARY KEY, offset INTEGER, last_seq INTEGER);
"""

TERMINAL = {"brain.commit": "committed", "brain.cancelled": "cancelled"}


def parse_ts(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").timestamp() * 1000.0


def span_name(event: dict) -> str:
    t, p = event["type"], event.get("payload") or {}
    if t.startswith("percept."):
        return "perceive"
    if t.startswith(("memory.recall", "memory.store")):
        return "recall"
    if t.startswith(("memory.write", "memory.extract")):
        return "remember"
    if t.startswith("brain.route"):
        return "route"
    if t.startswith("brain.plan"):
        return "plan"
    if t == "brain.step.model_call":
        sid = str(p.get("step_id", ""))
        if sid == "plan":
            return "plan"
        if sid == "draft":
            return "draft"
        if sid.startswith("critique"):
            return "critique:" + sid.split("-", 1)[-1]
    if t.startswith("brain.step"):
        return f"step:{p.get('step_id', '?')}"
    if t == "brain.waiting_for_user" or t == "brain.resumed":
        return "waiting"
    if t.startswith("brain.draft"):
        return "draft"
    if t.startswith("brain.critique"):
        return f"critique:{p.get('loop_index', 0)}"
    if t == "brain.commit":
        return "commit"
    if t.startswith(("tool.", "policy.decision")):
        return f"tool:{p.get('capability', '')}"
    if t.startswith("voice."):
        return "express"
    if t.startswith("persona."):
        return "persona"
    if t == "brain.error":
        return "error"
    return t.split(".")[0]


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ------------------------------------------------------------- ingest state
    def get_offset(self, file: str) -> tuple[int, int]:
        row = self.db.execute("SELECT offset, last_seq FROM ingest_state WHERE file=?", (file,)).fetchone()
        return (row["offset"], row["last_seq"]) if row else (0, 0)

    def set_offset(self, file: str, offset: int, last_seq: int) -> None:
        with self._lock:
            self.db.execute("INSERT INTO ingest_state(file, offset, last_seq) VALUES(?,?,?) "
                            "ON CONFLICT(file) DO UPDATE SET offset=excluded.offset, last_seq=excluded.last_seq",
                            (file, offset, last_seq))

    # ------------------------------------------------------------------ writes
    def add(self, event: dict, source: str) -> bool:
        with self._lock:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO events(id, seq, ts, type, layer, request_id, thread_id, span_id, "
                "parent_span_id, level, source, body) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (event["id"], event.get("seq"), event["ts"], event["type"], event.get("layer"),
                 event.get("request_id"), event.get("thread_id"), event.get("span_id"),
                 event.get("parent_span_id"), event.get("level"), source,
                 json.dumps(event, ensure_ascii=False)))
            if cur.rowcount and event.get("request_id") and event.get("layer") != "L6":
                self._update_trace(event)
            return bool(cur.rowcount)

    def commit(self) -> None:
        with self._lock:
            self.db.commit()

    def _update_trace(self, e: dict) -> None:
        rid = e["request_id"]
        row = self.db.execute("SELECT * FROM traces WHERE request_id=?", (rid,)).fetchone()
        if row is None:
            self.db.execute("INSERT INTO traces(request_id, thread_id, started_at, ended_at, outcome, metrics, "
                            "event_count) VALUES (?,?,?,?,?,?,0)",
                            (rid, e.get("thread_id"), e["ts"], e["ts"], "active", "{}"))
            row = self.db.execute("SELECT * FROM traces WHERE request_id=?", (rid,)).fetchone()
        m = json.loads(row["metrics"] or "{}")
        t, p = e["type"], e.get("payload") or {}
        ts = parse_ts(e["ts"])
        start = parse_ts(row["started_at"])
        upd: dict = {"ended_at": e["ts"], "event_count": (row["event_count"] or 0) + 1}
        if t == "percept.received":
            m["t_percept"] = ts
        base = m.get("t_percept", start)
        if t == "percept.normalized":
            upd["percept"] = p.get("percept_summary", "")
        if t == "brain.route.decided":
            upd["path"], upd["request_class"] = p.get("path"), p.get("request_class")
            m.setdefault("ttfp_ms", round(ts - base, 1))
        if t == "brain.route.escalated":
            m["escalated"] = True
            upd["path"] = "deliberate"
        if t in ("voice.first_words", "voice.shaping.completed"):
            m.setdefault("ttft_ms", round(ts - base, 1))
        if t == "voice.delivered":
            m["ttc_ms"] = round(ts - base, 1)
        if t == "brain.step.model_call":
            m["model_calls"] = m.get("model_calls", 0) + 1
            m["tokens"] = m.get("tokens", 0) + int(p.get("input_tokens", 0)) + int(p.get("output_tokens", 0))
        if t == "tool.requested":
            m["tool_calls"] = m.get("tool_calls", 0) + 1
        if t == "brain.critique.completed" and p.get("verdict") == "revise":
            m["revisions"] = m.get("revisions", 0) + 1
        if t == "brain.waiting_for_user":
            upd["outcome"] = "waiting_for_user"
        if t == "brain.resumed":
            upd["outcome"] = "active"
        if t == "brain.error":
            m["errors"] = m.get("errors", 0) + 1
        if t in TERMINAL:
            upd["outcome"] = TERMINAL[t]
            if t == "brain.commit":
                upd["preview"] = p.get("final_preview", "")
                m["flags"] = p.get("flags", [])
        upd["metrics"] = json.dumps(m)
        sets = ", ".join(f"{k}=?" for k in upd)
        self.db.execute(f"UPDATE traces SET {sets} WHERE request_id=?", (*upd.values(), rid))

    # ------------------------------------------------------------------- reads
    def traces(self, limit: int = 50, request_class: str | None = None, q: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM traces", []
        where = []
        if request_class:
            where.append("request_class=?")
            args.append(request_class)
        if q:
            where.append("(percept LIKE ? OR preview LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self.db.execute(sql, args).fetchall()
        return [self._trace_row(r) for r in rows]

    @staticmethod
    def _trace_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["metrics"] = json.loads(d.get("metrics") or "{}")
        d["metrics"].pop("t_percept", None)
        return d

    def trace(self, request_id: str) -> dict | None:
        with self._lock:
            row = self.db.execute("SELECT * FROM traces WHERE request_id=?", (request_id,)).fetchone()
            if not row:
                return None
            events = [json.loads(r["body"]) for r in self.db.execute(
                "SELECT body FROM events WHERE request_id=? ORDER BY id", (request_id,))]
        return {"trace": self._trace_row(row), "events": events, "spans": build_spans(events)}

    def events_for(self, request_id: str) -> list[dict]:
        with self._lock:
            return [json.loads(r["body"]) for r in self.db.execute(
                "SELECT body FROM events WHERE request_id=? ORDER BY id", (request_id,))]

    def recent_events(self, limit: int = 300) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT body FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r["body"]) for r in reversed(rows)]

    def metric_series(self, n: int = 100) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT path, metrics FROM traces WHERE outcome='committed' "
                                   "ORDER BY started_at DESC LIMIT ?", (n,)).fetchall()
        return [{"path": r["path"], **json.loads(r["metrics"] or "{}")} for r in rows]

    # --------------------------------------------------------------- retention (ADR-0013 §9)
    def prune_oldest(self, fraction: float = 0.1) -> tuple[int, str | None]:
        """Delete the oldest `fraction` of stored events, and every trace that started by then (with its events).
        Returns (events deleted, the cutoff timestamp)."""
        with self._lock:
            total = self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            if not total:
                return 0, None
            k = max(1, int(total * fraction))
            cutoff = self.db.execute("SELECT ts FROM events ORDER BY ts LIMIT 1 OFFSET ?", (k - 1,)).fetchone()[0]
            before = self.db.total_changes
            self.db.execute("DELETE FROM events WHERE request_id IN "
                            "(SELECT request_id FROM traces WHERE started_at <= ?)", (cutoff,))
            self.db.execute("DELETE FROM events WHERE ts <= ?", (cutoff,))
            deleted = self.db.total_changes - before
            self.db.execute("DELETE FROM traces WHERE started_at <= ?", (cutoff,))
            self.db.commit()
            return deleted, cutoff

    def compact(self) -> None:
        """Give the space back to the disk: SQLite keeps freed pages until VACUUM, and the WAL until a checkpoint."""
        with self._lock:
            self.db.commit()
            self.db.execute("VACUUM")
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def oldest_ts(self) -> str | None:
        with self._lock:
            row = self.db.execute("SELECT MIN(ts) FROM events").fetchone()
        return row[0] if row else None

    def counts(self) -> dict:
        with self._lock:
            ev = self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            tr = self.db.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
        return {"events": ev, "traces": tr}


def build_spans(events: list[dict]) -> list[dict]:
    spans: dict[str, dict] = {}
    for e in events:
        if e.get("layer") == "L6":
            continue  # the observer's own bookkeeping isn't part of the trace
        sid = e.get("span_id") or "root"
        s = spans.get(sid)
        if s is None:
            s = spans[sid] = {"span_id": sid, "parent_span_id": e.get("parent_span_id"), "layer": e.get("layer"),
                              "name": "request" if not e.get("parent_span_id") else span_name(e),
                              "started_at": e["ts"], "ended_at": e["ts"], "status": "ok", "event_ids": []}
        s["ended_at"] = e["ts"]
        s["event_ids"].append(e["id"])
        if e.get("level") in ("warn", "error") or e["type"].endswith((".failed", ".error", ".denied")):
            s["status"] = "error" if e.get("level") == "error" or e["type"].endswith(("failed", "error")) else "warn"
    for s in spans.values():
        s["duration_ms"] = round(parse_ts(s["ended_at"]) - parse_ts(s["started_at"]), 1)
    return list(spans.values())
