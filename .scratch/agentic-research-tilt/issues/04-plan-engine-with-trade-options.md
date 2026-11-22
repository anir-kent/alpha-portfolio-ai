# 04: Plan engine with trade options

**What to build:** One pure evaluation produces a Recommendation's content from a Portfolio's inputs (Holdings with Tax Lots, Target Allocation, Tolerance Bands, Restrictions, accounts, the run's settings) and a set of choices: tilt sizes per Insight, destination per Asset Class (full or partial), lot method per sell, account per buy, defer, and skip. It returns the allowed tilts and Tilted Target, the Trade Lines with reasons, drift against both targets, Suitability results, realised short- and long-term gain, cost per Trade Line and in total, turnover, the approval route, and validation errors. It writes nothing.

The rule-based Recommendation is now built through this evaluation with default choices: full destination, the default lot method, buys placed by tax status (bonds to tax-advantaged first, equity to taxable), skip below the minimum trade amount, no deferral. "Partial" stops once a class is within half its warn threshold of the Tilted Target. The minimum trade amount (default $1,000) replaces the class-level de-minimis. Cost comes from bps per Instrument kind (defaults 2 bps ETFs and funds, 5 bps single equities, 0 cash). "Defer" drops or shortens a sell that would realise short-term gain when short-term gains are not allowed or the short-term-gain budget would be exceeded. The panel shows cost; the new settings are on the Governance page. The existing executable-Trade-Line checks, Suitability Rules and approval routing wrap the result unchanged.

See spec: The plan engine; Settings.

**Blocked by:** 01, 02, 03

**Status:** resolved

Note: a deferred sell that is shortened keeps a "tax choice" leg for the units left out. A skipped line leaves no Trade Line to carry one, so skips are reported in the evaluation (`skipped`, with the cause) instead. The agent tickets (05, 06) decide how these show to the Advisor.

- [x] A single pure evaluation returns all the outputs listed, for any valid set of choices, without writing anything
- [x] The rule-based Recommendation is produced through it with the default choices, and existing Recommendations keep their behaviour apart from the new defaults
- [x] Partial destination, minimum trade amount, account placement, defer and cost behave as described; skip and defer add tax-choice reasons to Trade Lines
- [x] Allow-short-term-gains, short-term-gain budget, minimum trade amount, partial destination and cost bps are Governance settings recorded in each run's config
- [x] Cost per Trade Line and in total appear on the Recommendation panel
- [x] Seam-2 tests cover the choice combinations: lot methods, deferral against the budget and the switch, partial versus full, minimum trade, account placement, cost, Tilted Target arithmetic
