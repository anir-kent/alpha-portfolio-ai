# 02: Tax Lots on every Holding

**What to build:** Every Holding is made of Tax Lots (acquisition date, quantity, cost per unit). The seeder creates 1 to 4 lots per Holding with dates spread over the last three years, so both short- and long-term lots exist. A Holding's quantity is the sum of its lots and its cost basis the lot average. Applying Trade Lines consumes lots on sells by the default lot method (a setting, default HIFO) and creates a lot on buys, dated at the run's as-of date. Each sell reports its realised short- and long-term gain, with the holding period measured from the run's as-of date. The taxable-gain Suitability Rule uses the gain on the lots actually sold. The Recommendation panel shows the gain split per sell and in total; the default lot method is a Governance setting.

See spec: Data (Tax Lots, taxable-gain Suitability Rule); The plan engine (Lots).

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Seeded Holdings have 1 to 4 dated Tax Lots summing to their quantity, with both short- and long-term lots present across the seed
- [ ] Holding cost basis equals the lot average; existing screens show the same values as before for Holdings with one lot
- [ ] Sells consume lots by the configured method; buys create a lot at the run's as-of date
- [ ] Each sell's realised gain is split into short- and long-term; the totals appear on the Recommendation panel
- [ ] The taxable-gain Suitability Rule evaluates the gain on the lots sold
- [ ] The default lot method is editable on the Governance page and recorded in each run's config
- [ ] Seam-2 tests cover HIFO, FIFO and long-term-first on mixed lots, and the holding-period boundary (more than one year is long-term)
