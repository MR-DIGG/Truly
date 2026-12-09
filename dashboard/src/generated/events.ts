// GENERATED from schema/events.schema.json by tools/gen_types.py. Do not edit.

export type EventType =
  | "brain.cancelled"
  | "brain.commit"
  | "brain.critique.completed"
  | "brain.draft.created"
  | "brain.error"
  | "brain.plan.created"
  | "brain.plan.revised"
  | "brain.request.accepted"
  | "brain.resumed"
  | "brain.route.decided"
  | "brain.route.escalated"
  | "brain.step.completed"
  | "brain.step.model_call"
  | "brain.step.started"
  | "brain.step.tool_requested"
  | "brain.step.tool_result"
  | "brain.waiting_for_user"
  | "clock.reminder.fired"
  | "connection.changed"
  | "connection.found"
  | "connection.notified"
  | "connection.rejected"
  | "connection.started"
  | "connection.status"
  | "connection.stopped"
  | "fs.change.undone"
  | "fs.drive.added"
  | "fs.drive.removed"
  | "fs.map.built"
  | "fs.map.failed"
  | "memory.correct"
  | "memory.extract.completed"
  | "memory.extract.started"
  | "memory.fact.restored"
  | "memory.fact.saved"
  | "memory.forget"
  | "memory.recall.completed"
  | "memory.recall.started"
  | "memory.session.ended"
  | "memory.session.started"
  | "memory.store.hit"
  | "memory.store.miss"
  | "memory.write.episodic"
  | "observe.artifact.stored"
  | "observe.control.issued"
  | "observe.data.usage"
  | "observe.ingest.lag"
  | "observe.redaction.applied"
  | "observe.retention.pruned"
  | "observe.trace.closed"
  | "observe.trace.opened"
  | "percept.bargein"
  | "percept.coalesced"
  | "percept.normalized"
  | "percept.received"
  | "percept.rejected"
  | "percept.transcript.final"
  | "percept.transcript.partial"
  | "percept.turn.ended"
  | "persona.core.proposed"
  | "persona.drift.alarm"
  | "persona.edit.applied"
  | "persona.edit.checked"
  | "persona.edit.proposed"
  | "persona.edit.rejected"
  | "persona.pinned"
  | "persona.reflection.completed"
  | "persona.reflection.started"
  | "persona.reverted"
  | "persona.voice.changed"
  | "persona.voice.chosen"
  | "persona.voice.locked"
  | "persona.voice.rejected"
  | "persona.voice.reverted"
  | "policy.audit.appended"
  | "policy.budget.exhausted"
  | "policy.budget.warning"
  | "policy.changed"
  | "policy.decision"
  | "policy.kill.cleared"
  | "policy.kill.triggered"
  | "policy.loaded"
  | "policy.place.changed"
  | "runtime.boot.completed"
  | "runtime.boot.started"
  | "runtime.component.healthy"
  | "runtime.component.unhealthy"
  | "runtime.config.loaded"
  | "runtime.disk.low"
  | "runtime.egress.blocked"
  | "runtime.eventlog.rotated"
  | "runtime.hardware.profiled"
  | "runtime.model.loaded"
  | "runtime.model.restarted"
  | "runtime.model.unhealthy"
  | "runtime.shutdown.completed"
  | "runtime.shutdown.started"
  | "tool.audit"
  | "tool.completed"
  | "tool.confirm.needed"
  | "tool.denied"
  | "tool.failed"
  | "tool.permission.query"
  | "tool.permitted"
  | "tool.progress"
  | "tool.requested"
  | "tool.started"
  | "tool.timeout"
  | "tool.validated"
  | "voice.backchannel"
  | "voice.bargein"
  | "voice.delivered"
  | "voice.direction.created"
  | "voice.engine.chunk"
  | "voice.engine.completed"
  | "voice.engine.fallback"
  | "voice.engine.started"
  | "voice.first_words"
  | "voice.hushed"
  | "voice.live.started"
  | "voice.live.stopped"
  | "voice.live.transcript.completed"
  | "voice.live.wake"
  | "voice.restyle.applied"
  | "voice.shaping.completed"
  | "voice.shaping.conflict"
  | "voice.shaping.started"
  | "voice.wake.heard";

