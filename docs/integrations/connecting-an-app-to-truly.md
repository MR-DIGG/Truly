# Connecting your app to Truly

*For the people who make or manage Spark Catcher, the notes app, Storm and its tools, Media Maker, Transcriber, Manifest Studio, Cinema, or any other program that should work with Truly. Version 1, December 2026.*

## The short version (read this first)

**Truly** is Ian's personal assistant. She runs entirely on his PC, she talks and listens, and she never uses the internet. Ian wants to be able to say things like *"Truly, save this idea in Spark Catcher"* or *"transcribe yesterday's voice memo"*, and have Truly ask your program to do it.

To make that work, your program needs to do three things:

1. **Describe itself in one small text file** called `truly-connection.toml`: its name, what it does, and the list of things Truly may ask it to do (we call these *actions*).
2. **Answer Truly's requests** on Ian's PC, either through a tiny local web server or by being run as a command. Each request names one action; your program does it and replies with a short result.
3. **Optionally, tell Truly when something happens** (a render finished, an idea is due) by sending her a *notice*.

That's all. Your program stays its own program. Nothing of Truly's goes inside it, and nothing of yours goes inside Truly.

**What Ian sees:** when your file appears, Truly tells him "Spark Catcher wants to connect to me." He reads your description and your list of actions in Truly's dashboard and turns it on. From then on, Truly can use your actions. Anything that only *looks* or *adds* happens straight away. Anything that *changes* something asks Ian first, until he says "always". Anything that *removes* something asks him every time. If you change your file later, the connection switches off until he approves it again.

**The ground rules:**
- **This PC only.** Truly only talks to programs on the same computer (`127.0.0.1`). She will refuse any other address.
- **Truly stays offline.** Your program may use the internet itself, but it must say so in its file (`uses_internet = true`) so Ian knows.
- **Be honest about effects.** If an action changes or removes things, label it that way. Mislabeling an action is the one way to lose Ian's trust in your app.
- **Plain words.** Truly reads your descriptions and results to decide what to do and to tell Ian what happened. Write them the way you'd explain it to Ian.

The rest of this document is for whoever builds the connection.

---

## 1. The connection file

Put one folder for your app inside Truly's `connections` folder, with one file in it:

```
<Truly's app folder>\connections\spark_catcher\truly-connection.toml
```

Ian's Truly folder is `C:\Users\<user>\Documents\Claude\Projects\Truly`. Your installer can write the file there, or you can give the file to Ian and he drops it in. The format is [TOML](https://toml.io): plain text, `name = "value"`.

A complete example, with every field:

```toml
truly_connection = 1                 # always 1 for this version of the contract; must be present

id = "spark_catcher"                 # 2–31 characters: lowercase letters, digits, _ ; starts with a letter
name = "Spark Catcher"               # what Ian sees (60 characters max)
description = "Catches quick ideas so Ian can find them later."   # one or two sentences, for Ian and Truly
maker = "Spark Catcher team"         # optional
version = "1.4.0"                    # optional; your app's version
secret = "f3c1e9…(at least 24 random characters)…"  # see section 4
uses_internet = false                # true if your app itself goes online for any of this

[reach]                              # how Truly reaches your app: "http" OR "command"
kind = "http"
url = "http://127.0.0.1:7420"        # must be 127.0.0.1 or localhost, with a port

[[actions]]                          # one block per action, at most 30
name = "capture_idea"                # lowercase letters, digits, _
description = "Save a new idea."     # what it does, in plain words (300 characters max)
effect = "make"                      # look | make | change | remove  (see section 3)
timeout_s = 10                       # how long it may take; Truly caps this at 30 seconds
[actions.args.text]                  # one table per argument
type = "text"                        # text | number | yes_no
required = true
help = "the idea in one sentence"    # Truly reads this to know what to pass

[actions.args.tags]
type = "text"
required = false
help = "comma-separated tags, like 'lamp, garden'"

[[actions]]
name = "find_ideas"
description = "Find saved ideas by words in them. Returns the newest 20."
effect = "look"
[actions.args.words]
type = "text"
required = false
help = "words to look for; leave out for the newest ideas"

[[notices]]                          # optional: things your app may tell Truly (section 5)
name = "idea_due"
description = "An idea Ian scheduled for today is due."
```

For a program Truly should run instead of call, the `[reach]` section looks like this:

```toml
[reach]
kind = "command"
program = "C:/Program Files/Transcriber/transcriber-truly.exe"   # .exe, .cmd or .bat; absolute, or relative to this file
```

If the file has a problem, Truly lists it in her dashboard (Tools → Connected apps) with the reason, for example *"'secret' must be at least 24 characters"*.

## 2. Answering Truly's requests

### If your app runs a local web server (`kind = "http"`)

Truly sends:

```
POST http://127.0.0.1:7420/truly/v1/actions/capture_idea
Content-Type: application/json
X-Truly-Secret: <your secret>

{"truly_connection": 1, "request_id": "01JF…", "action": "capture_idea",
 "args": {"text": "a lamp that follows the sun", "tags": "lamp"}}
```

