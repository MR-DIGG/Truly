# ADR-0021 — By default she only has her own folder; a History tab

- **Status:** Accepted
- **Date:** 2026-12-04
- **Deciders:** Ian
- **Affects:** L7 default places (`config/policy.toml` v3), L6 dashboard (History tab, Tools tab). Supersedes ADR-0017's
  default places.

## Context

Ian: "change traces to history and make traces a subsection then move earlier and her changes into that history tab,
also remove the drives section and remove all default folder access except its own folder where it lives."

## Decision

1. **Default places:** only Truly's own app folder (look) and its `workspace/` (change). Documents, Desktop, Downloads,
   Pictures, Videos and Music are no longer places by default; she asks there until Ian adds them in the Tools tab or
   answers "Always". `policy.toml` goes to version 3; Truly.exe moves a version-2 file to
   `old-source/config-backups/policy-v2.toml` and writes the new one. Ian's own places in `data/places.json` are kept.
   Off-limits and protected folders are unchanged.
2. **History tab** (was Traces): "Earlier conversations" (moved from the sidebar), "Her changes" with Undo (moved from
   Tools), then the Traces table with search. `#/traces` still opens it.
3. **Tools tab:** the Drives section is removed. Plugging in a drive is still announced, and she still asks before
   looking in it (ADR-0017 §4).

## Consequences

She asks more often at first; each "Always" answer adds a place. Nothing she could do before is lost, only the defaults.
