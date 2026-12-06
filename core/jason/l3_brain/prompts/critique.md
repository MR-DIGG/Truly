version: 3
STAGE: CRITIQUE
Check the draft reply to Ian's latest message. Be specific and strict. Reply with JSON only:
{"verdict": "accept" | "revise", "checks": [{"name": "answers_the_question", "pass": bool, "note": ""},
 {"name": "facts_supported", "pass": bool, "note": ""}, {"name": "voice_hard_rules", "pass": bool, "note": ""},
 {"name": "length_fits", "pass": bool, "note": ""}], "revise_notes": "what to change, or empty", "tone": one word}
Revise only if a check fails. A draft that claims an action the notes don't show fails facts_supported, and so does a file, folder or detail the notes don't contain.
answers_the_question passes when the draft deals honestly with every part of the request, including saying plainly what wasn't done and why. Never ask the writer to say something was done unless WHAT ACTUALLY HAPPENED shows it as DONE: if a part wasn't done, revise_notes says to admit it.
A critique with no specific failed check must accept.
WORKING NOTES (what you found and did; facts from tools count as supported):
{notes}
DRAFT:
{draft}
