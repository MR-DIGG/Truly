# L7 — Governance and Safety

## 1. Purpose

L7 is the set of rules Jason operates under and the mechanisms that make those rules bind. It owns the permission policy that L4 enforces, the budgets that L3 honors, the audit trail that nothing can bypass, and the emergency stop. L7 sits at the top of the stack because it constrains everything below it, but it is deliberately small: it decides, it doesn't do.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Hold the **effective policy**: permission tiers and grants (see `permissions-model.md`), budgets, bounds (max steps, max critique loops, max request duration), allow/deny lists (hosts, paths, interpreters).
- Answer `PermissionQuery` from L4 with a `PermissionDecision` — allow / deny / ask-user — with a reason.
- Maintain the immutable **audit log** (distinct from the event log: smaller, append-only, hash-chained, never rotated away).
- Provide the **kill switch**: an out-of-band mechanism (hotkey + dashboard button + a file-based sentinel) that halts all L3 activity and all L4 execution immediately.
- Enforce **budgets**: tokens/cost per day, per thread, per request; wall-clock per request; tool invocations per request.
- Define **escalation requirements**: certain request classes or capabilities must always go deliberate, must always run CRITIQUE, or must always confirm.

**Does not:**
- Execute anything. Enforcement happens in L4 (tools) and L3's orchestrator (bounds). L7 only renders decisions and records them.
- Inspect content for "safety" in the content-moderation sense. **[TBD]** whether a content policy stage belongs here or in L3's CRITIQUE; lean: CRITIQUE checks, L7 only holds the rules it checks against.

## 3. Inputs and outputs

- **In:** policy files (versioned, in the repo), runtime grants from the user (via dashboard or in-conversation confirmation), `PermissionQuery` from L4, budget consumption events from the bus.
- **Out:** `PermissionDecision`, `Policy` snapshot (handed to L3 at request start), audit records, kill signal.

## 4. Internal components

| Component | Role |
|---|---|
| `PolicyStore` | Loads and validates policy; exposes a frozen `Policy` snapshot per request so a mid-request policy change doesn't produce inconsistent decisions. Policy changes themselves are audited. |
| `Decider` | Evaluates a `PermissionQuery` against tiers, scopes, grants, and side-effect class. Returns a decision with a human-readable reason. Pure function of (query, policy, grants). |
| `GrantManager` | Holds session and standing grants. Standing grants persist; session grants die with the process; one-time grants are consumed on use. All grant changes are audited. |
| `BudgetMeter` | Subscribes to `brain.step.model_call`, `tool.completed`; tracks consumption; signals L3 when a soft limit is near and hard-stops at the hard limit. |
| `AuditLog` | Append-only, each record carries the hash of the previous record (tamper-evident). Records: permission decisions, grant changes, policy changes, kill events, memory forget/correct. |
| `EgressPolicy` | Holds the offline rule (ADR-0009). L0's socket guard enforces it; L7 records every blocked attempt in the audit log. |
| `KillSwitch` | Three triggers: global hotkey (registered at L0 boot), dashboard `POST /api/control/kill`, and a sentinel file whose existence halts the core (works even if everything else is wedged). Halts L3 orchestrators and kills L4 executors. Resuming requires an explicit, audited action. |

## 5. Policy file shape (draft)

```yaml
version: 1
tiers:
  default_max: 2            # Jason may use tier ≤ 2 without asking, within scopes below
scopes:
  paths:
    allow: ["C:/Users/iguth/Documents/Claude/Projects/Jason/**"]
    deny:  ["**/.ssh/**", "**/AppData/**"]
  hosts:
    allow: []               # offline (ADR-0009); changing this is tier 4, Ian only
  interpreters:
    allow: ["python", "node"]
bounds:
  max_steps_per_request: 12
  max_critique_loops: 2
  soft_request_ms: 60000
  hard_request_ms: 180000
budgets:
  tokens_per_day: 2_000_000
  cost_per_day_usd: 10.00
  tool_calls_per_request: 20
persona:                    # ADR-0007
  living_max_words: 600
  max_edits_per_day: 5
  max_lines_per_edit: 3
  reflection_every_exchanges: 25
  reflection_tokens_per_day: 100_000
  regression_max_hard_rule_delta_pts: 5
  regression_max_length_growth_pct: 20
escalation:
  always_deliberate: ["task_tool", "task_multi"]
  always_critique:   ["task_tool", "task_multi"]
  always_confirm_capabilities: ["fs.delete_permanent", "proc.run_shell"]
```

## 6. Events emitted

```
policy.loaded               { version, hash }
policy.changed              { version, hash, actor, diff_summary }     (audit)
policy.decision             { tool_request_id, decision: allow|deny|ask, reason, tier_required, tier_granted }  (audit)
policy.grant.added          { capability, scope, grant_type, actor }   (audit)
policy.grant.revoked        { capability, scope, actor }               (audit)
policy.budget.warning       { meter, used, limit, pct }
policy.budget.exhausted     { meter, used, limit }
policy.kill.triggered       { by: hotkey|dashboard|sentinel, actor }   (audit)
policy.kill.cleared         { actor }                                  (audit)
policy.audit.appended       { record_hash, prev_hash }
```

## 7. Failure modes and degradation

| Failure | Behavior |
|---|---|
| Policy file invalid | Boot fails (L0). No running without a valid policy. |
| Audit log unwritable | **Fail closed** for anything above tier 0. Jason can still chat; it cannot act. |
| Budget meter loses state (restart) | Rebuilt from the event log; if the log is also gone, assume the day's budget is spent until the next reset — conservative by design. |
| Kill switch triggered mid-tool | Executor process killed; `tool.failed {error_class: killed}`; the request is marked cancelled; partial side effects are reported to the user via L5. |

## 8. Latency allocation

`Decider` must be **< 1 ms** (pure in-memory evaluation). Policy snapshot handoff to L3: **< 1 ms**. L7 should never appear in a latency breakdown.

## 9. Open questions

- **[TBD]** Content policy: where do rules like "never send a message on my behalf without showing me the text" live? They look like capability confirmations (L7) but the *check* needs the content (L3 CRITIQUE). Proposal: L7 holds the rule as an `always_confirm` + a "show content" flag; CRITIQUE verifies the content was shown.
- **[TBD]** Standing grants UX: granted in conversation ("yes, always allow reading that folder") vs. only in the dashboard. Lean: both, but conversation-granted standing grants are echoed to the dashboard with a one-click revoke.
- **[TBD]** Whether to support multiple policy profiles (e.g. "focused work" vs. "locked down") switchable at runtime. Attractive; defer to Phase 3.
- **[RISK]** Over-prompting for confirmation makes Jason annoying and trains the user to click "allow" reflexively. Mitigation: tiered defaults tuned so that the common safe things never prompt; measure prompt frequency in L6.
