"""The map of names (ADR-0030): every file and folder name in the places Truly may look, kept on Ian's PC.

Names, paths, sizes and dates only, never what's inside a file. Off-limits and hidden folders are never listed.
Stored in data/namemap.sqlite (boring infrastructure, P8): built in the background, rebuilt every
`refresh_s`, and touched straight away when she changes something. A lookup finds candidates through a word
index (typos included) and scores them with findwords.score, so it takes well under a second where walking the
drive took 18 s (Ian's log, 2026-12-06). Until a place is mapped, `search` walks it live with the same scoring.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

from jason.l7_governance import canon, covers

from . import findwords as fw

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "$RECYCLE.BIN", "System Volume Information"}
LIVE_MAX_ITEMS = 400_000
LIVE_BUDGET_S = 25.0
CANDIDATES_PER_WORD = 20_000


def _walk(root: str, gov, on_item: Callable[[str, str, bool, int, float], None], stop: threading.Event | None = None,
          max_items: int = 10 ** 9, budget_s: float = 10 ** 9) -> tuple[int, bool]:
    """Every file/folder under root (not root itself), skipping hidden, tool and off-limits folders."""
    n, t0 = 0, time.monotonic()
    for dirpath, dirnames, filenames in os.walk(root):
        if stop is not None and stop.is_set():
            return n, True
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                       and not gov.off_limits(canon(os.path.join(dirpath, d)))]
        for names, is_dir in ((dirnames, True), (filenames, False)):
            for fn in names:
                full = os.path.join(dirpath, fn)
                try:
                    st = os.stat(full) if not is_dir else None
                except OSError:
                    st = None
                on_item(canon(full), fn, is_dir, st.st_size if st else 0, st.st_mtime if st else 0.0)
                n += 1
        if n > max_items or time.monotonic() - t0 > budget_s:
            return n, True
    return n, False


class NameMap:
    def __init__(self, db_path: Path, gov, *, publish: Callable[..., None] | None = None, refresh_s: float = 1800.0):
        self.db_path, self.gov, self.refresh_s = Path(db_path), gov, refresh_s
        self.publish = publish or (lambda *a, **k: None)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._vocab: dict[int, set[str]] = {}       # word length -> words
        self.mapped: dict[str, float] = {}          # root -> when it was mapped
        self.building = False
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, path TEXT UNIQUE, name TEXT, is_dir INTEGER,
                                             size INTEGER, mtime REAL, root TEXT);
            CREATE TABLE IF NOT EXISTS words(word TEXT, item INTEGER);
            CREATE INDEX IF NOT EXISTS words_word ON words(word);
            CREATE INDEX IF NOT EXISTS words_item ON words(item);
            CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY, built REAL, items INTEGER);
        """)
        self.mapped = {r: b for r, b in self.db.execute("SELECT path, built FROM roots")}
        self._load_vocab()

    # ------------------------------------------------------------------ which places
    def roots_wanted(self) -> list[str]:
        """The places she may look in, minus her own app folder, outermost only."""
        out: list[str] = []
        for pl in sorted(self.gov.places.listing(), key=lambda p: len(p["path"])):
            if pl.get("level") in ("look", "change") and not self.gov.own_folder_locked(canon(pl["path"])) \
                    and not any(covers(r, pl["path"]) for r in out) and os.path.isdir(pl["path"]):
                out.append(canon(pl["path"]))
        return out

    def covered(self, folder: str) -> bool:
        return any(covers(r, folder) for r in self.mapped)

    # ------------------------------------------------------------------ building
    def start(self) -> None:
        threading.Thread(target=self._loop, name="NameMap", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def refresh_soon(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.build()
            except Exception as exc:  # noqa: BLE001 — the map is a speed-up; live search still works
                self.publish("fs.map.failed", {"error": str(exc)[:200]}, level="warn")
            self._wake.wait(self.refresh_s)
            self._wake.clear()

    def build(self, roots: list[str] | None = None) -> int:
        """(Re)map every wanted place. Returns the number of items mapped."""
        roots = roots if roots is not None else self.roots_wanted()
        gone = [r for r in self.mapped if r not in roots]
        self.building = True
        total, t0 = 0, time.monotonic()
        try:
            with self._lock:
                for r in gone:
                    self._drop_root(r)
            for root in roots:
                rows: list[tuple] = []

                def add(path, name, is_dir, size, mtime, rows=rows, root=root):
                    rows.append((path, name, int(is_dir), size, mtime, root))
                n, cut = _walk(root, self.gov, add, self._stop)
                if self._stop.is_set():
                    return total
                with self._lock:
                    self._drop_root(root)
                    self._insert(rows)
                    self.db.execute("INSERT OR REPLACE INTO roots VALUES (?,?,?)", (root, time.time(), n))
                    self.db.commit()
                    self.mapped[root] = time.time()
                total += n
            self._load_vocab()
        finally:
            self.building = False
        self.publish("fs.map.built", {"places": len(roots), "items": total,
                                      "duration_ms": round((time.monotonic() - t0) * 1000, 1),
                                      "summary": f"Mapped {total} names in {len(roots)} place(s)"})
        return total

    def _drop_root(self, root: str) -> None:
        self.db.execute("DELETE FROM words WHERE item IN (SELECT id FROM items WHERE root = ?)", (root,))
        self.db.execute("DELETE FROM items WHERE root = ?", (root,))
        self.db.execute("DELETE FROM roots WHERE path = ?", (root,))
        self.mapped.pop(root, None)

    def _insert(self, rows: list[tuple]) -> None:
        cur = self.db.cursor()
        for path, name, is_dir, size, mtime, root in rows:
            cur.execute("INSERT OR REPLACE INTO items(path, name, is_dir, size, mtime, root) VALUES (?,?,?,?,?,?)",
                        (path, name, is_dir, size, mtime, root))
            iid = cur.lastrowid
            ws, ext = fw.name_words(name, bool(is_dir))
            for w in set(ws + ([ext] if ext else [])):
                cur.execute("INSERT INTO words VALUES (?,?)", (w, iid))

    def touch(self, path: str) -> None:
        """She made, moved or renamed something: update that spot now (the next rebuild catches the rest)."""
        p = canon(path)
        root = next((r for r in self.mapped if covers(r, p)), None)
        if root is None:
            return
        with self._lock:
            old = [i for (i,) in self.db.execute("SELECT id FROM items WHERE path = ? OR path LIKE ?",
                                                 (p, p.rstrip("/") + "/%"))]
            for i in old:
                self.db.execute("DELETE FROM words WHERE item = ?", (i,))
                self.db.execute("DELETE FROM items WHERE id = ?", (i,))
            rows: list[tuple] = []
            if os.path.exists(p):
                is_dir = os.path.isdir(p)
                st = os.stat(p)
                rows.append((p, os.path.basename(p.rstrip("/")), int(is_dir), 0 if is_dir else st.st_size,
                             st.st_mtime, root))
                if is_dir:
                    _walk(p, self.gov, lambda a, b, c, d, e: rows.append((a, b, int(c), d, e, root)))
            self._insert(rows)
            self.db.commit()
            for _p, name, is_dir, *_ in rows:
                for w in fw.name_words(name, bool(is_dir))[0]:
                    self._vocab.setdefault(len(w), set()).add(w)

    def _load_vocab(self) -> None:
        v: dict[int, set[str]] = {}
        with self._lock:
            for (w,) in self.db.execute("SELECT DISTINCT word FROM words"):
                v.setdefault(len(w), set()).add(w)
        self._vocab = v

    # ------------------------------------------------------------------ looking things up
    def _near_words(self, t: str) -> set[str]:
        """Words in the map that could be what Ian typed (same, plural, start of, typo)."""
        out = set()
        for n in range(max(1, len(t) - 2), len(t) + 3):
            for w in self._vocab.get(n, ()):
                if fw.word_match(t, w):
                    out.add(w)
        if len(t) >= 3:                         # "rec" → recording (longer words)
            for n, ws in self._vocab.items():
                if n > len(t) + 2:
                    out.update(w for w in ws if w.startswith(t))
        return out

    def _from_map(self, q: fw.Query, folders: list[str]) -> list[tuple[float, str, bool]]:
        want: set[str] = set()
        vocab = self._vocab
        for i, t in enumerate(q.tokens):
            want |= self._near_words(t)
            if len(t) >= 6 and t not in vocab.get(len(t), ()):     # "recordingdata": two words said as one
                for k in range(3, len(t) - 2):
                    a, b = t[:k], t[k:]
                    if a in vocab.get(len(a), ()) and b in vocab.get(len(b), ()):
                        want |= {a, b}
            if i + 1 < len(q.tokens):
                want.add(q.tokens[i] + q.tokens[i + 1])
        if not want:
            return []
        ids: set[int] = set()
        with self._lock:
            for w in want:
                for (i,) in self.db.execute("SELECT item FROM words WHERE word = ? LIMIT ?", (w, CANDIDATES_PER_WORD)):
                    ids.add(i)
            rows = []
            idl = list(ids)
            for k in range(0, len(idl), 900):
                chunk = idl[k:k + 900]
                rows += self.db.execute(f"SELECT path, is_dir FROM items WHERE id IN ({','.join('?' * len(chunk))})",
                                        chunk).fetchall()
        out = []
        for path, is_dir in rows:
            base = next((f for f in folders if covers(f, path)), None)
            if base is None or path == base:
                continue
            s = fw.score(q, path, bool(is_dir), base)
            if s >= fw.FLOOR:
                out.append((s, path, bool(is_dir)))
        return out

    def _live(self, q: fw.Query, folder: str) -> tuple[list[tuple[float, str, bool]], int, bool]:
        out: list[tuple[float, str, bool]] = []

        def look(path, name, is_dir, size, mtime):
            s = fw.score(q, path, is_dir, folder)
            if s >= fw.FLOOR:
                out.append((s, path, is_dir))
        n, cut = _walk(folder, self.gov, look, None, LIVE_MAX_ITEMS, LIVE_BUDGET_S)
        return out, n, cut

    def search(self, text: str, folders: list[str]) -> dict:
        """Score everything under `folders` against Ian's words. Uses the map where it's built, a live walk
        elsewhere. Every result is checked to still exist. Returns {"verdict", "ranked", "checked", "stopped",
        "from_map"}."""
        q = fw.parse(text)
        folders = [canon(f) for f in folders if os.path.isdir(f)]
        mapped = [f for f in folders if self.covered(f)]
        live = [f for f in folders if f not in mapped]
        found: dict[str, tuple[float, bool]] = {}
        checked, stopped = 0, False
        if mapped:
            for s, p, d in self._from_map(q, mapped):
                if s > found.get(p, (0.0, d))[0]:
                    found[p] = (s, d)
            checked += sum(self.db.execute("SELECT COUNT(*) FROM items WHERE root = ?", (r,)).fetchone()[0]
                           for r in self.mapped if any(covers(f, r) or covers(r, f) for f in mapped))
        for f in live:
            hits, n, cut = self._live(q, f)
            checked += n
            stopped = stopped or cut
            for s, p, d in hits:
                if s > found.get(p, (0.0, d))[0]:
                    found[p] = (s, d)
        ranked = sorted(((s, p) for p, (s, d) in found.items()), key=lambda r: (-r[0], r[1].count("/"), r[1].lower()))
        alive = []
        for s, p in ranked:
            if os.path.exists(p):
                alive.append((round(s, 3), p))
            elif mapped:
                self.touch(p)                  # gone since the last map: forget it
            if len(alive) >= 25:
                break
        return {"verdict": fw.decide(alive), "ranked": alive, "checked": checked, "stopped": stopped,
                "from_map": bool(mapped), "query": q}
