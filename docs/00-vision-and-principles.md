# 00 — Vision and Principles

## What Jason is

Jason is a personal AI agent built as a stack of cooperating layers rather than a single model call. The name is deliberate: a person's name, not a product name, because the intent is something that feels like a competent colleague — quick, direct, knows when to think harder, tells you what it's doing.

Three experiences define success:

1. **Talking to Jason feels fast and natural.** You ask; it answers. Short things get short answers. It doesn't open with "Great question!" and it doesn't close with "Let me know if you need anything else." It has a stable voice you'd recognize.
2. **Jason can act on your behalf, within limits you set.** Read a folder, run a script, open an app, draft a file. Each capability is explicitly granted, scoped, and logged. You never wonder what it touched.
3. **You can always look inside.** A backend dashboard shows the live state of the system and, for any request, the full chain of steps the process brain took — what it perceived, what it retrieved, how it planned, which tools it called, what it drafted, how it critiqued itself, what it finally said. Every step is timestamped and inspectable.

## What Jason is NOT

- **Not a chatbot wrapper.** A system prompt plus an API call is a component of Jason, not Jason.
- **Not an autonomous agent that runs unattended by default.** Autonomy is a permission tier, off until granted.
- **Not a model.** Jason is an architecture; the model(s) underneath are swappable local components (see ADR-0004, ADR-0009).
- **Not a cloud service.** Nothing leaves the machine.
- **Not a black box.** If a step can't be traced, it doesn't ship.

## Principles

These are the tie-breakers. When two reasonable designs conflict, the one that better honors the higher principle wins.

### P1. Observability is a feature, not a debug aid
Every layer emits structured events. The trace is a first-class product surface, not log noise. Design the event *before* designing the behavior that emits it.

### P2. Latency is a budget, spent deliberately
Each layer gets a time allocation per request class (see `latency-budget.md`). A layer that overspends must justify it or get out of the fast path. Nothing blocks the first token that doesn't absolutely need to.

### P3. Two speeds, one mind
Fast path and deliberate path are not two different agents with different personalities. They share memory, voice, and trace. The router chooses the depth of thought, not the identity.

### P4. Least privilege, always auditable
Tools are registered capabilities with declared scopes. Permission is granted per capability, per scope, per tier. Every invocation is logged with inputs, outputs, and the reasoning step that requested it.

### P5. Layers talk through contracts, not through each other's internals
Each layer has a declared input type, output type, and event vocabulary (see `data-contracts.md`). A layer can be rewritten without the others noticing.

### P6. Voice is engineered, not prompted
The persona has a written style guide with positive and negative examples, a response-shaping stage that enforces length and structure, and tests. "Be concise" in a system prompt is not a voice.

### P7. Provider-agnostic
Any layer that calls a model does so through an adapter interface. Swapping providers, running local models, or mixing them per path is a configuration change.

### P8. Boring infrastructure
Prefer the well-understood option (SQLite before a distributed store, HTTP+SSE before a custom protocol, a monorepo before microservices) until a measured need says otherwise.

### P9. Offline and self-contained
Jason runs entirely on this PC with no network at runtime, and the whole system lives in the project folder. Privacy and independence come before raw model quality (ADR-0009).

## Success criteria for the design phase

The design phase is complete when:

- [ ] Every layer has a spec with: purpose, inputs, outputs, events emitted, failure modes, and open questions.
- [ ] The event/trace model is specified well enough that the dashboard could be built against it *before* the brain exists (using synthetic events).
- [ ] The permissions model has concrete tiers with examples of what each tier allows and denies.
- [ ] The latency budget assigns numbers to each stage for at least two request classes.
- [ ] The roadmap has phases with exit criteria that can be checked, not vibes.
- [ ] Open questions are listed, not buried.
