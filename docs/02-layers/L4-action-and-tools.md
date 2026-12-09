# L4 — Action and Tools

## 1. Purpose

L4 is Jason's hands. It holds the registry of everything Jason *can* do on your computer (and only your computer — ADR-0009), checks each request against the permission model before doing it, executes it in the most contained way available, and returns a normalized result with a full audit trail. L3 never touches the filesystem, network, or OS directly — it only ever emits a `ToolRequest`.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Maintain the **Capability Registry**: each capability declares a name, description (for the model), input schema, output schema, required permission tier, scope type, side-effect class, and timeout.
- Validate every `ToolRequest` against its capability's input schema.
- Call L7 for a permission decision; enforce the answer.
- Execute via an **Executor** appropriate to the capability (in-process, subprocess, sandboxed worker, remote API).
- Normalize results into `ToolResult` (ok/error, structured output, human summary, resource usage, artifacts).
- Emit a complete audit trail for every invocation.
- Support dry-run for side-effecting capabilities (returns what *would* happen).

**Does not:**
- Decide whether a tool is a good idea (L3).
- Define policy (L7). L4 asks; L7 answers; L4 obeys.

## 3. Inputs and outputs

- **In:** `ToolRequest { request_id, step_id, capability, args, scope, dry_run }` from L3.
- **Out:** `ToolResult { tool_request_id, ok, output, summary, error?, artifacts[], usage }` to L3.
- Side channel: `PermissionQuery` → L7 → `PermissionDecision`.

## 4. Capability model

Every capability is declared, not discovered (connected apps declare theirs in their connection file, ADR-0018). A declaration (`l4_action/base.py` `Capability`):

```python
Capability(name="fs.move", effect="change", timeout_ms=60000,
           description="Move a file or folder. 'to' is a folder to move it into, or the full new path.",
           args={"path": ("str", True, "full path"), "to": ("str", True, "folder, or full new path")},
           resolve=_resolve_move,          # targets: (path, src, change), (path, dest, make)
           handler=move, ask_words="move {path} from {path_dir} to {to_dir}")
```

### Effects (ADR-0017 §2)

| Effect | Meaning | Default handling (permissions-model.md v2) |
|---|---|---|
| `look` | Reads only. | Allowed inside a look or change place. |
| `make` | Adds something; nothing existing is touched. | Allowed inside a change place; journaled, undoable. |
| `change` | Alters or moves something existing. | Allowed inside a change place; journaled, undoable. |
| `remove` | Recycle Bin, or an app's delete. | Always asks. |

### Capability catalog (ADR-0017, ADR-0018)

| Namespace | Capability | Effect | Notes |
|---|---|---|---|
| `fs` | `list_drives` | look | Drives, free space, whether she may use them. |
| `fs` | `list`, `info`, `read`, `search` | look | Text only; reads capped at 12,000 characters. |
| `fs` | `create_file`, `new_folder`, `copy` | make | Never replace anything. |
| `fs` | `edit_file` | change | Old version saved to `data/backups/`. |
| `fs` | `move`, `rename` | change | Never replace anything. |
| `fs` | `remove_empty_folder` | change | Only empty folders. |
| `fs` | `recycle` | remove | Windows Recycle Bin; always asks. |
| `fs` | `recent_changes`, `undo` | look / change | The change journal. |
| `pc` | `open` | look | A file or folder (look on it), or an app by name (apps list). Never programs or scripts. |
| `clock` | `now`, `set_reminder`, `list_reminders`, `cancel_reminder` | look / make / change | Her own data: no target. |
| `clock` | `wait` | look | ADR-0032: wait (up to 60 min) while an app finishes work she started; wakes early on that app's notice, or when Ian writes or presses stop. Waiting isn't her working time. No target. |
| `listen` | `transcribe` | look | ADR-0023: the last minutes of mic sound (kept in memory only while live listening is on) as text with times. Her own data: no target. |
| `listen` | `stop` | change | ADR-0023: turn live listening off when Ian asks. She can't turn it on; Ian does, from the tray or the window. No target. |
| `jason` | `persona.edit` | change | Living persona only, gated by L5 `PersonaGate` (ADR-0007). Internal. |
| `jason` | `voice.edit` | change | Her own voice, refused if Ian locked it (ADR-0014). Internal. |
| `<app id>` | `<action>` | as declared | A connected app's action, when Ian has turned the app on (ADR-0018). |
| ~~`proc`~~ | ~~`run_script`~~ | — | **Removed by ADR-0017.** |
| ~~`net`~~ | ~~`http_get`, `http_post`~~ | — | **Removed by ADR-0009 (offline).** |

