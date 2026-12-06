# ADR-0029: A name can be a path; parents never match; she can't repeat a look

**Status:** Accepted (2026-12-06). Amends ADR-0028 §2 (matching) and the TURN loop of ADR-0027.

## Context
Truly 1.0.35, Ian: "can you locate the manifest studio backups folder". She searched for `manifest_studio_backups`. The real folder is `Manifest Studio/Backups`. ADR-0028's "one contains the other" rule matched folders whose names were *part of* the query, so `Manifest Studio` and `Truly/connections/manifest_studio` tied and she asked Ian to pick. After he answered she ran the same `fs.find` 5 times and listed the same 4 folders 4 times; one folder in a TP-7 device backup raised `[Errno 22] Invalid argument` every time.

## Decision
1. **A name can be a path.** In `files.find_named`, a candidate with several words in the query also counts as a same-name match when its name joined with its parent's (or parent's and grandparent's) equals the query, ignoring capitals, spaces, dashes and underscores. `Manifest Studio` + `Backups` = `manifest studio backups`.
2. **Parents never match by being part of the query.** `name_tier` tier 2 is only "the real name contains what she asked for", never the other way round.
3. **Several matches: she checks them herself first.** `fs.find` and the locator tell her to look inside each and pick; she asks Ian only if she still can't tell.
4. **No circles.** In one job, a look (`effect == look`) with exactly the same tool and args isn't run again; she's shown its first result and told to do something new or finish. After 3 repeats she's told to finish; after 5 the loop ends with the honest what-happened reply. Any successful change clears this memory.
5. **Folders Windows can't open** (any OSError from listing) give a plain "can't be looked in; don't try it again".

## Consequences
- Tests reproduce Ian's exact case (fail on 1.0.35, pass now).
