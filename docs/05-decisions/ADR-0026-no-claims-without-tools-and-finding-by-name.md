# ADR-0026: No action claims without tools on any path; files and folders are found by name, not guessed

**Status:** Accepted (2026-12-06). Extends ADR-0024.

## Context
First run of Truly 1.0.30, 2026-12-06 01:20: "take that newproject you made and rename it to Raw Audio" was routed to the fast path, which has no tools, and she replied "Project renamed to Raw Audio." Nothing was renamed. Next, "add recording data folder to that project": she renamed the project (correctly, after the app said no such project), then guessed `Downloads/recording data`, then tried to **create** that folder. Ian said no, and ADR-0024's honest fallback reported it truthfully. The earlier request had already found the real folder, but nothing carried that path into the next request.

Model check: Qwen3-14B scores near the top of local models for picking the right tool (Docker tool-selection F1 0.971, cited by insiderllm.com, updated 2026-11-04). The failures were design gaps, not tool choice: a path without tools, guessing instead of finding, and no memory of found paths.

## Decision
1. **Routing:** asking her to do something to a thing (rename/move/add/delete/make/open… it/that/project/folder/file/track…) goes to the tool path (`router.DO_IT`).
2. **Fast-path guard:** when Ian's message asks for an action, every fast-path sentence passes `unbacked_claims` before it's sent. A claim hands the job to the tool path. Nothing false is sent, and delivery starts only once the first sentence passes.
3. **Find by name, in code:** a connected app's file/folder args (`folder`, `file`, `path`, `source`, `target`…) that don't exist are looked up by name (capitals, spaces, dashes and underscores ignored) in the places she may look (`files.find_by_name`). One match is used and noted. Several matches, or none, is an error telling her to ask Ian, never to make it.
4. **Earlier results carry over:** the act prompt (v4) gets the last hour's successful tool results ("WHAT YOUR TOOLS FOUND EARLIER") and a rule never to make a file or folder to stand in for one Ian asked her to find.

## Consequences
- A bigger model would still help with judgement, but it isn't the fix for these failures. Model upgrades go through the installer and the Phase 2 benchmark (CLAUDE.md), separately.
- Lookups search Ian's look/change places, bounded by `SEARCH_MAX_FILES` and time.
