"""Publish-time event validation (ADR-0002, event-and-trace-model.md §1 rule 4).

A small validator for exactly the JSON Schema subset our registry uses (type, enum, required,
const, maxLength, minimum). Stdlib-only so Jason needs no third-party packages in Phase 1.
"""
from __future__ import annotations

from jason.contracts.events import ENVELOPE_SPEC, EVENT_TYPES, LAYER_OF, PAYLOAD_SPECS

_JSON_TYPES = {
    "string": str, "integer": int, "number": (int, float), "boolean": bool,
    "array": list, "object": dict, "null": type(None),
}


class EventValidationError(ValueError):
    pass


def _check_fragment(path: str, value, spec: dict, errors: list[str]) -> None:
    if "enum" in spec and value not in spec["enum"]:
        errors.append(f"{path}: {value!r} not in {spec['enum']}")
    if "const" in spec and value != spec["const"]:
        errors.append(f"{path}: must be {spec['const']!r}")
    t = spec.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        ok = False
        for name in types:
            py = _JSON_TYPES.get(name)
            if py is None:
                continue
            if name in ("integer", "number") and isinstance(value, bool):
                continue
            if isinstance(value, py):
                ok = True
                break
        if not ok:
            errors.append(f"{path}: expected {t}, got {type(value).__name__}")
            return
    if "maxLength" in spec and isinstance(value, str) and len(value) > spec["maxLength"]:
        errors.append(f"{path}: longer than {spec['maxLength']}")
    if "minimum" in spec and isinstance(value, (int, float)) and value < spec["minimum"]:
        errors.append(f"{path}: below {spec['minimum']}")


def validate_event(event: dict) -> None:
    """Raise EventValidationError listing every problem, or return None."""
    errors: list[str] = []
    env_props = ENVELOPE_SPEC["properties"]
    for field in ENVELOPE_SPEC["required"]:
        if field not in event:
            errors.append(f"envelope.{field}: missing")
    etype = event.get("type")
    if etype not in EVENT_TYPES:
        errors.append(f"envelope.type: unknown event type {etype!r}")
        raise EventValidationError("; ".join(errors))
    for field, spec in env_props.items():
        if field in event and field != "type":
            _check_fragment(f"envelope.{field}", event[field], spec, errors)
    if event.get("layer") != LAYER_OF[etype]:
        errors.append(f"envelope.layer: {etype} belongs to {LAYER_OF[etype]}, got {event.get('layer')}")
    payload = event.get("payload")
    if isinstance(payload, dict):
        required, props = PAYLOAD_SPECS[etype]
        for field in required:
            if field not in payload:
                errors.append(f"payload.{field}: missing")
        for field, spec in props.items():
            if field in payload and spec:
                _check_fragment(f"payload.{field}", payload[field], spec, errors)
    if errors:
        raise EventValidationError(f"{etype}: " + "; ".join(errors))
