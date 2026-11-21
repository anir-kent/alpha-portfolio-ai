# 06: The five trade options for the Rebalancing Agent

**What to build:** The Rebalancing Agent chooses all five trade options as well as the tilt sizes: destination per Asset Class (full or partial), lot method per sell (HIFO, FIFO, long-term first), account per buy among the Client's accounts, deferring a sell that would realise short-term gain or break the short-term-gain budget, and skipping a Trade Line below the minimum trade amount. Its what-if tool accepts these choices and returns the evaluation, so the agent can compare tries before submitting. Each tax choice adds a reason with the agent's Claim to the affected Trade Lines. Validation accepts only these five options with their allowed values; anything else is a rejection reason.

See spec: The agent (Tools); The plan engine.

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] The what-if and submit tools accept the five options and nothing else
- [ ] The agent's chosen options are reflected in the validated Recommendation's Trade Lines, gain split, cost and drift
- [ ] Tax-choice reasons with their Claims appear on the affected Trade Lines
- [ ] An unknown option or value is rejected with a reason and counts toward the one resubmission
- [ ] Seam-1 tests with a scripted agent cover each option, including a short-term-gain deferral that leaves drift, and a rejected option
