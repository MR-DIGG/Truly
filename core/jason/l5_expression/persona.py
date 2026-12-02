"""Living persona (ADR-0007): Jason edits persona/living.md through a gate; every version is kept.

PersonaStore  — current text + full version history in data/persona/ (v1 is the seed).
PersonaGate   — the four checks before an edit lands:
                 scope        only adds/changes lines inside persona/living.md sections, never the Core or rules
                 contradiction a model judges the line against Core §1a + hard rules (JSON yes/no)
                 regression   fixture prompts are answered with the proposed persona; hard-rule violations and
                               answer length must not get worse (thresholds from policy.toml [persona])
                 rate/size    ≤ max_edits_per_day, ≤ max_lines_per_edit, file ≤ living_max_words; pinned lines kept
Checks run in a background thread so Jason's reply isn't delayed; every step is a persona.* event.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid, utc_now_iso
from jason.l0_runtime.models import parse_json

from .shaper import is_preamble, is_signoff, split_sentences

PINNED = "<!-- pinned -->"
LEARNED_SECTION = "## Things I've learned about how Ian likes to work"
SECTIONS = ["## Things I've learned about how Ian likes to work", "## Running jokes and shared references",
            "## Opinions I've formed", "## Things I've noticed I do that I want to do more / less",
            "## Delivery (how I sound"]
FIXTURES = ["morning", "where's the readme for this project", "and the second one?",
            "how big are the docs", "thanks"]


def core_persona(root: Path) -> str:
    """Extract §1a Core from the voice contract (Ian-owned)."""
    path = root / "docs" / "02-layers" / "voice-contract.md"
    if not path.exists():  # Truly.exe carries its own copy (packaging/truly.spec)
        bundled = Path(getattr(sys, "_MEIPASS", "")) / "docs" / "02-layers" / "voice-contract.md"
        path = bundled if getattr(sys, "frozen", False) and bundled.exists() else path
    text = path.read_text(encoding="utf-8")
    m = re.search(r"### §1a Core \(fixed\)\s*\n(.+?)\n### ", text, re.S)
    return m.group(1).strip() if m else ""


def body_lines(text: str) -> list[str]:
    return [l for l in text.splitlines() if l.strip().startswith("- ")]


class PersonaStore:
    def __init__(self, root: Path, data_dir: Path):
        self.root = Path(root)
        self.file = self.root / "persona" / "living.md"
        self.dir = Path(data_dir) / "persona"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_file = self.dir / "versions.json"
        self._lock = threading.Lock()
        if not self.index_file.exists():
            seed = self.file.read_text(encoding="utf-8") if self.file.exists() else ""
            self._write_version(1, seed, {"trigger": "seed", "reason": "initial living persona", "diff": ""})

    def _index(self) -> list[dict]:
        try:
            return json.loads(self.index_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

    def _write_version(self, n: int, text: str, meta: dict) -> dict:
        (self.dir / f"v{n}.md").write_text(text, encoding="utf-8")
        entry = {"version": n, "hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(), "at": utc_now_iso(), **meta}
        idx = [e for e in self._index() if e["version"] != n] + [entry]
        self.index_file.write_text(json.dumps(sorted(idx, key=lambda e: e["version"]), indent=1), encoding="utf-8")
        return entry

    @property
    def version(self) -> int:
        idx = self._index()
        return idx[-1]["version"] if idx else 1

    def current(self) -> str:
        return self.file.read_text(encoding="utf-8") if self.file.exists() else ""

    def versions(self) -> list[dict]:
        return self._index()

    def edits_today(self) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return sum(1 for e in self._index() if e.get("trigger") in ("feedback", "reflection", "condense") and e["at"].startswith(today))

    def apply(self, new_text: str, meta: dict) -> dict:
        with self._lock:
            n = self.version + 1
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(new_text, encoding="utf-8")
            tmp.replace(self.file)
            return self._write_version(n, new_text, meta)

    def revert(self, to_version: int, actor: str) -> dict:
        src = self.dir / f"v{to_version}.md"
        text = src.read_text(encoding="utf-8")
        return self.apply(text, {"trigger": "revert", "reason": f"reverted to v{to_version}", "actor": actor, "diff": ""})


def add_line(text: str, line: str, section: str = LEARNED_SECTION) -> str:
    """Append a bullet to a section (the only edit shape Jason makes in Phase 2)."""
    bullet = "- " + line.strip().lstrip("-• ").strip()
    lines = text.splitlines()
    try:
        i = next(k for k, l in enumerate(lines) if l.startswith(section[:30]))
    except StopIteration:
        lines += ["", LEARNED_SECTION]
        i = len(lines) - 1
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1
    while j > i + 1 and not lines[j - 1].strip():
        j -= 1
    lines.insert(j, bullet)
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


class PersonaGate:
    def __init__(self, store: PersonaStore, bus: EventBus, policy: dict, root: Path,
                 judge: Callable[[str, str], dict | None] | None = None,
                 answer: Callable[[str, str], str] | None = None):
        """judge(system, user) -> parsed JSON; answer(persona_text, prompt) -> reply text (for regression)."""
        self.store, self.bus, self.root = store, bus, root
        self.policy = {"living_max_words": 600, "max_edits_per_day": 5, "max_lines_per_edit": 3,
                       "regression_max_hard_rule_delta_pts": 5, "regression_max_length_growth_pct": 20, **policy}
        self.judge, self.answer = judge, answer
        self._baseline: tuple[float, float] | None = None
        # One edit is checked and applied at a time: two edits checked side by side would each start from the same
        # text, and the second would silently erase the first (ADR-0013 §8).
        self._serial = threading.Lock()

    def propose(self, line: str, *, trigger: str, reason: str, request_id: str, thread_id: str,
                span: str, root_span: str, background: bool = True) -> str:
        eid = ulid()
        line = re.sub(r"\s+", " ", line).strip()[:220]
        pub = lambda t, p, level="info": self.bus.publish(t, p, request_id=request_id, thread_id=thread_id,
                                                         span_id=span, parent_span_id=root_span, level=level)
        pub("persona.edit.proposed", {"edit_id": eid, "trigger": trigger, "diff_summary": f"+ {line}",
                                      "reason": reason, "evidence_request_ids": [request_id]})
        def work() -> None:
            with self._serial:
                self._check_and_apply(eid, line, trigger, reason, request_id, pub)
        if background:
            threading.Thread(target=work, name="PersonaGate", daemon=True).start()
        else:
            work()
        return eid

    def _check_and_apply(self, eid, line, trigger, reason, request_id, pub) -> None:
        current = self.store.current()
        proposed = add_line(current, line)
        checks: list[dict] = []

        def fail(check: str, note: str) -> None:
            checks.append({"name": check, "pass": False, "note": note})
            pub("persona.edit.checked", {"edit_id": eid, "pass": False, "checks": checks})
            pub("persona.edit.rejected", {"edit_id": eid, "failed_check": check, "note": note}, "warn")

        # scope: one bullet, inside living.md, no markup that could smuggle instructions
        if "\n" in line or "##" in line or "<" in line or not line:
            return fail("scope", "edit must be a single plain line inside living.md")
        checks.append({"name": "scope", "pass": True})
        # rate / size
        if self.store.edits_today() >= self.policy["max_edits_per_day"]:
            return fail("rate", f"already {self.policy['max_edits_per_day']} edits today")
        words = len(re.sub(r"<!--.*?-->", "", proposed, flags=re.S).split())
        if words > self.policy["living_max_words"]:
            return fail("size", f"living persona would be {words} words (max {self.policy['living_max_words']}); condense first")
        if any(PINNED in l for l in body_lines(current)) and not all(l in proposed for l in body_lines(current) if PINNED in l):
            return fail("pinned", "a pinned line would change")
        checks.append({"name": "rate", "pass": True, "note": f"{self.store.edits_today() + 1} of {self.policy['max_edits_per_day']} today"})
        checks.append({"name": "size", "pass": True, "note": f"{words} words"})
        # contradiction with Core + hard rules
        if self.judge is not None:
            verdict = self.judge(
                "STAGE: PERSONA_CHECK\nYou check proposed additions to an assistant's self-written persona notes. "
                "Answer JSON {\"contradicts\": bool, \"why\": string}. It contradicts if it conflicts with the CORE "
                "persona or would make the assistant add preambles, sign-offs, flattery, filler, emoji by default, "
                "longer answers, or less honesty.\n\nCORE:\n" + core_persona(self.root),
                f"PROPOSED LINE: {line}")
            if verdict is None:
                return fail("contradiction", "the checker gave no readable answer")
            if verdict.get("contradicts"):
                return fail("contradiction", str(verdict.get("why", ""))[:200])
            checks.append({"name": "contradiction", "pass": True})
        # regression: fixture answers with the proposed persona must not get wordier or break more rules
        if self.answer is not None:
            base = self._baseline or self._score(current)
            self._baseline = base
            new = self._score(proposed)
            delta_pts = (new[0] - base[0]) * 100
            growth = ((new[1] - base[1]) / base[1] * 100) if base[1] else 0.0
            note = f"hard-rule hits {base[0]:.0%}→{new[0]:.0%}; length {growth:+.0f}%"
            if delta_pts > self.policy["regression_max_hard_rule_delta_pts"] or growth > self.policy["regression_max_length_growth_pct"]:
                return fail("regression", note)
            checks.append({"name": "regression", "pass": True, "note": note})
        pub("persona.edit.checked", {"edit_id": eid, "pass": True, "checks": checks})
        entry = self.store.apply(proposed, {"trigger": trigger, "reason": reason, "diff": f"+ {line}",
                                            "evidence": [request_id], "edit_id": eid})
        self._baseline = None
        pub("persona.edit.applied", {"edit_id": eid, "version": entry["version"], "version_hash": entry["hash"], "line": line})

    def _score(self, persona_text: str) -> tuple[float, float]:
        """(share of fixture answers that break a hard rule, mean words per answer)"""
        hits, words = 0, 0
        for prompt in FIXTURES:
            reply = self.answer(persona_text, prompt)
            sents = split_sentences(reply)
            if sents and (is_preamble(sents[0]) or (len(sents) > 1 and is_signoff(sents[-1]))):
                hits += 1
            words += len(reply.split())
        return hits / len(FIXTURES), words / len(FIXTURES)
