# 08: Copilot cards and Trajectory link

**What to build:** The Advisor sees the agent's work wherever a Recommendation is shown. The Copilot's Suggest Research Tilt card shows, per offered Insight, the agent's choice (skip, half, full), its Claim with grounded or flagged status, and the tilt the engine allowed with any clipping. The Propose Trade Lines card shows each Trade Line's reasons, drift against the Target Allocation and the Tilted Target, cost, and the gain split. Both Screen Contexts carry the same engine figures, so Copilot Answers about "why this trade" cite stored reasons and figures only. The Recommendation panel and both cards mark a rule-based fallback and link to the agent's LLM Trajectory on the Exchanges page.

See spec: API and screens.

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] The Suggest Research Tilt card shows choice, Claim status and allowed tilt per offered Insight
- [ ] The Propose Trade Lines card shows reasons, both drift columns, cost and gain split
- [ ] Screen Context figures match the cards and the Recommendation panel exactly
- [ ] The panel and cards mark fallbacks and link to the Trajectory
- [ ] Seam-1 tests check the cards' data and Screen Context figures against the stored Recommendation
