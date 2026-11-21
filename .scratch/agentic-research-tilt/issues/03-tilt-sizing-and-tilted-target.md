# 03: Tilt sizing from confidence, and the Tilted Target

**What to build:** The LLM no longer chooses a tilt size as a number. The existing single-call Research Tilt step now returns, per offered Insight, skip / half / full with a short reason, and it is offered only approved Insights on subjects the Portfolio holds. The engine sizes each tilt: sign from the Insight's direction; magnitude from the confidence table at full (defaults low 0.5, medium 1.0, high 2.0 pp), half of that at half; tilts on the same subject netted; each subject clipped to the Risk Profile's bound (defaults conservative 1.0, moderate 1.5, growth 2.0, aggressive 2.5 pp); the sum of |tilt| capped at 2 × the bound. A neutral Insight never tilts and is recorded as a neutral view. The result is the Tilted Target, and the Recommendation panel shows drift against both the Target Allocation and the Tilted Target. The confidence table, per-Risk-Profile bound and total cap are Governance settings.

This keeps the app working while the engine changes. Ticket 05 replaces the single call with the Rebalancing Agent.

See spec: The plan engine (Tilt sizing, Levels); Settings.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] The tilt step's reply is skip / half / full with a reason per Insight; any number it returns is ignored
- [ ] Only approved Insights on held subjects are offered; a tilt on an unheld subject cannot occur
- [ ] Sizing follows the confidence table, nets per subject, clips to the per-Risk-Profile bound and to the total cap, with clipping noted
- [ ] A neutral Insight is recorded as a neutral view, not a direction conflict
- [ ] The Recommendation stores the Tilted Target; the panel shows drift against both targets
- [ ] The confidence table, per-Risk-Profile bound and total cap are editable on the Governance page and recorded in each run's config
- [ ] Seam-1 tests cover sizing, netting of conflicting Insights, both clips, neutral and unheld cases
