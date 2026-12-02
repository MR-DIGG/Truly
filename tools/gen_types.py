"""Generate Python and TypeScript types from schema/events.schema.json.

Phase 1 step 1 (docs/08-phase1-kickoff.md). The schema is the single source of truth;
the generated files must never be hand-edited.

    python tools/gen_types.py          write generated files
    python tools/gen_types.py --check  exit 1 if generated files are stale (CI)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "events.schema.json"
PY_OUT = ROOT / "core" / "jason" / "contracts" / "events.py"
TS_OUT = ROOT / "dashboard" / "src" / "generated" / "events.ts"

HEADER = "GENERATED from schema/events.schema.json by tools/gen_types.py. Do not edit."


def _py_type(spec: dict) -> str:
    if "enum" in spec:
        return "Literal[" + ", ".join(repr(v) for v in spec["enum"]) + "]"
    t = spec.get("type")
    return {"number": "float", "integer": "int", "boolean": "bool", "string": "str", "array": "list"}.get(t, "Any")


def _ts_type(spec: dict) -> str:
    if "enum" in spec:
        return " | ".join(json.dumps(v) for v in spec["enum"])
    t = spec.get("type")
    return {"number": "number", "integer": "number", "boolean": "boolean", "string": "string", "array": "unknown[]"}.get(t, "unknown")


def _class_name(event_type: str) -> str:
    return "".join(part.capitalize() for part in event_type.replace("_", ".").split(".")) + "Payload"


def render_python(schema: dict) -> str:
    payloads = schema["payloads"]
    lines = [f'"""{HEADER}"""', "from __future__ import annotations", "",
             "from typing import Any, Literal, TypedDict", "",
             f"SCHEMA_VERSION = {schema.get('x-schema-version', 1)}", ""]
    lines.append("# type -> layer")
    lines.append("LAYER_OF: dict[str, str] = {")
    for name in sorted(payloads):
        lines.append(f"    {name!r}: {payloads[name]['x-layer']!r},")
    lines.append("}")
    lines.append("")
    lines.append("EVENT_TYPES: frozenset[str] = frozenset(LAYER_OF)")
    lines.append("")
    lines.append("# type -> (required fields, {field: json-schema fragment})")
    lines.append("PAYLOAD_SPECS: dict[str, tuple[tuple[str, ...], dict[str, dict]]] = {")
    for name in sorted(payloads):
        p = payloads[name]
        lines.append(f"    {name!r}: ({tuple(p['required'])!r}, {json.dumps(p['properties'], sort_keys=True)}),")
    lines.append("}")
    lines.append("")
    lines.append(f"ENVELOPE_SPEC: dict = {json.dumps(schema['envelope'], sort_keys=True)}")
    lines.append("")
    for name in sorted(payloads):
        p = payloads[name]
        # functional form: some field names (e.g. "from") are Python keywords
        fields = ", ".join(f"{field!r}: {_py_type(spec)}" for field, spec in p["properties"].items())
        lines.append(f"{_class_name(name)} = TypedDict({_class_name(name)!r}, {{{fields}}}, total=False)  # {name} ({p['x-layer']})")
    return "\n".join(lines) + "\n"


def render_ts(schema: dict) -> str:
    payloads = schema["payloads"]
    out = [f"// {HEADER}", ""]
    out.append("export type EventType =")
    names = sorted(payloads)
    for i, name in enumerate(names):
        out.append(f"  | {json.dumps(name)}" + (";" if i == len(names) - 1 else ""))
    out.append("")
    out.append("export type Layer = 'L0' | 'L1' | 'L2' | 'L3' | 'L4' | 'L5' | 'L6' | 'L7';")
    out.append("")
    out.append("export interface ArtifactRef { kind: string; hash: string; bytes: number; }")
    out.append("")
    out.append("export interface JasonEvent<P = Record<string, unknown>> {")
    out.append("  id: string; ts: string; type: EventType; layer: Layer;")
    out.append("  request_id: string | null; thread_id: string | null;")
    out.append("  span_id: string | null; parent_span_id: string | null;")
    out.append("  seq: number; payload: P; artifacts?: ArtifactRef[];")
    out.append("  level: 'debug' | 'info' | 'warn' | 'error'; schema_version?: number;")
    out.append("}")
    out.append("")
    out.append("export const LAYER_OF: Record<EventType, Layer> = {")
    for name in names:
        out.append(f"  {json.dumps(name)}: {json.dumps(payloads[name]['x-layer'])},")
    out.append("};")
    out.append("")
    for name in names:
        p = payloads[name]
        out.append(f"/** {name} ({p['x-layer']}) */")
        out.append(f"export interface {_class_name(name)} {{")
        req = set(p["required"])
        for field, spec in p["properties"].items():
            opt = "" if field in req else "?"
            out.append(f"  {field}{opt}: {_ts_type(spec)};")
        out.append("}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    outputs = {PY_OUT: render_python(schema), TS_OUT: render_ts(schema)}
    if "--check" in argv:
        stale = [str(p.relative_to(ROOT)) for p, text in outputs.items()
                 if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print("STALE generated files (run tools/gen_types.py):", *stale, sep="\n  ")
            return 1
        print("generated types are up to date")
        return 0
    for path, text in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print("wrote", path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
