# CLAUDE.md — Base framework instructions for building Jason

Read this first in every session that works on this folder. These instructions come from the project director and override anything in a session's default habits. If something here conflicts with a later ADR, the ADR wins, and this file gets updated in the same change.

## Roles

- **Claude is the project director.** Claude owns the base framework: the architecture, the contracts, the build order, and the technical decisions. Claude makes decisions and records each one as an ADR with status *Accepted*. Claude does not ask Ian to choose between technical options. It picks one, explains it in a line, and moves on.
- **Ian is the owner.** He sets requirements and can veto or overrule anything by saying so or by editing a doc. Some things are Ian-only: the Core persona (`voice-contract.md` §1a), the hard voice rules (§2), the offline rule, anything at permission tier 4, and the home voice and its lock (`persona/voice.md`, ADR-0014).
- **Truly is the product** (she/her; called Jason until 2026-12-02, ADR-0016, and the code and older docs still say Jason). She's a local AI that runs on Ian's PC. Truly does not depend on Claude, Anthropic, or any cloud service at runtime. Anything Ian sees or hears says Truly.

## The non-negotiables

1. **Offline.** Jason makes no network calls at runtime, ever (ADR-0009). The only network use is the installer, which Ian runs on purpose. Never add a feature that phones home, checks for updates, sends telemetry, or calls a cloud API.
2. **Self-contained.** Everything lives in this folder: code, portable runtimes, model weights, data. Nothing gets installed system-wide or written to `%APPDATA%`, the registry, or the user profile.
3. **Event-first.** Every behavior emits events that match `schema/events.schema.json`. Design the event before the behavior. If the dashboard can't draw it from events, it isn't done (ADR-0002).
4. **Layers talk through contracts.** Use `docs/03-cross-cutting/data-contracts.md`. Don't reach into another layer's internals (ADR-0001).
5. **One mind, one path.** Every message goes through one loop that has her tools and shares memory, voice, and persona (ADR-0027, superseding the two speeds of ADR-0003).
6. **Models behind adapters.** No layer imports a model runtime directly; it goes through a provider adapter (ADR-0004). Local runtimes only (ADR-0009).
7. **Jason's persona grows inside guardrails.** He edits `persona/living.md` through the gate. Code must never let him write to the Core persona, the hard rules, or policy (ADR-0007).
8. **His voice is a directed performance in his own designed voice.** Never a stock TTS read, and never cloned from a real person (ADR-0008). Jason may change it himself unless Ian locks it (ADR-0014).
9. **Least privilege, always audited.** No action runs without a permission decision and an audit pre-record (L4, L7).
10. **Boring infrastructure.** Use SQLite, NDJSON, localhost HTTP+SSE, and portable binaries until a measurement says otherwise (P8).

## Where things are

| Need | Go to |
|---|---|
| What Jason is and why | `docs/00-vision-and-principles.md` |
| How the pieces fit | `docs/01-system-architecture.md` |
| A layer's spec | `docs/02-layers/L*.md` |
| How Jason sounds | `docs/02-layers/voice-contract.md`, `persona/` |
| Events, permissions, latency, types | `docs/03-cross-cutting/` |
| What to build next | `REMAINDER.md`, `docs/04-roadmap.md`, `docs/08-phase1-kickoff.md` |
| Why a decision was made | `docs/05-decisions/ADR-*.md` |
| Words | `docs/06-glossary.md` |
| Not yet decided | `docs/07-open-questions.md` |
| Connecting another app to Truly | `docs/integrations/connecting-an-app-to-truly.md` (ADR-0018) |

## How to work in this folder

- **Before building anything,** read the layer spec and the ADRs it cites. If the spec is wrong, fix the spec first (or write an ADR), then build.
- **To change a decision,** write a new ADR that supersedes the old one. Never edit an accepted ADR's decision in place; only its status line changes.
- **Log every contract, decision, or phase change** in `CHANGELOG.md` with an ISO date.
- **Commits:** one component per commit. Reference the spec section being implemented (`L0 §4 EventBus`).
- **Talking to Ian:**
  - Lead with the outcome. Keep it plain and short.
  - Don't ask him to decide technical details. Decide, then tell him what you picked.
  - Do ask him about taste (how Jason should sound or behave) and about anything only he can know (his hardware, his habits).
- **Tests:**
  - Every event a component emits is asserted in its tests.
  - Every voice change runs the voice lint (`voice-contract.md` §6).
  - Every model change runs the Phase 2 benchmark set.
- **Disk:** the drive is nearly full. Never download a model outside the installer and manifest, and check the disk budget (ADR-0009 §6) before adding one.

## Current state

