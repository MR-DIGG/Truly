# Remainder — where Jason stands

*Updated 2026-12-05.* **Truly stays in the tray, and can listen in the background (ADR-0023).** Closing her window hides it; right-click her tray icon and pick "Exit Truly" to stop her. Turn on "Live listening" (tray menu or the sidebar) and she listens on the PC's mic even with the window closed: say "Truly, …" and she answers out loud. She keeps the last 10 minutes of sound in memory only, and "Write out the last 10 minutes" puts it in the chat as text. The tray icon gets a red dot whenever the mic is on. "Start Truly in the tray" makes a double-click open just the icon.

*Updated 2026-12-05.* **Truly has short-term and long-term memory (ADR-0022).** A conversation ends after a 2-hour break or when you press New conversation. In a long chat she keeps a summary of how it started. Say "remember that…" or "forget that…" and it happens straight away; she also notes lasting facts about you after each conversation, and keeps a short summary of every conversation. History shows "What she remembers" (forget, add, bring back) and "Past conversations". To check: run `benchmark-jason.cmd` once, since her base prompt changed.

*Updated 2026-12-04.* **Truly's tools were rebuilt from scratch (ADR-0017) and other apps can now plug in (ADR-0018).** She can move, rename, copy, make folders, tidy empty folders, notice new drives and undo any change she made. Permissions are now folders you set to Look, Look and change, or Off. Reminders and opening apps were rebuilt; the script sandbox is gone. Connected apps can run in the background: Truly starts them with just a tray icon when she needs them and closes them when she's done (ADR-0020). Next: connect the first app (Spark Catcher or Transcriber) once its makers follow the guide.

*Updated 2026-10-22, late.* **Jason now owns his voice (ADR-0014).**
- **He changes it himself.** Ask "can you talk with a British accent?", "go deeper", or "whisper this one". He switches mid-reply and keeps talking in the new voice. Permanent changes are saved and listed in the Voice tab, where you can revert any of them.
- **He acts, a little.** He can mark how a line should land (dry, warm, quieter) and drop in a real laugh or sigh. You never see the marks; the voice performs them.
- **A better CPU voice is already installed** (Supertonic: ten voices, real laughs and sighs). British voices use Kokoro.
- **You own the home voice.** You set it, and you decide whether he's allowed to change it (the lock in the Voice tab). Nobody's voice gets copied: he can't imitate a real person.
- **Optional: the GPU voice.** It takes a written description and performs it, with any accent, any age, and real acting. Run `install-jason.cmd` again and say yes to stage 4. It's about 12 GB on disk and uses about 4.5 GB of the graphics card next to his brain. I couldn't test that install from here, because the sites it downloads from are blocked for me; if it fails, Jason keeps using the CPU voice and the Voice tab says why.
- 141 tests pass, including the real voice models.

Earlier the same day:
- **Phase 4a:** speech in and out on the CPU.
- **The audit (ADR-0013):** other websites can't send Jason commands; there's no way out of the sandbox; your main folders are protected; lists keep their line breaks; `data/` stays under 10 GB. Report: `docs/audits/2026-10-22-system-audit.md`.

## Ian: try it

1. **Restart Jason** (`stop-jason.cmd`, then `start-jason.cmd`).
2. **Ask him in chat or out loud:** "can you talk with a British accent?", then "go back to your usual voice". Try "be a grumpy old pirate for this answer". Voice replies have to be on (Now tab).
3. **Open the Voice tab:**
   - "Right now" shows what he sounds like and who chose it.
   - Under "Describe a voice", play the starting points or write your own casting note: age, pitch, texture, accent, attitude, pace. "Make this his home voice" saves it as his baseline.
   - Untick "Let Jason change his own voice" if you want him fixed to your choice.
4. **Optional GPU voice:** run `install-jason.cmd` and answer **y** at stage 4. Then restart Jason. The Voice tab shows "GPU voice running" once it has loaded (the first load takes about a minute).
5. **Clean-up:** delete the `_to_delete` folder in the Jason folder. It holds about 1.2 GB of download leftovers.