export type Layer = 'L0' | 'L1' | 'L2' | 'L3' | 'L4' | 'L5' | 'L6' | 'L7';

export interface ArtifactRef { kind: string; hash: string; bytes: number; }

export interface JasonEvent<P = Record<string, unknown>> {
  id: string; ts: string; type: EventType; layer: Layer;
  request_id: string | null; thread_id: string | null;
  span_id: string | null; parent_span_id: string | null;
  seq: number; payload: P; artifacts?: ArtifactRef[];
  level: 'debug' | 'info' | 'warn' | 'error'; schema_version?: number;
}

export const LAYER_OF: Record<EventType, Layer> = {
  "brain.cancelled": "L3",
  "brain.commit": "L3",
  "brain.critique.completed": "L3",
  "brain.draft.created": "L3",
  "brain.error": "L3",
  "brain.plan.created": "L3",
  "brain.plan.revised": "L3",
  "brain.request.accepted": "L3",
  "brain.resumed": "L3",
  "brain.route.decided": "L3",
  "brain.route.escalated": "L3",
  "brain.step.completed": "L3",
  "brain.step.model_call": "L3",
  "brain.step.started": "L3",
  "brain.step.tool_requested": "L3",
  "brain.step.tool_result": "L3",
  "brain.waiting_for_user": "L3",
  "clock.reminder.fired": "L4",
  "connection.changed": "L4",
  "connection.found": "L4",
  "connection.notified": "L4",
  "connection.rejected": "L4",
  "connection.started": "L4",
  "connection.status": "L4",
  "connection.stopped": "L4",
  "fs.change.undone": "L4",
  "fs.drive.added": "L4",
  "fs.drive.removed": "L4",
  "fs.map.built": "L4",
  "fs.map.failed": "L4",
  "memory.correct": "L2",
  "memory.extract.completed": "L2",
  "memory.extract.started": "L2",
  "memory.fact.restored": "L2",
  "memory.fact.saved": "L2",
  "memory.forget": "L2",
  "memory.recall.completed": "L2",
  "memory.recall.started": "L2",
  "memory.session.ended": "L2",
  "memory.session.started": "L2",
  "memory.store.hit": "L2",
  "memory.store.miss": "L2",
  "memory.write.episodic": "L2",
  "observe.artifact.stored": "L6",
  "observe.control.issued": "L6",
  "observe.data.usage": "L6",
  "observe.ingest.lag": "L6",
  "observe.redaction.applied": "L6",
  "observe.retention.pruned": "L6",
  "observe.trace.closed": "L6",
  "observe.trace.opened": "L6",
  "percept.bargein": "L1",
  "percept.coalesced": "L1",
  "percept.normalized": "L1",
  "percept.received": "L1",
  "percept.rejected": "L1",
  "percept.transcript.final": "L1",
  "percept.transcript.partial": "L1",
  "percept.turn.ended": "L1",
  "persona.core.proposed": "L5",
  "persona.drift.alarm": "L5",
  "persona.edit.applied": "L5",
  "persona.edit.checked": "L5",
  "persona.edit.proposed": "L5",
  "persona.edit.rejected": "L5",
  "persona.pinned": "L5",
  "persona.reflection.completed": "L5",
  "persona.reflection.started": "L5",
  "persona.reverted": "L5",
  "persona.voice.changed": "L5",
  "persona.voice.chosen": "L5",
  "persona.voice.locked": "L5",
  "persona.voice.rejected": "L5",
  "persona.voice.reverted": "L5",
  "policy.audit.appended": "L7",
  "policy.budget.exhausted": "L7",
  "policy.budget.warning": "L7",
  "policy.changed": "L7",
  "policy.decision": "L7",
  "policy.kill.cleared": "L7",
  "policy.kill.triggered": "L7",
  "policy.loaded": "L7",
  "policy.place.changed": "L7",
  "runtime.boot.completed": "L0",
  "runtime.boot.started": "L0",
  "runtime.component.healthy": "L0",
  "runtime.component.unhealthy": "L0",
  "runtime.config.loaded": "L0",
  "runtime.disk.low": "L0",
  "runtime.egress.blocked": "L0",
  "runtime.eventlog.rotated": "L0",
  "runtime.hardware.profiled": "L0",
  "runtime.model.loaded": "L0",
  "runtime.model.restarted": "L0",
  "runtime.model.unhealthy": "L0",
  "runtime.shutdown.completed": "L0",
  "runtime.shutdown.started": "L0",
  "tool.audit": "L4",
  "tool.completed": "L4",
  "tool.confirm.needed": "L4",
  "tool.denied": "L4",
  "tool.failed": "L4",
  "tool.permission.query": "L4",
  "tool.permitted": "L4",
  "tool.progress": "L4",
  "tool.requested": "L4",
  "tool.started": "L4",
  "tool.timeout": "L4",
  "tool.validated": "L4",
  "voice.backchannel": "L5",
  "voice.bargein": "L5",
  "voice.delivered": "L5",
  "voice.direction.created": "L5",
  "voice.engine.chunk": "L5",
  "voice.engine.completed": "L5",
  "voice.engine.fallback": "L5",
  "voice.engine.started": "L5",
  "voice.first_words": "L5",
  "voice.hushed": "L1",
  "voice.live.started": "L1",
  "voice.live.stopped": "L1",
  "voice.live.transcript.completed": "L1",
  "voice.live.wake": "L1",
  "voice.restyle.applied": "L5",
  "voice.shaping.completed": "L5",
  "voice.shaping.conflict": "L5",
  "voice.shaping.started": "L5",
  "voice.wake.heard": "L1",
};

