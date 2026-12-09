# Connecting your app to Truly

*For the people who make or manage Spark Catcher, the notes app, Storm and its tools, Media Maker, Transcriber, Manifest Studio, Cinema, or any other program that should work with Truly. Version 1.2, December 2026.*

## The short version (read this first)

**Truly** is Ian's personal assistant. She runs entirely on his PC, she talks and listens, and she never uses the internet. Ian wants to say things like *"Truly, save this idea in Spark Catcher"*, *"make a thumbnail of yesterday's video"* or *"transcribe this voice memo"*, and have Truly use your program to do it, **without your program's window popping up.**

Here is how that works with your app:

1. **Ian asks Truly for something your app can do.**
2. **Truly starts your app in the background.** It shows only its icon in the taskbar or system tray, with no main window. (If your app is already open, she just uses it.)
3. **Truly asks your app to run one of its commands,** and your app answers with a short result.
4. **When she's done, Truly asks your app to close.** She waits a couple of minutes first, in case Ian has a follow-up. She never closes your app if Ian opened it himself.

**What we need from you:**

1. **A list of commands Truly may use.** This is the most important part, and it's yours to decide. Each command is one thing your app can do, with a plain description, what Truly needs to give it, and whether it only looks, adds something, changes something, or removes something. Section 1 is a worksheet to write this list.
2. **One small text file,** `truly-connection.toml`, that holds that list plus your app's name and how to start it. Section 2 shows it.
3. **A "background mode" in your app:** started with `--truly-background`, it shows no window, only its tray icon, and listens for Truly's requests on this PC. When Truly says she's done, it closes. Sections 3 and 4.
4. **Optionally, notices:** your app can tell Truly when something happens ("your render finished"), and she passes it on to Ian. Notices are **off until Ian turns them on** for your app; until then they're quietly dropped. Your app never makes Truly do anything: she asks, your app answers.

**What Ian sees:** when your file appears, Truly tells him "Media Maker wants to connect to me." He reads your description and your command list in Truly's dashboard and turns it on. Commands that only *look* or *add* run straight away. Commands that *change* something ask Ian first, until he says "always". Commands that *remove* something ask him every time. If your file changes later, the connection switches off until he approves it again.

**The ground rules:**
- **This PC only.** Truly only talks to programs on the same computer (`127.0.0.1`).
- **Truly stays offline.** Your app may use the internet itself, but it must say so (`uses_internet = true`) so Ian knows.
- **Be honest about what a command does.** If it changes or removes things, label it that way.
- **Plain words.** Truly reads your descriptions and results to decide what to do and to tell Ian what happened. Write them the way you'd explain it to Ian.

Sections 1 and 2 are for whoever decides what Truly can do with your app. Sections 3 to 7 are for whoever builds the connection.

---

## 1. Worksheet: the commands Truly can use

Fill in one row per command. Think about what Ian would ask out loud. Keep each command to one job; Truly can chain several.

| Command name | What it does (one sentence, for Ian) | What Truly gives it | What it does to Ian's things | Takes about |
|---|---|---|---|---|
| `make_thumbnail` | Makes a thumbnail picture from a video. | `file`: the video's full path (text, required) | adds | 10 s |
| `list_projects` | Lists recent projects with their dates. | nothing | looks | 1 s |
| `rename_project` | Renames a project. | `project`: its name (text, required); `new_name` (text, required) | changes | 1 s |
| | | | | |

- **Command name:** lowercase letters, digits and `_`, like `make_thumbnail`.
- **What Truly gives it:** each input has a name, a type (`text`, `number` or `yes_no`), whether it's required, and a short hint so Truly knows what to pass ("the video's full path").
- **What it does to Ian's things:** one of
  - **looks**: reads or finds things, changes nothing;
  - **adds**: makes something new, touches nothing existing;
  - **changes**: alters, moves or renames something that exists;
  - **removes**: deletes, trashes or archives something.
  If a command can do more than one, pick the strongest. If in doubt, pick the stronger one.
- **Takes about:** most commands should finish in under 30 seconds. For longer jobs, start the job, return straight away ("Started the render; it'll take about 4 minutes") with `"pending": true` in the reply, and send a notice when it's done (section 5). Truly waits for that notice and then carries on with the rest of Ian's request (1.2). A status command ("what's running, how far along") helps her check while she waits.
- Prefer commands that can be undone, and say in the result how to undo one if there's a way.

## 2. The connection file

Put one folder for your app inside Truly's `connections` folder, with one file in it:

```
<Truly's app folder>\connections\media_maker\truly-connection.toml
```

