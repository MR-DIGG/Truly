# ADR-0017 — Media hands: drives, recordings, transcripts, songs

- **Status:** Accepted
- **Date:** 2026-12-04
- **Deciders:** Claude as project director (Ian can veto any line)
- **Affects:** L4 (catalog, executors, a background job runner), L7 (a look-only scope, network drives), L3 (base prompt v8, act prompt v2, router), schema (four `media.transcribe.*` events), dashboard (chat notices), installer (optional stage 5).

## Context

Ian, 2026-12-04: "I need her to be able to read folders and find drives and read data, transcribe, setup music etc." He records audio (a TP-7: WAV, 96 kHz, 24-bit, stereo), keeps a film archive on separate drives, transcribes with his own TP Transcriber app, writes songs in his Spark Catcher app, and wants Truly to be the one that moves things between them.

Until now Truly could read only Ian's main folders without asking (ADR-0011 §2), knew nothing about drives, read only plain text, and had no way to handle audio.

## Decisions

### 1. Local drives are look-only, without asking

New policy scope `scopes.paths.read`, default `["?:/**"]`: every drive letter. Capabilities that are tier ≤ 1 **and** have no side effects (`fs.list_dir`, `fs.read_file`, `fs.search`, `media.inspect`, `media.transcribe`) run there without asking. Anything that changes something there (new file, overwrite, Recycle Bin, open, song file) still asks, as before. The deny list still wins everywhere (`.ssh`, `AppData`, keys).

- **Why every drive:** that's what Ian asked for, and a look can't harm anything on an offline machine (ADR-0009): nothing she reads can leave the PC. Asking for each folder on a 19,000-file film archive would train reflexive "yes" (permissions-model.md §2's own warning).
- **The sandbox** (`proc.run_script`) may read the same scope, so "read data" includes running a script over a CSV on E:.
- **Older policies** (written before this ADR, without a `read` line) get the default. `read = []` in `config/policy.toml` turns it off; `["E:/**"]` limits it.
- **Scope-free tools** (`fs.list_drives`, `media.jobs`) act on nothing of Ian's; with no side effects they're in scope (permissions-model.md §5 "none").

### 2. Drives, and network drives

`fs.list_drives` (tier 1): letter, label, kind (fixed / removable / CD / network), size, free space. It reads only the Windows drive table and each local volume's own label and size, with Windows' "insert a disk" boxes suppressed.

A mapped network drive is the network under a letter, so it's refused everywhere a network path already is (ADR-0013 §5): `odd_path` in L7 checks the drive type (`GetDriveTypeW`, which reads the drive table only), and the sandbox gets the list of network letters at launch. `fs.list_drives` names them but never touches them.

### 3. Media files: WAV natively, everything else through ffmpeg

`media.inspect` (tier 1): length, container, video size and frame rate, audio tracks and languages, subtitles, tags.

- **WAV is read with the standard library** (`l4_action/media.py`): PCM 8/16/24/32-bit, float, `WAVE_FORMAT_EXTENSIBLE`, any rate and channel count. That covers the TP-7 and most recorders with nothing installed.
- **Everything else uses ffmpeg/ffprobe**: Truly's own copy in `runtime/ffmpeg` (new optional installer stage 5, a pinned, SHA-256-checked build), or one on PATH. Without it, Truly says so and names stage 5.
- **ffmpeg can't reach the network.** It's a separate process, outside the in-process offline guard, so it's only ever given `-protocol_whitelist file` and a `file:` path, and only for known audio/video extensions (no playlists, `.sdp`, `.ffconcat`). It runs with no console window and a timeout.

### 4. Transcription: Truly's own recognizer, as a background job

`media.transcribe` (tier 1, no side effects) turns speech in any audio/video file into text.

- **Engine:** the Nemotron streaming recognizer already installed for her voice (ADR-0012), with the Silero VAD cutting the audio into stretches of speech (≤ 20 s, 0.4 s of lead-in kept so first words aren't clipped). English only, CPU only. Measured on the cloud test machine (2 cores): about real time. Ian's PC is faster. The model is shared with the live voice and locked one second of audio at a time, so talking to Truly mid-transcript waits a moment at most. If voice is switched off, a copy is loaded on first use.
- **Resampling:** any rate to 16 kHz mono in pure Python: one running sum (built in C by `itertools.accumulate`) gives downmix and a box low-pass at once; ≤ 16 kHz input is interpolated. Chunk boundaries don't change the result (tested).
- **Why a background job:** an hour of audio takes many minutes, past the 3-minute request limit. The tool waits up to 40 s for short files and returns the text; longer ones keep running and Truly posts the result in the chat when done (like a reminder, ADR-0011 §5: a chat message plus a dashboard notice). `media.jobs` shows progress. One job at a time.
- **Why it's look-only:** its only write is the transcript in Truly's own `workspace/transcripts/`, never Ian's folders. So it can read the look-only drives without asking.
- **Not TP Transcriber.** Ian's app uses PyTorch Whisper on the GPU; calling it would mean starting another program with arguments (a new, riskier executor) and PyTorch next to the brain on 16 GB. Truly's recognizer is already loaded. TP Transcriber stays the place for diarisation and his transcript library.
- **New events:** `media.transcribe.started | progress | completed | failed`.

### 5. Songs: a Spark Catcher file

`music.new_song` (tier 2, reversible; default folder `~/Music/Spark Catcher`): a `.musicality.json` song file, the format Spark Catcher opens (schema version 1, `src/song/model.ts`).

- Lyrics become sections: a header line (`[Chorus]`, `(Verse 2)`, `Bridge:`) names the section below it, otherwise a blank line starts a new one. Unnamed blocks are numbered verses; a block that repeats word for word is the chorus, kept once and played twice in the song's form.
- Keys are spelled the way Spark Catcher's key list spells them (`C#` → `Db major`, `d#m` → `Eb minor`). Tempo 20–400.
- Every file is checked against Spark Catcher's own rules before it's written, and never overwrites (`name-2.musicality.json`). Verified against Spark Catcher's real parser.
- Melody and chords stay Ian's: the file starts the song, he writes it.
- **From a recording:** transcribe, read the transcript, pass the words as lyrics (act prompt v2 says so).

### 6. Word and Excel files

`fs.read_file` reads `.docx` (paragraphs, tabs, line breaks) and `.xlsx` (each sheet as tab-separated rows, values as last calculated, first 300 rows and 40 columns, 5 sheets) with `zipfile` and `xml.etree`. Each XML part is capped at 30 MB uncompressed, and files with a DOCTYPE or entity declarations are refused (no entity expansion). Macros, links and embedded objects are never opened. PDF is still out (no standard-library reader).

## Consequences

- Truly can find drives, look at anything on them, read documents and spreadsheets, inspect and transcribe recordings, and start songs. Anything that changes Ian's files outside his main folders still asks.
- New dependency for non-WAV media: ffmpeg (optional, installer stage 5, 120 MB download).
- Base prompt v8 and act prompt v2: the Phase 2 benchmark's character check must be re-run on Ian's PC (it needs the real model).
- 171 tests (29 new in `tests/test_media.py`). The real-recognizer test runs where the voice models are installed; in the cloud the same code transcribed a 96 kHz 24-bit stereo WAV, a 44.1 kHz float WAV, an 8-bit 8 kHz WAV and an AAC `.m4a` correctly with the real Nemotron and Silero models.