/** brain.cancelled (L3) */
export interface BrainCancelledPayload {
  request_id: unknown;
  by: "user" | "policy" | "timeout";
  at_stage: unknown;
}

/** brain.commit (L3) */
export interface BrainCommitPayload {
  request_id: unknown;
  response_hash: unknown;
  salience: unknown;
  total_duration_ms: number;
  total_tokens: number;
  path: unknown;
}

/** brain.critique.completed (L3) */
export interface BrainCritiqueCompletedPayload {
  request_id: unknown;
  verdict: "accept" | "revise" | "abort";
  checks: unknown[];
  loop_index: number;
  summary: string;
}

/** brain.draft.created (L3) */
export interface BrainDraftCreatedPayload {
  request_id: unknown;
  draft_hash: unknown;
  length_chars: number;
  model: unknown;
  prompt_version: unknown;
}

/** brain.error (L3) */
export interface BrainErrorPayload {
  request_id: unknown;
  stage: unknown;
  error_class: unknown;
  message: unknown;
}

/** brain.plan.created (L3) */
export interface BrainPlanCreatedPayload {
  request_id: unknown;
  steps: unknown[];
  model: unknown;
  prompt_version: unknown;
  tokens: unknown;
}

/** brain.plan.revised (L3) */
export interface BrainPlanRevisedPayload {
  request_id: unknown;
  reason: unknown;
  steps: unknown[];
}

/** brain.request.accepted (L3) */
export interface BrainRequestAcceptedPayload {
  request_id: unknown;
  thread_id: unknown;
  percept_summary: unknown;
}

/** brain.resumed (L3) */
export interface BrainResumedPayload {
  request_id: unknown;
  after_ms: number;
}

/** brain.route.decided (L3) */
export interface BrainRouteDecidedPayload {
  request_id: unknown;
  request_class: unknown;
  path: unknown;
  confidence: unknown;
  reason: unknown;
  duration_ms: number;
}

/** brain.route.escalated (L3) */
export interface BrainRouteEscalatedPayload {
  request_id: unknown;
  from: unknown;
  reason: unknown;
}

