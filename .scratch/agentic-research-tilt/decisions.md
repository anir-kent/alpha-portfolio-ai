# Decisions: agentic Research Tilt and Trade Lines

Grilling log. Input: `research.md` in this folder. The repo keeps no ADRs; `/to-spec` folds these into `spec.md`.

## Round 1 (2026-11-21)

1. **LLM decides, tools compute, engine checks.** The agent owns every decision and the loop: which approved Insights to act on, at what level (Asset Class or sector), how strongly (from fixed size choices), and which trade options to try. Every number (pp, quantities, drift, Suitability results, tax impact) comes from a tool. Deterministic code validates the final proposal before anything is saved. This retires the old rule that "the engine computes every Trade Line"; the rule that "the LLM never produces a figure the engine did not compute" stays.
2. **One agent per Portfolio for both tilt and trades.** It decides the Research Tilt and chooses among trade options (account, lots, partial moves, tax trade-offs), iterating on what-if results until it submits.
3. **A Research Tilt alone can trigger a Recommendation.** A Portfolio inside its Tolerance Bands can get one when the allowed tilt is material (threshold: later round). Post-trade drift is reported against both the Target Allocation and the Tilted Target.
4. **It runs inside the Analysis Run,** once per Portfolio that is out of tolerance or has relevant approved Insights; no human in the loop until the Decision. A Copilot Function that re-runs the agent to make a new Recommendation version is a separate, later effort. Existing Copilot Functions keep reading the run's result.
5. **Realism in scope:** confidence-to-size table; rebalance destination short of target; minimum trade amount; Tax Lots with dates, a lot selector and the short-/long-term gain split; tax policy switches (allow short-term gains, short-term-gain budget); asset location for buys; a cost estimate per Trade Line. **Out:** wash-sale checks, turnover cap, loss harvesting, optimiser.

## Round 2 (2026-11-21)

6. **Sizing:** per approved Insight the agent picks skip / half / full with a reason. The engine sets the sign from the Insight's direction and the magnitude from a confidence table (low 0.5, medium 1.0, high 2.0 pp at full), nets tilts on the same subject, clips each subject to a per-Risk-Profile bound, and caps the sum of |tilt| across subjects at 2 × the bound. All numbers are settings. The agent never writes a pp figure.
7. **Trade levers (exactly five):** destination per Asset Class (full to target or partial); lot method per sell (HIFO, FIFO, long-term first); account per buy; defer a sell that realises short-term gain or breaks the short-term-gain budget; skip a Trade Line below the minimum trade amount. The engine computes all quantities. A what-if tool returns Trade Lines, drift against both targets, Suitability results, tax split, cost and turnover. Substitutes and other instruments are out of scope.
8. **Tilt-only trigger:** the agent runs for every Portfolio that is out of tolerance or holds a subject with a relevant approved Insight. Inside its bands, a Recommendation is drafted only if the largest allowed |tilt| ≥ `tilt_trigger_pp` (default 1.0); otherwise the outcome "no action" is recorded with reasons.
9. **Budget and failure:** Request budget per Portfolio (default 10). The submission is validated deterministically (bounds, `rebalance.validate`, Suitability Rules re-run). A failed validation returns its reasons once for one resubmission within budget. On budget exhaustion, an unparseable reply or a second failure: the rule-based Recommendation for an out-of-tolerance Portfolio, none for one inside its bands. The Run Step ends done with a fallback count.
10. **Per-Trade-Line reasons survive netting:** rebalance leg, tilt on a subject with Insight ids, or a tax choice; each with the agent's justification as a Claim that must be Grounded. Netted lines show both legs. The Recommendation narrative stays a separate step.
11. **Tax Lots:** the seeder makes 1–4 lots per Holding with dates over the last 3 years; holding period from the run's as-of date; Holding cost basis is the lot average; SR-07 uses the gain on the lots sold. Defaults: HIFO, short-term gains allowed, short-term-gain budget off.
12. **Name:** Rebalancing Agent (added to GLOSSARY.md).
13. **Concurrency:** agents for different Portfolios run concurrently, bounded by a setting (default 4); progress shows "n of m Portfolios".

## Round 3 (2026-11-21)

14. **Name:** Rebalancing Plan, the agent's submitted choices; it becomes a Recommendation only after validation (added to GLOSSARY.md).
15. **Placement:** the scoring transaction stays deterministic; `record_run` still drafts the rule-based Recommendation for out-of-tolerance Portfolios as the safety net. A new AI Run Step, "Rebalancing agents", runs after `record_run` and before the narratives. A validated Rebalancing Plan supersedes the rule-based Recommendation (same mechanism as a new run superseding open ones), or creates the first one for a Portfolio inside its bands. Failure leaves things as they were. Narratives run on whichever Recommendation is current.
16. **Visibility:** the agent's Insight tool returns only approved Insights on subjects the Portfolio holds; no tilting into unheld subjects in this effort. Restrictions are visible through a constraints tool and still enforced at validation.
17. **Audit Events:** `rebalancing_agent_ran` (LLM actor: Trajectory reference, outcome, Insights offered) → `rebalancing_plan_validated` (engine actor: allowed tilts, levers, rejection reasons) → the Recommendation draft event. These replace `research_tilt_proposed` / `research_tilt_applied`.
18. **Advisor view:** per-Trade-Line reasons with grounded/flagged status on the Recommendation panel and the Propose Trade Lines card; drift against Target Allocation and Tilted Target; the Suggest Research Tilt card shows per offered Insight the agent's choice, its reason and what the engine allowed; a link to the LLM Trajectory. No new Copilot Function.
19. **Testing and ship bar:** scripted fake-chat pytest for every guardrail; a live gold set of 6 Portfolios (in-band with tilt, out-of-tolerance, short-term-gain deferral, restriction, conflicting Insights, no action), each run 3 times; bar: pass^3 on at least 5 of 6, extending the `LLM_LIVE=1` eval.
20. **Regulatory frame:** neutral wording ("in the Client's best interest, given risks, costs and taxes"); no regime chosen.

## Round 4 (2026-11-21)

21. **Single-call tilt proposer removed:** the `research_tilt@v1` prompt and one-shot request go; the fallback is the rule-based Recommendation. The deterministic bounding, netting and Tilted Target logic move into the engine that validates a Rebalancing Plan. Old single-call tests are rewritten against the agent.
22. **Settings:** all new settings (confidence table, per-Risk-Profile bound, total cap, trigger, partial destination, minimum trade amount, tax switches, cost bps, Request budget, concurrency) live in `Config`, edited on the Governance page, versioned in each run's `config_json`.
23. **Defaults (illustrative):** partial destination stops within half the warn threshold of the Tilted Target; minimum trade amount $1,000; cost 2 bps ETFs/funds, 5 bps single equities, 0 cash; bound conservative 1.0, moderate 1.5, growth 2.0, aggressive 2.5 pp.
24. **No memory across runs:** each run starts from current Holdings, approved Insights and settings; past Decisions are not shown to the agent.
25. **Model:** the chat-model factory's configured model; every request captured as an LLM Exchange.
26. **Architecture docs:** the "deterministic code computes every Trade Line" rule is rewritten to "the Rebalancing Agent makes the choices; the engine computes every number and validates the plan", with the architecture test and diagram script; its own ticket.
27. **Branch:** `feature/rebalancing-agent` from `development`; main checkout, `/implement` per ticket, one commit each.