Not yet: computer use (`send_keys`, `click`, `screenshot`), reading Word and PDF files.

## 5. Internal components

| Component | Role |
|---|---|
| `CapabilityRegistry` | Loads declarations; exposes the catalog to L3 (for prompting) and L6 (for display). |
| `Validator` | Schema-checks args; rejects before anything runs. |
| `PermissionGate` | Builds a `PermissionQuery` from the request + capability; calls L7; caches standing grants for the session. |
| `Executors` | In-process thread with a hard timeout (files, clock), `os` (opening things), `http` and `command` (connected apps on this PC, ADR-0018). |
| `ResultNormalizer` | Turns raw executor output into `ToolResult`, generates the human `summary` (template-based, not a model call), stores large outputs as artifacts. |
| `Auditor` | Writes the immutable invocation record (who/what/when/scope/decision/outcome). |

## 6. Events emitted

```
tool.requested        { request_id, step_id, tool_request_id, capability, scope, args_hash, dry_run }
tool.validated        { tool_request_id, ok, errors[] }
tool.permission.query { tool_request_id, tier_required, scope, side_effects }
tool.permitted        { tool_request_id, grant_type: standing|session|once, decided_by: policy|user }
tool.denied           { tool_request_id, reason, decided_by }
tool.confirm.needed   { tool_request_id, prompt }            → surfaces in dashboard + L5
tool.started          { tool_request_id, executor, timeout_ms }
tool.progress         { tool_request_id, pct?, note }          (long-running only)
tool.completed        { tool_request_id, ok, duration_ms, output_summary, artifacts[], usage }
tool.failed           { tool_request_id, error_class, message, retryable }
tool.timeout          { tool_request_id, after_ms }
tool.audit            { tool_request_id, record_hash }         (always; immutable)
fs.drive.added        { drive, label, kind }                   (ADR-0017 §4)
fs.drive.removed      { drive }
fs.change.undone      { change_id, actor }
connection.found | rejected | changed | status | notified    (ADR-0018)
```
`tool.permission.query` carries `{ effect, scope, targets[] }` and `tool.permitted.grant_type` is `place | built_in | connection | once | always` (ADR-0017).

## 7. Failure modes and degradation

| Failure | Behavior |
|---|---|
| L7 unreachable | **Fail closed.** Everything above tier 0 is denied. Dashboard shows a prominent warning. |
| Executor hangs | Hard-killed at `timeout_ms`; `tool.timeout`; L3 decides next move. |
| Sandbox unavailable | Capabilities declared `executor: sandbox` become unavailable (not downgraded to subprocess). |
| Output too large | Truncated into the result with `truncated: true`; full output stored as artifact. |
| Audit write fails | The invocation is aborted *before* execution if the pre-record can't be written. No unaudited actions. |

## 8. Latency allocation

L4 overhead (validate + permission check with cached grant + normalize) target **< 15 ms**. Execution time is the capability's own and is reported, not budgeted, by L4.

## 9. Open questions

- ~~Sandbox technology on Windows~~ **Resolved by ADR-0011 §4, then removed with the sandbox by ADR-0017:** restricted subprocess. Portable Python in isolated mode, an audit hook installed before the script runs (writes only to its scratch folder, reads only allowed folders, no network, no processes, no ctypes), and a Job Object (one process, capped memory, killed when the run ends). Windows Sandbox and WSL were rejected because they need system-wide installs (ADR-0009).
- **[TBD]** Computer-use capabilities (`send_keys`, `click`) — build on a vision model loop inside L4, or expose them to L3 as primitive steps? Lean: L4 owns a small "UI agent" sub-loop so L3's trace stays readable.
- ~~Whether `ToolResult.summary` should ever be model-generated~~ **Resolved (ADR-0011):** no. Summaries and permission questions are templates.
- **[RISK]** Capability sprawl. Mitigation: every capability must be in the catalog table in this doc before it's implemented.
