# 07: Demo wrap-up: scripted Conversation, eval cases, graph diagram, checklist

**What to build:** Everything the interview demo needs to run reliably and look good:
- **A scripted end-to-end Conversation test** on the fake chat model: Run Analysis (approve) → Who needs attention now → focus a Client → Propose Trade Lines → Write advisor memo (approve). Its seeded Client and figures stay stable, because it doubles as the walkthrough.
- **New workflow cases in the existing Assistant eval** for live-model tool choice: "who should I call today?" with no run leads to `run_analysis`, and "show Trade Lines" with no Focused Client leads to `focus_client` or a question to the Advisor.
- **A rendered diagram of the compiled Copilot graph**, with one node per Copilot Function.
- **The manual e2e checklist** updated for the Copilot flow.

See spec: Demo stories, Testing Decisions.

**Blocked by:** 04, 05, 06

**Status:** ready-for-agent

- [ ] The scripted end-to-end Conversation test passes on the HTTP API seam and asserts the cards, interrupts and Audit Events at each step
- [ ] The eval includes the workflow cases and still passes its existing Q&A cases
- [ ] A graph diagram generated from the compiled graph is committed and referenced from the architecture docs
- [ ] The manual e2e checklist covers landing, pills, Focused Client, each card, both confirm cards, the run progress card and the non-Advisor drawer