/** brain.step.completed (L3) */
export interface BrainStepCompletedPayload {
  request_id: unknown;
  step_id: unknown;
  outcome: "content" | "tool" | "ask_user" | "escalate";
  duration_ms: number;
  summary: string;
}

/** brain.step.model_call (L3) */
export interface BrainStepModelCallPayload {
  request_id: unknown;
  step_id: unknown;
  model: unknown;
  prompt_version: unknown;
  input_tokens: number;
  output_tokens: number;
  duration_ms: number;
  cached: boolean;
}

/** brain.step.started (L3) */
export interface BrainStepStartedPayload {
  request_id: unknown;
  step_id: unknown;
  goal: unknown;
}

/** brain.step.tool_requested (L3) */
export interface BrainStepToolRequestedPayload {
  request_id: unknown;
  step_id: unknown;
  tool_request_id: unknown;
  capability: unknown;
  scope: unknown;
}

/** brain.step.tool_result (L3) */
export interface BrainStepToolResultPayload {
  request_id: unknown;
  step_id: unknown;
  tool_request_id: unknown;
  ok: boolean;
  summary: unknown;
}

/** brain.waiting_for_user (L3) */
export interface BrainWaitingForUserPayload {
  request_id: unknown;
  question: unknown;
}

/** clock.reminder.fired (L4) */
export interface ClockReminderFiredPayload {
  reminder_id: unknown;
  text: unknown;
  due_at: unknown;
  missed: unknown;
}

/** connection.changed (L4) */
export interface ConnectionChangedPayload {
  connection_id: string;
  state: "on" | "off" | "gone";
  actor: unknown;
  action?: unknown;
  rule?: unknown;
  summary?: string;
}

/** connection.found (L4) */
export interface ConnectionFoundPayload {
  connection_id: string;
  name: unknown;
  state: "new" | "changed";
  actions?: number;
  summary?: string;
}

/** connection.notified (L4) */
export interface ConnectionNotifiedPayload {
  connection_id: string;
  name: string;
  message: string;
  shown?: boolean;
  summary?: string;
}

/** connection.rejected (L4) */
export interface ConnectionRejectedPayload {
  folder: string;
  reason: string;
  summary?: string;
}

/** connection.started (L4) */
export interface ConnectionStartedPayload {
  connection_id: string;
  pid?: number;
  summary?: string;
}

/** connection.status (L4) */
export interface ConnectionStatusPayload {
  connection_id: string;
  status: "up" | "down" | "asleep";
  note?: unknown;
  summary?: string;
}

/** connection.stopped (L4) */
export interface ConnectionStoppedPayload {
  connection_id: string;
  reason: string;
  closed: boolean;
  summary?: string;
}

/** fs.change.undone (L4) */
export interface FsChangeUndonePayload {
  change_id: string;
  actor: unknown;
  summary?: string;
}

/** fs.drive.added (L4) */
export interface FsDriveAddedPayload {
  drive: string;
  label: unknown;
  kind: unknown;
  summary?: string;
}

/** fs.drive.removed (L4) */
export interface FsDriveRemovedPayload {
  drive: string;
  label?: unknown;
  summary?: string;
}

/** fs.map.built (L4) */
export interface FsMapBuiltPayload {
  places: number;
  items: number;
  duration_ms?: number;
  summary?: string;
}

/** fs.map.failed (L4) */
export interface FsMapFailedPayload {
  error: string;
  summary?: string;
}

/** memory.correct (L2) */
export interface MemoryCorrectPayload {
  item_id: unknown;
  old_hash: unknown;
  new_hash: unknown;
  actor: unknown;
}

/** memory.extract.completed (L2) */
export interface MemoryExtractCompletedPayload {
  record_id: unknown;
  facts_written: number;
  facts_queued: number;
  summary: string;
}

/** memory.extract.started (L2) */
export interface MemoryExtractStartedPayload {
  record_id: unknown;
}

/** memory.fact.restored (L2) */
export interface MemoryFactRestoredPayload {
  fact_id: string;
  actor: unknown;
}

