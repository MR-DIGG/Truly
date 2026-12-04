# ADR-0019 — Truly gets her own desktop window and the "Forest" look

- **Status:** Accepted
- **Date:** 2026-12-04
- **Deciders:** Ian (look: picked mockup F "Forest" of ten; "local, not a web app"), Claude (window technology)
- **Affects:** L6 dashboard (style, layout), `packaging/` (launcher, window, spec), build workflow. Supersedes the
  look half of ADR-0016 (the name and pronouns stand). Adds the second approved third-party Python package.

## Context

Ian: "I hate the color scheme and I'd like it to be local, not a web app." Truly.exe opened the dashboard in the
default web browser and kept a console box open; the ADR-0016 palette was pure black and white with a yellow accent.
Ten mockups were made (`truly-ui/mockups/` in the project files); Ian picked F, "Forest".

## Decision

**1. Her own window.** Truly.exe shows the dashboard in a native desktop window, not a browser tab:
- `packaging/truly_window.py` runs as a separate windowless process (`Truly.exe --window`) using **pywebview 6.2.1**
  on **WebView2**, the Edge engine that ships with Windows 10/11. pywebview and pythonnet are bundled inside
  Truly.exe at build time; nothing is installed on Ian's PC.
- Offline (ADR-0009): the engine starts with `--disable-background-networking`, `--disable-component-update`,
  no pings/sync/SmartScreen, and `--host-resolver-rules` that make every host except 127.0.0.1/localhost
  unresolvable. The window refuses any non-loopback URL. Its profile lives in `data/window/` (self-contained).
- Double-clicking Truly.exe relaunches it without a console box (`--run`, output to `data/logs/truly.log`); run
  from a terminal it keeps printing there. Closing the window is a clean stop (`data/STOP`). The window is in the
  launcher's kill-on-close job. After a crash or an emergency stop the window stays until Ian closes it.
- No WebView2 or a broken engine → exit code 3 → the old behaviour (default browser). `--selfcheck` checks the engine.

**2. Forest look.** Deep green (#16211C page, #111A16 sidebar, #1F2E27 panels), cream text (#E3E8DF), one gold
accent (#D4B26A); soft 14 px corners, 1 px lines, regular-weight type. Dark only. Layout: a left sidebar with the
views (Talk, Traces, Events, Tools, Voice), an "Earlier" list of recent requests, and the status and Stop button
at the bottom. The Talk view (was "Now") shows the last exchanges as a conversation, the input box under it, and
the pipeline strip under that; clicking an exchange shows its steps. Windows High Contrast mode still wins.

The window adds no behaviour of its own: everything it shows still comes from L6 events (ADR-0002), and closing it
uses the core's existing stop path, which emits `runtime.shutdown.*`.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Edge `--app=` window | No new package | Still Edge: Edge's icon and process, Edge's own profile and updater | Ian asked for not-a-web-app |
| Rewrite the UI in tkinter | Standard library | Rewriting the live pipeline, tables and voice UI; looks dated | Months of work for a worse result |
| Electron / Tauri | Polished | Bundles a second runtime (Node or Rust toolchain), 100+ MB | Too heavy for a nearly full disk |
| pywebview + WebView2 (chosen) | Real window, keeps the dashboard code, engine already on Windows, small | One pip dependency (+pythonnet) | — |

## Consequences

- Easier: Truly feels like an app; one window to open and close.
- Harder: the build now pins pywebview; a Windows without WebView2 falls back to the browser.
- Must do: keep the offline flags and the loopback check under test (`tests/test_window.py`).
- Giving up: the light theme.

## Revisit when

WebView2 starts making network calls the flags don't stop, or Ian wants a smaller "companion" window (mockup G).
