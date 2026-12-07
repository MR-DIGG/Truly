# ADR-0031 — A real wake word, talking over her by name, and short spoken questions

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Ian (what, and the three taste calls below), Claude (how)
- **Affects:** L1 (`voice/live.py` listening, `voice/__init__.py` spotter), L4 (`ask_spoken`), L5 (`VoiceOut`),
  chat channel (spoken answers), installer stage 3, dashboard voice bar, events (`voice.wake.heard`, `voice.hushed`).
  Builds on ADR-0012 and ADR-0023.

## Context

Ian: "Right now you can't interrupt and there is no wake word and when she responds she will sometimes read your
entire message."

Her event log on his PC (2026-12-07) showed:
- **The read-back is her permission questions.** `ask_prompt` ends with "It's for: {goal}", the goal is Ian's whole
  message, and `VoiceOut` spoke every ask with `force=True`, even for typed requests. One ran 29 s, with paths like
  "C:/Users". Her replies follow the "spoke to her → she speaks" rule; asks skipped it.
- **The wake word existed but was hidden.** Only live listening (tray / sidebar) used it, it had never been turned on,
  and it worked by running the full speech recognizer on everything said in the room and checking the first words.
- **No talking over her on the PC mic.** Live listening is half-duplex (winmm has no echo cancelling), so it ignored the
  mic while she talked.

Ian's calls on the plan (2026-12-07, "yes yes truly"): spoken questions may be shorter than the screen; "Truly, stop"
just makes her go quiet; the wake word stays "Truly".

## Decision

**1. A keyword spotter listens for "Truly".** sherpa-onnx's 3.3M-parameter zipformer keyword spotter
(`sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01`, 17 MB download, 33 MB on disk, `[kws]` in
`models/voice/installed.toml`) runs on the CPU with one thread. Its keyword is the word pieces `▁T RU LY`. Measured
in the cloud on synthetic speech: hears "Truly…", "Hey Truly", "Truly, stop"; ignores "Julie", "Trudy", "tulips"
and plain talk; about 2 % of real time. While listening for her name and idle, only the spotter runs; the full
recognizer starts when it fires, fed the last 1.6 s of sound so the turn starts with her name. The transcript is still
checked (`after_name`): "I truly think so" is let go. Without the spotter (older installs) the old transcript check is
used unchanged. The installer adds it to an existing voice install the same way Supertonic was added.

**2. Her name stops her, through speakers.** The spotter also runs while she talks. A hit while she's talking stops
her at once (`voice.bargein` with `by: "name"`) and starts listening. Echo: she knows what she said and when
(`VoiceOut.spoken`); if her own words in the last 2.5 s contain "Truly", a hit is taken as her own voice and ignored
(`voice.wake.heard` outcome `echo`). Any other talk while she speaks still doesn't interrupt on the PC mic. Windows'
own echo canceller (true talk-over without her name) is held back unless this isn't enough.

**3. "Truly, stop" goes quiet.** A turn that is only her name plus stop / be quiet / never mind / shh / that's
enough / cancel / pause makes her stop talking and is not sent to the brain (`voice.hushed`).

**4. One chime.** A soft chime when the spotter hears her name; "Truly" alone still opens 8 s for the question,
without a second chime.

**5. Spoken permission questions are short, and only when he spoke.** L4 builds a second line next to the full
question: `ask_spoken` → "Can I make the folder Seed Photos in Garden? Yes or no?" (names, not paths;
no reason; never his message). The hub `ask` carries both; the screen and chat show `prompt`, the voice says
`spoken`. Asks now follow the reply rule (spoken when the request came by voice, or "Speak every reply"); `force` stays
only for reminders. A spoken "yes" / "no" / "always" answers the pending question the same way typing it does.

**6. One switch.** The voice bar under the chat gets a "Listen for Truly" button: the same switch as live listening in
the tray and sidebar, which are relabelled to match.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Keep finding the name in the full transcript | No new model | Full recognizer on all room talk; slower; can't run while she talks | Heavier and can't do barge-in |
| openWakeWord / Porcupine | Purpose-built wake words | New package (ADR needed for pip deps) or a closed licence and custom training | sherpa-onnx already ships a spotter |
| Windows Voice Capture DSP (echo cancelling) now | Talk over her with any words | COM via ctypes, a lot of new surface, hard to test without his hardware | Bigger job; held back until name barge-in proves not enough |
| Interrupt only after the transcript confirms the name | Fewer false stops ("did you truly…") | Half a second or more slower to stop | Ian asked for stopping her; speed matters more |

## Consequences

- Live listening costs much less CPU while the room is talking. The spotter is a new 33 MB model (well inside the
  disk budget, ADR-0009 §6) that Ian installs by running the installer once.
- She can be stopped by name with no headphones. A false hit while she talks ("did you truly…") stops her; the
  transcript check then lets that talk go, so nothing is sent to the brain.
- What's spoken for a permission question differs from what's shown, by Ian's choice. Replies are still never trimmed
  (ADR-0027); the 70-word spoken cap with "the rest is on screen" (ADR-0012) is unchanged.

## Revisit when

- The spotter misses Ian's "Truly" or fires on other words on his real mic: tune `threshold` (0.3) in `WakeSpotter`.
- He wants to talk over her without saying her name: Windows' echo canceller.
