# 01: Trade Line reasons survive netting

**What to build:** On today's Recommendations, every Trade Line carries its reasons, and netting keeps them. A reason is a rebalance leg (the Asset Class it moves towards target) or a Research Tilt leg (the subject and its approved Insight ids). A netted Trade Line, such as a rebalance sell partly offset by a tilt buy, shows both legs. A tilt that produced no trade, because of a Restriction, no fund to buy, or an unheld subject, is reported as "no trade" with that cause instead of being described as applied. The Recommendation read model returns the reasons, and the Recommendation panel shows them on each Trade Line.

This is the prefactor the Rebalancing Agent builds on: later tickets add tax-choice reasons and the agent's Claims to the same list.

See spec: The plan engine (reasons per Trade Line); Problem Statement.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Every Trade Line of a new Recommendation has at least one reason; rebalance legs name their Asset Class, tilt legs name their subject and Insight ids
- [ ] A netted Trade Line keeps the reasons of every leg it nets
- [ ] A tilt with no resulting trade is recorded with its cause, and the Recommendation summary no longer lists it as applied
- [ ] The Recommendation read model returns the reasons; the Recommendation panel shows them per Trade Line
- [ ] Seam-1 tests (Analysis Run through the HTTP API, scripted model, real engine) cover a rebalance-only line, a tilt-only line, a netted line and a tilt that produced no trade