Tell me which voices you like and which you don't. Taste is your call, and I'll tune the presets and his default to it.

## What she's allowed to touch (ADR-0017, 2026-12-04)

| Where | Without asking | Asks first | Never |
|---|---|---|---|
| Any folder you set to "Look and change" (none by default since ADR-0021) | look, read, search, make files and folders, edit (old version kept), copy, move, rename, tidy empty folders, open | the Recycle Bin | move, rename or bin the main folder itself |
| Truly's own folder (and any folder you set to "Look") | look, read, search | changes (except her `workspace/`, which is hers) | changing her own code, settings or permissions |
| A folder you set to "Off" | | | anything |
| Anywhere else, and new drives | | everything; "Always" adds the folder | |
| `.ssh`, `AppData`, key files, `.env` | | | anything, even reading |
| Apps by name | notepad, calculator, Explorer, Paint, Settings, Task Manager, plus any you add | any other app | programs and scripts by double-click |
| Connected apps (when you turn one on) | looking things up, adding things | changing things, until you say "Always" | |

Every change she makes is in "Her changes" in the Tools tab with an Undo button. Nothing she does deletes a file.

## Built

| Piece | What it does |
|---|---|
| Voice (L1/L5, Phase 4a/4b) | Push-to-talk or hands-free, streaming transcription, interrupt him by talking. He changes his own voice from casting notes and directs his delivery (tone, laughs, sighs); CPU voices (Supertonic, Kokoro), optional GPU voice designer (Qwen3-TTS). |
| Tools (L4, rebuilt by ADR-0017) | Files and folders (look, read, search, make, edit, copy, move, rename, tidy empty folders, Recycle Bin, undo), drives, opening files and apps, reminders. Every action goes through a permission decision and a tamper-evident audit record, and shows on the step diagram. |
| Permissions (L7, ADR-0017) | Places (look / change / off) that you manage in the Tools tab; "Always" adds a folder; removing always asks; her own folder is look-only. |
| App connections (ADR-0018) | Your other programs plug in with one file each; off until you turn them on. Guide for their makers: `docs/integrations/connecting-an-app-to-truly.md`. |
| Model runtime (L0) | Starts and watches the local model servers, restarts them if they die, streams answers. Thinking text never reaches you. |
| Perception (L1) | Cleans up what you type and tags it with cheap hints for the router. |
| Memory (L2) | Short-term: this conversation, with a running summary when it's long. Long-term: facts about Ian, summaries of past conversations, and keyword recall of exchanges (ADR-0022). |
| Process brain (L3) | Routes each message. Fast path: one streamed answer. Deliberate path: plan, reason step by step, draft, self-critique, rewrite if needed. Escalates from fast to deliberate when a question turns out to be hard. |
| Voice rules (L5) | Strips "Great question!", "Hope this helps!", emoji and filler as the answer streams. |
| Living persona | "Stop doing X" becomes a checked, versioned line in `persona/living.md`. Edits that contradict his core or make him wordier are rejected. |
| Permissions + audit (L4/L7) | His one action, editing his own notes, goes through a policy decision and a tamper-evident audit log, the same path file tools will use. |
| Dashboard | Chat box, his reply streaming under the step diagram, model-loading status, Stop button. |

## Not yet

- **Can't see the screen or click and type in apps.** Seeing needs a vision model; clicking is Phase 5.
- **Can't read Word or PDF files yet,** only text.
- **Dashboard view for persona history.** Edits already show in the trace.
- **A global hotkey for the kill switch.** The dashboard button and `kill-jason.cmd` work today.

## Next

- **Phase 4b, rest:** "mm-hm" while you talk and "one sec" while he thinks; a blind listening test of the voices with you; tune the presets to your taste once you've tried the GPU voice.
- **Phase 3b:** reading Word and PDF files.
