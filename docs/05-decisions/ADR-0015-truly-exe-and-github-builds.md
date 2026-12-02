# ADR-0015 — Truly.exe, built and released by GitHub

- **Status:** Accepted
- **Date:** 2026-12-02
- **Deciders:** Ian (requirement), Claude (design)
- **Affects:** L0 (config root), L5 (core persona lookup), L4 (sandbox interpreter), packaging, install

## Context

Jason's code lived only in one folder on Ian's PC, started by `start-jason.cmd` with a portable Python. Ian wants
the code in GitHub (`MR-DIGG/Truly`, main branch), a ready-to-run `Truly.exe` built automatically on every change
and checked to start, the old source moved aside, and a one-word "update" that puts the newest exe on his PC.
Nothing may be installed on his PC, and Jason stays offline (ADR-0009).

## Decision

Build a one-file, console `Truly.exe` with PyInstaller on GitHub Actions (Windows, Python 3.12 to match
`runtime/python` so `runtime/pylib`'s sherpa-onnx loads in-process). The exe carries the code, prompts, built
dashboard, the sandbox and GPU-voice worker scripts, the core persona, default config and the icon. Everything
that is Ian's or large stays in the app folder next to the exe: config, persona, models, runtimes, data, workspace.

- `JASON_ROOT` (set by the launcher to the exe's folder) overrides the source-layout root in `config.py`.
- The launcher runs the L6 backend as a second, windowless copy of itself in a kill-on-close Job Object and the
  core in its own window; on a crash or kill switch the dashboard stays up until Ian closes the window.
- Each passing build on main is published as a GitHub release (`build-N`, marked latest). "Update" = download the
  latest release's `Truly.exe` into the app folder, from the cloud side, while Jason is stopped.
- The installer (`install-jason.cmd`, `tools/install.ps1`) stays in the app folder; it is still the only network use.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Tiny launcher exe that runs `runtime\python` on loose source | No freezing quirks | Source must stay loose in the folder; nothing is "bundled" | Ian asked for one exe with everything bundled |
| One-folder PyInstaller build | Faster start | A folder of files to copy on every update | One file is simpler to update and to reason about |
| Build artifacts only (no releases) | Less clutter | Expire after 90 days; harder to fetch "the latest" | Releases are permanent and have a stable "latest" |

## Consequences

- The exe unpacks to a temp folder at start (a few seconds). Paths found via `__file__` point there, so every
  file the code finds that way is listed in `packaging/truly.spec`; `Truly.exe --selfcheck` verifies them.
- The whole standard library is bundled because sherpa-onnx is imported from the app folder at run time.
- Development happens in the repo; the app folder is a runtime, not a workspace.

## Revisit when

Start-up time from unpacking becomes noticeable, or Jason gains a dependency that can't be frozen.
