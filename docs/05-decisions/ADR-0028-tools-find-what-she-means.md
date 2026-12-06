# ADR-0028: Every file and folder tool finds what she means, in code, and keeps looking before it fails

**Status:** Accepted (2026-12-06). Extends ADR-0026 §3 (which only covered connected apps' args) to every tool. Adds `fs.find` to the ADR-0017 catalog.

## Context
Ian, testing 1.0.33: "if told to interact with a file she will … put underscores between the words, search for that exact folder and if it doesn't exist give up."

Why the ADR-0026 fix didn't catch it:
- Name lookup ran only for **connected apps'** args. Her own file tools (`fs.list`, `fs.read`, `fs.move`…) took the path exactly as typed and said "doesn't exist".
- It searched only the **places she may look without asking**. By default (ADR-0021) that is just her own app folder, which it also skipped, so on Ian's PC it searched nothing of his.
- A bare name with no match was passed to the app as typed, so the app said "not found".
- Telling her (in the prompt) to search first relied on the model; she didn't.

## Decision
1. **Locate before anything runs** (`l4_action/locate.py`, in the L4 pipeline before the permission check). Every file/folder arg of every built-in tool, `pc.open` paths, and connected apps' file/folder args:
   - exists → used as is;
   - each missing part is matched against what's really in the folder above (capitals, spaces, dashes and underscores never matter: `recording_data` = `Recording Data`);
   - otherwise a search by name, widening: the nearest existing folder → the places Ian lets her look → all of Home. Each search is a real `fs.find` call (permission-checked, audited, evented). Outside her places it asks Ian once to look through Home; "Always" makes Home a look place.
2. **Matching** (`files.name_tier`): same name (4), same name other extension (3), one contains the other (2), all the words or a small typo (1). One best match is used and noted in the result. Several equally good: an error listing them, so she asks Ian. For changes, removals and app args, only a same-name match is used on its own; a closer-only match is offered ("the closest is …; use that full path if it's the one"), so nothing is changed on a guess.
3. **New things:** a new file/folder's missing parent parts are matched the same way; a new folder that already exists under another spelling is refused ("use that one"), so no stand-ins.
4. **Nothing found anywhere:** the error says where she looked and how many items, tells her to say so plainly and ask, and never to make it.
5. **New tool `fs.find`** (look): name, optional folder (default Home), optional kind; close matches; best first.
6. **One miss never ends a job:** if her last tool said something wasn't there and she tries to finish without having used `fs.find`, she's told once to look by name first. The "tools keep failing" stop now needs 8 failures in a row (was 5 in total).
7. Prompt `turn.md` v2 points her at `fs.find` and says paths are looked up for her.

## Consequences
- The first time a name isn't in a folder she may already look in, Ian gets one question to let her look through Home.
- A missing path costs a search (bounded: 400,000 items or 25 s per folder).
- The benchmark's character check should be re-run on Ian's PC (prompt change).
