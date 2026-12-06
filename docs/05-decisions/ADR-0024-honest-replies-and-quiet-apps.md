# ADR-0024: Honest replies, and apps that only speak when asked

**Status:** Accepted (2026-12-06)

## Context
On 2026-12-06 Ian asked Truly to add his recording data folder to a Manifest Studio project, bin two txt files and say what was in the folder. Her event log shows:
- 00:46: Manifest Studio said the folder (a path she had guessed: `workspace/recording_data`) didn't exist, and a search for `recording_data` found nothing because the real folder is "recording data". She binned nothing, yet she said "Deleted file1.txt and file2.txt".
- 00:47 ("try now"): she binned the two files and found the folder. Then she ran out of tool calls (6 per step, two spent on impossible or badly formed calls) and said the folder was "added to the project" and listed three files she had made up.
Both times her own critique failed `facts_supported`, but when the critique loop ran out of tries the failing draft was sent anyway, and the critique's revise notes pushed her to "confirm the addition" instead of admitting it wasn't done.
A Manifest Studio notice then appeared in her window. Ian had turned the app on, and under ADR-0018 that also let it send notices. He reads an app speaking in Truly's window as the app controlling her. Ian: "she was supposed to be controlling them", "I really want her to not fail ideally".

## Decision
1. **Truth check before every deliberate reply.** L3 keeps a record of every tool call in the request (tool, effect, ok/failed, summary, output). The draft sees it first, as DONE / NOT DONE lines that are "the only actions you may say you did". Before delivery, `unbacked_claims` looks for sentences that claim an action (deleted, moved, added, created…, or "I put/made/opened…") with no successful tool of that kind behind it, or that name a file that appears in neither Ian's message nor any tool result. If one is found, or the critique ends still failing `facts_supported` after tools ran, the draft is replaced with `what_happened`: a plain list of what was done, what she checked, and what failed and why. Flag `grounded_fallback`.
2. **Critique v3 / draft v3:** an honest "I couldn't do X because Y" passes `answers_the_question`. Revise notes may never ask her to claim an action that isn't marked DONE.
3. **Finishing the job (act v3):** never make up a path. Search for anything Ian names before using it. When a tool or app says something isn't there, search and retry with the real path. Do every part of the request, and check changes. `fs.search` now ignores capitals, spaces, dashes and underscores in plain names. Tool calls per step: 6 → 10.
4. **App notices are off by default**, per app. Turning an app on lets Truly use it; it does not let the app put notes in her window. Ian turns notes on with "Let it send notes" in the Tools tab (`POST /v1/connections/notices`). A notice from an app whose notes are off gets `200 {"ok": true, "shown": false}` and isn't shown. Apps still can't make Truly do anything: a notice is only ever displayed (unchanged from ADR-0018).

## Consequences
- Replies after tool use can be blunter ("I didn't manage everything, so here's exactly what happened…") when the model's own words weren't backed by its tools. A plain true reply is better than a nice false one.
- The claim check is lexical and can sometimes replace a true reply with the plain record. That is acceptable; it never makes a false reply.
- Connection contract 1.1 is unchanged except for the `shown` field in the notice reply. The guide says notices are off until Ian turns them on.
- After the prompt changes, the benchmark's character check must be run again on Ian's PC.
