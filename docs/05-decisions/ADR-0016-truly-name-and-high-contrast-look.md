# ADR-0016 — The assistant is Truly (she/her); the dashboard goes high contrast

- **Status:** Accepted; the high-contrast look is superseded by ADR-0019 (the name and pronouns stand)
- **Date:** 2026-12-02
- **Deciders:** Ian (name, pronouns, "more high contrast"), Claude (design)
- **Affects:** L3 prompts, voice-contract §1a (Core persona), voice defaults, L6 dashboard, user-facing messages, installer text, app icon

## Context

Ian: "Jason is no more, Truly is our new assistant and she is great. I'm thinking something more high contrast."
The app was already called Truly (ADR-0015); the assistant inside it was still Jason (he/him), and the dashboard used
a low-contrast indigo-and-gold palette with serif type.

## Decision

1. **Name and pronouns.** Everything Ian sees or hears, and everything the model reads about itself, says Truly,
   she/her: the Core persona (§1a, Ian's own words make this his change), the base prompt (v7, which also tells her the
   old name is retired so older notes and memories that say Jason still read as her), the dashboard, console and
   pop-up messages, the installer's text, and the voice wake word ("Truly", not "Jason").
2. **Her default voice is a woman's** with the same character as before (relaxed, mid-low, dry, unhurried). The
   presets are mostly women's voices now; one man's voice stays as a character option. Ian's own `persona/voice.md`
   on his PC is his file and isn't changed by a build.
3. **Internal names stay.** The Python packages (`jason`, `jason_observe`), capability ids (`jason.persona.edit`,
   `jason.voice.edit`), event names, config file names, the `jason_can_change` key, the Credential Manager prefix and
   the `*-jason.cmd` scripts keep their names. Renaming them would touch every layer, the audit log and Ian's existing
   data for no visible gain. Older docs and ADRs keep "Jason" as the historical name.
4. **High-contrast dashboard.** Pure black page with white text and one bright yellow accent (dark), or white page,
   black text and a deep blue accent (light, because yellow can't carry text on white). All text meets WCAG AAA (7:1);
   lines and status dots meet 3:1. Bold sans-serif display type replaces the serif, rules and borders are thicker,
   the current nav item is a solid pill, focus rings are 3px. Windows' own High Contrast mode (`forced-colors`) is
   respected. The app icon and favicon follow: black tile, white line, yellow dot.

## Alternatives considered

- **Rename the code packages too.** Rejected for now (see 3); can be done later as its own change if it ever matters.
- **Dark only.** Rejected: the light scheme still follows Windows' setting, just high contrast too.

## Consequences

- The benchmark's character check (Ian's first conversation replayed) needs re-running on Ian's PC after this prompt change.
- `tests/test_brain.py` expects base@7 + reason_fast@6; `tests/test_voice_self.py` expects the female mid voice as default.
