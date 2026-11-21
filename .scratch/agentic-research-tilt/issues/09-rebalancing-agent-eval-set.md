# 09: Rebalancing Agent eval set

**What to build:** An eval set of six Portfolios, following the Assistant eval pattern: inside the bands with a material tilt; out of tolerance; a short-term-gain deferral; a Restriction; conflicting Insights; no action. Each case states the outcome properties a good run must have (for example which subjects tilt and in which direction, no sell of short-term lots, no Trade Line in a restricted Instrument, no Recommendation). CI runs the set against a scripted model to check the runner and the guardrails. A manual live script runs each case three times against the configured model and records the results in the data folder. It reports pass^3 per case and whether the ship bar is met: every run validates without fallback and matches its properties on at least five of six cases.

See spec: Testing Decisions (Seam 3).

**Blocked by:** 06, 07

**Status:** ready-for-agent

- [ ] Six eval cases with seeded inputs and stated outcome properties
- [ ] The CI run against a scripted model passes for every case
- [ ] The manual live script runs each case three times, records results in the data folder and reports pass^3 and the ship bar
- [ ] One live run is recorded and its result noted on this ticket
