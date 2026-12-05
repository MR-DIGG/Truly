"""L2 Memory (L2 spec; ADR-0022): short-term and long-term memory in data/memory.sqlite.

Short-term (this conversation):
- A conversation ("session") starts with the first message after a 2-hour pause, or after Ian presses
  New conversation. Its turns are recalled word for word, the last 12 of them.
- When a conversation runs longer than that, the older turns are folded into a running summary (the keeper does it
  in the background), so she still knows how it started.

Long-term (across conversations):
- Facts about Ian (the semantic store): saved straight away when he says "remember that…", and noticed by the keeper
  when a conversation ends. Always in mind, within a budget. He sees and forgets them in History.
- Conversation summaries: each finished conversation gets a title and a few sentences. The last one is always in
  mind; others come back when what he says matches them.
- Every exchange (the episodic store), recalled by keyword (SQLite FTS5 when available, LIKE otherwise).
Procedural memory is still to come; recall reports it as a miss so the trace stays honest.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid, utc_now_iso

from . import instructions

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, thread_id TEXT, request_id TEXT, role TEXT, text TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_turns_thread ON turns(thread_id, id);
CREATE TABLE IF NOT EXISTS episodic (record_id TEXT PRIMARY KEY, request_id TEXT, thread_id TEXT, percept TEXT,
  response TEXT, salience REAL, at TEXT);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, thread_id TEXT, started_at TEXT, last_at TEXT, ended_at TEXT,
  end_reason TEXT, turns INTEGER DEFAULT 0, title TEXT, summary TEXT, rolling TEXT, rolled_upto TEXT,
  digested INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_sessions_thread ON sessions(thread_id, id);
CREATE TABLE IF NOT EXISTS facts (id TEXT PRIMARY KEY, text TEXT, source TEXT, session_id TEXT, request_id TEXT,
  created_at TEXT, updated_at TEXT, forgotten_at TEXT, forgot_reason TEXT);
"""
_STOP = set("""a an the and or but if then so to of in on at for with by from up about into over after is are was were be
been being am i you he she it we they me him her us them my your our their this that these those what which who whom
whose do does did done have has had can could should would will just not no yes ok okay please hey hi ian ian's truly
remember forget""".split())

SESSION_GAP_S = 2 * 3600  # a pause this long ends a conversation; older turns are recalled by search, not replayed
WORKING_TURNS = 12        # turns of the current conversation recalled word for word
FACTS_BUDGET_CHARS = 1600  # about 400 tokens of facts about Ian in every prompt
RECENT_SUMMARY_DAYS = 7   # the last conversation's summary is always in mind if it ended within this many days


@dataclass
class Context:
    working: list[dict] = field(default_factory=list)
    episodic: list[dict] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)          # long-term facts about Ian
    conversations: list[dict] = field(default_factory=list)  # summaries of earlier conversations
    rolling: str = ""                                        # summary of this conversation's older turns
    note: str = ""                                           # what she just remembered or forgot, so she can say so
    session_id: str | None = None
    provenance: list[str] = field(default_factory=list)
    partial: bool = False


def _ts(at: str | None) -> float:
    try:
        return datetime.fromisoformat((at or "").replace("Z", "+00:00")).timestamp()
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


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']{3,}", (text or "").lower()) if w not in _STOP}


