# Remainder — where Jason stands

*Updated 2026-12-04.* **Truly can read your drives, transcribe recordings and start songs (ADR-0017).**
- **Drives:** ask "what drives do I have?" She finds every drive (C:, your archive drives, a plugged-in recorder or card) and can look at anything on them without asking. Changing anything outside your main folders still asks. Network drives are off limits.
- **Documents and data:** she reads Word (.docx) and Excel (.xlsx) files now, not just text. Not PDFs yet.
- **Recordings:** "what's in this file?" gives length, format, tracks and tags. "Transcribe the recording on my desktop" turns speech into text (English). Short ones come straight back; long ones run in the background and she posts the transcript in the chat when it's done. Transcripts are saved in `workspace/transcripts/`.
- **Songs:** "start a song called Island Light in A minor at 92 BPM" (with lyrics if you like) makes a Spark Catcher song file in `Music/Spark Catcher`. Open it in Spark Catcher with Open. "Turn my voice memo into a song" transcribes it and puts the words in as lyrics.
- **Optional: ffmpeg.** She reads WAV files on her own (your TP-7's files included). For MP3, M4A, video and the rest, run `install-jason.cmd` and say yes to stage 5 (a 120 MB download).
- To keep her off a drive, edit `config/policy.toml`: `read = ["E:/**", "K:/**"]` for only those, or `read = []` for none.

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

## What he's allowed to touch

| Where | Without asking | Asks first | Never |
|---|---|---|---|
| Documents, Desktop, Downloads, Pictures, Videos, Music | read, list, search, create new files, bin a file, open | overwrite a file (old version backed up), bin a folder | bin the folder itself (e.g. all of Documents) |
| Anywhere else on the PC | | everything | |
| The Jason folder | read | | change anything, except `workspace/` |
| `.ssh`, `AppData`, key files, `.env` | | | anything, even reading |
| Apps | notepad, calculator, Explorer, Paint, Settings, Task Manager | any other app | programs and scripts by double-click |

Scripts run in a sandbox:
- They can read the allowed folders and write only to their own folder in `workspace/scripts/`.
- No internet, and no starting other programs.
- 20 seconds by default.

## Built

| Piece | What it does |
|---|---|
| Voice (L1/L5, Phase 4a/4b) | Push-to-talk or hands-free, streaming transcription, interrupt him by talking. He changes his own voice from casting notes and directs his delivery (tone, laughs, sighs); CPU voices (Supertonic, Kokoro), optional GPU voice designer (Qwen3-TTS). |
| Tools (L4, Phase 3) | Files, apps, reminders, sandboxed scripts. Every action goes through a permission decision and a tamper-evident audit record, and shows on the step diagram. |
| Permissions (L7, Phase 3) | Allowed folders, deny list, read-only own folder; your answers become grants you can revoke in the Tools tab. |
| Model runtime (L0) | Starts and watches the local model servers, restarts them if they die, streams answers. Thinking text never reaches you. |
| Perception (L1) | Cleans up what you type and tags it with cheap hints for the router. |
| Memory (L2) | Keeps the conversation, and recalls earlier exchanges by keyword. |
| Process brain (L3) | Routes each message. Fast path: one streamed answer. Deliberate path: plan, reason step by step, draft, self-critique, rewrite if needed. Escalates from fast to deliberate when a question turns out to be hard. |
| Voice rules (L5) | Strips "Great question!", "Hope this helps!", emoji and filler as the answer streams. |
| Living persona | "Stop doing X" becomes a checked, versioned line in `persona/living.md`. Edits that contradict his core or make him wordier are rejected. |
| Permissions + audit (L4/L7) | His one action, editing his own notes, goes through a policy decision and a tamper-evident audit log, the same path file tools will use. |
| Dashboard | Chat box, his reply streaming under the step diagram, model-loading status, Stop button. |

## Not yet

- **Can't see the screen or click and type in apps.** Seeing needs a vision model; clicking is Phase 5.
- **Can't read PDF files yet.** Text, Word and Excel work.
- **Dashboard view for persona history.** Edits already show in the trace.
- **A global hotkey for the kill switch.** The dashboard button and `kill-jason.cmd` work today.

## Next

- **Phase 4b, rest:** "mm-hm" while you talk and "one sec" while he thinks; a blind listening test of the voices with you; tune the presets to your taste once you've tried the GPU voice.
- **Phase 3b:** long-term memory of facts about you, and reading PDF files.
