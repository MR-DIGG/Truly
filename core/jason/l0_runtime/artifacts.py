"""Content-addressed artifact store (event-and-trace-model.md §4).

The core writes artifacts here (write-through, never blocking on L6); L6 serves them from the
same folder. Layout: data/artifacts/<first 2 hex>/<sha256>.  Identical content dedupes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


class ArtifactStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        return self.directory / digest[:2] / digest

    def put(self, content: str | bytes, kind: str) -> dict:
        data = content.encode("utf-8") if isinstance(content, str) else content
        digest = hashlib.sha256(data).hexdigest()
        path = self._path(digest)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        return {"kind": kind, "hash": f"sha256:{digest}", "bytes": len(data)}

    def put_json(self, obj, kind: str) -> dict:
        return self.put(json.dumps(obj, ensure_ascii=False, indent=2), kind)

    def get(self, ref_hash: str) -> bytes | None:
        digest = ref_hash.split(":", 1)[-1]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return None
        path = self._path(digest)
        return path.read_bytes() if path.exists() else None
