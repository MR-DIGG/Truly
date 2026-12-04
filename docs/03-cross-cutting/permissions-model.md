# Permissions Model

How Jason gets access to things on your computer, and how that access stays bounded. Owned by L7 (policy), enforced by L4 (execution), displayed by L6.

## 1. Vocabulary

- **Capability** — a named thing Jason can do (`fs.read_file`). Declared in L4's registry.
- **Scope** — the resource boundary a capability acts within: a path glob, an app name, a network host, or none.
- **Tier** — a 0–4 level of trust a capability requires. Higher tier = more potential for harm.
- **Grant** — permission for (capability, scope) at some tier, with a lifetime: `once`, `session`, or `standing`.
- **Side-effect class** — `none` / `reversible` / `irreversible`, declared per capability (see L4).
- **Decision** — `allow`, `deny`, or `ask` (surface a confirmation to the user).

## 2. Tiers

| Tier | Name | What it covers | Default behavior |
|---|---|---|---|
| **0** | Inert | No external effect: ask the user a question, show something in the dashboard, read the clock. | Always allowed. |
| **1** | Observe | Read-only access inside allowed scopes: list/read files, HTTP GET to allow-listed hosts, screenshot. | Allowed within scope; no prompt. |
| **2** | Act-reversible | Create new files, append, move to trash, open an app, run an allow-listed script in a sandbox, schedule a reminder. | Allowed within scope by default (`tiers.default_max: 2`); each use audited; `undo_hint` recorded. |
| **3** | Act-irreversible | Overwrite/delete permanently, send keystrokes/clicks to apps, HTTP POST, send a message/email. | **Ask** every time unless a standing grant exists for that exact (capability, scope). |
| **4** | Unrestricted | Arbitrary shell, modify Jason's own policy or code, access outside all scopes. | **Ask** every time; standing grants not allowed; each use produces a prominent audit entry. |

**Decision (2026-10-21):** tier 2 is the default ceiling for no-prompt actions (`tiers.default_max: 2`), *within allow-listed scopes only*. Rationale: the allow-list is the real safety boundary; prompting for every new file inside a folder you've already opened to Jason trains reflexive approval. The first week of L6 data on `tool.confirm.needed` frequency decides whether this holds.

A capability's declared tier is a floor. Policy can raise it for a scope (e.g. `fs.read_file` is tier 1, but reading inside `**/.ssh/**` is denied outright).

## 3. Decision procedure

`Decider(query, policy, grants) -> Decision`, evaluated in order:

1. **Kill switch active?** → `deny` (reason: halted).
2. **Scope in deny list?** → `deny`.
3. **Budget exhausted?** → `deny`.
4. **Tier ≤ `tiers.default_max` and scope in allow list?** → `allow` (grant_type: policy).
5. **Capability in `escalation.always_confirm_capabilities`?** → `ask`.
6. **Standing grant matches (capability, scope)?** → `allow` (grant_type: standing). Not available for tier 4.
7. **Session grant matches?** → `allow` (grant_type: session).
8. **Unconsumed one-time grant matches?** → `allow` and consume (grant_type: once).
9. Otherwise → `ask`.

