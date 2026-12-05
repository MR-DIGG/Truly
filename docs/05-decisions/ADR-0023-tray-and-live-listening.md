# ADR-0023 — Truly lives in the tray, and listens in the background when asked

- **Status:** Accepted
- **Date:** 2026-12-05
- **Deciders:** Ian (what: tray, background listening with a wake phrase, a rolling 10-minute buffer), Claude (how)
- **Affects:** `packaging/` (launcher, window, new tray), L1 (live listening), L4 (`listen.*`), L6 dashboard (sidebar),
  events (`voice.live.*`). Changes ADR-0019's "closing the window stops Truly".

## Context

Ian: "Truly needs to be able to be opened in either a regular window or already closed but not all the way just to a
taskbar icon… I need [her] to stay up in the background until exited from icon. I want a live monitoring mode where
Truly listens to the mic in the background and is able to chime in when asked with some sort of keyphrase. Also I'd
like Truly to record maybe 10 minutes of audio that she can constantly delete the old audio to only have 10 min on
hand and at request can transcribe the audio."

Until now the only microphone was the dashboard tab's (the browser's `getUserMedia`), so closing the window ended
listening; and closing the window stopped Truly.

## Decision

**1. Tray icon.** Truly's window process (`truly_window.py`) also owns an icon in the Windows notification area
(`packaging/truly_tray.py`: plain Win32 `Shell_NotifyIconW` through ctypes, no new package).
- Closing the window hides it (the first time, a notification says she's still running). "Exit Truly" in the tray menu
  is the real stop (`data/STOP`, the same clean stop as before). The window's Stop button still halts her.
- Left click opens the window. Menu: Open Truly · Live listening · Write out the last 10 minutes · Keep the last 10
  minutes of sound · Start Truly in the tray · Exit Truly.
- Start-up: `start_in = "window" | "tray"` in `data/app-settings.json` (ticked in the tray menu or the window), or
  `Truly.exe --tray`. Tray start creates the window hidden.
- A second double-click on Truly.exe writes `data/SHOW`; the running window shows itself. No tray (no WebView2) →
  the old behaviour.
- No "start with Windows": that needs the registry or the user's Startup folder (non-negotiable 2). Ian can put a
  shortcut to `Truly.exe --tray` in his Startup folder himself.

**2. Live listening on the PC's own mic** (`core/jason/voice/listening.py`, `winaudio.py`).
- The core reads the default microphone through Windows' built-in `winmm` waveIn (ctypes), 16 kHz mono, so it works
  with the window closed. Spoken answers play through `winmm` waveOut. Fully local: the same sherpa-onnx models.
- The mic and speakers are wrapped to look like a dashboard tab to `VoiceSession`, so it's the same turn-taking,
  transcripts, events, brain and voice as the window's hands-free mode, with `listen_for = name`:
  - A turn counts only if "Truly" is in its first four words ("Truly, …", "hey Truly …"). Talk that isn't for her is
    let go after four words, until the next pause, so a long conversation in the room doesn't keep the recognizer busy.
  - "Truly?" on its own plays a short chime and opens 8 seconds for the question (`voice.live.wake`).
  - No echo cancelling on the PC's own speakers, so while she talks (and half a second after) the mic is ignored: say
    nothing over her. Stop her from the window or by turning listening off.
  - While live listening is on, spoken answers play only through the PC speakers (a window with voice replies on
    doesn't play them twice), and a window's own hands-free mic stands aside.
- Visible: the tray icon gets a red dot and the tooltip says "listening (mic on)"; the window's sidebar shows "Mic on:
  listening" with a pulsing red dot; Windows shows its own microphone mark in the taskbar.
- On/off is remembered: if Ian leaves it on, it's on again after a restart. Truly can turn it off (`listen.stop`) but
  never on.

**3. The last 10 minutes.** While live listening is on, the mic's sound is kept in memory (never on disk), oldest
dropped first; `[live] keep_minutes` (default 10) in `config/jason.toml`; "Keep the last 10 minutes" can be turned
off (and that clears it). On request (tray, window, or asking Truly: L4 `listen.transcribe`) the VAD finds the
stretches of speech and the recognizer writes each one out with its clock time. Ian's requests post the transcript in
the chat; Truly's own come back to her as a tool result. Event `voice.live.transcript.completed`.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Keep listening in the (hidden) WebView2 page | No native audio code | Hidden WebView2 pages throttle; dies if the window process is restarted; no window = no ears | Background listening must not depend on the window |
| pystray / sounddevice | Tidy APIs | Two new pip packages (P8, needs an ADR each) | winmm and Shell_NotifyIcon ship with Windows |
| A keyword-spotting model for the wake word | Cheaper than the recognizer | A new model download and install stage | The recognizer already hears "Truly"; early let-go keeps the cost down. Revisit if CPU use is a problem |
| Keep the 10 minutes on disk | Survives a restart | Sound of the room written to disk | Memory only is the more private default |

## Consequences

- Easier: Truly is always around, one click or one word away.
- Harder: the core now has Windows-only audio code (tested on the Windows build machine for "opens or says why").
- Must do: keep `tests/test_live_listening.py` and the tray tests in `tests/test_window.py` green.
- Giving up: talking over her to interrupt, in live listening (no echo cancelling).

## Revisit when

CPU use while listening to a busy room is noticeable (→ a keyword-spotting model), or Ian wants to interrupt her by
voice (→ echo cancelling).
