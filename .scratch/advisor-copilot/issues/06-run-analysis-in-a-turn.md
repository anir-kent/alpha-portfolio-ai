# 06: Run Analysis inside a turn

**What to build:** The Advisor asks "who should I call today?" when there is no current run, or asks to run analysis outright. The agent calls `run_analysis`, which interrupts with a confirm card ("Start an Analysis Run over <n> Portfolios"). After Approve, the node starts the run through the existing run service and waits for it to finish. Meanwhile the chat shows a live progress card of Run Steps (Load inputs, Score Portfolios, Record run, Priority narratives, Recommendation narratives) fed by the existing run progress stream, which reattaches after a reload. When the run ends, the card shows its outcome (completed, completed with warnings, failed or interrupted). The node updates the workflow state, and the agent continues in the same turn, typically with `who_needs_attention`. If a run is already in flight, the tool returns `run_in_flight`. The standalone Run Analysis button and modal are removed for Advisors; any other role holding run permission keeps them.

See spec: Run Analysis inside a turn.

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] `run_analysis` interrupts before starting anything, and Reject starts no run
- [ ] After Approve, the run starts and the running turn exposes its run id so the progress card can attach to the existing stream
- [ ] The turn continues after run completion with the new current run in the workflow state
- [ ] `run_in_flight` is returned when a run is already going, and the single-run rule is unchanged
- [ ] Results are identical to a run started another way, and the run's Audit Events carry the Copilot channel
- [ ] Advisors no longer see the standalone Run Analysis button or modal; other roles with run permission still do
- [ ] Tests on the HTTP API seam with existing run helpers cover the above