/** memory.fact.saved (L2) */
export interface MemoryFactSavedPayload {
  fact_id: string;
  source: "ian" | "truly";
  updated: boolean;
  replaces?: unknown;
  preview: string;
}

/** memory.forget (L2) */
export interface MemoryForgetPayload {
  target: unknown;
  reason: unknown;
  actor: unknown;
}

/** memory.recall.completed (L2) */
export interface MemoryRecallCompletedPayload {
  request_id: unknown;
  counts: unknown;
  duration_ms: number;
  provenance_ids: unknown[];
  summary: string;
}

/** memory.recall.started (L2) */
export interface MemoryRecallStartedPayload {
  request_id: unknown;
  budget_tokens: number;
}

/** memory.session.ended (L2) */
export interface MemorySessionEndedPayload {
  session_id: string;
  reason: "pause" | "new_conversation";
  turns: number;
  actor?: unknown;
}

/** memory.session.started (L2) */
export interface MemorySessionStartedPayload {
  session_id: string;
  reason: string;
}

/** memory.store.hit (L2) */
export interface MemoryStoreHitPayload {
  request_id: unknown;
  store: unknown;
  item_id: unknown;
  score: unknown;
}

/** memory.store.miss (L2) */
export interface MemoryStoreMissPayload {
  request_id: unknown;
  store: unknown;
}

/** memory.write.episodic (L2) */
export interface MemoryWriteEpisodicPayload {
  request_id: unknown;
  record_id: unknown;
  salience: unknown;
}

/** observe.artifact.stored (L6) */
export interface ObserveArtifactStoredPayload {
  hash: unknown;
  bytes: number;
  kind: unknown;
}

/** observe.control.issued (L6) */
export interface ObserveControlIssuedPayload {
  action: unknown;
  target: unknown;
  actor: unknown;
}

/** observe.data.usage (L6) */
export interface ObserveDataUsagePayload {
  used_bytes: number;
  cap_bytes: number;
  pct: number;
  by_area?: unknown;
}

/** observe.ingest.lag (L6) */
export interface ObserveIngestLagPayload {
  lag_ms: number;
  backlog: number;
}

/** observe.redaction.applied (L6) */
export interface ObserveRedactionAppliedPayload {
  artifact_hash: unknown;
  rule: unknown;
}

/** observe.retention.pruned (L6) */
export interface ObserveRetentionPrunedPayload {
  freed_bytes: number;
  used_bytes: number;
  cap_bytes: number;
  removed: unknown;
  summary?: string;
}

/** observe.trace.closed (L6) */
export interface ObserveTraceClosedPayload {
  request_id: unknown;
  outcome: unknown;
  total_ms: number;
}

/** observe.trace.opened (L6) */
export interface ObserveTraceOpenedPayload {
  request_id: unknown;
}

/** percept.bargein (L1) */
export interface PerceptBargeinPayload {
  thread_id: unknown;
  during_request_id: unknown;
}

/** percept.coalesced (L1) */
export interface PerceptCoalescedPayload {
  request_id: unknown;
  merged_count: number;
}

/** percept.normalized (L1) */
export interface PerceptNormalizedPayload {
  request_id: unknown;
  percept_summary: unknown;
  hints: unknown[];
}

/** percept.received (L1) */
export interface PerceptReceivedPayload {
  channel: unknown;
  modality: unknown;
  byte_len: number;
  request_id: unknown;
}

/** percept.rejected (L1) */
export interface PerceptRejectedPayload {
  channel: unknown;
  reason: unknown;
}

/** percept.transcript.final (L1) */
export interface PerceptTranscriptFinalPayload {
  request_id: unknown;
  text: unknown;
  confidence: unknown;
  duration_ms: number;
}

/** percept.transcript.partial (L1) */
export interface PerceptTranscriptPartialPayload {
  request_id: unknown;
  text: unknown;
  confidence: unknown;
}

/** percept.turn.ended (L1) */
export interface PerceptTurnEndedPayload {
  request_id: unknown;
  silence_ms: number;
  semantic_confidence: unknown;
}

