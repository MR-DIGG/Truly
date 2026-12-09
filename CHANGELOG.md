# Changelog

All notable changes to the Jason design. Newest first.

## 2026-12-08
- **Long jobs keep going (ADR-0032).** Ian: "truly got stuck on a task that took longer than she could handle, I want her to keep going." Her log: a 225-recording transcription job ended every time a recording took a while ("it'll notify me"), the app's done-notice was dropped, each "keep going" started over, and her context was already ~11k of 16k tokens before the first step.
  - New `clock.wait`: waits (up to 60 min) for an app's work; wakes on its notice, or when Ian writes or presses stop. Not counted as her working time.
  - App notices always reach Truly when the app is on; the "Let it send notes" switch only decides whether Ian's window shows them. `connection.notified` gets `shown`.
  - Saying "done" while an app is still working for her sends her back to wait and carry on. Contract 1.2: optional `"pending": true` in action replies.
  - No step cap, no time limit by default (`hard_request_ms = 0`); budgets count only actions that didn't work. She stops when done, when Ian stops her, or when 12 steps in a row got nowhere.
  - `JobContext` keeps any job inside the model's context: newest steps in full, older ones as a short log, folded in chunks; tighter and retried if llama-server says it's too long.
  - App status checks are never blocked as repeats; the idle closer no longer asks an app to quit while it's starting or working for her.
  - `turn.md` v4, `policy.toml` v5, connection contract 1.2.

