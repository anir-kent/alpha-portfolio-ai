# 09: Rebalancing Agent eval set

**What to build:** An eval set of six Portfolios, following the Assistant eval pattern: inside the bands with a material tilt; out of tolerance; a short-term-gain deferral; a Restriction; conflicting Insights; no action. Each case states the outcome properties a good run must have (for example which subjects tilt and in which direction, no sell of short-term lots, no Trade Line in a restricted Instrument, no Recommendation). CI runs the set against a scripted model to check the runner and the guardrails. A manual live script runs each case three times against the configured model and records the results in the data folder. It reports pass^3 per case and whether the ship bar is met: every run validates without fallback and matches its properties on at least five of six cases.

See spec: Testing Decisions (Seam 3).

**Blocked by:** 06, 07

**Status:** ready-for-agent

- [x] Six eval cases with seeded inputs and stated outcome properties
- [x] The CI run against a scripted model passes for every case
- [x] The manual live script runs each case three times, records results in the data folder and reports pass^3 and the ship bar
- [ ] One live run is recorded and its result noted on this ticket

## Implementation notes

- `tests/fixtures/rebalancing_eval.py`: the six cases (C001 in band, C003 out of tolerance, C003 with a recent SGOV lot and short-term gains disallowed, C001 with a Restriction on XLK, C005 with two equal and opposite Real Estate Insights, C005 below the tilt trigger), the judge, the runner and the live script. `tests/test_rebalancing_eval.py` runs them against a scripted model in CI.
- Only the case's Portfolio gets the model under test; every other step answers from `DemoPipeline` and the other Portfolios' agents fail at once, so a live run costs one agent's requests.
- Run live: `uv run python -m tests.fixtures.rebalancing_eval` (writes `data/rebalancing_eval.json`).

## Live run

**Not recorded yet.** The attempt on 2026-11-22 (model `anthropic/claude-sonnet-5.5`, `rebalancing_agent@v1`) got HTTP 402 from OpenRouter on every request (the account could afford 27,965 of the 65,536 tokens requested), so all 18 runs fell back and the ship bar read "not met" for that reason alone. The results file was not kept. Top up the credits and run the script again, then note pass^3 per case and the ship bar here.

