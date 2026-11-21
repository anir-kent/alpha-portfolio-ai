# 05: Rebalancing Agent tracer bullet: tilt choices for out-of-tolerance Portfolios

**What to build:** A new AI Run Step, "Rebalancing agents", runs after "Record run" and before the narratives. For each out-of-tolerance Portfolio it runs a Rebalancing Agent: a hand-built LangGraph tool loop on the LLM layer (model from the chat-model factory, no prebuilt agent helpers), up to 4 Portfolios at a time (a setting) with a Request budget per Portfolio (a setting, default 10). Its tools read the Portfolio's exposure, targets and drift, the Client's constraints, the approved Insights on held subjects, and Holdings with Tax Lots; a what-if tool runs the plan engine's evaluation; a terminal tool submits the Rebalancing Plan. In this ticket the agent chooses tilt sizes only, with trade options left at their defaults. Every choice carries a justification Claim that goes through the Grounded check; flagged Claims stay visible, marked, on the Trade Line reasons.

The engine validates the submitted plan by re-running the evaluation from its choices. A failed validation returns its reasons once for one resubmission. A validated plan supersedes the rule-based Recommendation through the existing supersede path. Budget exhaustion, an unparseable reply or a second failure leaves the rule-based Recommendation in place. The Run Step shows "n of m Portfolios" and ends done with a fallback count. Each agent run is recorded as `rebalancing_agent_ran` (Trajectory reference, outcome, Insights offered) followed by `rebalancing_plan_validated` (allowed tilts, options, rejection reasons), both parents of the Recommendation's draft event. Every request is an LLM Exchange, and the requests form one LLM Trajectory. The Recommendation records whether it came from the agent or the fallback, and the narratives run on the current Recommendation.

The single-call Research Tilt step and its prompt are removed, along with their events, `research_tilt_proposed` and `research_tilt_applied`. Tests that asserted single-call behaviour are rewritten against the agent.

See spec: Shape and placement; The agent; Audit.

**Blocked by:** 01, 03, 04

**Status:** ready-for-agent

- [ ] The new Run Step runs agents for out-of-tolerance Portfolios, bounded by the concurrency setting, and reports progress and a fallback count
- [ ] The agent's tool arguments are ids and enums; no model-written number reaches a Recommendation
- [ ] A validated plan supersedes the rule-based Recommendation; every failure mode leaves the rule-based one in place
- [ ] One resubmission after a failed validation, within the Request budget
- [ ] Choice Claims are grounded or flagged and shown on the Trade Line reasons
- [ ] Both new Audit Events are recorded with the right parents; one LLM Trajectory per agent run
- [ ] The single-call tilt step, its prompt and its events are gone; nothing references them
- [ ] Request budget and concurrency are Governance settings
- [ ] Seam-1 tests with a scripted agent cover supersede, each fallback, resubmission, the budget, grounding and the audit chain
