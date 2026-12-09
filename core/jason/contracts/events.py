"""GENERATED from schema/events.schema.json by tools/gen_types.py. Do not edit."""
from __future__ import annotations

from typing import Any, Literal, TypedDict

SCHEMA_VERSION = 1

# type -> layer
LAYER_OF: dict[str, str] = {
    'brain.cancelled': 'L3',
    'brain.commit': 'L3',
    'brain.critique.completed': 'L3',
    'brain.draft.created': 'L3',
    'brain.error': 'L3',
    'brain.plan.created': 'L3',
    'brain.plan.revised': 'L3',
    'brain.request.accepted': 'L3',
    'brain.resumed': 'L3',
    'brain.route.decided': 'L3',
    'brain.route.escalated': 'L3',
    'brain.step.completed': 'L3',
    'brain.step.model_call': 'L3',
    'brain.step.started': 'L3',
    'brain.step.tool_requested': 'L3',
    'brain.step.tool_result': 'L3',
    'brain.waiting_for_user': 'L3',
    'clock.reminder.fired': 'L4',
    'connection.changed': 'L4',
    'connection.found': 'L4',
    'connection.notified': 'L4',
    'connection.rejected': 'L4',
    'connection.started': 'L4',
    'connection.status': 'L4',
    'connection.stopped': 'L4',
    'fs.change.undone': 'L4',
    'fs.drive.added': 'L4',
    'fs.drive.removed': 'L4',
    'fs.map.built': 'L4',
    'fs.map.failed': 'L4',
    'memory.correct': 'L2',
    'memory.extract.completed': 'L2',
    'memory.extract.started': 'L2',
    'memory.fact.restored': 'L2',
    'memory.fact.saved': 'L2',
    'memory.forget': 'L2',
    'memory.recall.completed': 'L2',
    'memory.recall.started': 'L2',
    'memory.session.ended': 'L2',
    'memory.session.started': 'L2',
    'memory.store.hit': 'L2',
    'memory.store.miss': 'L2',
    'memory.write.episodic': 'L2',
    'observe.artifact.stored': 'L6',
    'observe.control.issued': 'L6',
    'observe.data.usage': 'L6',
    'observe.ingest.lag': 'L6',
    'observe.redaction.applied': 'L6',
    'observe.retention.pruned': 'L6',
    'observe.trace.closed': 'L6',
    'observe.trace.opened': 'L6',
    'percept.bargein': 'L1',
    'percept.coalesced': 'L1',
    'percept.normalized': 'L1',
    'percept.received': 'L1',
    'percept.rejected': 'L1',
    'percept.transcript.final': 'L1',
    'percept.transcript.partial': 'L1',
    'percept.turn.ended': 'L1',
    'persona.core.proposed': 'L5',
    'persona.drift.alarm': 'L5',
    'persona.edit.applied': 'L5',
    'persona.edit.checked': 'L5',
    'persona.edit.proposed': 'L5',
    'persona.edit.rejected': 'L5',
    'persona.pinned': 'L5',
    'persona.reflection.completed': 'L5',
    'persona.reflection.started': 'L5',
    'persona.reverted': 'L5',
    'persona.voice.changed': 'L5',
    'persona.voice.chosen': 'L5',
    'persona.voice.locked': 'L5',
    'persona.voice.rejected': 'L5',
    'persona.voice.reverted': 'L5',
    'policy.audit.appended': 'L7',
    'policy.budget.exhausted': 'L7',
    'policy.budget.warning': 'L7',
    'policy.changed': 'L7',
    'policy.decision': 'L7',
    'policy.kill.cleared': 'L7',
    'policy.kill.triggered': 'L7',
    'policy.loaded': 'L7',
    'policy.place.changed': 'L7',
    'runtime.boot.completed': 'L0',
    'runtime.boot.started': 'L0',
    'runtime.component.healthy': 'L0',
    'runtime.component.unhealthy': 'L0',
    'runtime.config.loaded': 'L0',
    'runtime.disk.low': 'L0',
    'runtime.egress.blocked': 'L0',
    'runtime.eventlog.rotated': 'L0',
    'runtime.hardware.profiled': 'L0',
    'runtime.model.loaded': 'L0',
    'runtime.model.restarted': 'L0',
    'runtime.model.unhealthy': 'L0',
    'runtime.shutdown.completed': 'L0',
    'runtime.shutdown.started': 'L0',
    'tool.audit': 'L4',
    'tool.completed': 'L4',
    'tool.confirm.needed': 'L4',
    'tool.denied': 'L4',
    'tool.failed': 'L4',
    'tool.permission.query': 'L4',
    'tool.permitted': 'L4',
    'tool.progress': 'L4',
    'tool.requested': 'L4',
    'tool.started': 'L4',
    'tool.timeout': 'L4',
    'tool.validated': 'L4',
    'voice.backchannel': 'L5',
    'voice.bargein': 'L5',
    'voice.delivered': 'L5',
    'voice.direction.created': 'L5',
    'voice.engine.chunk': 'L5',
    'voice.engine.completed': 'L5',
    'voice.engine.fallback': 'L5',
    'voice.engine.started': 'L5',
    'voice.first_words': 'L5',
    'voice.hushed': 'L1',
    'voice.live.started': 'L1',
    'voice.live.stopped': 'L1',
    'voice.live.transcript.completed': 'L1',
    'voice.live.wake': 'L1',
    'voice.restyle.applied': 'L5',
    'voice.shaping.completed': 'L5',
    'voice.shaping.conflict': 'L5',
    'voice.shaping.started': 'L5',
    'voice.wake.heard': 'L1',
}

EVENT_TYPES: frozenset[str] = frozenset(LAYER_OF)

