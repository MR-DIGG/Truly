# ADR-0031: Truly may start programs, asking Ian first

**Status:** Accepted (2026-12-07). Adds `pc.run` to the ADR-0017 catalog. Supersedes ADR-0017 §"Programs and scripts are still never opened" for programs only; scripts stay off.

## Context
Ian, after 1.0.38: "can truly not open exes?" Her log showed `pc.open` refusing a program and its shortcut on his PC. Asked "Let Truly start programs, asking you first?", Ian chose "Yes, asking me first": she can start any program (.exe or shortcut); each new one asks him; Always remembers that program and asks again if the file changes.

## Decision
1. **New tool `pc.run(program)`** (kind change, executor os). Takes a `.exe` path, a `.lnk` shortcut (resolved in code to its target, `l4_action/programs.py`), or Ian's words for one (found by `locate.py` / `fs.find`, preferring `.exe` and `.lnk`).
2. **Only real programs.** The target must be an `.exe`. Scripts (`.bat`, `.cmd`, `.ps1`, `.vbs`, `.js`…), installers (`.msi`) and anything else stay refused. A shortcut that points at a script is refused too.
3. **Permission kind "program"** (L7). The target is `"<exe path>|<sha256>"`. Off-limits and odd paths: denied. Programs inside her own app folder: denied (she never starts herself or her runtimes). A program Ian allowed with this exact file hash: allowed. Anything else: ask Ian ("start the program X"); "Always" stores the path and hash in `places.json` `programs`. If the file later changes (an update), the hash no longer matches and she asks again.
4. `pc.open` on a program now tells her to use `pc.run`; it still never starts programs itself.
5. Budget: `pc.run` counts as app work (40 per job). Audited and evented like every action.

## Consequences
- The first start of each program costs Ian one question.
- An updated program asks once more after the update.
- She cannot pass arguments to programs; if that's needed later it gets its own ADR.
