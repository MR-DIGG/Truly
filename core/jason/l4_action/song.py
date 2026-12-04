"""Spark Catcher song files (ADR-0017 §5): the `.musicality.json` format Ian's songwriting app opens.

Mirrors `parseSong` in Spark Catcher's src/song/model.ts (schema version 1): every file written here is checked
against the same rules before it's saved, so Spark Catcher never rejects one.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = 1
EXTENSION = ".musicality.json"
SECTION_TYPES = ("intro", "verse", "prechorus", "chorus", "bridge", "outro", "other")
_HEADER = re.compile(r"^\s*[\[(]\s*([^\])]{1,40}?)\s*[\])]\s*:?\s*$|^\s*([A-Za-z][A-Za-z \-]{1,30}?)\s*(\d*)\s*:\s*$")
_TYPE_WORDS = [("pre-chorus", "prechorus"), ("prechorus", "prechorus"), ("pre chorus", "prechorus"),
               ("chorus", "chorus"), ("refrain", "chorus"), ("hook", "chorus"), ("verse", "verse"),
               ("bridge", "bridge"), ("middle 8", "bridge"), ("intro", "intro"), ("outro", "outro"),
               ("coda", "outro"), ("ending", "outro")]


class SongError(Exception):
    pass


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4()}"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def section_type(name: str) -> str:
    low = name.lower()
    for word, kind in _TYPE_WORDS:
        if word in low:
            return kind
    return "other"


def _section(kind: str, name: str, lyrics: list[str]) -> dict:
    return {"id": _id("sec"), "type": kind, "name": name[:60], "bars": 8, "locked": False,
            "melody": [], "chords": [], "lyrics": lyrics}


def split_lyrics(text: str) -> list[dict]:
    """Lyrics → sections. A header line ([Chorus], (Verse 2), 'Bridge:') starts a named section; otherwise a blank
    line starts the next one. Unnamed sections are numbered verses, and a block repeated word for word is a chorus."""
    blocks: list[tuple[str | None, list[str]]] = []
    name: str | None = None
    lines: list[str] = []

    def close():
        nonlocal name, lines
        if lines or name:
            blocks.append((name, lines))
        name, lines = None, []

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        m = _HEADER.match(line) if line else None
        if m and section_type(m.group(1) or m.group(2) or "") != "other" or (m and m.group(1)):
            close()
            name = (m.group(1) or ((m.group(2) or "") + (" " + m.group(3) if m.group(3) else ""))).strip()
            name = name[:1].upper() + name[1:]
            continue
        if not line:
            if lines:
                close()
            continue
        lines.append(line[:200])
    close()

    seen: dict[str, int] = {}
    for _n, ls in blocks:
        key = "\n".join(x.lower() for x in ls)
        if ls:
            seen[key] = seen.get(key, 0) + 1
    sections, verses = [], 0
    for nm, ls in blocks:
        if nm:
            kind = section_type(nm)
        elif ls and seen.get("\n".join(x.lower() for x in ls), 0) > 1:
            kind, nm = "chorus", "Chorus"
        else:
            verses += 1
            kind, nm = "verse", f"Verse {verses}"
        sections.append(_section(kind, nm, ls))
    return sections


def new_song(title: str, lyrics: str = "", key: str = "", tempo: float | None = None, genre: str = "") -> dict:
    title = (title or "").strip()[:120] or "Untitled song"
    sections = split_lyrics(lyrics) if (lyrics or "").strip() else []
    if not sections:
        sections = [_section("verse", "Verse", []), _section("chorus", "Chorus", [])]
    # a chorus that appears again later is the same section played twice: one section, repeated in the form
    form, by_text = [], {}
    unique = []
    for s in sections:
        k = (s["type"], "\n".join(s["lyrics"]).lower())
        if s["type"] == "chorus" and s["lyrics"] and k in by_text:
            form.append(by_text[k])
            continue
        by_text[k] = s["id"]
        unique.append(s)
        form.append(s["id"])
    now = _stamp()
    song = {
        "schemaVersion": SCHEMA_VERSION, "id": _id("song"), "title": title, "createdAt": now, "updatedAt": now,
        "meta": {"tempo": float(tempo) if tempo else 100, "timeSignature": [4, 4], "key": normalize_key(key),
                 "genre": (genre or "pop").strip()[:40].lower() or "pop"},
        "sections": unique, "form": form,
    }
    check(song)
    return song


_NOTE = re.compile(r"^\s*([A-Ga-g])\s*([#♯b♭]?)\s*(m|min|minor|maj|major|M)?\s*$")


def normalize_key(key: str) -> str:
    """'am', 'A min', 'F#' → 'A minor', 'F# major'. Anything unrecognised is kept as written."""
    k = (key or "").strip()
    if not k:
        return ""
    m = _NOTE.match(k.replace("major", "maj").replace("minor", "min").replace(" ", " "))
    if not m:
        return k[:20]
    letter, acc, mode = m.group(1).upper(), m.group(2), m.group(3) or ""
    acc = {"♯": "#", "♭": "b"}.get(acc, acc)
    minor = mode in ("m", "min", "minor")
    pc = ({"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[letter] + {"#": 1, "b": -1}.get(acc, 0)) % 12
    return f"{(MINOR_NAMES if minor else MAJOR_NAMES)[pc]} {'minor' if minor else 'major'}"


# Spark Catcher's key list spells each key one way (src/song/keys.ts): C# major is Db major, D# minor is Eb minor.
MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]


def check(song: dict) -> None:
    """The same checks as Spark Catcher's parseSong (src/song/model.ts)."""
    def need(cond, what):
        if not cond:
            raise SongError(f"song file check failed: {what}")
    need(isinstance(song.get("title"), str), "title")
    m = song.get("meta", {})
    need(isinstance(m.get("tempo"), (int, float)) and 20 <= m["tempo"] <= 400, "tempo must be 20-400 BPM")
    ts = m.get("timeSignature")
    need(isinstance(ts, list) and len(ts) == 2 and all(isinstance(x, int) and 1 <= x <= 32 for x in ts), "time signature")
    need(isinstance(m.get("key"), str) and isinstance(m.get("genre"), str), "key and genre")
    ids = set()
    for s in song.get("sections", []):
        need(s.get("type") in SECTION_TYPES, f"section type {s.get('type')}")
        need(isinstance(s.get("bars"), int) and 1 <= s["bars"] <= 256, "bars")
        need(all(isinstance(x, str) for x in s.get("lyrics", [])), "lyrics")
        ids.add(s["id"])
    need(len(ids) == len(song.get("sections", [])), "section ids")
    need(all(f in ids for f in song.get("form", [])), "form")


def file_base(title: str) -> str:
    """Spark Catcher's own fileBaseFor: lowercase, runs of other characters become '-'."""
    base = re.sub(r"[^a-z0-9]+", "-", title.strip().lower()).strip("-")
    return base or "song"


def to_text(song: dict) -> str:
    return json.dumps(song, indent=2, ensure_ascii=False) + "\n"