*As built (ADR-0011):* step 5 is checked before step 4, so an always-confirm capability asks even inside the allowed folders. Step 2 also covers `deny_write` (Jason's own folder, except `workspace/`) for anything with side effects. Policy-allowed actions are recorded as `grant_type: standing, decided_by: policy`.

*As built (ADR-0013 §3, §5):* step 2 also refuses network and device paths and NTFS streams, and refuses to bin any folder on the `protected` list (home, the main user folders, the Jason folder, drive roots), whatever grant exists. Binning any other folder counts as tier 3, so it asks.

*As built (ADR-0017):* step 4 has a second, look-only scope. `scopes.paths.read` (default `?:/**`, every local drive) lets tier-1 capabilities with no side effects (list, read, search, inspect, transcribe) run without asking; anything that changes something there still asks. Network drives are refused in step 2 like network paths. Capabilities with no scope at all (`fs.list_drives`, `media.jobs`) are in scope when they have no side effects.

Every decision is a `policy.decision` event with the reason and the rule that fired. The dashboard shows it; L5 can say it in one sentence if the user asks "why did you need permission for that?"

## 4. The `ask` flow

When the decision is `ask`:

1. L4 emits `tool.confirm.needed { prompt }`. The prompt is built from a template: *what* capability, *on what* scope, *why* (the `goal` of the L3 step that requested it), and *side-effect class*.
2. It surfaces in two places simultaneously: the dashboard's pending-confirmations panel and the active conversation channel (via L5, in Jason's voice: "I need to overwrite `report.md` to apply the fix — go ahead?").
3. The user answers in either place with one of: `allow once`, `allow for this session`, `allow always` (standing; not offered for tier 4), `deny`.
4. L7 records the grant, re-evaluates, L4 proceeds or aborts. Timeout (configurable, default 120 s) → treated as `deny`, and L3 is told the step was denied by timeout so it can tell the user and move on.

The request is **suspended**, not failed, while waiting — L3 holds its plan in working memory (`brain.waiting_for_user`).

## 5. Scope semantics

- **Paths**: glob patterns, case-insensitive on Windows, evaluated against the canonical absolute path *after* resolving symlinks/junctions (so a link out of the allowed folder doesn't escape).
- **Apps**: by executable name and, where available, window title pattern.
- **Hosts**: exact host or wildcard subdomain; scheme must be https unless explicitly allowed.
- **None**: capability acts on no external resource (tier 0 things).

Scopes compose with AND when a capability touches more than one (e.g. `run_script` touches an interpreter scope *and* a working-directory path scope).

## 6. Worked examples

| Request from L3 | Capability / scope | Tier | Decision | Why |
|---|---|---|---|---|
| "List the files in my Jason folder" | `fs.list_dir` / `Projects/Jason/**` | 1 | allow | ≤ default_max, in allow list |
| "Read my SSH config" | `fs.read_file` / `~/.ssh/config` | 1 | deny | scope in deny list |
| "Write a new file `notes.md` in Jason folder" | `fs.write_file` (new) / `Projects/Jason/notes.md` | 2 | allow | ≤ default_max, reversible |
| "Overwrite `README.md`" | `fs.overwrite_file` / `Projects/Jason/README.md` | 3 | ask | irreversible; no standing grant |
| same, after "allow always" | same | 3 | allow (standing) | standing grant matches exactly |
| "Run `cleanup.py`" | `proc.run_script` / python + `Projects/Jason/**` | 2 | allow | sandboxed, allow-listed interpreter |
| "Run `rm -rf build`" via shell | `proc.run_shell` / — | 4 | ask (every time) | tier 4; no standing grants |
| "Email this to Sam" | none (no network capabilities exist; ADR-0009) | — | deny | Jason offers to open the draft in your mail app via `app.open_app` (tier 2) so *you* send it. |

## 7. Audit

Every `ask`/`allow`/`deny` decision, every grant change, and every tier-3+ execution lands in L7's hash-chained audit log, independent of the event log. The dashboard's Tools & Permissions view reads from both. There is no code path that executes a capability without an audit pre-record (see L4 failure modes).

## 8. Open questions

- **[TBD]** Standing grants with expiry (e.g. "allow for a week")? Simple to add; worth it for things like a project folder you're actively working in.
- **[TBD]** Scope inheritance for files Jason itself created (it created `notes.md`; should it get overwrite rights to it without asking?). Lean: yes, as an automatic session grant, flagged in the audit.
- **[TBD]** UI for bulk review: "show me everything Jason touched today" — belongs in L6's Tools view; needs the audit log to be queryable by day/scope.
- **[RISK]** Confirmation fatigue. See L7 §9. The tier-2 default is the main lever; tune it from real usage data in L6.
