# 07: Tilt-only Recommendations for Portfolios inside their bands

**What to build:** A Portfolio inside its Tolerance Bands that holds a sector or Asset Class with a relevant approved Insight is now eligible for the Rebalancing Agent. When its validated plan's largest allowed |tilt| reaches `tilt_trigger_pp` (a setting, default 1.0), the plan creates the Portfolio's first Recommendation of the run. Below the trigger, or when the agent skips every Insight, the outcome is "no action": no Recommendation, with the agent's reasons recorded on `rebalancing_agent_ran`. If the agent fails for an in-band Portfolio, there is no Recommendation, and the failure counts as a fallback.

See spec: Shape and placement; The plan engine (Trigger).

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] Eligibility includes in-band Portfolios that hold a subject with a relevant approved Insight, and only those
- [ ] At or above the trigger, a validated plan creates a Recommendation; below it, the outcome is "no action" with reasons, audited, and no Recommendation
- [ ] A failing agent for an in-band Portfolio produces no Recommendation and is counted as a fallback
- [ ] The trigger is a Governance setting recorded in each run's config
- [ ] Seam-1 tests cover above the trigger, below the trigger, all-skipped and failure for in-band Portfolios