/** persona.core.proposed (L5) */
export interface PersonaCoreProposedPayload {
  proposal_id: unknown;
  diff_summary: string;
  reason: string;
}

/** persona.drift.alarm (L5) */
export interface PersonaDriftAlarmPayload {
  metric: string;
  baseline: number;
  current: number;
}

/** persona.edit.applied (L5) */
export interface PersonaEditAppliedPayload {
  edit_id: unknown;
  version: number;
  version_hash: string;
}

/** persona.edit.checked (L5) */
export interface PersonaEditCheckedPayload {
  edit_id: unknown;
  checks: unknown[];
  pass: boolean;
}

/** persona.edit.proposed (L5) */
export interface PersonaEditProposedPayload {
  edit_id: unknown;
  trigger: "feedback" | "reflection" | "condense";
  diff_summary: string;
  reason: string;
  evidence_request_ids: unknown[];
}

/** persona.edit.rejected (L5) */
export interface PersonaEditRejectedPayload {
  edit_id: unknown;
  failed_check: "scope" | "contradiction" | "regression" | "rate" | "size" | "pinned";
  note: string;
}

/** persona.pinned (L5) */
export interface PersonaPinnedPayload {
  line_hash: string;
  actor: string;
}

/** persona.reflection.completed (L5) */
export interface PersonaReflectionCompletedPayload {
  request_id: unknown;
  proposed: number;
  applied: number;
  summary: string;
}

/** persona.reflection.started (L5) */
export interface PersonaReflectionStartedPayload {
  request_id: unknown;
  window_exchanges: number;
}

/** persona.reverted (L5) */
export interface PersonaRevertedPayload {
  from_version: number;
  to_version: number;
  new_version: number;
  actor: string;
}

/** persona.voice.changed (L5) */
export interface PersonaVoiceChangedPayload {
  scope: unknown;
  description: unknown;
  by: unknown;
  source?: unknown;
  version?: unknown;
  engine: unknown;
  voice?: unknown;
  approximate?: unknown;
}

/** persona.voice.chosen (L5) */
export interface PersonaVoiceChosenPayload {
  engine: unknown;
  mix: unknown;
  speed: unknown;
  actor: unknown;
}

/** persona.voice.locked (L5) */
export interface PersonaVoiceLockedPayload {
  locked: unknown;
  by: unknown;
}

/** persona.voice.rejected (L5) */
export interface PersonaVoiceRejectedPayload {
  scope: unknown;
  description?: unknown;
  reason: unknown;
  by: unknown;
}

/** persona.voice.reverted (L5) */
export interface PersonaVoiceRevertedPayload {
  to_version: unknown;
  by: unknown;
  description?: unknown;
}

/** policy.audit.appended (L7) */
export interface PolicyAuditAppendedPayload {
  record_hash: unknown;
  prev_hash: unknown;
}

/** policy.budget.exhausted (L7) */
export interface PolicyBudgetExhaustedPayload {
  meter: unknown;
  used: number;
  limit: number;
}

/** policy.budget.warning (L7) */
export interface PolicyBudgetWarningPayload {
  meter: unknown;
  used: number;
  limit: number;
  pct: number;
}

/** policy.changed (L7) */
export interface PolicyChangedPayload {
  version: unknown;
  hash: unknown;
  actor: unknown;
  diff_summary: unknown;
}

/** policy.decision (L7) */
export interface PolicyDecisionPayload {
  tool_request_id: unknown;
  decision: "allow" | "deny" | "ask";
  reason: unknown;
  rule: unknown;
  effect?: unknown;
}

/** policy.kill.cleared (L7) */
export interface PolicyKillClearedPayload {
  actor: unknown;
}

/** policy.kill.triggered (L7) */
export interface PolicyKillTriggeredPayload {
  by: "hotkey" | "dashboard" | "sentinel";
  actor: unknown;
}

/** policy.loaded (L7) */
export interface PolicyLoadedPayload {
  version: unknown;
  hash: unknown;
}

