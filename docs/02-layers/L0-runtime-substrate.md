# L0 — Runtime Substrate

## 1. Purpose

L0 is the floor everything else stands on. It hosts the other layers as components, gives them configuration and secrets, provides the event bus they all publish to, and manages startup, shutdown, and health. It has no opinion about AI; it would be equally happy hosting a web server.

## 2. Responsibilities / Non-responsibilities

**Does:**
- Process lifecycle: boot order, dependency wiring, graceful shutdown, crash recovery.
- Configuration: layered config (defaults → file → environment → runtime overrides), validated at boot, hot-reloadable where safe.
- Secrets: API keys and tokens loaded from an OS keychain or encrypted store, never from plaintext config, never logged.
- **Event bus**: in-process typed pub/sub plus a durable append-only event log. This is the spine described in `01-system-architecture.md`.
- Clock and IDs: monotonic timestamps, `request_id` / `span_id` generation (see `event-and-trace-model.md`).
- Health: liveness and readiness per component; exposes a minimal local health endpoint for L6 to poll.
- Model adapter registry: the abstract `ModelProvider` interface and the registry of concrete adapters (ADR-0004). L0 owns the *interface*; L3/L5 own *usage*.

**Does not:**
- Interpret events (that's L6).
- Make any decisions about routing, tools, or voice.
- Enforce permissions (L7 decides; L4 enforces; L0 only provides the plumbing).

## 3. Inputs and outputs

- **In:** config files, environment, OS secret store, component registrations at boot.
- **Out:** a wired component graph; a live event bus; a durable event log file/stream; health status.

Contracts: `Config`, `Event` (envelope), `ModelProvider` interface — see `03-cross-cutting/data-contracts.md`.

## 4. Internal components

| Component | Role |
|---|---|
| `Host` | Boots components in dependency order; owns shutdown hooks. |
| `ConfigLoader` | Merges config sources; validates against schema; emits `runtime.config.loaded`. |
| `SecretStore` | Adapter over OS keychain (Windows Credential Manager on your machine) with an encrypted-file fallback. |
| `EventBus` | Typed pub/sub. Synchronous dispatch to in-process subscribers; async append to the durable log. Backpressure policy: never block a publisher on a slow subscriber — drop to the log and let L6 catch up. |
| `EventLog` | Append-only, newline-delimited JSON (Phase 1). Rotated by size. L6 tails it. |
| `Clock` / `IdGen` | Monotonic time; ULID-style sortable IDs so event order survives sorting by ID. |
| `ModelProviderRegistry` | Maps provider names to adapters; exposes `get(name) -> ModelProvider`. |
| `HealthMonitor` | Aggregates component health; exposes `/health` locally. |
| `HardwareProbe` | **ADR-0009.** Detects GPU vendor/VRAM, RAM, free disk at install and boot; selects the hardware profile (`cpu`, `gpu-8`, `gpu-12`, `gpu-16`, `gpu-24`). |
| `ModelSupervisor` | **ADR-0009.** Starts, health-checks, and restarts the local model runtimes (`llama-server`, STT/voice workers) as child processes bound to localhost; verifies model files against `models/manifest.toml` checksums; enforces the VRAM budget; schedules GPU work with voice at higher priority than brain. |
| `EgressGuard` | **ADR-0009.** Installed at boot in every Jason process; refuses all outbound connections except loopback; emits `runtime.egress.blocked`. |

## 5. Events emitted

```
runtime.boot.started
runtime.boot.completed        { components[], duration_ms }
runtime.config.loaded         { source_precedence[], redacted_summary }
runtime.component.healthy     { component }
runtime.component.unhealthy   { component, reason }
runtime.shutdown.started      { reason }
runtime.shutdown.completed
runtime.eventlog.rotated      { old_path, new_path }
runtime.hardware.profiled     { profile, gpu_vendor, vram_gb, ram_gb, disk_free_gb }
runtime.model.loaded          { role, model, file, bytes, device, duration_ms }
runtime.model.unhealthy       { role, model, reason }
runtime.model.restarted       { role, model, attempt }
runtime.egress.blocked        { process, destination, caller }
runtime.disk.low              { free_gb, threshold_gb }
```

## 6. Failure modes and degradation

| Failure | Behavior |
|---|---|
| Secret missing at boot | Boot fails loudly with the *name* of the missing secret, never its value. |
| Config invalid | Boot fails; error names the field and the rule it broke. |
| Event log unwritable | L0 continues in-memory and raises `runtime.component.unhealthy {EventLog}`; L6 will show a red banner. Jason keeps answering — losing trace durability is bad, losing the assistant is worse. **[RISK]** silent trace loss; mitigated by the banner and a boot-time write check. |
| Subscriber throws | Caught, logged as an event, publisher unaffected. A subscriber that throws repeatedly is detached and flagged unhealthy. |

## 7. Latency allocation

L0 should be invisible in the per-request budget. Event publish overhead target: < 50 µs per event in-process (p99, on the 5900X). Measured 2026-10-21: p50 13 µs, p99 51 µs on a shared cloud CPU, with schema validation and an async log writer. Log append is off the request path.

## 8. Open questions

- **[TBD]** Process model: one process for L0–L5+L7 (Phase 1 assumption) vs. supervisor + workers. Decide when L4 sandboxing needs push it.
- **[TBD]** Event log format: NDJSON is the Phase 1 assumption for inspectability. Revisit if volume makes a binary format worthwhile.
- **[TBD]** Hot reload scope: which config keys are safe to change live (voice style: yes; model provider: probably; permission tiers: no — require restart or explicit L7 ceremony).
