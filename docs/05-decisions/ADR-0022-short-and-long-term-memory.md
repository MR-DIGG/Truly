# ADR-0022 — Short-term and long-term memory

- **Status:** Accepted
- **Date:** 2026-12-05
- **Deciders:** Claude (director), from Ian's request
- **Affects:** L2 memory (sessions, facts, summaries, the keeper), L3 prompt assembly (base prompt v9), L6 History
  tab and Talk view, chat channel `/v1/memory*`, events `memory.session.*`, `memory.fact.*`.

## Context

Ian: "Definitely some sort of long vs short memory, Idk how she currently works in that regard or if she even has
sessions atm." Until now L2 kept one endless chat. "This conversation" was the last 12 turns, cut at a 2-hour pause;
older material came back only as keyword hits on single exchanges. A long chat lost its own start, nothing lasting
about Ian was kept, and he couldn't tell her to remember or forget anything. The semantic store in the L2 spec was
never built.

## Decision

1. **Conversations (sessions) are real.** A `sessions` table; every turn and exchange carries its session. A
   conversation ends after a 2-hour pause (unchanged rule) or when Ian presses **New conversation** in the Talk view.
   Existing turns are split into sessions at 2-hour pauses on first start (migration in place, nothing deleted).
2. **Short-term memory** = the current conversation: its last 12 turns word for word, plus a **running summary** of
   the older turns once it grows past that (folded in six turns at a time).
3. **The keeper** (`l2_memory/keeper.py`) does the summarising in the background with her own brain model, through
   the L0 adapter (ADR-0004), only when she is idle (not answering, nothing new for 20 s). It never sits on the
   request path. For each finished conversation it writes a title and up to four sentences, and picks out lasting
   facts about Ian (at most 6 per conversation, near-duplicates merged, a newer fact can replace an older one).
   One-line chats are summed up without the model. A conversation it can't digest after three tries is skipped.
4. **Long-term memory:**
   - **Facts about Ian** (the L2 semantic store): always in the prompt within ~1,600 characters; past that, the ones
     Ian gave her and the ones matching his message win. Each fact records who added it (`ian` or `truly`).
   - "**remember that …**" saves a fact before she answers, so her confirmation is true; "**forget that …**" removes
     the closest match. "Remember to …" is a reminder, not a fact, and questions are left alone.
   - **Conversation summaries**: the last finished conversation (within 7 days) is always in mind; others come
     back when his words match them.
   - **Exchanges**: keyword recall as before, now excluding the whole current conversation.
5. **Ian sees and controls it** in History: "What she remembers" (every fact, Forget, Add, Bring back for recently
   forgotten) and "Past conversations" with their summaries. Forget is a soft forget: the fact leaves her prompt at
   once and can be brought back; the conversation records themselves stay in History as before.
6. Memory is her own data in `data/memory.sqlite`, so writes are not L4 actions; every write is an event
   (`memory.fact.saved`, `memory.forget`, `memory.fact.restored`, `memory.session.started|ended`,
   `memory.extract.started|completed`), and Ian's changes from History also go in the audit log.

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Embeddings / vector search | Finds paraphrases | Another model, more disk, more GPU | Disk is nearly full; keyword + summaries is enough until traces show misses (P8) |
| Extract facts after every exchange | Faster to learn | Model work while Ian is talking | Competes with replies on one GPU |
| Hard-delete on forget | Simplest privacy story | No undo | Truly's rule is that changes can be undone; the fact still leaves her mind at once |

## Consequences

She keeps the thread of long chats, greets a new conversation knowing what the last one was about, and builds up a
picture of Ian he can inspect. The keeper uses some GPU time when she's idle. Facts she picks up on her own can be
wrong; they're labelled "she noticed" and easy to forget. The base prompt changed (v9), so the benchmark's
character check must be rerun on Ian's PC.

## Revisit when

Ian finds she forgets things she should know (consider embeddings), or the fact list grows past ~100 entries.