/** policy.place.changed (L7) */
export interface PolicyPlaceChangedPayload {
  place: string;
  level: string;
  actor: unknown;
  summary?: string;
}

/** runtime.boot.completed (L0) */
export interface RuntimeBootCompletedPayload {
  components: unknown[];
  duration_ms: number;
  summary: string;
}

/** runtime.boot.started (L0) */
export interface RuntimeBootStartedPayload {
}

/** runtime.component.healthy (L0) */
export interface RuntimeComponentHealthyPayload {
  component: unknown;
}

/** runtime.component.unhealthy (L0) */
export interface RuntimeComponentUnhealthyPayload {
  component: unknown;
  reason: unknown;
}

/** runtime.config.loaded (L0) */
export interface RuntimeConfigLoadedPayload {
  source_precedence: unknown[];
  redacted_summary: unknown;
}

/** runtime.disk.low (L0) */
export interface RuntimeDiskLowPayload {
  free_gb: unknown;
  threshold_gb: unknown;
}

/** runtime.egress.blocked (L0) */
export interface RuntimeEgressBlockedPayload {
  process: unknown;
  destination: unknown;
  caller: unknown;
}

/** runtime.eventlog.rotated (L0) */
export interface RuntimeEventlogRotatedPayload {
  old_path: unknown;
  new_path: unknown;
}

/** runtime.hardware.profiled (L0) */
export interface RuntimeHardwareProfiledPayload {
  profile: unknown;
  gpu_vendor: unknown;
  vram_gb: unknown;
  ram_gb: unknown;
  disk_free_gb: unknown;
}

/** runtime.model.loaded (L0) */
export interface RuntimeModelLoadedPayload {
  role: unknown;
  model: unknown;
  file: unknown;
  bytes: number;
  device: unknown;
  duration_ms: number;
}

/** runtime.model.restarted (L0) */
export interface RuntimeModelRestartedPayload {
  role: unknown;
  model: unknown;
  attempt: unknown;
}

/** runtime.model.unhealthy (L0) */
export interface RuntimeModelUnhealthyPayload {
  role: unknown;
  model: unknown;
  reason: unknown;
}

/** runtime.shutdown.completed (L0) */
export interface RuntimeShutdownCompletedPayload {
  summary: string;
}

/** runtime.shutdown.started (L0) */
export interface RuntimeShutdownStartedPayload {
  reason: unknown;
}

/** tool.audit (L4) */
export interface ToolAuditPayload {
  tool_request_id: unknown;
  record_hash: unknown;
}

/** tool.completed (L4) */
export interface ToolCompletedPayload {
  tool_request_id: unknown;
  ok: boolean;
  duration_ms: number;
  output_summary: unknown;
  artifacts: unknown[];
  usage: unknown;
  summary: string;
}

/** tool.confirm.needed (L4) */
export interface ToolConfirmNeededPayload {
  tool_request_id: unknown;
  prompt: unknown;
}

/** tool.denied (L4) */
export interface ToolDeniedPayload {
  tool_request_id: unknown;
  reason: unknown;
  decided_by: unknown;
}

/** tool.failed (L4) */
export interface ToolFailedPayload {
  tool_request_id: unknown;
  error_class: unknown;
  message: unknown;
  retryable: boolean;
}

/** tool.permission.query (L4) */
export interface ToolPermissionQueryPayload {
  tool_request_id: unknown;
  effect: "look" | "make" | "change" | "remove";
  scope: unknown;
  targets?: unknown[];
}

/** tool.permitted (L4) */
export interface ToolPermittedPayload {
  tool_request_id: unknown;
  grant_type: "place" | "built_in" | "connection" | "once" | "always";
  decided_by: "policy" | "user";
}

/** tool.progress (L4) */
export interface ToolProgressPayload {
  tool_request_id: unknown;
  pct?: number;
  note: unknown;
}

/** tool.requested (L4) */
export interface ToolRequestedPayload {
  request_id: unknown;
  step_id: unknown;
  tool_request_id: unknown;
  capability: unknown;
  scope: unknown;
  args_hash: unknown;
  dry_run: boolean;
}

