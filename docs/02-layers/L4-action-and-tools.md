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

Every capability is declared, not discovered. A declaration looks like:

```yaml
name: fs.read_file
description: Read a text file within an allowed root.
input_schema:  { path: string, max_bytes?: int }
output_schema: { content: string, truncated: bool, size: int }
tier: 1                      # see permissions-model.md
scope_type: path             # path | app | network_host | none
side_effects: none           # none | reversible | irreversible
timeout_ms: 2000
executor: inprocess
```

### Side-effect classes

| Class | Meaning | Default handling |
|---|---|---|
| `none` | Pure read. | Allowed at the capability's tier with no extra ceremony. |
| `reversible` | Can be undone (write to a new file, move to recycle bin, start a process you can kill). | Allowed at tier; logged with an `undo_hint`. |
| `irreversible` | Cannot be undone (delete permanently, send a message, make a purchase, run arbitrary shell). | Requires explicit per-invocation confirmation unless the scope has a standing grant at tier 3+. |

### Initial capability catalog (Phase 2 targets)

| Namespace | Capabilities | Tier | Side effects |
|---|---|---|---|
| `fs` | `list_dir`, `read_file` (text, `.docx`, `.xlsx`; ADR-0017), `search` | 1 | none |
| `fs` | `list_drives` (letter, name, kind, size, free; network drives never touched; ADR-0017) | 1 | none |
| `media` | `inspect` (length, format, streams, tags of an audio/video file; ADR-0017) | 1 | none |
| `media` | `transcribe` (speech → text with Truly's own recognizer; background job, result posted in chat, saved in `workspace/transcripts/`; ADR-0017) | 1 | none† |
| `media` | `jobs` (transcriptions running or finished) | 1 | none |
| `music` | `new_song` (a Spark Catcher `.musicality.json` song file: title, lyrics split into sections, key, tempo, genre; ADR-0017) | 2 | reversible (new file, never overwrites) |
| `fs` | `write_file` (new), `append_file`, `move_to_trash` | 2 | reversible |
| `fs` | `delete_permanent`, `overwrite_file` | 3 | irreversible |
| `proc` | `run_script` (allow-listed interpreters, in sandbox) | 2 | reversible* |
| `proc` | `run_shell` (arbitrary) | 4 | irreversible |
| `app` | `open_app`, `focus_window`, `screenshot` | 2 | reversible |
| `app` | `send_keys`, `click` (computer use) | 3 | irreversible |
| ~~`net`~~ | ~~`http_get`, `http_post`~~ — **removed by ADR-0009 (offline).** Re-adding requires a tier 4 policy change by Ian. | — | — |
| `clock` | `now`, `schedule` | 0 / 2 | none / reversible |
| `jason` | `ask_user`, `show_in_dashboard` | 0 | none |
| `jason` | `persona.read`, `persona.propose_core` | 0 | none |
| `jason` | `persona.edit` (living persona only, gated by L5 `PersonaGate`) | 2 | reversible (every version kept) |
| `jason` | `voice.edit` (his own voice: reply / session / always; refused if Ian locked it or it imitates a real person; ADR-0014) | 2 | reversible (every version kept) |
| `jason` | `persona.edit_core`, edit hard rules | 4 | Ian only |

† `media.transcribe` writes only into Truly's own `workspace/transcripts/`, never into Ian's folders, so it's classed as look-only and may read the read-only drives (ADR-0017 §4).

\* `run_script` is "reversible" only because it runs in a sandbox with a scratch workspace; its effects on the real filesystem are gated by `fs` permissions.

## 5. Internal components

| Component | Role |
|---|---|
| `CapabilityRegistry` | Loads declarations; exposes the catalog to L3 (for prompting) and L6 (for display). |
| `Validator` | Schema-checks args; rejects before anything runs. |
| `PermissionGate` | Builds a `PermissionQuery` from the request + capability; calls L7; caches standing grants for the session. |
| `Executors` | `InProcessExecutor` (safe reads), `SubprocessExecutor` (scripts, with resource limits), `SandboxExecutor` (**[TBD]** container/VM/jail — see open questions), `RemoteExecutor` (HTTP APIs). |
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

media.transcribe.started   { job_id, file, audio_s }                       (ADR-0017; the job outlives the tool call)
media.transcribe.progress  { job_id, done_s, audio_s }                     (about every 10%, at most once a minute of audio)
media.transcribe.completed { job_id, file, transcript, words, audio_s, duration_ms }
media.transcribe.failed    { job_id, file, reason }                        (reason "cancelled" when stopped)
```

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

- ~~Sandbox technology on Windows~~ **Resolved by ADR-0011 §4:** restricted subprocess. Portable Python in isolated mode, an audit hook installed before the script runs (writes only to its scratch folder, reads only allowed folders, no network, no processes, no ctypes), and a Job Object (one process, capped memory, killed when the run ends). Windows Sandbox and WSL were rejected because they need system-wide installs (ADR-0009).
- **[TBD]** Computer-use capabilities (`send_keys`, `click`) — build on a vision model loop inside L4, or expose them to L3 as primitive steps? Lean: L4 owns a small "UI agent" sub-loop so L3's trace stays readable.
- ~~Whether `ToolResult.summary` should ever be model-generated~~ **Resolved (ADR-0011):** no. Summaries and permission questions are templates.
- **[RISK]** Capability sprawl. Mitigation: every capability must be in the catalog table in this doc before it's implemented.