# type -> (required fields, {field: json-schema fragment})
PAYLOAD_SPECS: dict[str, tuple[tuple[str, ...], dict[str, dict]]] = {
    'brain.cancelled': (('at_stage', 'by', 'request_id'), {"at_stage": {}, "by": {"enum": ["user", "policy", "timeout"]}, "request_id": {}}),
    'brain.commit': (('path', 'request_id', 'response_hash', 'salience', 'total_duration_ms', 'total_tokens'), {"path": {}, "request_id": {}, "response_hash": {}, "salience": {}, "total_duration_ms": {"type": "number"}, "total_tokens": {"type": "number"}}),
    'brain.critique.completed': (('checks', 'loop_index', 'request_id', 'summary', 'verdict'), {"checks": {"type": "array"}, "loop_index": {"type": "number"}, "request_id": {}, "summary": {"maxLength": 140, "type": "string"}, "verdict": {"enum": ["accept", "revise", "abort"]}}),
    'brain.draft.created': (('draft_hash', 'length_chars', 'model', 'prompt_version', 'request_id'), {"draft_hash": {}, "length_chars": {"type": "number"}, "model": {}, "prompt_version": {}, "request_id": {}}),
    'brain.error': (('error_class', 'message', 'request_id', 'stage'), {"error_class": {}, "message": {}, "request_id": {}, "stage": {}}),
    'brain.plan.created': (('model', 'prompt_version', 'request_id', 'steps', 'tokens'), {"model": {}, "prompt_version": {}, "request_id": {}, "steps": {"type": "array"}, "tokens": {}}),
    'brain.plan.revised': (('reason', 'request_id', 'steps'), {"reason": {}, "request_id": {}, "steps": {"type": "array"}}),
    'brain.request.accepted': (('percept_summary', 'request_id', 'thread_id'), {"percept_summary": {}, "request_id": {}, "thread_id": {}}),
    'brain.resumed': (('after_ms', 'request_id'), {"after_ms": {"type": "number"}, "request_id": {}}),
    'brain.route.decided': (('confidence', 'duration_ms', 'path', 'reason', 'request_class', 'request_id'), {"confidence": {}, "duration_ms": {"type": "number"}, "path": {}, "reason": {}, "request_class": {}, "request_id": {}}),
    'brain.route.escalated': (('from', 'reason', 'request_id'), {"from": {}, "reason": {}, "request_id": {}}),
    'brain.step.completed': (('duration_ms', 'outcome', 'request_id', 'step_id', 'summary'), {"duration_ms": {"type": "number"}, "outcome": {"enum": ["content", "tool", "ask_user", "escalate"]}, "request_id": {}, "step_id": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'brain.step.model_call': (('cached', 'duration_ms', 'input_tokens', 'model', 'output_tokens', 'prompt_version', 'request_id', 'step_id'), {"cached": {"type": "boolean"}, "duration_ms": {"type": "number"}, "input_tokens": {"type": "number"}, "model": {}, "output_tokens": {"type": "number"}, "prompt_version": {}, "request_id": {}, "step_id": {}}),
    'brain.step.started': (('goal', 'request_id', 'step_id'), {"goal": {}, "request_id": {}, "step_id": {}}),
    'brain.step.tool_requested': (('capability', 'request_id', 'scope', 'step_id', 'tool_request_id'), {"capability": {}, "request_id": {}, "scope": {}, "step_id": {}, "tool_request_id": {}}),
    'brain.step.tool_result': (('ok', 'request_id', 'step_id', 'summary', 'tool_request_id'), {"ok": {"type": "boolean"}, "request_id": {}, "step_id": {}, "summary": {}, "tool_request_id": {}}),
    'brain.waiting_for_user': (('question', 'request_id'), {"question": {}, "request_id": {}}),
    'clock.reminder.fired': (('due_at', 'missed', 'reminder_id', 'text'), {"due_at": {}, "missed": {}, "reminder_id": {}, "text": {}}),
    'connection.changed': (('actor', 'connection_id', 'state'), {"action": {}, "actor": {}, "connection_id": {"type": "string"}, "rule": {}, "state": {"enum": ["on", "off", "gone"]}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.found': (('connection_id', 'name', 'state'), {"actions": {"type": "integer"}, "connection_id": {"type": "string"}, "name": {}, "state": {"enum": ["new", "changed"]}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.notified': (('connection_id', 'message', 'name'), {"connection_id": {"type": "string"}, "message": {"maxLength": 500, "type": "string"}, "name": {"type": "string"}, "shown": {"description": "ADR-0032: Truly always gets the notice; shown says whether it also went in Ian's window", "type": "boolean"}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.rejected': (('folder', 'reason'), {"folder": {"type": "string"}, "reason": {"type": "string"}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.started': (('connection_id',), {"connection_id": {"type": "string"}, "pid": {"type": "integer"}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.status': (('connection_id', 'status'), {"connection_id": {"type": "string"}, "note": {}, "status": {"enum": ["up", "down", "asleep"]}, "summary": {"maxLength": 140, "type": "string"}}),
    'connection.stopped': (('closed', 'connection_id', 'reason'), {"closed": {"type": "boolean"}, "connection_id": {"type": "string"}, "reason": {"type": "string"}, "summary": {"maxLength": 140, "type": "string"}}),
    'fs.change.undone': (('actor', 'change_id'), {"actor": {}, "change_id": {"type": "string"}, "summary": {"maxLength": 140, "type": "string"}}),
    'fs.drive.added': (('drive', 'kind', 'label'), {"drive": {"type": "string"}, "kind": {}, "label": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'fs.drive.removed': (('drive',), {"drive": {"type": "string"}, "label": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'fs.map.built': (('items', 'places'), {"duration_ms": {"type": "number"}, "items": {"type": "integer"}, "places": {"type": "integer"}, "summary": {"maxLength": 140, "type": "string"}}),
    'fs.map.failed': (('error',), {"error": {"type": "string"}, "summary": {"maxLength": 140, "type": "string"}}),
    'memory.correct': (('actor', 'item_id', 'new_hash', 'old_hash'), {"actor": {}, "item_id": {}, "new_hash": {}, "old_hash": {}}),
    'memory.extract.completed': (('facts_queued', 'facts_written', 'record_id', 'summary'), {"facts_queued": {"type": "number"}, "facts_written": {"type": "number"}, "record_id": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'memory.extract.started': (('record_id',), {"record_id": {}}),
    'memory.fact.restored': (('actor', 'fact_id'), {"actor": {}, "fact_id": {"type": "string"}}),
    'memory.fact.saved': (('fact_id', 'preview', 'source', 'updated'), {"fact_id": {"type": "string"}, "preview": {"maxLength": 140, "type": "string"}, "replaces": {}, "source": {"enum": ["ian", "truly"], "type": "string"}, "updated": {"type": "boolean"}}),
    'memory.forget': (('actor', 'reason', 'target'), {"actor": {}, "reason": {}, "target": {}}),
    'memory.recall.completed': (('counts', 'duration_ms', 'provenance_ids', 'request_id', 'summary'), {"counts": {}, "duration_ms": {"type": "number"}, "provenance_ids": {"type": "array"}, "request_id": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'memory.recall.started': (('budget_tokens', 'request_id'), {"budget_tokens": {"type": "number"}, "request_id": {}}),
    'memory.session.ended': (('reason', 'session_id', 'turns'), {"actor": {}, "reason": {"enum": ["pause", "new_conversation"], "type": "string"}, "session_id": {"type": "string"}, "turns": {"type": "number"}}),
    'memory.session.started': (('reason', 'session_id'), {"reason": {"type": "string"}, "session_id": {"type": "string"}}),
    'memory.store.hit': (('item_id', 'request_id', 'score', 'store'), {"item_id": {}, "request_id": {}, "score": {}, "store": {}}),
    'memory.store.miss': (('request_id', 'store'), {"request_id": {}, "store": {}}),
    'memory.write.episodic': (('record_id', 'request_id', 'salience'), {"record_id": {}, "request_id": {}, "salience": {}}),
    'observe.artifact.stored': (('bytes', 'hash', 'kind'), {"bytes": {"type": "number"}, "hash": {}, "kind": {}}),
    'observe.control.issued': (('action', 'actor', 'target'), {"action": {}, "actor": {}, "target": {}}),
    'observe.data.usage': (('cap_bytes', 'pct', 'used_bytes'), {"by_area": {"type": "object"}, "cap_bytes": {"type": "number"}, "pct": {"type": "number"}, "used_bytes": {"type": "number"}}),
    'observe.ingest.lag': (('backlog', 'lag_ms'), {"backlog": {"type": "number"}, "lag_ms": {"type": "number"}}),
    'observe.redaction.applied': (('artifact_hash', 'rule'), {"artifact_hash": {}, "rule": {}}),
    'observe.retention.pruned': (('cap_bytes', 'freed_bytes', 'removed', 'used_bytes'), {"cap_bytes": {"type": "number"}, "freed_bytes": {"type": "number"}, "removed": {"type": "object"}, "summary": {"type": "string"}, "used_bytes": {"type": "number"}}),
    'observe.trace.closed': (('outcome', 'request_id', 'total_ms'), {"outcome": {}, "request_id": {}, "total_ms": {"type": "number"}}),
    'observe.trace.opened': (('request_id',), {"request_id": {}}),
    'percept.bargein': (('during_request_id', 'thread_id'), {"during_request_id": {}, "thread_id": {}}),
    'percept.coalesced': (('merged_count', 'request_id'), {"merged_count": {"type": "number"}, "request_id": {}}),
    'percept.normalized': (('hints', 'percept_summary', 'request_id'), {"hints": {"type": "array"}, "percept_summary": {}, "request_id": {}}),
    'percept.received': (('byte_len', 'channel', 'modality', 'request_id'), {"byte_len": {"type": "number"}, "channel": {}, "modality": {}, "request_id": {}}),
    'percept.rejected': (('channel', 'reason'), {"channel": {}, "reason": {}}),
    'percept.transcript.final': (('confidence', 'duration_ms', 'request_id', 'text'), {"confidence": {}, "duration_ms": {"type": "number"}, "request_id": {}, "text": {}}),
    'percept.transcript.partial': (('confidence', 'request_id', 'text'), {"confidence": {}, "request_id": {}, "text": {}}),
    'percept.turn.ended': (('request_id', 'semantic_confidence', 'silence_ms'), {"request_id": {}, "semantic_confidence": {}, "silence_ms": {"type": "number"}}),
    'persona.core.proposed': (('diff_summary', 'proposal_id', 'reason'), {"diff_summary": {"type": "string"}, "proposal_id": {}, "reason": {"type": "string"}}),
    'persona.drift.alarm': (('baseline', 'current', 'metric'), {"baseline": {"type": "number"}, "current": {"type": "number"}, "metric": {"type": "string"}}),
    'persona.edit.applied': (('edit_id', 'version', 'version_hash'), {"edit_id": {}, "version": {"type": "number"}, "version_hash": {"type": "string"}}),
    'persona.edit.checked': (('checks', 'edit_id', 'pass'), {"checks": {"type": "array"}, "edit_id": {}, "pass": {"type": "boolean"}}),
    'persona.edit.proposed': (('diff_summary', 'edit_id', 'evidence_request_ids', 'reason', 'trigger'), {"diff_summary": {"type": "string"}, "edit_id": {}, "evidence_request_ids": {"type": "array"}, "reason": {"type": "string"}, "trigger": {"enum": ["feedback", "reflection", "condense"]}}),
    'persona.edit.rejected': (('edit_id', 'failed_check', 'note'), {"edit_id": {}, "failed_check": {"enum": ["scope", "contradiction", "regression", "rate", "size", "pinned"]}, "note": {"type": "string"}}),
    'persona.pinned': (('actor', 'line_hash'), {"actor": {"type": "string"}, "line_hash": {"type": "string"}}),
    'persona.reflection.completed': (('applied', 'proposed', 'request_id', 'summary'), {"applied": {"type": "number"}, "proposed": {"type": "number"}, "request_id": {}, "summary": {"maxLength": 140, "type": "string"}}),
    'persona.reflection.started': (('request_id', 'window_exchanges'), {"request_id": {}, "window_exchanges": {"type": "number"}}),
    'persona.reverted': (('actor', 'from_version', 'new_version', 'to_version'), {"actor": {"type": "string"}, "from_version": {"type": "number"}, "new_version": {"type": "number"}, "to_version": {"type": "number"}}),
    'persona.voice.changed': (('by', 'description', 'engine', 'scope'), {"approximate": {}, "by": {}, "description": {}, "engine": {}, "scope": {}, "source": {}, "version": {}, "voice": {}}),
    'persona.voice.chosen': (('actor', 'engine', 'mix', 'speed'), {"actor": {}, "engine": {}, "mix": {}, "speed": {}}),
    'persona.voice.locked': (('by', 'locked'), {"by": {}, "locked": {}}),
    'persona.voice.rejected': (('by', 'reason', 'scope'), {"by": {}, "description": {}, "reason": {}, "scope": {}}),
    'persona.voice.reverted': (('by', 'to_version'), {"by": {}, "description": {}, "to_version": {}}),
    'policy.audit.appended': (('prev_hash', 'record_hash'), {"prev_hash": {}, "record_hash": {}}),
    'policy.budget.exhausted': (('limit', 'meter', 'used'), {"limit": {"type": "number"}, "meter": {}, "used": {"type": "number"}}),
    'policy.budget.warning': (('limit', 'meter', 'pct', 'used'), {"limit": {"type": "number"}, "meter": {}, "pct": {"type": "number"}, "used": {"type": "number"}}),
    'policy.changed': (('actor', 'diff_summary', 'hash', 'version'), {"actor": {}, "diff_summary": {}, "hash": {}, "version": {}}),
    'policy.decision': (('decision', 'reason', 'rule', 'tool_request_id'), {"decision": {"enum": ["allow", "deny", "ask"]}, "effect": {}, "reason": {}, "rule": {}, "tool_request_id": {}}),
    'policy.kill.cleared': (('actor',), {"actor": {}}),
    'policy.kill.triggered': (('actor', 'by'), {"actor": {}, "by": {"enum": ["hotkey", "dashboard", "sentinel"]}}),
    'policy.loaded': (('hash', 'version'), {"hash": {}, "version": {}}),
    'policy.place.changed': (('actor', 'level', 'place'), {"actor": {}, "level": {"type": "string"}, "place": {"type": "string"}, "summary": {"maxLength": 140, "type": "string"}}),
    'runtime.boot.completed': (('components', 'duration_ms', 'summary'), {"components": {"type": "array"}, "duration_ms": {"type": "number"}, "summary": {"maxLength": 140, "type": "string"}}),
    'runtime.boot.started': ((), {}),
    'runtime.component.healthy': (('component',), {"component": {}}),
    'runtime.component.unhealthy': (('component', 'reason'), {"component": {}, "reason": {}}),
    'runtime.config.loaded': (('redacted_summary', 'source_precedence'), {"redacted_summary": {}, "source_precedence": {"type": "array"}}),
    'runtime.disk.low': (('free_gb', 'threshold_gb'), {"free_gb": {}, "threshold_gb": {}}),
    'runtime.egress.blocked': (('caller', 'destination', 'process'), {"caller": {}, "destination": {}, "process": {}}),
    'runtime.eventlog.rotated': (('new_path', 'old_path'), {"new_path": {}, "old_path": {}}),
    'runtime.hardware.profiled': (('disk_free_gb', 'gpu_vendor', 'profile', 'ram_gb', 'vram_gb'), {"disk_free_gb": {}, "gpu_vendor": {}, "profile": {}, "ram_gb": {}, "vram_gb": {}}),
    'runtime.model.loaded': (('bytes', 'device', 'duration_ms', 'file', 'model', 'role'), {"bytes": {"type": "number"}, "device": {}, "duration_ms": {"type": "number"}, "file": {}, "model": {}, "role": {}}),
    'runtime.model.restarted': (('attempt', 'model', 'role'), {"attempt": {}, "model": {}, "role": {}}),
    'runtime.model.unhealthy': (('model', 'reason', 'role'), {"model": {}, "reason": {}, "role": {}}),
    'runtime.shutdown.completed': (('summary',), {"summary": {"maxLength": 140, "type": "string"}}),
    'runtime.shutdown.started': (('reason',), {"reason": {}}),
    'tool.audit': (('record_hash', 'tool_request_id'), {"record_hash": {}, "tool_request_id": {}}),
    'tool.completed': (('artifacts', 'duration_ms', 'ok', 'output_summary', 'summary', 'tool_request_id', 'usage'), {"artifacts": {"type": "array"}, "duration_ms": {"type": "number"}, "ok": {"type": "boolean"}, "output_summary": {}, "summary": {"maxLength": 140, "type": "string"}, "tool_request_id": {}, "usage": {}}),
    'tool.confirm.needed': (('prompt', 'tool_request_id'), {"prompt": {}, "tool_request_id": {}}),
    'tool.denied': (('decided_by', 'reason', 'tool_request_id'), {"decided_by": {}, "reason": {}, "tool_request_id": {}}),
    'tool.failed': (('error_class', 'message', 'retryable', 'tool_request_id'), {"error_class": {}, "message": {}, "retryable": {"type": "boolean"}, "tool_request_id": {}}),
    'tool.permission.query': (('effect', 'scope', 'tool_request_id'), {"effect": {"enum": ["look", "make", "change", "remove"]}, "scope": {}, "targets": {"type": "array"}, "tool_request_id": {}}),
    'tool.permitted': (('decided_by', 'grant_type', 'tool_request_id'), {"decided_by": {"enum": ["policy", "user"]}, "grant_type": {"enum": ["place", "built_in", "connection", "once", "always"]}, "tool_request_id": {}}),
    'tool.progress': (('note', 'tool_request_id'), {"note": {}, "pct": {"type": "number"}, "tool_request_id": {}}),
    'tool.requested': (('args_hash', 'capability', 'dry_run', 'request_id', 'scope', 'step_id', 'tool_request_id'), {"args_hash": {}, "capability": {}, "dry_run": {"type": "boolean"}, "request_id": {}, "scope": {}, "step_id": {}, "tool_request_id": {}}),
    'tool.started': (('executor', 'timeout_ms', 'tool_request_id'), {"executor": {}, "timeout_ms": {"type": "number"}, "tool_request_id": {}}),
    'tool.timeout': (('after_ms', 'tool_request_id'), {"after_ms": {"type": "number"}, "tool_request_id": {}}),
    'tool.validated': (('errors', 'ok', 'tool_request_id'), {"errors": {"type": "array"}, "ok": {"type": "boolean"}, "tool_request_id": {}}),
    'voice.backchannel': (('kind', 'thread_id'), {"kind": {}, "thread_id": {}}),
    'voice.bargein': (('at_seq', 'audio_ms_played', 'request_id', 'stop_latency_ms'), {"at_seq": {"type": "number"}, "audio_ms_played": {}, "request_id": {}, "stop_latency_ms": {"type": "number"}}),
    'voice.delivered': (('channel', 'chars', 'request_id'), {"channel": {}, "chars": {"type": "number"}, "request_id": {}}),
    'voice.direction.created': (('emotion', 'emphasis', 'energy', 'nonverbal', 'pace', 'request_id', 'seq'), {"emotion": {}, "emphasis": {"type": "array"}, "energy": {}, "nonverbal": {}, "pace": {}, "request_id": {}, "seq": {"type": "number"}}),
    'voice.engine.chunk': (('audio_ms', 'chars', 'request_id', 'seq'), {"audio_ms": {"type": "number"}, "chars": {"type": "number"}, "request_id": {}, "seq": {"type": "number"}}),
    'voice.engine.completed': (('first_audio_ms', 'request_id', 'summary', 'total_audio_ms'), {"first_audio_ms": {"type": "number"}, "request_id": {}, "summary": {"maxLength": 140, "type": "string"}, "total_audio_ms": {"type": "number"}}),
    'voice.engine.fallback': (('from_provider', 'reason', 'request_id', 'to_provider'), {"from_provider": {}, "reason": {}, "request_id": {}, "to_provider": {}}),
    'voice.engine.started': (('mode', 'provider', 'request_id', 'voice_id'), {"mode": {}, "provider": {}, "request_id": {}, "voice_id": {}}),
    'voice.first_words': (('chars', 'request_id'), {"chars": {"type": "number"}, "request_id": {}, "ttft_ms": {"type": "number"}}),
    'voice.hushed': (('request_id', 'text'), {"request_id": {}, "summary": {"type": "string"}, "text": {"type": "string"}}),
    'voice.live.started': (('by', 'keep_minutes', 'wake'), {"by": {"type": "string"}, "keep_minutes": {"type": "number"}, "wake": {"type": "string"}}),
    'voice.live.stopped': (('by', 'reason'), {"by": {"type": "string"}, "reason": {"type": "string"}}),
    'voice.live.transcript.completed': (('audio_s', 'by', 'chars', 'duration_ms', 'lines', 'request_id', 'summary'), {"audio_s": {"type": "number"}, "by": {"type": "string"}, "chars": {"type": "number"}, "duration_ms": {"type": "number"}, "lines": {"type": "number"}, "request_id": {}, "summary": {"type": "string"}}),
    'voice.live.wake': (('follow_up_s', 'request_id', 'text'), {"follow_up_s": {"type": "number"}, "request_id": {}, "text": {"type": "string"}}),
    'voice.restyle.applied': (('model', 'prompt_version', 'request_id'), {"model": {}, "prompt_version": {}, "request_id": {}}),
    'voice.shaping.completed': (('output_chars', 'request_id', 'rules_applied', 'summary', 'trimmed'), {"output_chars": {"type": "number"}, "request_id": {}, "rules_applied": {"type": "array"}, "summary": {"maxLength": 140, "type": "string"}, "trimmed": {"type": "boolean"}}),
    'voice.shaping.conflict': (('reason', 'request_id', 'rule'), {"reason": {}, "request_id": {}, "rule": {}}),
    'voice.shaping.started': (('channel', 'input_chars', 'request_class', 'request_id'), {"channel": {}, "input_chars": {"type": "number"}, "request_class": {}, "request_id": {}}),
    'voice.wake.heard': (('outcome', 'request_id', 'while_speaking'), {"outcome": {"enum": ["listening", "interrupted", "echo"]}, "request_id": {}, "summary": {"type": "string"}, "while_speaking": {"type": "boolean"}}),
}

ENVELOPE_SPEC: dict = {"properties": {"artifacts": {"items": {"properties": {"bytes": {"type": "integer"}, "hash": {"type": "string"}, "kind": {"type": "string"}}, "required": ["kind", "hash", "bytes"], "type": "object"}, "type": "array"}, "id": {"description": "ULID", "type": "string"}, "layer": {"enum": ["L0", "L1", "L2", "L3", "L4", "L5", "L6", "L7"]}, "level": {"enum": ["debug", "info", "warn", "error"]}, "parent_span_id": {"type": ["string", "null"]}, "payload": {"type": "object"}, "request_id": {"type": ["string", "null"]}, "schema_version": {"const": 1, "type": "integer"}, "seq": {"minimum": 0, "type": "integer"}, "span_id": {"type": ["string", "null"]}, "thread_id": {"type": ["string", "null"]}, "ts": {"format": "date-time", "type": "string"}, "type": {"enum": ["brain.cancelled", "brain.commit", "brain.critique.completed", "brain.draft.created", "brain.error", "brain.plan.created", "brain.plan.revised", "brain.request.accepted", "brain.resumed", "brain.route.decided", "brain.route.escalated", "brain.step.completed", "brain.step.model_call", "brain.step.started", "brain.step.tool_requested", "brain.step.tool_result", "brain.waiting_for_user", "clock.reminder.fired", "connection.changed", "connection.found", "connection.notified", "connection.rejected", "connection.started", "connection.status", "connection.stopped", "fs.change.undone", "fs.drive.added", "fs.drive.removed", "fs.map.built", "fs.map.failed", "memory.correct", "memory.extract.completed", "memory.extract.started", "memory.fact.restored", "memory.fact.saved", "memory.forget", "memory.recall.completed", "memory.recall.started", "memory.session.ended", "memory.session.started", "memory.store.hit", "memory.store.miss", "memory.write.episodic", "observe.artifact.stored", "observe.control.issued", "observe.data.usage", "observe.ingest.lag", "observe.redaction.applied", "observe.retention.pruned", "observe.trace.closed", "observe.trace.opened", "percept.bargein", "percept.coalesced", "percept.normalized", "percept.received", "percept.rejected", "percept.transcript.final", "percept.transcript.partial", "percept.turn.ended", "persona.core.proposed", "persona.drift.alarm", "persona.edit.applied", "persona.edit.checked", "persona.edit.proposed", "persona.edit.rejected", "persona.pinned", "persona.reflection.completed", "persona.reflection.started", "persona.reverted", "persona.voice.changed", "persona.voice.chosen", "persona.voice.locked", "persona.voice.rejected", "persona.voice.reverted", "policy.audit.appended", "policy.budget.exhausted", "policy.budget.warning", "policy.changed", "policy.decision", "policy.kill.cleared", "policy.kill.triggered", "policy.loaded", "policy.place.changed", "runtime.boot.completed", "runtime.boot.started", "runtime.component.healthy", "runtime.component.unhealthy", "runtime.config.loaded", "runtime.disk.low", "runtime.egress.blocked", "runtime.eventlog.rotated", "runtime.hardware.profiled", "runtime.model.loaded", "runtime.model.restarted", "runtime.model.unhealthy", "runtime.shutdown.completed", "runtime.shutdown.started", "tool.audit", "tool.completed", "tool.confirm.needed", "tool.denied", "tool.failed", "tool.permission.query", "tool.permitted", "tool.progress", "tool.requested", "tool.started", "tool.timeout", "tool.validated", "voice.backchannel", "voice.bargein", "voice.delivered", "voice.direction.created", "voice.engine.chunk", "voice.engine.completed", "voice.engine.fallback", "voice.engine.started", "voice.first_words", "voice.hushed", "voice.live.started", "voice.live.stopped", "voice.live.transcript.completed", "voice.live.wake", "voice.restyle.applied", "voice.shaping.completed", "voice.shaping.conflict", "voice.shaping.started", "voice.wake.heard"], "type": "string"}}, "required": ["id", "ts", "type", "layer", "seq", "payload", "level"], "type": "object"}

BrainCancelledPayload = TypedDict('BrainCancelledPayload', {'request_id': Any, 'by': Literal['user', 'policy', 'timeout'], 'at_stage': Any}, total=False)  # brain.cancelled (L3)
BrainCommitPayload = TypedDict('BrainCommitPayload', {'request_id': Any, 'response_hash': Any, 'salience': Any, 'total_duration_ms': float, 'total_tokens': float, 'path': Any}, total=False)  # brain.commit (L3)
BrainCritiqueCompletedPayload = TypedDict('BrainCritiqueCompletedPayload', {'request_id': Any, 'verdict': Literal['accept', 'revise', 'abort'], 'checks': list, 'loop_index': float, 'summary': str}, total=False)  # brain.critique.completed (L3)
BrainDraftCreatedPayload = TypedDict('BrainDraftCreatedPayload', {'request_id': Any, 'draft_hash': Any, 'length_chars': float, 'model': Any, 'prompt_version': Any}, total=False)  # brain.draft.created (L3)
BrainErrorPayload = TypedDict('BrainErrorPayload', {'request_id': Any, 'stage': Any, 'error_class': Any, 'message': Any}, total=False)  # brain.error (L3)
BrainPlanCreatedPayload = TypedDict('BrainPlanCreatedPayload', {'request_id': Any, 'steps': list, 'model': Any, 'prompt_version': Any, 'tokens': Any}, total=False)  # brain.plan.created (L3)
BrainPlanRevisedPayload = TypedDict('BrainPlanRevisedPayload', {'request_id': Any, 'reason': Any, 'steps': list}, total=False)  # brain.plan.revised (L3)
BrainRequestAcceptedPayload = TypedDict('BrainRequestAcceptedPayload', {'request_id': Any, 'thread_id': Any, 'percept_summary': Any}, total=False)  # brain.request.accepted (L3)
BrainResumedPayload = TypedDict('BrainResumedPayload', {'request_id': Any, 'after_ms': float}, total=False)  # brain.resumed (L3)
BrainRouteDecidedPayload = TypedDict('BrainRouteDecidedPayload', {'request_id': Any, 'request_class': Any, 'path': Any, 'confidence': Any, 'reason': Any, 'duration_ms': float}, total=False)  # brain.route.decided (L3)
BrainRouteEscalatedPayload = TypedDict('BrainRouteEscalatedPayload', {'request_id': Any, 'from': Any, 'reason': Any}, total=False)  # brain.route.escalated (L3)
BrainStepCompletedPayload = TypedDict('BrainStepCompletedPayload', {'request_id': Any, 'step_id': Any, 'outcome': Literal['content', 'tool', 'ask_user', 'escalate'], 'duration_ms': float, 'summary': str}, total=False)  # brain.step.completed (L3)
BrainStepModelCallPayload = TypedDict('BrainStepModelCallPayload', {'request_id': Any, 'step_id': Any, 'model': Any, 'prompt_version': Any, 'input_tokens': float, 'output_tokens': float, 'duration_ms': float, 'cached': bool}, total=False)  # brain.step.model_call (L3)
BrainStepStartedPayload = TypedDict('BrainStepStartedPayload', {'request_id': Any, 'step_id': Any, 'goal': Any}, total=False)  # brain.step.started (L3)
BrainStepToolRequestedPayload = TypedDict('BrainStepToolRequestedPayload', {'request_id': Any, 'step_id': Any, 'tool_request_id': Any, 'capability': Any, 'scope': Any}, total=False)  # brain.step.tool_requested (L3)
BrainStepToolResultPayload = TypedDict('BrainStepToolResultPayload', {'request_id': Any, 'step_id': Any, 'tool_request_id': Any, 'ok': bool, 'summary': Any}, total=False)  # brain.step.tool_result (L3)
BrainWaitingForUserPayload = TypedDict('BrainWaitingForUserPayload', {'request_id': Any, 'question': Any}, total=False)  # brain.waiting_for_user (L3)
ClockReminderFiredPayload = TypedDict('ClockReminderFiredPayload', {'reminder_id': Any, 'text': Any, 'due_at': Any, 'missed': Any}, total=False)  # clock.reminder.fired (L4)
ConnectionChangedPayload = TypedDict('ConnectionChangedPayload', {'connection_id': str, 'state': Literal['on', 'off', 'gone'], 'actor': Any, 'action': Any, 'rule': Any, 'summary': str}, total=False)  # connection.changed (L4)
ConnectionFoundPayload = TypedDict('ConnectionFoundPayload', {'connection_id': str, 'name': Any, 'state': Literal['new', 'changed'], 'actions': int, 'summary': str}, total=False)  # connection.found (L4)
ConnectionNotifiedPayload = TypedDict('ConnectionNotifiedPayload', {'connection_id': str, 'name': str, 'message': str, 'shown': bool, 'summary': str}, total=False)  # connection.notified (L4)
ConnectionRejectedPayload = TypedDict('ConnectionRejectedPayload', {'folder': str, 'reason': str, 'summary': str}, total=False)  # connection.rejected (L4)
ConnectionStartedPayload = TypedDict('ConnectionStartedPayload', {'connection_id': str, 'pid': int, 'summary': str}, total=False)  # connection.started (L4)
ConnectionStatusPayload = TypedDict('ConnectionStatusPayload', {'connection_id': str, 'status': Literal['up', 'down', 'asleep'], 'note': Any, 'summary': str}, total=False)  # connection.status (L4)
ConnectionStoppedPayload = TypedDict('ConnectionStoppedPayload', {'connection_id': str, 'reason': str, 'closed': bool, 'summary': str}, total=False)  # connection.stopped (L4)
FsChangeUndonePayload = TypedDict('FsChangeUndonePayload', {'change_id': str, 'actor': Any, 'summary': str}, total=False)  # fs.change.undone (L4)
FsDriveAddedPayload = TypedDict('FsDriveAddedPayload', {'drive': str, 'label': Any, 'kind': Any, 'summary': str}, total=False)  # fs.drive.added (L4)
FsDriveRemovedPayload = TypedDict('FsDriveRemovedPayload', {'drive': str, 'label': Any, 'summary': str}, total=False)  # fs.drive.removed (L4)
FsMapBuiltPayload = TypedDict('FsMapBuiltPayload', {'places': int, 'items': int, 'duration_ms': float, 'summary': str}, total=False)  # fs.map.built (L4)
FsMapFailedPayload = TypedDict('FsMapFailedPayload', {'error': str, 'summary': str}, total=False)  # fs.map.failed (L4)
MemoryCorrectPayload = TypedDict('MemoryCorrectPayload', {'item_id': Any, 'old_hash': Any, 'new_hash': Any, 'actor': Any}, total=False)  # memory.correct (L2)
MemoryExtractCompletedPayload = TypedDict('MemoryExtractCompletedPayload', {'record_id': Any, 'facts_written': float, 'facts_queued': float, 'summary': str}, total=False)  # memory.extract.completed (L2)
MemoryExtractStartedPayload = TypedDict('MemoryExtractStartedPayload', {'record_id': Any}, total=False)  # memory.extract.started (L2)
MemoryFactRestoredPayload = TypedDict('MemoryFactRestoredPayload', {'fact_id': str, 'actor': Any}, total=False)  # memory.fact.restored (L2)
MemoryFactSavedPayload = TypedDict('MemoryFactSavedPayload', {'fact_id': str, 'source': Literal['ian', 'truly'], 'updated': bool, 'replaces': Any, 'preview': str}, total=False)  # memory.fact.saved (L2)
MemoryForgetPayload = TypedDict('MemoryForgetPayload', {'target': Any, 'reason': Any, 'actor': Any}, total=False)  # memory.forget (L2)
MemoryRecallCompletedPayload = TypedDict('MemoryRecallCompletedPayload', {'request_id': Any, 'counts': Any, 'duration_ms': float, 'provenance_ids': list, 'summary': str}, total=False)  # memory.recall.completed (L2)
MemoryRecallStartedPayload = TypedDict('MemoryRecallStartedPayload', {'request_id': Any, 'budget_tokens': float}, total=False)  # memory.recall.started (L2)
MemorySessionEndedPayload = TypedDict('MemorySessionEndedPayload', {'session_id': str, 'reason': Literal['pause', 'new_conversation'], 'turns': float, 'actor': Any}, total=False)  # memory.session.ended (L2)
MemorySessionStartedPayload = TypedDict('MemorySessionStartedPayload', {'session_id': str, 'reason': str}, total=False)  # memory.session.started (L2)
MemoryStoreHitPayload = TypedDict('MemoryStoreHitPayload', {'request_id': Any, 'store': Any, 'item_id': Any, 'score': Any}, total=False)  # memory.store.hit (L2)
MemoryStoreMissPayload = TypedDict('MemoryStoreMissPayload', {'request_id': Any, 'store': Any}, total=False)  # memory.store.miss (L2)
MemoryWriteEpisodicPayload = TypedDict('MemoryWriteEpisodicPayload', {'request_id': Any, 'record_id': Any, 'salience': Any}, total=False)  # memory.write.episodic (L2)
ObserveArtifactStoredPayload = TypedDict('ObserveArtifactStoredPayload', {'hash': Any, 'bytes': float, 'kind': Any}, total=False)  # observe.artifact.stored (L6)
ObserveControlIssuedPayload = TypedDict('ObserveControlIssuedPayload', {'action': Any, 'target': Any, 'actor': Any}, total=False)  # observe.control.issued (L6)
ObserveDataUsagePayload = TypedDict('ObserveDataUsagePayload', {'used_bytes': float, 'cap_bytes': float, 'pct': float, 'by_area': Any}, total=False)  # observe.data.usage (L6)
ObserveIngestLagPayload = TypedDict('ObserveIngestLagPayload', {'lag_ms': float, 'backlog': float}, total=False)  # observe.ingest.lag (L6)
ObserveRedactionAppliedPayload = TypedDict('ObserveRedactionAppliedPayload', {'artifact_hash': Any, 'rule': Any}, total=False)  # observe.redaction.applied (L6)
ObserveRetentionPrunedPayload = TypedDict('ObserveRetentionPrunedPayload', {'freed_bytes': float, 'used_bytes': float, 'cap_bytes': float, 'removed': Any, 'summary': str}, total=False)  # observe.retention.pruned (L6)
ObserveTraceClosedPayload = TypedDict('ObserveTraceClosedPayload', {'request_id': Any, 'outcome': Any, 'total_ms': float}, total=False)  # observe.trace.closed (L6)
ObserveTraceOpenedPayload = TypedDict('ObserveTraceOpenedPayload', {'request_id': Any}, total=False)  # observe.trace.opened (L6)
PerceptBargeinPayload = TypedDict('PerceptBargeinPayload', {'thread_id': Any, 'during_request_id': Any}, total=False)  # percept.bargein (L1)
PerceptCoalescedPayload = TypedDict('PerceptCoalescedPayload', {'request_id': Any, 'merged_count': float}, total=False)  # percept.coalesced (L1)
PerceptNormalizedPayload = TypedDict('PerceptNormalizedPayload', {'request_id': Any, 'percept_summary': Any, 'hints': list}, total=False)  # percept.normalized (L1)
PerceptReceivedPayload = TypedDict('PerceptReceivedPayload', {'channel': Any, 'modality': Any, 'byte_len': float, 'request_id': Any}, total=False)  # percept.received (L1)
PerceptRejectedPayload = TypedDict('PerceptRejectedPayload', {'channel': Any, 'reason': Any}, total=False)  # percept.rejected (L1)
PerceptTranscriptFinalPayload = TypedDict('PerceptTranscriptFinalPayload', {'request_id': Any, 'text': Any, 'confidence': Any, 'duration_ms': float}, total=False)  # percept.transcript.final (L1)
PerceptTranscriptPartialPayload = TypedDict('PerceptTranscriptPartialPayload', {'request_id': Any, 'text': Any, 'confidence': Any}, total=False)  # percept.transcript.partial (L1)
PerceptTurnEndedPayload = TypedDict('PerceptTurnEndedPayload', {'request_id': Any, 'silence_ms': float, 'semantic_confidence': Any}, total=False)  # percept.turn.ended (L1)
PersonaCoreProposedPayload = TypedDict('PersonaCoreProposedPayload', {'proposal_id': Any, 'diff_summary': str, 'reason': str}, total=False)  # persona.core.proposed (L5)
PersonaDriftAlarmPayload = TypedDict('PersonaDriftAlarmPayload', {'metric': str, 'baseline': float, 'current': float}, total=False)  # persona.drift.alarm (L5)
PersonaEditAppliedPayload = TypedDict('PersonaEditAppliedPayload', {'edit_id': Any, 'version': float, 'version_hash': str}, total=False)  # persona.edit.applied (L5)
PersonaEditCheckedPayload = TypedDict('PersonaEditCheckedPayload', {'edit_id': Any, 'checks': list, 'pass': bool}, total=False)  # persona.edit.checked (L5)
PersonaEditProposedPayload = TypedDict('PersonaEditProposedPayload', {'edit_id': Any, 'trigger': Literal['feedback', 'reflection', 'condense'], 'diff_summary': str, 'reason': str, 'evidence_request_ids': list}, total=False)  # persona.edit.proposed (L5)
PersonaEditRejectedPayload = TypedDict('PersonaEditRejectedPayload', {'edit_id': Any, 'failed_check': Literal['scope', 'contradiction', 'regression', 'rate', 'size', 'pinned'], 'note': str}, total=False)  # persona.edit.rejected (L5)
PersonaPinnedPayload = TypedDict('PersonaPinnedPayload', {'line_hash': str, 'actor': str}, total=False)  # persona.pinned (L5)
PersonaReflectionCompletedPayload = TypedDict('PersonaReflectionCompletedPayload', {'request_id': Any, 'proposed': float, 'applied': float, 'summary': str}, total=False)  # persona.reflection.completed (L5)
PersonaReflectionStartedPayload = TypedDict('PersonaReflectionStartedPayload', {'request_id': Any, 'window_exchanges': float}, total=False)  # persona.reflection.started (L5)
PersonaRevertedPayload = TypedDict('PersonaRevertedPayload', {'from_version': float, 'to_version': float, 'new_version': float, 'actor': str}, total=False)  # persona.reverted (L5)
PersonaVoiceChangedPayload = TypedDict('PersonaVoiceChangedPayload', {'scope': Any, 'description': Any, 'by': Any, 'source': Any, 'version': Any, 'engine': Any, 'voice': Any, 'approximate': Any}, total=False)  # persona.voice.changed (L5)
PersonaVoiceChosenPayload = TypedDict('PersonaVoiceChosenPayload', {'engine': Any, 'mix': Any, 'speed': Any, 'actor': Any}, total=False)  # persona.voice.chosen (L5)
PersonaVoiceLockedPayload = TypedDict('PersonaVoiceLockedPayload', {'locked': Any, 'by': Any}, total=False)  # persona.voice.locked (L5)
PersonaVoiceRejectedPayload = TypedDict('PersonaVoiceRejectedPayload', {'scope': Any, 'description': Any, 'reason': Any, 'by': Any}, total=False)  # persona.voice.rejected (L5)
PersonaVoiceRevertedPayload = TypedDict('PersonaVoiceRevertedPayload', {'to_version': Any, 'by': Any, 'description': Any}, total=False)  # persona.voice.reverted (L5)
PolicyAuditAppendedPayload = TypedDict('PolicyAuditAppendedPayload', {'record_hash': Any, 'prev_hash': Any}, total=False)  # policy.audit.appended (L7)
PolicyBudgetExhaustedPayload = TypedDict('PolicyBudgetExhaustedPayload', {'meter': Any, 'used': float, 'limit': float}, total=False)  # policy.budget.exhausted (L7)
PolicyBudgetWarningPayload = TypedDict('PolicyBudgetWarningPayload', {'meter': Any, 'used': float, 'limit': float, 'pct': float}, total=False)  # policy.budget.warning (L7)
PolicyChangedPayload = TypedDict('PolicyChangedPayload', {'version': Any, 'hash': Any, 'actor': Any, 'diff_summary': Any}, total=False)  # policy.changed (L7)
PolicyDecisionPayload = TypedDict('PolicyDecisionPayload', {'tool_request_id': Any, 'decision': Literal['allow', 'deny', 'ask'], 'reason': Any, 'rule': Any, 'effect': Any}, total=False)  # policy.decision (L7)
PolicyKillClearedPayload = TypedDict('PolicyKillClearedPayload', {'actor': Any}, total=False)  # policy.kill.cleared (L7)
PolicyKillTriggeredPayload = TypedDict('PolicyKillTriggeredPayload', {'by': Literal['hotkey', 'dashboard', 'sentinel'], 'actor': Any}, total=False)  # policy.kill.triggered (L7)
PolicyLoadedPayload = TypedDict('PolicyLoadedPayload', {'version': Any, 'hash': Any}, total=False)  # policy.loaded (L7)
PolicyPlaceChangedPayload = TypedDict('PolicyPlaceChangedPayload', {'place': str, 'level': str, 'actor': Any, 'summary': str}, total=False)  # policy.place.changed (L7)
RuntimeBootCompletedPayload = TypedDict('RuntimeBootCompletedPayload', {'components': list, 'duration_ms': float, 'summary': str}, total=False)  # runtime.boot.completed (L0)
RuntimeBootStartedPayload = TypedDict('RuntimeBootStartedPayload', {}, total=False)  # runtime.boot.started (L0)
RuntimeComponentHealthyPayload = TypedDict('RuntimeComponentHealthyPayload', {'component': Any}, total=False)  # runtime.component.healthy (L0)
RuntimeComponentUnhealthyPayload = TypedDict('RuntimeComponentUnhealthyPayload', {'component': Any, 'reason': Any}, total=False)  # runtime.component.unhealthy (L0)
RuntimeConfigLoadedPayload = TypedDict('RuntimeConfigLoadedPayload', {'source_precedence': list, 'redacted_summary': Any}, total=False)  # runtime.config.loaded (L0)
RuntimeDiskLowPayload = TypedDict('RuntimeDiskLowPayload', {'free_gb': Any, 'threshold_gb': Any}, total=False)  # runtime.disk.low (L0)
RuntimeEgressBlockedPayload = TypedDict('RuntimeEgressBlockedPayload', {'process': Any, 'destination': Any, 'caller': Any}, total=False)  # runtime.egress.blocked (L0)
RuntimeEventlogRotatedPayload = TypedDict('RuntimeEventlogRotatedPayload', {'old_path': Any, 'new_path': Any}, total=False)  # runtime.eventlog.rotated (L0)
RuntimeHardwareProfiledPayload = TypedDict('RuntimeHardwareProfiledPayload', {'profile': Any, 'gpu_vendor': Any, 'vram_gb': Any, 'ram_gb': Any, 'disk_free_gb': Any}, total=False)  # runtime.hardware.profiled (L0)
RuntimeModelLoadedPayload = TypedDict('RuntimeModelLoadedPayload', {'role': Any, 'model': Any, 'file': Any, 'bytes': float, 'device': Any, 'duration_ms': float}, total=False)  # runtime.model.loaded (L0)
RuntimeModelRestartedPayload = TypedDict('RuntimeModelRestartedPayload', {'role': Any, 'model': Any, 'attempt': Any}, total=False)  # runtime.model.restarted (L0)
RuntimeModelUnhealthyPayload = TypedDict('RuntimeModelUnhealthyPayload', {'role': Any, 'model': Any, 'reason': Any}, total=False)  # runtime.model.unhealthy (L0)
RuntimeShutdownCompletedPayload = TypedDict('RuntimeShutdownCompletedPayload', {'summary': str}, total=False)  # runtime.shutdown.completed (L0)
RuntimeShutdownStartedPayload = TypedDict('RuntimeShutdownStartedPayload', {'reason': Any}, total=False)  # runtime.shutdown.started (L0)
ToolAuditPayload = TypedDict('ToolAuditPayload', {'tool_request_id': Any, 'record_hash': Any}, total=False)  # tool.audit (L4)
ToolCompletedPayload = TypedDict('ToolCompletedPayload', {'tool_request_id': Any, 'ok': bool, 'duration_ms': float, 'output_summary': Any, 'artifacts': list, 'usage': Any, 'summary': str}, total=False)  # tool.completed (L4)
ToolConfirmNeededPayload = TypedDict('ToolConfirmNeededPayload', {'tool_request_id': Any, 'prompt': Any}, total=False)  # tool.confirm.needed (L4)
ToolDeniedPayload = TypedDict('ToolDeniedPayload', {'tool_request_id': Any, 'reason': Any, 'decided_by': Any}, total=False)  # tool.denied (L4)
ToolFailedPayload = TypedDict('ToolFailedPayload', {'tool_request_id': Any, 'error_class': Any, 'message': Any, 'retryable': bool}, total=False)  # tool.failed (L4)
ToolPermissionQueryPayload = TypedDict('ToolPermissionQueryPayload', {'tool_request_id': Any, 'effect': Literal['look', 'make', 'change', 'remove'], 'scope': Any, 'targets': list}, total=False)  # tool.permission.query (L4)
ToolPermittedPayload = TypedDict('ToolPermittedPayload', {'tool_request_id': Any, 'grant_type': Literal['place', 'built_in', 'connection', 'once', 'always'], 'decided_by': Literal['policy', 'user']}, total=False)  # tool.permitted (L4)
ToolProgressPayload = TypedDict('ToolProgressPayload', {'tool_request_id': Any, 'pct': float, 'note': Any}, total=False)  # tool.progress (L4)
ToolRequestedPayload = TypedDict('ToolRequestedPayload', {'request_id': Any, 'step_id': Any, 'tool_request_id': Any, 'capability': Any, 'scope': Any, 'args_hash': Any, 'dry_run': bool}, total=False)  # tool.requested (L4)
ToolStartedPayload = TypedDict('ToolStartedPayload', {'tool_request_id': Any, 'executor': Any, 'timeout_ms': float}, total=False)  # tool.started (L4)
ToolTimeoutPayload = TypedDict('ToolTimeoutPayload', {'tool_request_id': Any, 'after_ms': float}, total=False)  # tool.timeout (L4)
ToolValidatedPayload = TypedDict('ToolValidatedPayload', {'tool_request_id': Any, 'ok': bool, 'errors': list}, total=False)  # tool.validated (L4)
VoiceBackchannelPayload = TypedDict('VoiceBackchannelPayload', {'thread_id': Any, 'kind': Any}, total=False)  # voice.backchannel (L5)
VoiceBargeinPayload = TypedDict('VoiceBargeinPayload', {'request_id': Any, 'at_seq': float, 'audio_ms_played': Any, 'stop_latency_ms': float}, total=False)  # voice.bargein (L5)
VoiceDeliveredPayload = TypedDict('VoiceDeliveredPayload', {'request_id': Any, 'channel': Any, 'chars': float}, total=False)  # voice.delivered (L5)
VoiceDirectionCreatedPayload = TypedDict('VoiceDirectionCreatedPayload', {'request_id': Any, 'seq': float, 'emotion': Any, 'energy': Any, 'pace': Any, 'nonverbal': Any, 'emphasis': list}, total=False)  # voice.direction.created (L5)
VoiceEngineChunkPayload = TypedDict('VoiceEngineChunkPayload', {'request_id': Any, 'seq': float, 'chars': float, 'audio_ms': float}, total=False)  # voice.engine.chunk (L5)
VoiceEngineCompletedPayload = TypedDict('VoiceEngineCompletedPayload', {'request_id': Any, 'total_audio_ms': float, 'first_audio_ms': float, 'summary': str}, total=False)  # voice.engine.completed (L5)
VoiceEngineFallbackPayload = TypedDict('VoiceEngineFallbackPayload', {'request_id': Any, 'from_provider': Any, 'to_provider': Any, 'reason': Any}, total=False)  # voice.engine.fallback (L5)
VoiceEngineStartedPayload = TypedDict('VoiceEngineStartedPayload', {'request_id': Any, 'provider': Any, 'voice_id': Any, 'mode': Any}, total=False)  # voice.engine.started (L5)
VoiceFirstWordsPayload = TypedDict('VoiceFirstWordsPayload', {'request_id': Any, 'chars': float, 'ttft_ms': float}, total=False)  # voice.first_words (L5)
VoiceHushedPayload = TypedDict('VoiceHushedPayload', {'request_id': Any, 'text': str, 'summary': str}, total=False)  # voice.hushed (L1)
VoiceLiveStartedPayload = TypedDict('VoiceLiveStartedPayload', {'by': str, 'wake': str, 'keep_minutes': float}, total=False)  # voice.live.started (L1)
VoiceLiveStoppedPayload = TypedDict('VoiceLiveStoppedPayload', {'by': str, 'reason': str}, total=False)  # voice.live.stopped (L1)
VoiceLiveTranscriptCompletedPayload = TypedDict('VoiceLiveTranscriptCompletedPayload', {'request_id': Any, 'by': str, 'audio_s': float, 'lines': float, 'chars': float, 'duration_ms': float, 'summary': str}, total=False)  # voice.live.transcript.completed (L1)
VoiceLiveWakePayload = TypedDict('VoiceLiveWakePayload', {'request_id': Any, 'text': str, 'follow_up_s': float}, total=False)  # voice.live.wake (L1)
VoiceRestyleAppliedPayload = TypedDict('VoiceRestyleAppliedPayload', {'request_id': Any, 'model': Any, 'prompt_version': Any}, total=False)  # voice.restyle.applied (L5)
VoiceShapingCompletedPayload = TypedDict('VoiceShapingCompletedPayload', {'request_id': Any, 'output_chars': float, 'rules_applied': list, 'trimmed': bool, 'summary': str}, total=False)  # voice.shaping.completed (L5)
VoiceShapingConflictPayload = TypedDict('VoiceShapingConflictPayload', {'request_id': Any, 'rule': Any, 'reason': Any}, total=False)  # voice.shaping.conflict (L5)
VoiceShapingStartedPayload = TypedDict('VoiceShapingStartedPayload', {'request_id': Any, 'request_class': Any, 'channel': Any, 'input_chars': float}, total=False)  # voice.shaping.started (L5)
VoiceWakeHeardPayload = TypedDict('VoiceWakeHeardPayload', {'request_id': Any, 'outcome': Literal['listening', 'interrupted', 'echo'], 'while_speaking': bool, 'summary': str}, total=False)  # voice.wake.heard (L1)
