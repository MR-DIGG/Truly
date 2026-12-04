# ADR-0018 — App connections: one standard way for Ian's other programs to plug in

- **Status:** Accepted; extended (not replaced) by ADR-0020 (background use, contract 1.1)
- **Date:** 2026-12-04
- **Deciders:** Claude as project director; Ian asked for the infrastructure
- **Affects:** L4 (dynamic capabilities, executors), L7 (permission for app actions), L3 (catalog, router), channel API, dashboard, events. Builds on ADR-0009 (offline), ADR-0013 §1 (local guard), ADR-0017 (effects).

## Context

Ian wants his other programs to plug into Truly one at a time: Spark Catcher, a notes app, Storm and its tools, Media Maker, Transcriber, later Manifest Studio and Cinema. Different people make them. They need one template they can follow without reading Truly's code, and Truly must stay offline, audited and permission-gated.

## Decision

**One file per app, two ways to reach it, four effects, and Ian's switch.** The contract for makers is `docs/integrations/connecting-an-app-to-truly.md`.

1. **The connection file.** `connections/<folder>/truly-connection.toml` in Truly's app folder: `truly_connection = 1`, `id`, `name`, `description`, `maker`, `version`, a per-install `secret` (≥ 24 characters), `uses_internet`, a `[reach]` section, `[[actions]]` (name, description, effect, timeout, typed args: text / number / yes_no) and optional `[[notices]]`. TOML because Truly reads it with the standard library and a person can read it. Truly scans the folder every 60 s.
2. **Reach.** `http`: the app runs a small web server on `127.0.0.1` (only loopback URLs are accepted); Truly calls `POST /truly/v1/actions/<action>` and `GET /truly/v1/health` with header `X-Truly-Secret`. `command`: Truly runs the app's `.exe`/`.cmd`/`.bat` with `--truly`, JSON on stdin, JSON on stdout. Both answer `{"ok", "summary", "output"}` or `{"ok": false, "error"}`.
3. **Notices.** The app tells Truly something with `POST http://127.0.0.1:7342/v1/connections/<id>/notice` (secret header, a declared notice name, a message ≤ 500 characters; 30 a minute). It shows in the chat and the dashboard and goes in her memory. Browser pages can't send them (local guard).
4. **Ian's switch.** A new connection is **off**. Changing the file turns it off again (its hash is stored), so an app can't quietly give itself new actions. On, its actions appear in her tool list as `<id>.<action>`.
5. **Permissions** (ADR-0017 effects): `look` and `make` run when the app is on; `change` asks until Ian says Always (or picks "Just does it" in the Tools tab); `remove` always asks; Ian can set any action to "Asks first". All of it goes through the L4 pipeline: validation, L7 decision, audit pre-record, events.
6. **Health.** Every 60 s Truly checks enabled http apps (`connection.status` on change). A down app fails plainly ("isn't answering"), and the brain doesn't retry more than once.

Events: `connection.found`, `connection.rejected`, `connection.changed`, `connection.status`, `connection.notified`.

## Alternatives considered

| Option | Why not |
|---|---|
| MCP (Model Context Protocol) servers | A heavier protocol than these apps need, and its client would be a new dependency in the core (P8). An app can still wrap an MCP server behind this contract. |
| Python plug-ins loaded into the core | An app bug or a bad version would run inside Truly, past the permission gate. |
| A shared folder of request files | Slow and fiddly to get right on both sides; HTTP on loopback is already Truly's own infrastructure. |
| Apps register themselves by calling Truly | Truly would have to trust whoever calls first; a file Ian can see and switch is simpler to reason about. |

## Consequences

- Each app is separate: adding, breaking or removing one never touches the others.
- Truly itself stays offline. An app may use the internet; it must say so (`uses_internet = true`), and the Tools tab shows it.
- Connection files hold secrets, so `connections/*` is kept out of GitHub (only `connections/README.md` is in the repo).

## Revisit when

An app needs to stream results (long renders, transcription progress), call back into Truly with questions, or offer more than 30 actions.