def _similar(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 1.0 if a.strip().lower() == b.strip().lower() else 0.0
    return len(wa & wb) / len(wa | wb)


class Memory:
    def __init__(self, path: Path, bus: EventBus, *, session_gap_s: float = SESSION_GAP_S):
        self.bus = bus
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.session_gap_s = session_gap_s
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.fts = True
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS episodic_fts USING fts5(record_id UNINDEXED, body)")
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(id UNINDEXED, body)")
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(id UNINDEXED, body)")
        except sqlite3.OperationalError:
            self.fts = False
        self._migrate()
        self.db.commit()
        self.keeper = None

    # ------------------------------------------------------------- migration
    def _migrate(self) -> None:
        """Before ADR-0022 turns had no session. Give every old turn one, split at 2-hour pauses, so earlier
        conversations get summaries too (the keeper writes them in the background, when she's idle)."""
        for table in ("turns", "episodic"):
            cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if "session_id" not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN session_id TEXT")
        self.db.execute("CREATE INDEX IF NOT EXISTS ix_turns_session ON turns(session_id, id)")
        rows = self.db.execute("SELECT id, thread_id, request_id, at FROM turns WHERE session_id IS NULL "
                               "ORDER BY thread_id, id").fetchall()
        if not rows:
            return
        cur: dict | None = None
        for r in rows:
            t = _ts(r["at"])
            if cur is None or cur["thread"] != r["thread_id"] or t - cur["last"] > self.session_gap_s:
                if cur is not None:
                    self._backfill_close(cur)
                cur = {"id": ulid(), "thread": r["thread_id"], "first": r["at"], "last": t, "last_at": r["at"], "n": 0}
                self.db.execute("INSERT INTO sessions (id, thread_id, started_at, last_at) VALUES (?,?,?,?)",
                                (cur["id"], r["thread_id"], r["at"], r["at"]))
            cur["last"], cur["last_at"], cur["n"] = t, r["at"], cur["n"] + 1
            self.db.execute("UPDATE turns SET session_id=? WHERE id=?", (cur["id"], r["id"]))
            self.db.execute("UPDATE episodic SET session_id=? WHERE request_id=? AND session_id IS NULL",
                            (cur["id"], r["request_id"]))
        if cur is not None:
            self._backfill_close(cur, keep_open=time.time() - cur["last"] <= self.session_gap_s)

    def _backfill_close(self, cur: dict, keep_open: bool = False) -> None:
        self.db.execute("UPDATE sessions SET last_at=?, turns=?, ended_at=?, end_reason=? WHERE id=?",
                        (cur["last_at"], cur["n"], None if keep_open else cur["last_at"],
                         None if keep_open else "pause", cur["id"]))

    # -------------------------------------------------------------- sessions
    def _pub(self, type: str, payload: dict, *, thread_id: str | None = None, request_id: str | None = None,
             span: str | None = None, root: str | None = None, level: str = "info") -> None:
        self.bus.publish(type, payload, request_id=request_id, thread_id=thread_id, span_id=span or ulid(),
                         parent_span_id=root, level=level)

    def _open_session(self, thread_id: str):
        return self.db.execute("SELECT * FROM sessions WHERE thread_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
                               (thread_id,)).fetchone()

    def current_session(self, thread_id: str) -> dict | None:
        """The conversation in progress, or None if the last one has ended (or paused long enough to end)."""
        with self._lock:
            s = self._open_session(thread_id)
        if s is None or time.time() - _ts(s["last_at"]) > self.session_gap_s:
            return None
        return dict(s)

    def _end(self, s, reason: str, actor: str = "truly") -> None:
        at = s["last_at"] if reason == "pause" else utc_now_iso()
        self.db.execute("UPDATE sessions SET ended_at=?, end_reason=? WHERE id=?", (at, reason, s["id"]))
        self.db.commit()
        self._pub("memory.session.ended", {"session_id": s["id"], "reason": reason, "turns": s["turns"] or 0,
                                           "actor": actor}, thread_id=s["thread_id"])
        if self.keeper is not None:
            self.keeper.nudge()

    def _session_for(self, thread_id: str, request_id: str | None) -> str:
        s = self._open_session(thread_id)
        if s is not None and time.time() - _ts(s["last_at"]) > self.session_gap_s:
            self._end(s, "pause")
            s = None
        if s is not None:
            return s["id"]
        sid, now = ulid(), utc_now_iso()
        self.db.execute("INSERT INTO sessions (id, thread_id, started_at, last_at) VALUES (?,?,?,?)",
                        (sid, thread_id, now, now))
        self.db.commit()
        self._pub("memory.session.started", {"session_id": sid, "reason": "first message"},
                  thread_id=thread_id, request_id=request_id)
        return sid

    def new_session(self, thread_id: str = "main", actor: str = "ian") -> dict:
        """Ian pressed New conversation: end this one now. The next message starts a fresh conversation."""
        with self._lock:
            s = self._open_session(thread_id)
            if s is None:
                return {"ended": None}
            self._end(s, "new_conversation", actor)
        return {"ended": s["id"]}

    def close_stale(self) -> int:
        """End conversations that have sat quiet past the gap, so the keeper can sum them up."""
        n = 0
        with self._lock:
            for s in self.db.execute("SELECT * FROM sessions WHERE ended_at IS NULL").fetchall():
                if time.time() - _ts(s["last_at"]) > self.session_gap_s:
                    self._end(s, "pause")
                    n += 1
        return n

    # ----------------------------------------------------------------- write
    def add_turn(self, thread_id: str, request_id: str, role: str, text: str) -> str:
        with self._lock:
            sid = self._session_for(thread_id, request_id)
            now = utc_now_iso()
            self.db.execute("INSERT INTO turns (id, thread_id, request_id, role, text, at, session_id) "
                            "VALUES (?,?,?,?,?,?,?)", (ulid(), thread_id, request_id, role, text, now, sid))
            self.db.execute("UPDATE sessions SET last_at=?, turns=turns+1 WHERE id=?", (now, sid))
            self.db.commit()
        return sid

    def remember(self, *, request_id: str, thread_id: str, percept: str, response: str, salience: float,
                 span: str, root: str) -> str:
        rid = ulid()
        with self._lock:
            row = self.db.execute("SELECT session_id FROM turns WHERE request_id=? LIMIT 1", (request_id,)).fetchone()
            self.db.execute("INSERT INTO episodic (record_id, request_id, thread_id, percept, response, salience, at, "
                            "session_id) VALUES (?,?,?,?,?,?,?,?)",
                            (rid, request_id, thread_id, percept, response, salience, utc_now_iso(),
                             row["session_id"] if row else None))
            if self.fts:
                self.db.execute("INSERT INTO episodic_fts(record_id, body) VALUES (?,?)", (rid, f"{percept}\n{response}"))
            self.db.commit()
        self.bus.publish("memory.write.episodic", {"request_id": request_id, "record_id": rid, "salience": salience},
                         request_id=request_id, thread_id=thread_id, span_id=span, parent_span_id=root)
        if self.keeper is not None:
            self.keeper.nudge()
        return rid

    # ----------------------------------------------------------------- facts
    def facts(self, include_forgotten: bool = False) -> list[dict]:
        with self._lock:
            q = "SELECT * FROM facts" + ("" if include_forgotten else " WHERE forgotten_at IS NULL") + " ORDER BY id"
            return [dict(r) for r in self.db.execute(q).fetchall()]

    def save_fact(self, text: str, *, source: str, session_id: str | None = None, request_id: str | None = None,
                  replaces: str | None = None, thread_id: str | None = None, root: str | None = None) -> dict:
        """source: "ian" (he said so, or typed it in History) or "truly" (she noticed it in a conversation).
        A near-duplicate updates the fact already there instead of adding a second one."""
        text = re.sub(r"\s+", " ", (text or "")).strip()[:300]
        if not text:
            raise ValueError("empty fact")
        with self._lock:
            now = utc_now_iso()
            same = None
            for f in self.facts():
                if _similar(f["text"], text) >= 0.75:
                    same = f
                    break
            if same is not None:
                newer = text if source == "ian" or same["source"] != "ian" else same["text"]
                self.db.execute("UPDATE facts SET text=?, updated_at=?, source=? WHERE id=?",
                                (newer, now, "ian" if "ian" in (source, same["source"]) else source, same["id"]))
                if self.fts and newer != same["text"]:
                    self.db.execute("DELETE FROM facts_fts WHERE id=?", (same["id"],))
                    self.db.execute("INSERT INTO facts_fts(id, body) VALUES (?,?)", (same["id"], newer))
                fid, updated = same["id"], True
            else:
                fid, updated = ulid(), False
                self.db.execute("INSERT INTO facts (id, text, source, session_id, request_id, created_at, updated_at) "
                                "VALUES (?,?,?,?,?,?,?)", (fid, text, source, session_id, request_id, now, now))
                if self.fts:
                    self.db.execute("INSERT INTO facts_fts(id, body) VALUES (?,?)", (fid, text))
            replaced = None
            if replaces and replaces != fid:
                old = self.db.execute("SELECT * FROM facts WHERE id=? AND forgotten_at IS NULL", (replaces,)).fetchone()
                if old is not None:
                    self.db.execute("UPDATE facts SET forgotten_at=?, forgot_reason=? WHERE id=?",
                                    (now, f"replaced by {fid}", replaces))
                    replaced = replaces
            self.db.commit()
        self._pub("memory.fact.saved", {"fact_id": fid, "source": source, "updated": updated, "replaces": replaced,
                                        "preview": text[:140]}, thread_id=thread_id, request_id=request_id, root=root)
        if replaced:
            self._pub("memory.forget", {"target": replaced, "reason": f"replaced by {fid}", "actor": source},
                      thread_id=thread_id, request_id=request_id, root=root)
        return {"id": fid, "text": text, "updated": updated, "replaced": replaced}

    def forget_fact(self, fact_id: str, *, actor: str, reason: str = "asked to forget",
                    thread_id: str | None = None, request_id: str | None = None, root: str | None = None) -> bool:
        with self._lock:
            cur = self.db.execute("UPDATE facts SET forgotten_at=?, forgot_reason=? WHERE id=? AND forgotten_at IS NULL",
                                  (utc_now_iso(), reason, fact_id))
            self.db.commit()
        if not cur.rowcount:
            return False
        self._pub("memory.forget", {"target": fact_id, "reason": reason, "actor": actor},
                  thread_id=thread_id, request_id=request_id, root=root)
        return True

    def restore_fact(self, fact_id: str, *, actor: str = "ian") -> bool:
        with self._lock:
            cur = self.db.execute("UPDATE facts SET forgotten_at=NULL, forgot_reason=NULL, updated_at=? "
                                  "WHERE id=? AND forgotten_at IS NOT NULL", (utc_now_iso(), fact_id))
            self.db.commit()
        if not cur.rowcount:
            return False
        self._pub("memory.fact.restored", {"fact_id": fact_id, "actor": actor})
        return True

    def find_facts(self, text: str, limit: int = 3) -> list[dict]:
        """Active facts that best match `text`, best first (for "forget that…")."""
        want = _words(text)
        scored = []
        for f in self.facts():
            have = _words(f["text"])
            if not want or not have:
                continue
            overlap = len(want & have)
            if overlap:
                scored.append((overlap / len(want), f))
        scored.sort(key=lambda x: -x[0])
        return [dict(f, score=round(s, 2)) for s, f in scored[:limit]]

    def apply_instruction(self, text: str, *, request_id: str, thread_id: str, root: str | None = None) -> str:
        """'remember that…' / 'forget that…' (ADR-0022 §4). Done before she answers, so what she says is true.
        Returns a note for her prompt ('' when the message wasn't one)."""
        ins = instructions.parse(text)
        if ins is None:
            return ""
        if ins.kind == "remember":
            sid = None
            with self._lock:
                row = self.db.execute("SELECT session_id FROM turns WHERE request_id=? LIMIT 1", (request_id,)).fetchone()
                sid = row["session_id"] if row else None
            f = self.save_fact(ins.what, source="ian", session_id=sid, request_id=request_id, thread_id=thread_id,
                               root=root)
            return (f"You just saved this to your long-term memory, because Ian asked: \"{f['text']}\". "
                    "Tell him in a few words that you'll remember it.")
        hits = [h for h in self.find_facts(ins.what) if h["score"] >= 0.5]
        if not hits:
            return (f"Ian asked you to forget \"{ins.what}\", but nothing in your long-term memory matches it. "
                    "Tell him so, and that he can see everything you remember in the History tab.")
        best = hits[0]
        self.forget_fact(best["id"], actor="ian", reason="Ian asked to forget it", thread_id=thread_id,
                         request_id=request_id, root=root)
        return (f"You just removed this from your long-term memory, because Ian asked: \"{best['text']}\". "
                "Confirm it in a few words. (He can bring it back from the History tab.)")

    def _facts_for(self, text: str, budget: int = FACTS_BUDGET_CHARS) -> list[dict]:
        """All facts if they fit; otherwise the ones Ian gave her and the ones that match what he just said first."""
        facts = self.facts()
        if sum(len(f["text"]) + 3 for f in facts) <= budget:
            return facts
        want = _words(text)
        n = len(facts)
        scored = sorted(enumerate(facts), key=lambda p: -(2 * len(want & _words(p[1]["text"]))
                                                           + (1 if p[1]["source"] == "ian" else 0) + p[0] / max(n, 1)))
        out, used = [], 0
        for _, f in scored:
            if used + len(f["text"]) + 3 > budget:
                continue
            out.append(f)
            used += len(f["text"]) + 3
        return sorted(out, key=lambda f: f["id"])

    # ------------------------------------------------------------------ read
    def recall(self, text: str, *, request_id: str, thread_id: str, root: str, deliberate: bool,
               working_turns: int = WORKING_TURNS, session_gap_s: float | None = None, note: str = "") -> Context:
        gap = self.session_gap_s if session_gap_s is None else session_gap_s
        span = ulid()
        t0 = time.perf_counter()
        pub = lambda t, p, level="info": self.bus.publish(t, {"request_id": request_id, **p}, request_id=request_id,
                                                         thread_id=thread_id, span_id=span, parent_span_id=root, level=level)
        pub("memory.recall.started", {"budget_tokens": 3000 if deliberate else 1200})
        ctx = Context(note=note)
        with self._lock:
            s = self._open_session(thread_id)
            if s is not None and time.time() - _ts(s["last_at"]) > gap:
                s = None
            ctx.session_id = s["id"] if s is not None else None
            # The request being answered is not "earlier conversation": the brain adds Ian's message itself.
            # (Including it here sent every message to the model twice; ADR-0013 §4.)
            rows = self.db.execute("SELECT * FROM turns WHERE session_id=? AND request_id IS NOT ? ORDER BY id DESC LIMIT ?",
                                   (ctx.session_id, request_id, working_turns)).fetchall() if s is not None else []
            in_session = {r["request_id"] for r in self.db.execute(
                "SELECT DISTINCT request_id FROM turns WHERE session_id=?", (ctx.session_id,))} if s is not None else set()
            ctx.rolling = (s["rolling"] or "") if s is not None else ""
        rows = _current_session(rows, gap)
        ctx.working = [{"role": r["role"], "text": r["text"], "request_id": r["request_id"]} for r in reversed(rows)]
        if ctx.working:
            pub("memory.store.hit", {"store": "working", "item_id": rows[0]["id"], "score": 1.0, "count": len(rows),
                                     "summarised_earlier": bool(ctx.rolling)})
        else:
            pub("memory.store.miss", {"store": "working"})

        ctx.facts = self._facts_for(text)
        if ctx.facts:
            ctx.provenance += [f["id"] for f in ctx.facts]
            pub("memory.store.hit", {"store": "semantic", "item_id": ctx.facts[-1]["id"], "score": 1.0,
                                     "count": len(ctx.facts)})
        else:
            pub("memory.store.miss", {"store": "semantic"})

        ctx.conversations = self._conversations_for(text, exclude=ctx.session_id, limit=3 if deliberate else 2)
        for c in ctx.conversations:
            ctx.provenance.append(c["session_id"])
            pub("memory.store.hit", {"store": "summaries", "item_id": c["session_id"], "score": c["score"]})
        if not ctx.conversations:
            pub("memory.store.miss", {"store": "summaries"})

        in_working = {r["request_id"] for r in rows} | in_session
        hits = self._search(text, limit=4 if deliberate else 2, exclude=in_working)
        for h in hits:
            ctx.episodic.append(h)
            ctx.provenance.append(h["record_id"])
            pub("memory.store.hit", {"store": "episodic", "item_id": h["record_id"], "score": h["score"]})
        if not hits:
            pub("memory.store.miss", {"store": "episodic"})
        pub("memory.store.miss", {"store": "procedural", "reason": "not built yet"})
        dur = round((time.perf_counter() - t0) * 1000, 1)
        bits = [f"{len(ctx.working)} recent turns"]
        if ctx.rolling:
            bits.append("summary of earlier turns")
        bits.append(f"{len(ctx.facts)} fact{'s' if len(ctx.facts) != 1 else ''}")
        if ctx.conversations:
            bits.append(f"{len(ctx.conversations)} past conversation{'s' if len(ctx.conversations) != 1 else ''}")
        bits.append(f"{len(ctx.episodic)} earlier exchange{'s' if len(ctx.episodic) != 1 else ''}")
        pub("memory.recall.completed", {
            "counts": {"working": len(ctx.working), "episodic": len(ctx.episodic), "semantic": len(ctx.facts),
                       "summaries": len(ctx.conversations), "procedural": 0},
            "duration_ms": dur, "provenance_ids": ctx.provenance, "summary": ", ".join(bits)[:140]})
        return ctx

    def _conversations_for(self, text: str, exclude: str | None, limit: int) -> list[dict]:
        """The last finished conversation (if recent) plus the summaries that match what Ian said."""
        out: list[dict] = []
        with self._lock:
            last = self.db.execute("SELECT * FROM sessions WHERE ended_at IS NOT NULL AND summary IS NOT NULL "
                                   "AND summary != '' ORDER BY ended_at DESC LIMIT 1").fetchone()
            if last is not None and last["id"] != exclude and time.time() - _ts(last["ended_at"]) <= RECENT_SUMMARY_DAYS * 86400:
                out.append(self._conv(last, 1.0, "last conversation"))
            words = [w for w in _words(text)][:8]
            if words:
                if self.fts:
                    q = " OR ".join(f'"{w}"' for w in words)
                    rows = self.db.execute("SELECT s.*, bm25(sessions_fts) AS rank FROM sessions_fts JOIN sessions s "
                                           "USING(id) WHERE sessions_fts MATCH ? ORDER BY rank LIMIT ?",
                                           (q, limit * 2)).fetchall()
                else:
                    like = " OR ".join("(summary LIKE ? OR title LIKE ?)" for _ in words)
                    args = [a for w in words for a in (f"%{w}%", f"%{w}%")]
                    rows = self.db.execute(f"SELECT *, 0 AS rank FROM sessions WHERE summary IS NOT NULL AND ({like}) "
                                           "ORDER BY id DESC LIMIT ?", (*args, limit * 2)).fetchall()
                for r in rows:
                    if len(out) >= limit:
                        break
                    if r["id"] == exclude or any(o["session_id"] == r["id"] for o in out):
                        continue
                    out.append(self._conv(r, round(1.0 / (1.0 + abs(float(r["rank"] or 0))), 2), "matched"))
        return out[:limit]

    @staticmethod
    def _conv(r, score: float, why: str) -> dict:
        return {"session_id": r["id"], "title": r["title"] or "", "summary": r["summary"] or "",
                "at": r["started_at"], "score": score, "why": why}

    def _search(self, text: str, limit: int, exclude: set[str]) -> list[dict]:
        words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP][:8]
        if not words:
            return []
        with self._lock:
            if self.fts:
                q = " OR ".join(f'"{w}"' for w in words)
                rows = self.db.execute(
                    "SELECT e.*, bm25(episodic_fts) AS rank FROM episodic_fts JOIN episodic e USING(record_id) "
                    "WHERE episodic_fts MATCH ? ORDER BY rank LIMIT ?", (q, limit * 3 + len(exclude))).fetchall()
            else:
                like = " OR ".join("(percept LIKE ? OR response LIKE ?)" for _ in words)
                args = [a for w in words for a in (f"%{w}%", f"%{w}%")]
                rows = self.db.execute(f"SELECT *, 0 AS rank FROM episodic WHERE {like} ORDER BY at DESC LIMIT ?",
                                       (*args, limit * 3 + len(exclude))).fetchall()
        out = []
        for r in rows:
            if r["request_id"] in exclude:
                continue
            out.append({"record_id": r["record_id"], "percept": r["percept"], "response": r["response"], "at": r["at"],
                        "score": round(1.0 / (1.0 + abs(float(r["rank"] or 0))), 2)})
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------- for the keeper
    def session_turns(self, session_id: str, after: str | None = None) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM turns WHERE session_id=? AND id > ? ORDER BY id",
                                   (session_id, after or "")).fetchall()
        return [dict(r) for r in rows]

    def set_rolling(self, session_id: str, rolling: str, upto: str) -> None:
        with self._lock:
            self.db.execute("UPDATE sessions SET rolling=?, rolled_upto=? WHERE id=?", (rolling, upto, session_id))
            self.db.commit()

    def set_summary(self, session_id: str, title: str, summary: str) -> None:
        with self._lock:
            self.db.execute("UPDATE sessions SET title=?, summary=?, digested=1 WHERE id=?", (title, summary, session_id))
            if self.fts:
                self.db.execute("DELETE FROM sessions_fts WHERE id=?", (session_id,))
                self.db.execute("INSERT INTO sessions_fts(id, body) VALUES (?,?)", (session_id, f"{title}\n{summary}"))
            self.db.commit()

    def digest_failed(self, session_id: str, give_up_after: int = 3) -> None:
        with self._lock:
            self.db.execute("UPDATE sessions SET attempts=attempts+1, digested=CASE WHEN attempts+1>=? THEN -1 "
                            "ELSE digested END WHERE id=?", (give_up_after, session_id))
            self.db.commit()

    def sessions_to_digest(self, limit: int = 1) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM sessions WHERE ended_at IS NOT NULL AND digested=0 "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def open_sessions(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM sessions WHERE ended_at IS NULL").fetchall()]

    # ------------------------------------------------------------ dashboard
    def overview(self, thread_id: str = "main", sessions: int = 30) -> dict:
        """What she remembers, for the History tab."""
        with self._lock:
            facts = self.facts(include_forgotten=True)
            rows = self.db.execute("SELECT * FROM sessions WHERE thread_id=? AND turns > 0 ORDER BY id DESC LIMIT ?",
                                   (thread_id, sessions)).fetchall()
        cur = self.current_session(thread_id)
        active = [f for f in facts if not f["forgotten_at"]]
        gone = sorted((f for f in facts if f["forgotten_at"] and not (f["forgot_reason"] or "").startswith("replaced")),
                      key=lambda f: f["forgotten_at"], reverse=True)[:8]
        slim = lambda f: {"id": f["id"], "text": f["text"], "source": f["source"], "at": f["updated_at"],
                          "forgotten_at": f["forgotten_at"]}
        return {
            "facts": [slim(f) for f in reversed(active)],
            "forgotten": [slim(f) for f in gone],
            "current": {"id": cur["id"], "started_at": cur["started_at"], "turns": cur["turns"],
                        "summarised": bool(cur["rolling"])} if cur else None,
            "conversations": [{"id": r["id"], "started_at": r["started_at"], "last_at": r["last_at"],
                               "turns": r["turns"], "title": r["title"] or "", "summary": r["summary"] or "",
                               "open": cur is not None and r["id"] == cur["id"],
                               "pending": not r["summary"] and r["digested"] == 0} for r in rows],
            "keeper": self.keeper.state() if self.keeper is not None else "off",
        }

    def start_keeper(self, models, idle=lambda: True, **kw) -> None:
        """Start the background note-taker (summaries and facts) with the brain's model (ADR-0022 §3)."""
        from .keeper import Keeper
        self.keeper = Keeper(self, models, idle=idle, **kw)
        self.keeper.start()

    def close(self) -> None:
        if self.keeper is not None:
            self.keeper.stop()
        with self._lock:
            self.db.close()

    def history(self, thread_id: str, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM turns WHERE thread_id=? ORDER BY id DESC LIMIT ?", (thread_id, limit)).fetchall()
        return [{"role": r["role"], "text": r["text"], "request_id": r["request_id"], "at": r["at"],
                 "session_id": r["session_id"]} for r in reversed(rows)]
