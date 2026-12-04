# ADR-0020 — Background app use: start hidden, use, close when idle

- **Status:** Accepted
- **Date:** 2026-12-04
- **Deciders:** Claude as project director; Ian asked for it
- **Affects:** connections (ADR-0018, contract 1 → 1.1), host shutdown, events, Tools tab, the app makers' guide.

## Context

Ian: "I'd love for Truly to be able to use features of apps without fully opening the app, getting it to open with a taskbar icon but not open the UI and even close it when done. The person I give the doc to can make a list of commands she can use it for." Under ADR-0018 an http app had to be running already.

## Decision

An http connection may name its program in `[reach] start`. Then:

1. **Start on demand.** When Truly needs one of its actions and its health check doesn't answer, she starts the program with `start_args` (default `["--truly-background"]`), minimised and without focus, and waits up to `start_wait_s` (default 20, at most 60) for `GET /truly/v1/health`. The app, seeing the flag, shows no window, only its tray or taskbar icon.
2. **Close when idle.** After `close_after_idle_s` (default 120; 0 = leave it running) with no calls, she sends `POST /truly/v1/quit`; the app closes itself. She only closes apps she started, never one Ian opened, and never kills a process: if it doesn't close within 10 s she reports it (`connection.stopped` with `closed: false`) and tries again after another idle stretch. Turning the connection off, or Truly closing, also closes the apps she started.
3. **Status.** A closed background app is `asleep` (not `down`). The Tools tab shows "on, closed until needed" or "on, running in the background".
4. **Commands are still `[[actions]]`.** The app maker writes the list; nothing changes in how Truly is permitted to use them (ADR-0017/0018 effects).

The contract stays `truly_connection = 1`: the new fields are optional, so existing connection files keep working. The guide calls it version 1.1.

Events: `connection.started`, `connection.stopped`; `connection.status` gains `asleep`.

## Alternatives considered

| Option | Why not |
|---|---|
| Truly hides the app's windows herself (SW_HIDE) | An app that doesn't expect it could be left invisible with no way for Ian to close it. Minimised-without-focus plus the app's own flag is safer. |
| Kill the app after use | Could lose unsaved work. Asking it to quit is enough; the app decides when it's safe. |
| Command-style apps only | Many of Ian's apps keep state (projects, libraries) and start slowly; a running app reused for a few minutes is faster. |

## Revisit when

An app needs longer than 60 s to start, or Ian wants some apps kept open all day.