You reply (HTTP 200, JSON):

```json
{"ok": true,
 "summary": "Saved your idea",
 "output": "Saved idea #41: a lamp that follows the sun (tagged lamp)"}
```

- `summary`: one short line Ian may see in the dashboard (200 characters max).
- `output`: what Truly reads to answer Ian. Be specific: names, counts, ids she may need for a follow-up. Up to 20,000 characters; less is better.
- On failure: `{"ok": false, "error": "that idea is locked"}`. Write the error for a person. Truly tells Ian roughly what it says.
- Check the `X-Truly-Secret` header on every request and refuse (HTTP 403) if it doesn't match.
- Only listen on `127.0.0.1`, never on `0.0.0.0`.

Truly also checks that you're running, about once a minute, while Ian has you turned on:

```
GET http://127.0.0.1:7420/truly/v1/health
X-Truly-Secret: <your secret>
```

Reply HTTP 200 with `{"ok": true}` when you're ready. If you're not running, Truly shows "not answering" and tells Ian plainly if he asks for something.

### If Truly runs your program (`kind = "command"`)

Truly starts your program as `your-program.exe --truly`, with no window, in the program's own folder. She writes the same request JSON as above to its **standard input**, and reads one JSON reply (same shape as above) from the **last line of its standard output**. Exit when done. If it takes longer than the action's `timeout_s` (30 seconds at most), Truly stops it and tells Ian it took too long.

This suits tools that do one job and finish, like a transcriber. If your app is already running all the time, use `http`.

## 3. Effects: look, make, change, remove

Every action declares what it does. This decides when Ian is asked:

| Effect | Means | Ian is asked? |
|---|---|---|
| `look` | Reads or finds things; changes nothing. | No (once your app is on). |
| `make` | Adds something new; nothing existing is touched. A new idea, a new note, a new render. | No. |
| `change` | Alters or moves something that already exists. Editing a note, retagging, renaming a project. | Yes, until he answers "Always" for that action. |
| `remove` | Deletes, trashes or archives something. | Yes, every time. |

Ian can also set any action to "Asks first" in Truly's dashboard. If an action can do more than one of these, label it with the strongest. If in doubt, choose the stronger one.

Prefer actions that are reversible, and say in the `output` how to undo something if there is a way.

## 4. The secret

Make a random secret **when your app is installed** (at least 24 characters; for example 32 random letters and digits), write it into your connection file, and keep your own copy. Never ship the same secret to everyone.

- Truly sends it to you in `X-Truly-Secret`, so you know a request came from her.
- You send it to her in `X-Truly-Secret` when you send a notice, so she knows it came from you.

The connection file stays on Ian's PC. Truly never shows the secret in her dashboard or sends it anywhere else.

## 5. Telling Truly something (notices)

When something Ian would want to know happens, send:

```
POST http://127.0.0.1:7342/v1/connections/spark_catcher/notice
Content-Type: application/json
X-Truly-Secret: <your secret>

{"name": "idea_due", "message": "Your lamp idea is due today."}
```

- `name` must be one of the `[[notices]]` in your file. `message` is one or two plain sentences (500 characters max).
- Truly shows it in her chat and dashboard, and remembers it, so Ian can ask "what did Spark Catcher say?"
- Replies: 200 `{"ok": true}`; 403 wrong secret; 409 Ian hasn't turned you on; 400 unknown notice name or empty message; 429 more than 30 a minute.
- Send it from your app's own process, not from a web page: Truly refuses requests that come from browser pages.
- Port 7342 is Truly's default. If Truly isn't running, the request fails; just drop the notice (or keep it and try later).

## 6. Checklist before you hand it to Ian

- [ ] `truly-connection.toml` with `truly_connection = 1`, a unique `id`, plain `name` and `description`.
- [ ] A random secret made at install time.
- [ ] Every action's `effect` is honest, and its `description` and argument `help` say exactly what to pass.
- [ ] Replies are `{"ok", "summary", "output"}` or `{"ok": false, "error"}`, in plain words.
- [ ] HTTP apps: listen on `127.0.0.1` only, check the secret, answer `/truly/v1/health`.
- [ ] Command apps: read stdin, print one JSON line, exit; finish inside the timeout.
- [ ] `uses_internet = true` if your app goes online for any action.
- [ ] Tested with the example below (`example/try_connection.py` plays Truly's side).

## 7. Example and test kit

In this folder:

- `example/truly-connection.toml`: the Spark Catcher example above.
- `example/sample_app.py`: a complete working app in about 80 lines of Python (standard library only) that answers Truly over http and sends a notice. Run it with `python sample_app.py`.
- `example/try_connection.py`: pretends to be Truly. Point it at your connection file and it checks the file, calls your health check and an action, and prints what Truly would see: `python try_connection.py path\to\truly-connection.toml find_ideas`.

## 8. What's coming later

Not in version 1, and possible later if your app needs it: progress updates for long jobs, your app asking Truly a question, and files handed over between apps. Tell Ian what you'd need.

---

*Contract version 1 (`truly_connection = 1`). Decided in Truly's ADR-0018. Questions go to Ian.*
