# 05: Human approval via interrupt, with Write advisor memo as the first write

**What to build:** The Advisor asks for an up-to-date memo for the Focused Client. The agent calls `write_memo`, and the graph pauses with LangGraph `interrupt()`. The chat shows a confirm card ("Write a new advisor memo for <Client>, Recommendation v<n>") with Approve and Reject.
- **Approve** resumes the graph. A new memo is generated for the current Recommendation version through the existing narrative LLM Graph step and grounding. Earlier memos are kept, the newest is shown as a card, and the memo's Audit Event records the Advisor as actor and the Copilot as channel.
- **Reject** resumes with a "declined by the Advisor" tool result, and the agent carries on.

The graph is compiled with a SQLite-backed LangGraph checkpointer (a new dependency) with one thread per Conversation, so a paused turn survives a page reload and resumes. While an interrupt is pending, a new Advisor message cancels it as rejected. Each Approve or Reject is recorded as an Audit Event. The Request budget spans the pause. Structured refusals: `no_focused_client`, `no_recommendation`.

See spec: Human-in-the-loop via interrupts, Memo regeneration, Audit.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] Calling `write_memo` pauses the turn and the response carries the confirm payload; nothing is written before Approve
- [ ] Approve appends a new memo for the current Recommendation version, with no new Recommendation version, and old memos remain
- [ ] Reject returns "declined" to the model and the turn completes
- [ ] A reload mid-pause shows the same confirm card and resuming works
- [ ] A new message while paused cancels the interrupt as rejected
- [ ] A resume for a stale or already-resolved interrupt is refused
- [ ] Approve and Reject decisions and the memo write are Audit Events naming the Advisor and the Copilot channel
- [ ] The checkpoint is used only for pause and resume; Conversation and Audit Event records remain the record of truth
- [ ] Tests on the HTTP API seam cover the above