Ian's Truly folder is `C:\Users\<user>\Documents\Claude\Projects\Truly`. Your installer can write the file there, or you can give the file to Ian and he drops it in. The format is [TOML](https://toml.io): plain text, `name = "value"`. Here is the worksheet above as a connection file:

```toml
truly_connection = 1                 # always 1 (versions 1.1 and 1.2 only add optional fields); must be present

id = "media_maker"                   # 2–31 characters: lowercase letters, digits, _ ; starts with a letter
name = "Media Maker"                 # what Ian sees (60 characters max)
description = "Makes thumbnails, clips and covers from Ian's videos."   # one or two sentences
maker = "Media Maker team"           # optional
version = "2.3.0"                    # optional; your app's version
secret = "f3c1e9…(at least 24 random characters)…"  # see section 6
uses_internet = false                # true if your app itself goes online for any of this

[reach]
kind = "http"
url = "http://127.0.0.1:7431"        # where your app listens: 127.0.0.1 or localhost, with a port
start = "C:/Program Files/Media Maker/MediaMaker.exe"   # lets Truly start you in the background (section 3)
start_args = ["--truly-background"]  # optional; this is the default
start_wait_s = 20                    # optional; how long you may take to get ready (60 at most)
close_after_idle_s = 120             # optional; Truly asks you to close after this long unused (0 = never)

[[actions]]                          # one block per command, at most 30
name = "make_thumbnail"
description = "Makes a thumbnail picture from a video."
effect = "make"                      # look | make | change | remove  (= looks | adds | changes | removes)
timeout_s = 20                       # how long it may take; Truly caps this at 30 seconds
[actions.args.file]
type = "text"                        # text | number | yes_no
required = true
help = "the video's full path"

[[actions]]
name = "list_projects"
description = "Lists recent projects with their dates."
effect = "look"

[[actions]]
name = "rename_project"
description = "Renames a project."
effect = "change"
[actions.args.project]
type = "text"
required = true
help = "the project's current name"
[actions.args.new_name]
type = "text"
required = true
help = "the new name"

[[notices]]                          # optional: things your app may tell Truly (section 5)
name = "render_done"
description = "A render Ian started has finished."
```

Leave out `start` (and the lines under it) if your app should only be used while it's already open. If it does one job and exits, like a converter, see "Run once" in section 3.

If the file has a problem, Truly lists it in her dashboard (Tools → Connected apps) with the reason, for example *"'secret' must be at least 24 characters"*.

## 3. Background mode

### Started by Truly

When Truly needs one of your commands and your app isn't answering, she runs the program in `start` with `start_args` (by default `--truly-background`). She starts it minimised and without taking focus. Your app, seeing that flag, should:

1. **Show no main window.** A tray icon (or just the taskbar entry) is fine and lets Ian see it's running. If Ian clicks the icon, opening the normal window is fine too; at that point it's his session.
2. **Start its local web server** on the port in your file, on `127.0.0.1` only.
3. **Answer the health check** (`GET /truly/v1/health`) with `{"ok": true}` as soon as it can take commands. Truly waits up to `start_wait_s` seconds, then tells Ian your app didn't get ready.
4. **Close when Truly says so** (`POST /truly/v1/quit`, below): save anything that needs saving, then exit. If your app is busy (a render is running), it may stay open and close itself when finished.

Truly only ever asks to close an app **she started**. If Ian already had your app open, she uses it and leaves it alone. She never force-kills your app. If it doesn't close within 10 seconds of being asked, she leaves it and asks again later.

### Already running (no `start`)

Without `start`, Truly uses your app only while it's open, and tells Ian "Media Maker isn't answering (is it running?)" otherwise.

### Run once (`kind = "command"`)

For tools that do one job and exit, Truly can run the program per command instead of keeping it open:

```toml
[reach]
kind = "command"
program = "C:/Program Files/Transcriber/transcriber-truly.exe"   # .exe, .cmd or .bat; absolute or relative to this file
```

Truly starts it as `transcriber-truly.exe --truly` with no window. She writes the request JSON (section 4) to its **standard input** and reads one JSON reply from the **last line of its standard output**. It should exit when done, inside the command's `timeout_s`.

## 4. Requests and replies (http)

Every request from Truly carries the header `X-Truly-Secret: <your secret>`. Check it on every request and refuse (HTTP 403) if it doesn't match.

**Run a command:**

```
POST http://127.0.0.1:7431/truly/v1/actions/make_thumbnail
Content-Type: application/json
X-Truly-Secret: <your secret>

{"truly_connection": 1, "request_id": "01JF…", "action": "make_thumbnail",
 "args": {"file": "C:/Users/ian/Videos/trip.mp4"}}
```