## 2026-12-07
- **A real wake word, talking over her by name, and short spoken questions (ADR-0031).** Ian: "you can't interrupt and there is no wake word and when she responds she will sometimes read your entire message." Her log showed the read-back was permission questions ("It's for:" + his whole message) spoken even when he typed.
  - Wake word: sherpa-onnx's small keyword spotter listens only for "Truly" (`[kws]`, installer adds it, 17 MB); the full recognizer starts only after it hears her name. Without it, the old transcript check stays.
  - Say "Truly" while she talks and she stops at once (PC mic too, no headphones): her own "Truly" from the speakers is recognised as echo and ignored. "Truly, stop" (or be quiet / never mind) just makes her go quiet. One chime when she hears her name.
  - Permission questions are spoken short ("Can I make the folder X in Y? Yes or no?", `ask_spoken`), only when he spoke to her; the full question stays on screen (Ian OK'd, 2026-12-07). A spoken yes/no answers it.
  - "Listen for Truly" button on the voice bar; live listening in the tray and sidebar renamed to match.
  - Events `voice.wake.heard` (listening | interrupted | echo), `voice.hushed`; `voice.bargein` `by: "name"`.

## 2026-12-06
- **Finding things from Ian's own words (ADR-0030).** Ian: "take any string of words and find the files even if they are out of order spelled wrong". Tools take his words; `findwords` scores every real path on covering all of them (any order, typos, joined/split, spread over parent folders; parents never win by part); clear-winner rule; a background map of names (`data/namemap.sqlite`); a goal check before she stops; no repeated looks. 310 messy requests on a made-up PC: 310 right. `turn.md` v3.
- **Tools find what she means (ADR-0028).** Ian: "she will … put underscores between the words, search for that exact folder and if it doesn't exist give up". Every file/folder arg (her tools, `pc.open`, connected apps) is found by name in code before the tool runs: part-by-part fix, then a widening search (nearest folder → her places → all of Home, asking once). New `fs.find`. Several matches → ask Ian; none → say where she looked. A missed find gets one nudge to use `fs.find`; the failing-tools stop needs 8 in a row. `turn.md` v2.
- **One mind, one path (ADR-0027).** Ian: "what other random structures are in place that might fuck something up". Every message now goes through one loop that always has her tools and ends with her reply (`turn.md` v1). Gone: the fast path, router model call (and loading the router model), escalate tag, planner, model critique, length ceilings and the no_repeat backstop (voice-contract §2 change approved by Ian). One honest check in code: one nudge, then the plain what-happened reply. The last hour's tool results are in every turn.
- **No action claims without tools; find files by name (ADR-0026).** After 1.0.30 said "Project renamed to Raw Audio" from the fast path and then tried to create a folder it should have found. "Do something to it" requests route to tools; fast-path sentences that claim an action hand off to the tool path; app file/folder args are found by name in Ian's places; act v4 sees the last hour's tool results.
- **No workspace; budgets per kind of work; she waits for Ian (ADR-0025).** Ian: "Fuck the workspace entirely… separate them by task… not just give up when she asks permission."
  - Her own folder is fully look-only; undo sets things aside in `data/undone/`. Base prompt v10.
  - Per job: 60 looks/searches, 40 file changes, 25 removals, 40 app actions, 15 other, 150 in all (`[budgets]`, policy v4). Per-step cap is only a backstop.
  - Permission questions wait up to an hour and the job carries on; waiting doesn't count against her 10 minutes of working time; a "no" skips that part instead of ending the job.
- **Honest replies, and apps only speak when asked (ADR-0024).** Ian: "she said she did something that she didnt do", "she was supposed to be controlling them", "I really want her to not fail".
  - L3 keeps a record of every tool call in a request and feeds it to the draft as DONE / NOT DONE. A reply that claims an action no tool did, or names a file no tool showed, is replaced with a plain account of what happened (`grounded_fallback`).
  - Prompts: act v3 (search before using a path, retry with the real one, finish every part, check), draft v3, critique v3 (admitting what wasn't done passes; never ask her to claim it was).
  - `fs.search` plain names ignore capitals, spaces, dashes and underscores. Tool calls per step 6 → 10.
  - App notices are off per app until Ian picks "Let it send notes" (`POST /v1/connections/notices`); a quiet notice gets `{"ok": true, "shown": false}`.

## 2026-12-06
- **Quitting is easy to find (ADR-0023 follow-up).** Ian couldn't find a way to exit. New **Quit Truly** button in the window's sidebar (`POST /api/control/quit`, the same clean stop as the tray's "Exit Truly"). The tray icon is checked after it's added (retried while the taskbar starts); if Windows refuses it, or once Truly has stopped, closing the window really closes. Tray problems are logged to `data/logs/window.log`. The close notice says where the tray icon hides (^ by the clock).

## 2026-12-05
- **Icon fix.** Ian: "truly still has no icon." The window and taskbar now get Truly's icon explicitly (pywebview's own fallback came up blank); the tray loads the small icon size; the icon is redrawn in the Forest colours (green tile, cream line, gold dot). The window process now logs to `data/logs/window.log`.
- **Truly lives in the tray and can listen in the background (ADR-0023).** Ian: "stay up in the background until exited from icon… a live monitoring mode… record maybe 10 minutes of audio… transcribe at request."
  - Tray icon (`packaging/truly_tray.py`, Win32 via ctypes): closing the window hides it; "Exit Truly" stops her. Start in a window or tray only (`data/app-settings.json` `start_in`, or `Truly.exe --tray`). A second double-click shows the running window (`data/SHOW`).
  - Live listening on the PC's own mic and speakers (`voice/listening.py`, `voice/winaudio.py`, winmm via ctypes), working with the window closed; answers when "Truly" is in the first words, "Truly?" alone opens 8 s for the question; talk not for her is let go early. Visible in the tray icon, the sidebar and Windows' mic mark. Remembered across restarts.
  - The last `[live] keep_minutes` (10) of mic sound kept in memory only; "write it out" from the tray, the sidebar, or L4 `listen.transcribe`. New L4 `listen.stop`. Routes `GET/POST /v1/live`, `POST /v1/live/transcribe`.
  - Events `voice.live.started|stopped|wake|transcript.completed`.
- **Short-term and long-term memory (ADR-0022).** Ian: "Definitely some sort of long vs short memory."
  - Conversations are real sessions: they end after a 2-hour pause or with the new **New conversation** button. Old turns are split into sessions on first start.
  - Short-term: the last 12 turns plus a running summary of a long conversation's start.
  - Long-term: facts about Ian (always in mind; "remember that…" / "forget that…" work straight away; she also notes facts after a conversation ends), summaries of past conversations, and keyword recall of exchanges.
  - The memory keeper does summaries and facts with her own model only when she's idle.
  - History tab: "What she remembers" (forget, add, bring back) and "Past conversations". Channel `/v1/memory`, `/v1/memory/new|remember|forget|restore`.
  - Events: new `memory.session.started|ended`, `memory.fact.saved|restored`; `memory.forget` and `memory.extract.*` now used. Base prompt v9.

## 2026-12-04
- **Her own folder only, and a History tab (ADR-0021).** Default places are now just Truly's folder (look) and its workspace (change); `policy.toml` v3, the v2 file moves to `old-source/config-backups/`. Traces became History, with Earlier conversations and Her changes (with Undo) above the Traces table. The Drives section left the Tools tab.
- **Fix: Truly 1.0.15 failed to start on a double-click** ("No module named '_sqlite3'"). The windowless relaunch reused the first copy's unpacked files, which vanish when it exits; it now starts as an independent copy (`PYINSTALLER_RESET_ENVIRONMENT`). The build's start-up test now covers the relaunch path.
- **Background app use (ADR-0020, connection contract 1.1).** Ian: "use features of apps without fully opening the app… and even close it when done." `[reach] start` lets Truly start an app hidden (`--truly-background`, tray icon only) when she needs it, and ask it to quit (`POST /truly/v1/quit`) after `close_after_idle_s`. She only closes apps she started and never kills one. New events `connection.started`, `connection.stopped`; status `asleep`. Guide updated to 1.1 with a command worksheet for app makers.

- **Truly gets her own window and the "Forest" look (ADR-0019).** Ian: "I hate the color scheme and I'd like it to be local, not a web app." He picked mockup F of ten.
  - Truly.exe opens a desktop window (pywebview 6.2.1 on Windows' WebView2, bundled in the exe; offline engine flags, loopback only, profile in `data/window/`) instead of the browser, with no console box. Closing the window stops Truly. No engine → the browser, as before. New `--window` and `--run`; `--selfcheck` checks the engine.
  - Dashboard: deep green and gold, soft edges; views in a left sidebar with an Earlier list and the status; the Talk view (was Now) shows the conversation. Light theme dropped. ADR-0016's look is superseded.
- **Truly's tools and permissions rebuilt from scratch (ADR-0017).** Ian: "completely rework the truly system from the start, delete those permissions and tools. start with file basics."
  - **Places** replace tiers and grants: a folder or drive is look, change or off; anywhere else she asks; removing always asks. Answering "Always" now covers the folder. Ian manages places in the Tools tab (`data/places.json`). Her own folder stays look-only except `workspace/`, in code.
  - **File basics:** `fs.list_drives`, `fs.list`, `fs.info`, `fs.read`, `fs.search`, `fs.create_file`, `fs.new_folder`, `fs.copy`, `fs.edit_file`, `fs.move`, `fs.rename`, `fs.remove_empty_folder`, `fs.recycle`, `fs.recent_changes`, `fs.undo`. Nothing replaces or deletes.
  - **Change journal** (`data/journal.ndjson`): every change can be undone, from chat or the Tools tab.
  - **Drive watcher:** plugging in a drive is announced; she asks before looking in it.
  - Rebuilt on the new system (Ian's choice): reminders, the clock, opening apps (`app.open` → `pc.open`). **Removed:** `proc.run_script` and the script sandbox.
  - Events: `policy.grant.added/revoked` → `policy.place.changed`; new `fs.drive.added`, `fs.drive.removed`, `fs.change.undone`; `tool.permission.query`, `policy.decision`, `tool.permitted` carry effects instead of tiers. `policy.toml` version 2 (Truly.exe moves an older one to `old-source/config-backups/`).
  - Prompts: base v8, plan v3, act v2.
- **App connections (ADR-0018).** One standard way for Ian's other programs (Spark Catcher, notes, Storm, Media Maker, Transcriber, later Manifest Studio and Cinema) to plug in: a `truly-connection.toml` per app in `connections/`, reached over loopback http or as a command, actions labelled look/make/change/remove, notices back to Truly, off until Ian turns it on. New events `connection.found|rejected|changed|status|notified`. Guide for app makers: `docs/integrations/connecting-an-app-to-truly.md`, with an example app and a test kit.

## 2026-12-02

- **Jason is now Truly (she/her), and the dashboard is high contrast (ADR-0016).** Ian: "Jason is no more, Truly is our new assistant and she is great. I'm thinking something more high contrast."
  - Core persona (§1a), base prompt v7 and reason_fast v6 say Truly, she/her; the wake word is "Truly"; dashboard, console, pop-up and installer text say Truly. Default voice is a woman's with the same character; voice presets updated. Code package names, capability ids and events keep "jason".
  - New dashboard look: black and white with a yellow accent (blue in light mode), bold sans type, thicker lines, AAA text contrast, Windows High Contrast support. Fixed the Voice tab's broken "Starting points" layout. New icon to match.

- **Jason ships as Truly.exe, built by GitHub (ADR-0015).** The source now lives in the GitHub repo MR-DIGG/Truly (main branch); Ian's settings, logs, shortcuts, backups, data, models and runtimes stay out of it (`.gitignore`).
  - `packaging/truly_main.py` is the launcher: it starts the dashboard backend as a windowless copy of itself (in a kill-on-close job) and runs the core in its own window, like `start-jason.cmd` did. `--chat`, `--stop`, `--kill`, `--selfcheck`, `--version`. A second double-click just opens the dashboard.
  - The app folder is the folder Truly.exe sits in: the launcher sets `JASON_ROOT`, which `l0_runtime/config.py` now honours. Default `config/*.toml` and `persona/living.md` are written on first run if missing, never overwritten.
  - The core persona falls back to the copy of `voice-contract.md` inside the exe when the app folder has no `docs/`. The script sandbox refuses clearly (instead of misfiring) if the portable Python is missing inside the exe.
  - `.github/workflows/build.yml`: tests, PyInstaller build with the Truly icon, start-up test (`packaging/smoke_test.py`), then a GitHub release per build.

## 2026-10-22

- **Jason directs and changes his own voice (ADR-0014; Phase 4b started).** Ian: "it doesn't feel how I want it to… let Jason manipulate his own voice."
  - **A voice is a casting note** ("a man in his late thirties, relaxed mid-low voice, London accent, dry"), in layers: reply > session > living (Jason's, versioned, revertible) > home (`persona/voice.md`, Ian's, now with a `jason_can_change` lock). Supersedes ADR-0008's Ian-only voice rule and ADR-0012's mix picker. Never a real person.
  - **Jason changes it himself** with `<voice scope="always|session|reply">…</voice>` at the start of a reply; it's applied the moment the tag closes, so the rest of the answer is in the new voice. New L4 capability `jason.voice.edit` (tier 2, reversible, internal).
  - **He directs his delivery** with `<tone>…</tone>` and `<laugh> <sigh> <breath> <hmm>`; Ian never sees the marks. Deltas carry `speech` beside `text`. Director notes gain `tagged`, `instruct`, `sounds`, `tone`.
  - **Prompts:** base v6 (YOUR VOICE section, filled live with his current voice and what the engine can do), reason_fast v5 (British accent example).
  - **Engines:** Supertonic 3 on the CPU (10 voices, performs laughs and sighs; installed on Ian's PC, SHA-256 verified); Kokoro for southern-English voices; **Qwen3-TTS 12Hz 1.7B VoiceDesign** on the GPU as an optional worker (`voice/qwen_worker.py`, own Python in `runtime/voicegpu`, loopback only, falls back to CPU).
  - **Installer:** stage 3 adds Supertonic; new optional **stage 4** installs PyTorch cu128 + qwen-tts + the model (hash-checked) and switches the brain's KV cache to q8_0 (`kv_cache` in `models/installed.toml`, read by ModelSupervisor) to make room.
  - **Voice tab rebuilt:** current voice and engine, describe-and-play, nine presets, home voice, lock, Jason's change history with Revert. Endpoints `/v1/voice/profile|preview|home|lock|revert|set`.
  - **New events:** `persona.voice.changed`, `persona.voice.rejected`, `persona.voice.reverted`, `persona.voice.locked`.
  - **Benchmark:** the character check adds "can you talk with a british accent?" (needs a `<voice>` tag, no "I can't change my voice").
  - 141 tests (20 new in `tests/test_voice_self.py`), real-model tests on Supertonic.

- **System audit and hardening (ADR-0013).** Full report: `docs/audits/2026-10-22-system-audit.md`.
  - **C1, critical:** another web page could send commands to Jason. The chat API and the dashboard now check `Host` (stops DNS rebinding) and `Origin`, require JSON on chat POSTs, and cap bodies at 1 MB (`l0_runtime/localguard.py`).
  - **H1:** two sandbox escapes, both reproduced before the fix: a second thread slipping past the audit hook, and `sqlite3` creating files anywhere. The hook's guard is now per thread; `sqlite3` and `_winapi` calls are blocked.
  - **H2:** Jason could bin Ian's whole Documents (or Desktop, Downloads…) without asking, and Windows would permanently delete anything too big for the bin. Main folders are now `protected` in `policy.toml`; binning any folder asks; Windows warns before deleting for good.
  - **H3:** every message reached the model twice (recall returned the turn being answered). Fixed in L2 recall.
  - **M1:** a model that kept crashing was re-reported every 5 s forever, and the restart count never reset. It now gives up once, loudly, and resets after 10 healthy minutes. Log handles are closed (L4).
  - **M2:** lists and code were flattened into one paragraph. The Shaper keeps line breaks, `delta` messages carry `sep`, and the dashboard shows them. Closing quotes and brackets stay with their sentence.
  - **M3:** two persona edits close together could erase each other; the gate now runs one at a time.
  - **M4:** the 10 GB `data/` cap (ADR-0009 §6) is now enforced by an L6 retention job, with a "Data X of 10 GB" readout in the dashboard header. New events: `observe.data.usage`, `observe.retention.pruned`.
  - **M5:** network paths, device paths and NTFS streams are refused at L7 step 2; `app.open` refuses more launcher types.
  - **L1–L3:** UDP `sendto` is behind the offline guard; a nameless critique check no longer crashes a request; bad query values are clamped.
  - 122 tests (29 new in `tests/test_audit_fixes.py`).

- **Phase 4a built: Jason talks and listens (ADR-0012).** Fully local, on the CPU, through sherpa-onnx 1.13.8 (the first third-party Python package, unpacked into `runtime/pylib`).
  - **Engines:** Silero VAD; NVIDIA Nemotron Speech Streaming EN 0.6B (160 ms, int8) for speech-to-text; Kokoro v1.0 for his voice; Kyutai Pocket TTS as an alternative engine that speaks in the same designed voice.
  - **Installed on Ian's PC during the build.** Every archive was verified against its published SHA-256, and the result is recorded in `models/voice/installed.toml`.
  - **L1:**
    - The voice channel: streaming transcripts while Ian talks.
    - `TurnDetector` ends a turn on silence plus meaning: 650 ms when the line sounds finished, up to 1.7 s when it trails off.
    - Percepts carry `modality: speech`.
  - **L5:**
    - `Director` writes per-sentence performance notes (emotion, pace, pauses, emphasis) and speech-safe text: no markdown, and paths read as "file in Folder".
    - `VoiceOut` speaks each sentence as the brain streams it. Answers are capped at about 70 spoken words, then "The rest is on screen."
    - Barge-in stops him mid-answer, with the event recording how much was heard.
  - **Channel:** a standard-library WebSocket at `/v1/voice` (dashboard origin only), plus `/v1/voice/status`, `catalog`, `preview` and `choose`.
  - **Dashboard:**
    - Hold to talk (button or Space), a Hands-free toggle, and voice replies on, all, or off, with the live transcript and what he's saying shown under the chat box.
    - A new **Voice** tab: eight starting blends to play, a mixer (two voices, blend, speed, engine, your own test line), "Make this Jason's voice", and hands-free "only when I say Jason".
    - The diagram gains **listen** and **speak** stations.
  - **Jason's voice is a recipe** in `persona/voice.md` (Ian's file, read-only to Jason's tools): a blend of two Kokoro voices, so he isn't any stock speaker. `models/voices/jason-reference.wav` is rebuilt from it.
  - **Safety:** sherpa-onnx exits the process on a bad config, so every model is checked before it's loaded. Voice failures leave text working.
  - **Installer stage 3** does the same install from scratch, pinned, and checks the Visual C++ runtime.
  - **New events:** `persona.voice.chosen`. Existing `percept.transcript.*`, `percept.turn.ended`, `percept.bargein` and `voice.direction|engine|bargein.*` are now emitted.
  - **Verified with the real models:**
    - Synthesized speech fed back through the recognizer comes out word for word.
    - A spoken question goes round trip through the brain and back to audio.
    - In Chromium with a fake microphone, push-to-talk, hands-free and choosing a voice all work.
  - 93 tests in the default run plus 2 that use the real models when installed; they run on Ian's PC via `run-tests.cmd`.
  - **Phase 4b (next):** an expressive GPU voice engine that renders emotion and nonverbals, backchannels, spoken "one sec" acknowledgments, and the blind listening test.

## 2026-10-21

- **Phase 3 built: hands (ADR-0011).**
  - **What Jason can do now:**
    - List, read and search files.
    - Create new files.
    - Overwrite files: asks first, and the old version is backed up to `data/backups/`.
    - Move things to the Recycle Bin.
    - Open files, folders and simple apps.
    - Set, list and cancel reminders: a pop-up, a chat message and a dashboard notification. Missed ones fire at startup.
    - Run Python scripts in a sandbox.
    - Knows the date and time.
  - **L3:** each deliberate step is now an ACT loop with grammar-constrained JSON tool choice. A plain tool request skips planning. The fast path escalates "needs tools", and the router sends file, reminder and app requests straight to tools.
  - **L4:** a capability catalog plus one pipeline (validate → L7 decision → ask Ian ↺ → audit pre-record → run with timeout → result), a per-request tool budget, and template summaries and questions.
  - **L7:**
    - Path scopes with `~` and `{jason}`.
    - Allowed folders: Documents, Desktop, Downloads, Pictures, Videos, Music, and the Jason folder.
    - A wider deny list: keys, `.ssh`, `AppData`, `.env`.
    - The Jason folder is read-only to his tools except `workspace/`.
    - Grants: standing (`data/grants.json`), session, and once. Decision steps 6–8, revocable.
    - Audit `tail()`. Every answer, grant and revoke is audited.
  - **Sandbox:** isolated portable Python, an audit hook installed before the script runs, a Windows Job Object (one process, 1 GB), a time limit, and an output cap. Blocked attempts are reported as failures with the reason.
  - **Channel:** `/v1/answer`, `/v1/tools`, `/v1/grants/revoke`, `/v1/reminders/cancel`. Typing "yes", "no", "always" or "for this session" answers a pending question.
  - **Dashboard:** a permission card with Yes, this once / Yes, until restart / Always / No; reminder pop-ups with a chime and a browser notification; a new **Tools** view (reminders, the permissions you've given with Revoke, what he did from the audit log, what he can do). Waiting for an answer shows on the step; tool tags say "you allowed" or "not allowed".
  - **L0:** model servers are now held in a kill-on-close Job Object, so they can't outlive the core. A leftover server from an earlier crash is stopped at startup.
  - New event `clock.reminder.fired`.
  - Prompts: `base` v4 (tools in his can-do list), `reason_fast` v4, `plan` v2, `draft` v2 (say what you touched), `critique` v2 (checks claims against the tool notes), new `act` v1.
  - 80 tests, covering every Phase 3 exit criterion: list, read and write in one request with a full trace and audit; overwrite asks, and Always becomes a revocable grant; a sandboxed script writing outside its scope fails and is reported; the audit chain verifies after 1,000 entries.
  - Deferred to Phase 3b: the L2 semantic memory store, and reading `.docx`/`.pdf`.
- **Character pass 2** (from the benchmark's character check, 9/12):
  - `base` v3 adds tone examples, bans question-back endings ("What's on your mind?") and quoting his own instructions, and puts the current date and time last in every prompt, so the prompt cache holds. Ian asked for a clock.
  - `reason_fast` v3: missing facts aren't a reason to escalate.
  - Code: a reply that was only a tag gets one visible retry. "How can I help?"-style endings are stripped as sign-offs.
  - The benchmark also flags empty replies, question-back endings and parroted instructions.
- **Character fixes from Ian's first real conversation.**
  - The problems: Jason fell back on stock-assistant lines ("My responses are based on programming and data, not personality traits", three times running). He denied having a point of view. He offered to "look it up" while offline, and said he can't edit his memory, though he can. He guessed at Tron's plot twice. He ignored "wit, set to 75%" as feedback.
  - Prompts: `base` v2 adds Being yourself (no stock-AI disclaimers; answer questions about his nature honestly; settings talk is feedback), an explicit can/can't list (edits his own notes; no internet, never offers to look things up), and Honesty (say "I don't know" the first time; never repeat a sentence). `reason_fast` v2 includes a worked "wit at 75%" feedback example.
  - L1: feedback detection now catches "be funnier", "more blunt", "wit at 75%", "new setting: …" and "from now on".
  - L5 Shaper: new `no_repeat` (drops a sentence that matches one of his last 6 replies) and `no_disclaimer` (drops stock-AI disclaimers). Neither ever drops the first sentence. Both are recorded as soft rules `no_repeat` and `knows_himself`, plus `dont_guess`, and voice-contract pairs 031–033 come from the real transcript.
  - L2: working memory is now the current conversation only. A pause of 2 hours or more starts a new one; older turns are still recalled by search, not replayed.
  - L3: unsure routes no longer wait for the CPU router model (ADR-0010 addendum).
  - Benchmark: adds a character check that replays Ian's conversation against the real model. A PASS now also needs at least 11 of 12 clean turns.
  - 62 tests.
- **Chat box cursor fix.** The input was rebuilt whenever its redraw signature changed (first keystroke, model-status polls every 1.5 s), which reset the caret to the start. It's now created once and never replaced; status changes only update its hint text and enabled state, and it's never disabled while focused. Verified in a browser: 45 characters typed over 8 s of live updates plus a mid-word edit, with the caret and the element unchanged throughout.
- **Phase 2 built (A mind that talks).**
  - L0 `ModelSupervisor` + `LlamaCppProvider`: loopback llama-server, streaming, JSON schemas, thinking filter.
  - L1 text perception with router hints.
  - L2 working + episodic memory (SQLite, FTS5).
  - L3 stage machine: heuristic router with small-model fallback; fast path with escalation; plan → reason → draft → critique ↺ revise; bounds; cancel; versioned prompts.
  - L5 streaming Shaper and living persona store + gate (scope, rate, size, pinned, contradiction, regression).
  - L4/L7 permission path with a hash-chained audit log.
  - Chat channel (`:7342`) with the dashboard chat box and `python -m jason.chat`; dashboard Stop button (kill switch); model-loading banner.
  - Installer stage 2 pinned to llama.cpp b11803 CUDA 13.4 (GitHub SHA-256) + Qwen3 GGUFs (HF SHA-256), with a driver ≥ 580 check.
  - `benchmark-jason.cmd`.
  - New event `voice.first_words`.
  - ADR-0010.
  - 57 tests, including a browser run of a full conversation and the supervisor launching real processes.
- **Dashboard flicker fixed.**
  - Cause: the page was torn down and rebuilt on every event, and the process-brain diagram was redrawn a frame later, so it blanked (20 blank frames per 12 s).
  - Now: named slots update in place, only when their content changes, and always synchronously. The pulse keeps one rhythm across redraws; new steps fade in once; the diagram and the answer line have fixed heights; the permission prompt floats instead of pushing the page; open artifacts and the Events filter keep their state.
  - Measured over 45 s: 0 blank frames, 0 layout shifts, 0 pulse restarts.
- **Phase 1 built (Spine and Window).**
  - Schema → Python/TS type generator.
  - L0: ULID ids, publish-time validation, EventBus with secret denylist and subscriber isolation, async NDJSON log with rotation, content-addressed artifacts, ConfigLoader (paths can't leave the folder), SecretStore (Windows Credential Manager), EgressGuard (blocks non-loopback sockets and DNS, strips proxy env, and disables urllib's registry proxy), HardwareProbe (nvidia-smi/CIM → profile, Blackwell CUDA 12.8 note), Host with sentinel kill/stop.
  - Fake brain: scenarios a–g.
  - L6: tailing ingest with seq-gap detection, SQLite store, derived spans, live state, loopback HTTP API + SSE.
  - Dashboard: Now / Traces / Events, an ink-thread process-brain view with tool tags, revise loops, artifacts, and replay.
  - Launchers: `install-jason.cmd` (portable Python, the only network step), `start-`, `stop-`, `kill-`, `run-tests.cmd`.
  - 34 tests pass.
- Hardware confirmed: RTX 5070 Ti 16 GB → `gpu-16` (ADR-0009 addendum, VRAM budget, draft `models/manifest.toml`).
- Event registry moved to `schema/events.schema.json` (canonical); policy file is now `config/policy.toml`.
- ADR-0006 spike result: no framework; plain TS + own SVG layout.
- **ADR-0009 accepted: fully offline, self-contained in the project folder.** No network at runtime (policy + socket guard + localhost-only runtimes); portable runtimes in `runtime/`, weights in `models/` with a checksummed manifest, all state in `data/`. Local engines replace ADR-0008's cloud shortlist. Hardware profiles; disk budget ≤ 35 GB. `net.*` capabilities removed. Latency budget re-based for local; voice TTFT 1.4 s (1.2 s stretch). Added principle P9. Model-benchmark ADR renumbered to 0010.
- **Added `CLAUDE.md`:** base framework instructions; Claude is project director with decision authority, Ian has veto.
- **ADR-0008 accepted: voice as a directed performance.** Kept the cascade (text brain stays visible). Added L5 `Director` (per-sentence emotion/pace/emphasis/nonverbals), `VoiceEngine` (expressive streaming TTS, Jason's designed voice, cloud primary + local fallback; replaces `Synthesizer`), `Duplex` (barge-in, backchannels), and L1 `TurnDetector` (semantic end-of-turn). Voice TTFT target tightened to 1.2 s. Phase 4 rewritten. Native speech-to-speech as the main brain rejected. Model-choice ADR renumbered to 0009.
- **Phase 0 closed.** Ian delegated the remaining decisions; all made and recorded.
- ADR-0005 and ADR-0006 accepted as proposed. Q1–Q3, Q6 resolved.
- `voice-contract.md` → v1.0: persona kept, pairs 021–030 added.
- Tier-2 no-prompt default confirmed in `permissions-model.md` with rationale and a review trigger.
- Latency budget accepted as-is; numbers become real at Phase 2 exit measurement.
- Added `events.schema.json` (every event type with payload schema) and `docs/08-phase1-kickoff.md`.
- `REMAINDER.md` rewritten as the Phase 1 entry point.
- **ADR-0007 accepted: self-evolving persona.** Persona split into fixed Core and Jason-editable Living layer (`persona/living.md`), with scope/contradiction/regression/rate checks, full versioning, one-click revert, pinning, and a drift alarm. Wired into L3 (feedback + reflection), L4 (`jason.persona.*`), L5 (`PersonaStore`, `PersonaGate`, `DriftMonitor`), L6 (Persona view + API), L7 (persona policy). Model-choice ADR renumbered to 0008.

## 2026-10-19 (later)

- Drafted `voice-contract.md` v0.1: persona, 8 hard rules with detection patterns, 8 soft rules, pairs 001–020, system utterances, lint spec. Awaiting Ian's rewrite of the persona and approval of pairs.
- Proposed ADR-0005 (Python core + TypeScript dashboard; NDJSON event log) and ADR-0006 (small SPA with DAG layout library). Both await accept/reject.
- Added `REMAINDER.md` — the Phase 0 → Phase 1 handoff list.

## 2026-10-19

- Initial design framework created.
- Established the L0–L7 layer stack (ADR-0001).
- Adopted event-sourced tracing as the observability backbone (ADR-0002).
- Adopted two-speed cognition: fast path and deliberate path sharing one mind (ADR-0003).
- Adopted a provider-agnostic model adapter layer (ADR-0004).
- Wrote per-layer specs, cross-cutting specs (events, permissions, latency, contracts), roadmap, glossary, and open-questions log.