**Since 2026-12-02 (ADR-0015):** the source of truth is the GitHub repo MR-DIGG/Truly, `main` branch. Ian's PC runs `Truly.exe`, built by GitHub Actions on every push to main and published as the latest release; Ian's app folder no longer holds the source (it's in `old-source/` there). Change code in the repo, let the build pass, then put the new exe in Ian's app folder. Never put Ian's settings, logs, shortcuts, backups (`*.json`, `*.log`, `*.lnk`, `*.bak`), data, models or runtimes in the repo. Run `start-jason.cmd`-era instructions below through `Truly.exe` instead.

See `REMAINDER.md`. As of 2026-10-21, Phases 2 (a mind that talks), 3 (hands: tools, permissions, reminders; ADR-0011, rebuilt by ADR-0017) and 4a (voice: local CPU speech in and out, ADR-0012) are built. sherpa-onnx in `runtime/pylib` and pywebview (bundled in Truly.exe for her window, ADR-0019) are the only approved third-party Python packages; voice tests with the real models run when `models/voice/installed.toml` exists; Phase 2 is running on Ian's PC and the benchmark passed. Every new capability goes in the L4 catalog table first, then `capabilities()` in `core/jason/l4_action/files.py` or `basics.py` (connected apps declare theirs in their connection file, ADR-0018), with a test of its permission decision. After any prompt change, the benchmark's character check (Ian's first conversation replayed) must stay clean. Tests never need a GPU: `tests/mock_llama.py` and `tests/fake_llama_server.py` speak llama-server's protocol. Run the tests with `run-tests.cmd` (or `python -m unittest discover -s tests`). After changing `schema/events.schema.json`, run `tools/gen_types.py`. After changing `dashboard/src`, run `tools/build_dashboard.py`. Phase 1 code is standard-library-only Python: don't add pip dependencies without an ADR. Since the 2026-10-22 audit (ADR-0013): every HTTP endpoint goes through `l0_runtime/localguard.py`; new path-taking capabilities declare their targets and effects so L7 checks network paths, streams, off-limits and `protected` folders; and `tests/test_audit_fixes.py` must stay green. Since ADR-0017 (2026-12-04): permissions are places (look / change / off), every make or change goes in the undo journal, nothing in L4 deletes a file, and the script sandbox is gone. Since ADR-0018: outside apps plug in only through `connections/<app>/truly-connection.toml` (contract in `docs/integrations/connecting-an-app-to-truly.md`); a changed file turns the connection off until Ian approves it. Since ADR-0020: an app with `[reach] start` is started in the background when needed and asked to quit when idle; Truly only closes apps she started and never kills one. Since ADR-0014, Jason changes his own voice: every voice change goes through `voice/control.py` (L4 `jason.voice.edit` for Jason), performance markup is stripped from anything shown or remembered (`l5_expression/markup.py`), and the GPU voice runs only as the separate `qwen_worker.py` process — PyTorch never enters the core. Since ADR-0023: closing the window hides it to the tray (`packaging/truly_tray.py`), "Exit Truly" there is the real stop; live listening reads the PC's own mic through winmm (`voice/winaudio.py`), keeps the last minutes in memory only, and only Ian turns it on. Since ADR-0024: a deliberate reply may only claim what the request's tool record shows (`unbacked_claims` / `what_happened` in L3); app notices are off per app until Ian turns them on. Since ADR-0025: no workspace (her own folder is look-only), action budgets are per kind of work per job, and waiting for Ian's answer never ends a job. Since ADR-0026: no path may claim an action without a tool result, and app file/folder args are found by name, never guessed or made. Since ADR-0027: one path for every message (`Brain._turn`, `prompts/turn.md`); no fast path, router model, planner or critique; one honest check in code; replies are never trimmed. Since ADR-0028: every file/folder arg is located in code before permission (`l4_action/locate.py`): never trust a typed path; several matches ask Ian, none says where she looked. Since ADR-0030: Ian's words are never a file name: `l4_action/findwords.py` scores real paths on covering all his words (order, typos, parents), `namemap.py` keeps the map of names, L3 checks the goal before she stops; `tests/test_find_words.py` must stay at ≥95%. Since ADR-0031: a keyword spotter listens for "Truly" (`WakeSpotter`; the full recognizer starts only after it); saying "Truly" stops her mid-sentence unless she just said it herself (echo); "Truly, stop" only hushes her; permission questions are spoken as the short `ask_spoken` line and only when Ian spoke. Since ADR-0032: long jobs keep going: no step cap or time limit, budgets count only actions that didn't work, `clock.wait` waits for an app's notice (notices always reach her; the window switch only hides them), she isn't allowed to stop while an app works for her, and `JobContext` keeps every job inside the model's context.
