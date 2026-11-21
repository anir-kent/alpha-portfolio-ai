# 02: Copilot page with "Who needs attention now" as the tracer bullet

**What to build:** An Advisor logs in and lands on a chat-only **Copilot** page, which is first in their nav, with Queue right after it. The existing drawer on other screens is renamed to Copilot and continues the same Conversation. The Advisor asks "who should I call today?". The agent chooses the new `who_needs_attention` Copilot Function, and a result card shows the top Clients from the current Analysis Run's Queue, with Opportunity Score and priority narrative and an "Open full Queue" link. A grounded Answer explains the card. The turn ends with pills that mix LLM-chosen Suggested Questions and Suggested Functions, each marked by kind. Clicking a pill sends its text as an Advisor message.

If there is no current run, the tool returns a structured refusal, `no_current_run`, and the agent explains it. Tools are bound by role: Advisors get the Copilot Function tools, and Research Analysts, Compliance Officers and Auditors keep Questions and Answers only. The turn response carries the Answer, result cards in order, the workflow state, and the LLM Trajectory summary. The endpoints are named for the Copilot, and backend modules may keep their Assistant names. Frontend API types are regenerated.

See spec: Solution, Tools, API, Frontend.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Advisors' landing route is the Copilot page through the existing first-visible-nav rule; other roles' landing is unchanged
- [ ] The page and the drawer share one Conversation, which still ends at logout
- [ ] `who_needs_attention` has its own graph node and a description that states what it needs and what usually follows it
- [ ] Its card's figures match the Queue endpoint for the same run
- [ ] With no current run, the tool returns `no_current_run` as a tool result, not an exception, and the turn completes
- [ ] The Answer carries LLM-chosen Suggested Questions and Suggested Functions; the UI shows them as pills of two kinds, and a click sends the text as a message
- [ ] Advisors' model requests include the Copilot Function tools; other roles' include only the read-only lookups
- [ ] Copy and UI components say Copilot, not Assistant
- [ ] Tests on the HTTP API seam with a scripted model cover the above