/** tool.started (L4) */
export interface ToolStartedPayload {
  tool_request_id: unknown;
  executor: unknown;
  timeout_ms: number;
}

/** tool.timeout (L4) */
export interface ToolTimeoutPayload {
  tool_request_id: unknown;
  after_ms: number;
}

/** tool.validated (L4) */
export interface ToolValidatedPayload {
  tool_request_id: unknown;
  ok: boolean;
  errors: unknown[];
}

/** voice.backchannel (L5) */
export interface VoiceBackchannelPayload {
  thread_id: unknown;
  kind: unknown;
}

/** voice.bargein (L5) */
export interface VoiceBargeinPayload {
  request_id: unknown;
  at_seq: number;
  audio_ms_played: unknown;
  stop_latency_ms: number;
}

/** voice.delivered (L5) */
export interface VoiceDeliveredPayload {
  request_id: unknown;
  channel: unknown;
  chars: number;
}

/** voice.direction.created (L5) */
export interface VoiceDirectionCreatedPayload {
  request_id: unknown;
  seq: number;
  emotion: unknown;
  energy: unknown;
  pace: unknown;
  nonverbal: unknown;
  emphasis: unknown[];
}

/** voice.engine.chunk (L5) */
export interface VoiceEngineChunkPayload {
  request_id: unknown;
  seq: number;
  chars: number;
  audio_ms: number;
}

/** voice.engine.completed (L5) */
export interface VoiceEngineCompletedPayload {
  request_id: unknown;
  total_audio_ms: number;
  first_audio_ms: number;
  summary: string;
}

/** voice.engine.fallback (L5) */
export interface VoiceEngineFallbackPayload {
  request_id: unknown;
  from_provider: unknown;
  to_provider: unknown;
  reason: unknown;
}

/** voice.engine.started (L5) */
export interface VoiceEngineStartedPayload {
  request_id: unknown;
  provider: unknown;
  voice_id: unknown;
  mode: unknown;
}

/** voice.first_words (L5) */
export interface VoiceFirstWordsPayload {
  request_id: unknown;
  chars: number;
  ttft_ms?: number;
}

/** voice.hushed (L1) */
export interface VoiceHushedPayload {
  request_id: unknown;
  text: string;
  summary?: string;
}

/** voice.live.started (L1) */
export interface VoiceLiveStartedPayload {
  by: string;
  wake: string;
  keep_minutes: number;
}

/** voice.live.stopped (L1) */
export interface VoiceLiveStoppedPayload {
  by: string;
  reason: string;
}

/** voice.live.transcript.completed (L1) */
export interface VoiceLiveTranscriptCompletedPayload {
  request_id: unknown;
  by: string;
  audio_s: number;
  lines: number;
  chars: number;
  duration_ms: number;
  summary: string;
}

/** voice.live.wake (L1) */
export interface VoiceLiveWakePayload {
  request_id: unknown;
  text: string;
  follow_up_s: number;
}

/** voice.restyle.applied (L5) */
export interface VoiceRestyleAppliedPayload {
  request_id: unknown;
  model: unknown;
  prompt_version: unknown;
}

/** voice.shaping.completed (L5) */
export interface VoiceShapingCompletedPayload {
  request_id: unknown;
  output_chars: number;
  rules_applied: unknown[];
  trimmed: boolean;
  summary: string;
}

/** voice.shaping.conflict (L5) */
export interface VoiceShapingConflictPayload {
  request_id: unknown;
  rule: unknown;
  reason: unknown;
}

/** voice.shaping.started (L5) */
export interface VoiceShapingStartedPayload {
  request_id: unknown;
  request_class: unknown;
  channel: unknown;
  input_chars: number;
}

/** voice.wake.heard (L1) */
export interface VoiceWakeHeardPayload {
  request_id: unknown;
  outcome: "listening" | "interrupted" | "echo";
  while_speaking: boolean;
  summary?: string;
}