Reply (HTTP 200, JSON):

```json
{"ok": true,
 "summary": "Made a thumbnail",
 "output": "Saved the thumbnail as C:/Users/ian/Videos/trip-thumb.png (1280×720)."}
```

- `summary`: one short line Ian may see in the dashboard (200 characters max).
- `output`: what Truly reads to answer Ian. Be specific: names, paths, counts, ids she may need for a follow-up. Up to 20,000 characters; less is better.
- On failure: `{"ok": false, "error": "that video is still being imported"}`. Write the error for a person. Truly tells Ian roughly what it says.
- `pending` (optional, 1.2): `true` when you started work that is still running ("Started the render"). Truly then waits for your notice before she finishes Ian's request, and doesn't ask you to close while it runs. Leave it out or send `false` when the work is done. If you leave it out, Truly guesses from the summary ("Started…", "40% done").

**Health check** (when Truly starts you, then about once a minute while you're running):

```
GET http://127.0.0.1:7431/truly/v1/health        →  200 {"ok": true}
```

**Close** (only to an app Truly started, after it's been unused for `close_after_idle_s`, when Ian turns the connection off, or when Truly herself closes):

```
POST http://127.0.0.1:7431/truly/v1/quit
{"truly_connection": 1, "reason": "idle"}         →  200 {"ok": true}, then exit
```

## 5. Telling Truly something (notices)

When something Ian would want to know happens, send:

```
POST http://127.0.0.1:7342/v1/connections/media_maker/notice
Content-Type: application/json
X-Truly-Secret: <your secret>

{"name": "render_done", "message": "Your trip video finished rendering."}
```

- `name` must be one of the `[[notices]]` in your file. `message` is one or two plain sentences (500 characters max).
- Truly shows it in her chat and dashboard, and remembers it, so Ian can ask "what did Media Maker say?"
- Notes in Ian's window are off for every app until he picks "Let it send notes" in Truly's Tools tab. While they're off you get 200 `{"ok": true, "shown": false}`: Truly still gets the notice for work she's waiting on (1.2), but nothing is shown to Ian; don't retry.
- Replies: 200 `{"ok": true, "shown": true}`; 403 wrong secret; 409 Ian hasn't turned you on; 400 unknown notice name or empty message; 429 more than 30 a minute.
- Send it from your app's own process, not from a web page: Truly refuses requests that come from browser pages.
- Port 7342 is Truly's default. If Truly isn't running, the request fails; drop the notice or try later.

## 6. The secret

Make a random secret **when your app is installed** (at least 24 characters, for example 32 random letters and digits), write it into your connection file, and keep your own copy. Never ship the same secret to everyone. Truly sends it to you with every request, and you send it to her with every notice. The connection file stays on Ian's PC, and Truly never shows the secret anywhere.

## 7. Checklist before you hand it to Ian

- [ ] The command worksheet is filled in, and every command's effect (looks / adds / changes / removes) is honest.
- [ ] `truly-connection.toml` with `truly_connection = 1`, a unique `id`, plain `name` and `description`, and a random secret made at install time.
- [ ] Background mode: `--truly-background` shows no window, starts the local server on `127.0.0.1`, answers `/truly/v1/health`, and exits on `/truly/v1/quit`.
- [ ] Replies are `{"ok", "summary", "output"}` or `{"ok": false, "error"}`, in plain words, and finish inside the timeout.
- [ ] Every request's `X-Truly-Secret` is checked.
- [ ] `uses_internet = true` if your app goes online for any command.
- [ ] Tested with the kit below.

## 8. Example and test kit

In the `example` folder next to this guide:

- `truly-connection.toml`: a working example (Spark Catcher, an idea catcher) with background start.
- `sample_app.py`: a complete example app in about 100 lines of Python (standard library only). It has a background mode, a tray-style "no window" start, the three requests, quit, and a notice. Run `python sample_app.py --truly-background`.
- `try_connection.py`: plays Truly's side. It checks your file, starts your app the way Truly would if it isn't running, calls one command, then asks the app to close:
  `python try_connection.py path\to\truly-connection.toml make_thumbnail "{\"file\": \"C:/Videos/a.mp4\"}"`

## 9. What's coming later

Not in this version, and possible later if your app needs it: progress updates while a long job runs, your app asking Truly a question, and handing files between apps. Tell Ian what you'd need.

---

*Contract version 1.2 (`truly_connection = 1` plus optional background fields and the optional `"pending"` reply field). Decided in Truly's ADR-0018, ADR-0020 and ADR-0032. Questions go to Ian.*
