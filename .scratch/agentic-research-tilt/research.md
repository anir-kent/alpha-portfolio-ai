# Research: an agentic Research Tilt and Trade Line generator

Researched 2026-11-21 for the design interview on redesigning Research Tilt and Trade Line generation as an LLM tool loop. Vocabulary follows `GLOSSARY.md`. Every claim cites a URL. A claim checked only against a search-result excerpt or a secondary summary, not against the primary page, is marked **UNVERIFIED** or **(secondary)**.

**Question.** How do real wealth platforms turn research views into tilts and trades, including tax-aware and suitability-constrained rebalancing? And how should a hand-built LangGraph tool loop be designed so an LLM can drive that process safely, traceably and testably in this POC?

## Summary for the design interview

1. **Today a Research Tilt can never cause a trade on its own.** `rebalance.plan` returns no Trade Lines unless some Asset Class is already in `breach` of its Tolerance Band (`app/rebalance.py:31-34`, used by `recommendations.draft`, `app/recommendations.py:194-196`). A tilt only changes *where* a breached Portfolio is rebalanced *to*. In real platforms a tactical view changes the **target**, and the drift check then runs against the tilted target. This is the biggest gap between the POC and practice, and it decides what the agent is allowed to trigger.
2. **Industry practice is "strategic policy + bounded tactical deviation", with small bounds.** CFA Institute treats TAA as short-term deviations from the SAA policy portfolio, judged against it and constrained by pre-set ranges ([CFA 2025](https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2025/asset-allocation-with-real-world-constraints)). Published examples: CalPERS sets policy ranges of ±2 to ±5 pp per asset class and a 1.5% tracking-error budget for active allocation ([CalPERS LRS policy](https://CalPERS.ca.gov/docs/policy-lrs-fund.pdf)). BlackRock model portfolios run equity overweights of about 1 to 3 pp (secondary). The current ±2 pp per subject is in the realistic range.
3. **Conviction maps to size through a formula, not through the model's judgement.** The Grinold rule (alpha ≈ IC × volatility × score) and Idzorek's 0–100% confidence in Black-Litterman both turn a confidence level into a position size mechanically ([CFA appendix](https://www.cfainstitute.org/-/media/documents/support/programs/cfa/technical-append-to-analysis-of-active-portfolio-mgmt.pdf); [Idzorek](https://www.cis.upenn.edu/~mkearns/finread/idzorek.pdf), UNVERIFIED: not opened). The POC already stores Insight `confidence` (low/medium/high) but the engine ignores it; the LLM picks `tilt_pp` freely. A deterministic `confidence → max pp` table is the cheapest realism gain.
4. **Threshold rebalancing, moving to a destination short of target, is the evidence-backed default.** Vanguard's 2024 paper recommends a 200 bps trigger with a 175 bps destination: this gives the lowest transaction cost per rebalance and keeps drift to about 2% ([Vanguard, The Rebalancing Edge](https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf)). Leland shows that, with proportional costs, the optimal policy trades only to the edge of a no-trade region ([Leland 1999](https://escholarship.org/content/qt0fw6k0hm/qt0fw6k0hm.pdf?t=krnd5c)). The POC rebalances fully to target. A `destination` setting is a small change to `plan`.
5. **Tax-aware rebalancing needs lots, and the POC has none.** A Holding has one averaged `cost_basis_per_unit` (`app/db.py:110-117`). The rules: the IRS default for unidentified shares is first-in, first-out; specific identification requires telling the broker at the time of sale ([IRS Pub 550](https://www.irs.gov/publications/p550)); holding more than one year makes a gain long-term ([Topic 409](https://www.irs.gov/taxtopics/tc409)); a loss is disallowed if substantially identical securities are bought within 30 days before or after the sale, including in an IRA or by a spouse ([Pub 550, Wash Sales](https://www.irs.gov/publications/p550)). Without lots, HIFO selection, short-/long-term splitting and wash-sale checks cannot be done.
6. **Platforms expose tax behaviour as policy switches, not optimisation.** Orion Eclipse has "allow short-term gains" (allow / full-position disallow / tax-lot disallow) and "allow wash sales" preferences, plus trade-to-target vs. trade-to-tolerance (UNVERIFIED: release notes seen only in search excerpts; the site blocked fetching). Betterment uses cash flows first, a 3% drift tolerance for ETF portfolios and TaxMin lot selection ([Betterment](https://betterment.com/help/portfolio-rebalancing-methods)). For the POC this suggests a few config flags plus a deterministic lot selector.
7. **Under the rules the platform's output is a "recommendation", and the agent only prepares it.** Reg BI's Care Obligation requires a reasonable basis that the recommendation is in the customer's best interest given risks, rewards and **costs**. It also says a *series* of transactions must not be excessive ([17 CFR 240.15l-1](https://www.ecfr.gov/current/title-17/section-240.15l-1)). FINRA 2111 lists the investment-profile factors, **tax status** among them, and gives turnover and cost-equity as excessiveness factors ([FINRA 2111](https://www.finra.org/rules-guidance/rulebooks/finra-rules/2111)). The existing Suitability Rules and the turnover/committee thresholds cover part of this. Costs and taxes are the uncovered part.
8. **Regulators say existing rules apply to AI. For agents they ask for human-in-the-loop, action logging and limits on what agents can do.** See [FINRA RN 24-09](https://www.finra.org/rules-guidance/notices/24-09) and FINRA's 2026 Oversight Report (agent section, secondary). The SEC withdrew its predictive-data-analytics conflicts proposal on 2025-06-12 ([secondary](https://www.proskauer.com/alert/sec-withdraws-fourteen-rule-proposals)), so no AI-specific SEC rule applies. The design already matches this: advisor approval, nothing executed, Audit Events.
9. **The one guardrail principle that matters: the model chooses, tools compute.** PAL shows LLMs make arithmetic errors even when their decomposition is right, and moving the computation into code fixes that ([PAL](https://arxiv.org/abs/2211.10435)). Anthropic advises "poka-yoke your tools", ground truth from the environment at each step, and stopping conditions ([Anthropic](https://www.anthropic.com/engineering/building-effective-agents)). In the agent, every pp, quantity, tax figure and rule outcome should come from a tool. The model's own output should be choices from bounded sets plus prose.
10. **LangGraph supports all of this without prebuilt helpers.** The documented hand-built loop is model node → conditional edge → tool node → back ([workflows-agents](https://docs.langchain.com/oss/python/langgraph/workflows-agents)). `interrupt()` plus a checkpointer gives approval gates. The node re-runs from the start on resume, so writes before an interrupt must be idempotent ([interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)). `RemainingSteps` lets the graph route to a fallback before `GraphRecursionError` ([control flow](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)). The Copilot graph (`app/assistant_agent.py`) already uses every one of these patterns except `RemainingSteps`.
11. **Validate-then-commit is the shape to use.** Let the agent iterate on *what-if* tools that never write anything (`evaluate_trades`, `check_suitability`). Then run one deterministic validator over the final structured proposal (`rebalance.validate` + Suitability Rules + tilt bounds). Persist the result only after that. If the agent fails, fall back to today's rule-based Recommendation, as `research_tilt.assess` already does.
12. **Evaluate trajectories with plain pytest over the recorded Trajectory.** agentevals' strict / unordered / subset / superset tool-call matching is the documented approach ([LangSmith trajectory evals](https://docs.langchain.com/langsmith/trajectory-evals)). For reliability, τ-bench's pass^k (all k runs succeed) shows that even strong agents are inconsistent, with pass^8 below 25% ([τ-bench](https://arxiv.org/abs/2406.12045)). Grade the **final state** (the Trade Lines and allowed tilts) against gold outcomes, not just the tool sequence.

## Current logic (as found in code)

- **Proposal** (`research_tilt.assess`/`_request`, `app/research_tilt.py:86-186`, prompt `research_tilt@v1` in `app/prompts.py:75-91`). One structured-output call. The input is the Portfolio's look-through exposure by Asset Class and by sector, plus the *approved* Insights (id, subject, direction, confidence, passage). The output is `{"tilts":[{insight_id, impact, tilt_pp}]}`.
- **Engine half** (`evaluate`, `app/research_tilt.py:114-162`):
  - drops unknown or duplicate Insight ids;
  - ignores a tilt whose sign contradicts the Insight's direction;
  - sums the tilts per subject and clips the sum to ±`tilt_bound_pp` (default 2.0, `app/config_service.py:83`).
  - `confidence` is shown to the model but never used by the engine.
- **Asset-Class tilts** shift the targets. The other classes absorb the shift pro rata, and stacked tilts are scaled back so that no class moves more than the bound (`tilted_targets`, `app/research_tilt.py:189-206`).
- **Sector tilts** are switches inside equity, SPY ↔ sector ETF in the same account, sized as pp × Portfolio value. They are limited to what is held and skipped for restricted sectors or instruments (`rebalance.sector_sleeve`, `app/rebalance.py:101-147`).
- **Trade Lines** (`rebalance.plan`, `app/rebalance.py:35-59`):
  - only when some class is in `breach`;
  - every class more than 0.5 pp from target moves all the way to target;
  - sells are pro rata to the market value of the holdings;
  - buys go pro rata across the class's existing non-restricted funds, or to the class's default fund (SPY/AGG/SGOV), preferring a tax-advantaged account;
  - quantities are whole units, rounded down;
  - opposite sides net per (account, symbol) (`merge`).
- **Checks that already exist:**
  - `rebalance.validate`: known instrument and account, positive quantity, no duplicates, no overselling.
  - Suitability Rules SR-01..SR-07 on the post-trade Holdings (`app/suitability.py`): equity max, single position, sector concentration with look-through, cash floor and liquidity, Restrictions, horizon, and a taxable-gain *warning* that is not lot-aware.
  - Approval routing (`app/approvals.py`): a rule breach goes to Compliance; turnover ≥ 15% or any Trade Line ≥ 10% of the Portfolio goes to committee.
- **Audit:** `research_tilt_proposed` (LLM actor, with the Exchange ref) is followed by `research_tilt_applied` (engine actor, allowed and dropped tilts), with the Insight approval events as parents (`audit_assessment`, `app/research_tilt.py:252-282`).
- **What the data does not hold:** tax lots or acquisition dates, transaction costs, a cash-buffer target separate from the SR-04 floor, minimum trade size, substitute or alternate funds, and wash-sale history.

## Part A: domain practice

### A1. How research views become tilts

- **Strategic vs. tactical.** The Strategic Asset Allocation (SAA, "policy portfolio") is the long-run set of asset-class weights. Tactical Asset Allocation (TAA) allows short-term deviations from it that are expected to improve risk-adjusted return. Success is judged against the SAA, for example by the information ratio, and TAA adds trading and tax costs and can concentrate risk ([CFA Institute, Asset Allocation with Real-World Constraints, 2025](https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2025/asset-allocation-with-real-world-constraints); excerpt only). TAA is a source of tracking risk with the SAA as benchmark ([CFA Enterprising Investor](https://rpc.cfainstitute.org/blogs/enterprising-investor/2022/tactical-asset-allocation-the-flexibility-advantage), secondary). In this POC the Target Allocation plays the SAA role, and the Research Tilt is the TAA overlay.
- **Bounds in practice:**
  - **Policy ranges per asset class.** CalPERS's LRS fund (effective 2022-10-01) lists Global Equity 18% ±5% and Fixed Income 45% ±5%. An older CERBT table has REITs at 8% ±2% ([CalPERS LRS policy](https://CalPERS.ca.gov/docs/policy-lrs-fund.pdf); CERBT figure from search excerpt, UNVERIFIED).
  - **A tracking-error budget for active allocation.** CalPERS: "managed within a target forecast annual tracking error of 1.5%" (search excerpt of [CalPERS Total Fund Investment Policy](https://www.calpers.ca.gov/documents/total-fund-investment-policy/download), UNVERIFIED).
  - **Model-portfolio overweights.** BlackRock's Target Allocation models were reported at an equity overweight of 1% → 3% in November 2026, and its Global Allocation models are described as its "most tactical" ([Advisor Perspectives](https://www.advisorperspectives.com/articles/2026/11/16/blackrock-shifts-ai-bets-equity-risk-new-model-shakeup), secondary; reports conflict on 1% vs 3%).
  - **Some providers apply no tactical tilts at all.** Envestnet PMC's portfolios "generally do not implement tactical biases" (Envestnet methodology guide, search excerpt, UNVERIFIED). Morningstar notes that most model providers *do* offer tactical recommendations ([Morningstar, A Framework for Evaluating Model Portfolios](https://www.morningstar.com/content/dam/marketing/shared/research/foundational/A-Framework-for-Evaluating-Model-Portfolios.pdf), excerpt).
  - **No primary source found for a standard numeric tilt cap.** Bounds are a governance choice per firm. That argues for keeping `tilt_bound_pp` configurable, per Risk Profile if anything.
- **Conviction → size:**
  - Grinold's rule scales forecasts by the expected information coefficient (IC) times an asset score, and the fundamental law ties breadth and IC to the information ratio ([CFA technical appendix](https://www.cfainstitute.org/-/media/documents/support/programs/cfa/technical-append-to-analysis-of-active-portfolio-mgmt.pdf), excerpt).
  - Idzorek's Black-Litterman extension uses a user-specified 0–100% confidence per view to set how far weights move toward the view ([Idzorek](https://www.cis.upenn.edu/~mkearns/finread/idzorek.pdf), UNVERIFIED: not opened).
  - Either way the mapping is mechanical and auditable. For a POC, a lookup table is a defensible simplification, for example low 0.5 / medium 1.0 / high 2.0 pp maximum, scaled by exposure. The numbers are illustrative, not sourced.
- **Level of the tilt:**
  - asset class: shifts the SAA weight;
  - sector or region: a switch inside the class, as the POC already does;
  - security: rarely taken from house research in advisor platforms; usually reserved for direct indexing or SMAs.
  - The POC's two levels match what model-portfolio platforms expose. This is an inference from the sources above; no source states it outright.

### A2. Turning target changes into trades

- **Triggers.** Calendar, threshold, or both combined. Vanguard describes all three and suggests annual review for many investors ([Vanguard, rebalancing your portfolio](https://investor.vanguard.com/investor-resources-education/portfolio-management/rebalancing-your-portfolio)).
  - Vanguard's institutional research finds threshold rebalancing beats monthly or quarterly calendar rebalancing on cost and on drift control. It gives 15–22 bps a year in accumulation and 22–25 bps in decumulation versus monthly ([Vanguard 2024](https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf)).
  - Betterment's default drift tolerance is 3% for ETF portfolios and 5% with mutual funds, with drift defined as half the sum of absolute deviations ([Betterment](https://betterment.com/help/portfolio-rebalancing-methods)). That is the same definition as the glossary's Portfolio Drift.
- **To target vs. to band edge:**
  - Vanguard: "rebalanced back to a set destination point, which could be the target allocation itself or a point between the target and the threshold". With 200/175 on a 60/40 portfolio, a breach at 62% equity rebalances to 61.75% ([Vanguard 2024](https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf)).
  - Leland: with proportional costs, the optimal policy has a no-trade region and trades only to its boundary. Periodic rebalancing to target is not optimal ([Leland 1999](https://escholarship.org/content/qt0fw6k0hm/qt0fw6k0hm.pdf?t=krnd5c); [Leland 1996](https://econwpa.ub.uni-muenchen.de/econ-wp/fin/papers/9610/9610004.pdf); search excerpts).
  - Orion Eclipse added "trade to the model tolerance, or a range within your tolerance band" next to trade-to-target (UNVERIFIED).
- **Minimum trade size and lot rounding.** Eclipse has per-security "Min Trade amount" and "Min Initial Buy Amount" (UNVERIFIED). Tamarac prevents a trade that does not meet the greater of its minimums ([Tamarac help](https://help.tamaracinc.com/help/content/tamarac_trading/rebalances_and_trades/start_a_rebalance/min-max_rebalance.htm), excerpt). The POC's 0.5 pp de-minimis per class is a coarse version of this. It rounds whole units down and does not support fractional shares (Betterment does).
- **Cash.** Betterment brings a cash allocation back to target before investing and uses cash flows before selling ([Betterment](https://betterment.com/help/portfolio-rebalancing-methods)). Eclipse has a minimum cash threshold and cash set-asides (UNVERIFIED). In the POC cash is just an Asset Class with a default fund (SGOV). SR-04 checks the cash floor only after the trades.
- **Turnover limits.** FINRA's quantitative suitability names turnover rate and the cost-equity ratio as excessiveness factors ([FINRA 2111 .05(c)](https://www.finra.org/rules-guidance/rulebooks/finra-rules/2111)). The POC routes turnover ≥ 15% to committee but does not cap it.
- **Household / asset location:**
  - Vanguard estimates asset location adds about 0.05–0.30% a year in after-tax return. The rule of thumb: taxable bonds go in tax-advantaged accounts first, equities in taxable accounts. The benefit is largest with a Roth alongside traditional and taxable accounts ([Vanguard research summary](https://corporate.vanguard.com/content/corporatesite/us/en/corp/articles/how-asset-location-can-boost-after-tax-returns.html); [Vanguard investor article](https://investor.vanguard.com/investor-resources-education/article/asset-location-can-lead-to-lower-taxes)).
  - Orion's household trading changes rebalance logic based on tax sensitivity ([Orion blog](https://orionadvisortech.com/blog/household-trading-orion-eclipse/amp/), UNVERIFIED).
  - The POC already has a per-account `tax_status` and prefers a tax-advantaged account for a new default-fund buy. That is the start of asset location.
- **Substitutes and restricted lists:**
  - Betterment's "security groups" hold a primary ticker plus secondary or tertiary tickers to avoid wash sales ([Betterment rebalancing disclosure](https://www.betterment.com/legal/auto-adjust-disclosure), excerpt).
  - Wealthfront picks alternates that track a *different* index but correlate highly with the primary (for example ITOT for US stocks) ([Wealthfront TLH white paper](https://research.wealthfront.com/whitepapers/tax-loss-harvesting/), excerpt).
  - The POC has Client Restrictions (instrument or sector) but no substitute map.

### A3. Tax-aware rebalancing

All from primary IRS text unless marked otherwise.

- **Holding period.** More than one year is long-term; one year or less is short-term. Counting starts the day after acquisition ([Pub 550](https://www.irs.gov/publications/p550); [Topic 409](https://www.irs.gov/taxtopics/tc409)). Net capital loss deductible against income is capped at $3,000 a year ($1,500 married filing separately), and the rest carries forward ([Topic 409](https://www.irs.gov/taxtopics/tc409)).
- **Lot identification.**
  - If shares cannot be adequately identified, "the basis of the securities you sell is the basis of the securities you acquired first" (FIFO).
  - Average basis is allowed only for certain mutual fund shares.
  - For shares held at a broker, adequate identification means telling the broker which shares at the time of sale and getting written confirmation ([Pub 550, Identification not possible / Broker holds stock](https://www.irs.gov/publications/p550)).
  - HIFO, minimum-tax and similar methods are broker or platform policies on top of specific identification. They are not IRS terms (inference).
- **Wash sale.**
  - A loss is not deductible if, within 30 days before or after the sale, you buy substantially identical stock or securities. This includes acquiring options to buy them, acquiring them for your IRA or Roth IRA, and purchases by a spouse or a controlled corporation.
  - The disallowed loss is added to the basis of the new shares, and their holding period includes that of the shares sold.
  - "Substantially identical" depends on the facts and circumstances; one corporation's stock is ordinarily not substantially identical to another's ([Pub 550, Wash Sales](https://www.irs.gov/publications/p550)).
  - Whether two ETFs on the same index are substantially identical is not settled by the IRS text. Platforms avoid the question by switching to a different index ([Wealthfront](https://research.wealthfront.com/whitepapers/tax-loss-harvesting/), excerpt).
- **Tax budgets and harvesting while tilting:**
  - Platforms frame this as a constraint: Eclipse's short-term-gain and wash-sale switches (UNVERIFIED); Betterment puts loss harvests ahead of proactive rebalancing and shows a "Tax Impact Preview" before a goal change ([Betterment](https://betterment.com/help/portfolio-rebalancing-methods)).
  - Research shows the trade-off clearly: a tighter tracking-error limit leaves less room to harvest, and more frequent harvesting raises turnover. One MSCI study saw annual turnover rise from 14% to 23% ([MSCI](https://www.msci.com/research-and-insights/quick-take/drawdowns-can-have-a-silver-lining-for-your-taxes), excerpt; [AQR, Tax Benefits of Direct Indexing](https://www.aqr.com:443/-/media/AQR/Documents/Journal-Articles/AQR-The-Tax-Benefits-of-Direct-Indexing.pdf?sc_lang=en), excerpt).
  - No primary source was found that defines a standard "tax budget" mechanism. Treat it as a design choice: for example, a cap on realised net short-term gain per Recommendation.

### A4. Suitability and compliance

- **Reg BI (broker-dealers, retail).** The Care Obligation requires reasonable diligence, care and skill to:
  - understand the potential risks, rewards and costs, and have a reasonable basis that the recommendation could be in the best interest of at least some retail customers;
  - have a reasonable basis that it is in the best interest of *this* customer, given their investment profile and those risks, rewards and costs;
  - have a reasonable basis that a *series* of recommended transactions is not excessive taken together ([17 CFR 240.15l-1(a)(2)(ii)](https://www.ecfr.gov/current/title-17/section-240.15l-1)).
  - The adopting release discusses "reasonably available alternatives" and costs ([Release 34-86031](https://www.SEC.gov/rules/final/2019/34-86031.pdf); [Federal Register](https://www.govinfo.gov/content/pkg/FR-2019-07-12/html/2019-12164.htm); not opened, UNVERIFIED for exact wording).
- **FINRA 2111.** Reasonable-basis, customer-specific and quantitative obligations. The investment profile includes age, other investments, financial situation, **tax status**, objectives, experience, time horizon, liquidity needs and risk tolerance. The rule does not apply to recommendations covered by Reg BI ([FINRA 2111](https://www.finra.org/rules-guidance/rulebooks/finra-rules/2111)).
- **Investment advisers (RIAs)** owe a fiduciary duty of care and loyalty under Advisers Act §206. Care includes best-interest advice, best execution, and monitoring over the relationship; the duty cannot be waived ([SEC IA-5248](https://www.sec.gov/rules-regulations/2019/06/ia-5248); summary from search excerpt). Which regime applies depends on whether the platform's Advisor is a BD rep or an IAR. That is an open question below.
- **Automated or algorithmic advice.** SEC staff's 2017 robo-adviser guidance covers disclosure (explain the algorithm, its assumptions, limits and override), suitability (questionnaire design, handling inconsistent answers) and compliance (testing and monitoring of algorithms) ([SEC IM Guidance 2017-02](https://www.sec.gov/investment/im-guidance-2017-02.pdf); [press release](https://www.sec.gov/newsroom/press-releases/2017-52); the PDF could not be fetched, so content is from summaries, secondary). It applies to digital tools that traditional advisers use as well.
- **Generative AI.**
  - FINRA RN 24-09: FINRA's rules are "technology neutral" and continue to apply. Gen AI in supervision needs governance covering "model risk management, data privacy and integrity, reliability and accuracy". Firms should evaluate tools before deploying them ([FINRA 24-09](https://www.finra.org/rules-guidance/notices/24-09)).
  - FINRA's 2026 Oversight Report singles out AI agents. The risks: acting without human validation, and going beyond intended authority. The suggested controls: human-in-the-loop, logging agent actions, and guardrails that limit agent actions ([Mayer Brown summary](https://www.mayerbrown.com/-/media/files/perspectives-events/publications/2025/12/finra-2026-regulatory-oversight-report.pdf%3Frev=-1); [Debevoise](https://www.debevoise.com/insights/publications/2025/12/finras-2026-regulatory-oversight-report-continued); secondary).
  - The SEC's 2023 predictive-data-analytics proposal was withdrawn on 2025-06-12 ([Proskauer](https://www.proskauer.com/alert/sec-withdraws-fourteen-rule-proposals), secondary).
- **Advisor-approved recommendation vs. automated execution.**
  - When a human approves, the Advisor makes the recommendation. The platform must make it *defensible*: profile data, costs, alternatives, rationale and the record.
  - Automated execution (robo) brings in the 2017 guidance on algorithm testing, disclosure and override. It would also bring quantitative-suitability exposure for *patterns* of agent-generated trades.
  - The glossary's "never executes trades" keeps the POC in the first category. That is why the human Decision and the Audit Event chain are the key compliance artefacts. This is an inference from the sources above.

### A5. What the POC could implement, ranked by realism gained per effort

| # | Feature | Realism gained | Effort | Notes |
|---|---|---|---|---|
| 1 | Tilt changes the target the drift check runs against, so a tilt can trigger trades within a cap | High (fixes the biggest gap) | Low | Change in `recommendations.draft`/`plan`; needs a rule for when a tilt-only rebalance is allowed (e.g. tilt ≥ band warn) |
| 2 | Confidence → max-pp table, per Risk Profile | High | Low | Engine-side, in `evaluate`; the LLM stops choosing magnitudes |
| 3 | Destination short of target (Vanguard 200/175 style) | Medium | Low | One parameter in `plan` |
| 4 | Minimum trade amount, replacing the class-level 0.5 pp de-minimis | Medium | Low | Per-instrument or global setting |
| 5 | Tax lots (acquired date, quantity, cost) + deterministic lot selector (HIFO / FIFO / long-term-first) + short/long gain split per Trade Line | High | Medium | New `LotRow`; seeder must create lots; `apply` must consume lots; SR-07 becomes lot-aware |
| 6 | Tax budget (cap on realised short-term gain) + "allow short-term gains" switch | Medium | Low once #5 exists | A Suitability-style rule, or a constraint in the selector |
| 7 | Wash-sale check on a 30-day window, plus a substitute map (SPY↔IVV/VOO style, different index for loss sales) | Medium | Medium | Needs a trade/lot history with dates; buys in a tax-advantaged account also count |
| 8 | Asset location for buys (bonds to tax-advantaged, equity to taxable) | Medium | Low | Already half there in `_buys` |
| 9 | Cost estimate per Trade Line (spread/commission bps) + cost-equity figure | Medium (Reg BI "costs") | Low | Static bps per Instrument kind |
| 10 | Turnover cap, as opposed to committee routing | Low–Medium | Low | Scale trades back to the cap |
| 11 | Loss harvesting while tilting | Medium | High | Depends on #5 and #7; probably out of scope |
| 12 | Optimiser (tracking error + tax + cost objective) | High | High | Replaces the heuristic; out of scope for a POC |

## Part B: agent design

### B1. Hand-built LangGraph tool loops

- **Canonical shape.** A `StateGraph(MessagesState)` with an `llm_call` node (`model.bind_tools(tools)`), a `tool_node` that runs each `tool_calls` entry and returns `ToolMessage`s, `add_conditional_edges("llm_call", should_continue, ["tool_node", END])`, and `tool_node → llm_call` ([LangGraph, Workflows and agents](https://docs.langchain.com/oss/python/langgraph/workflows-agents); [Quickstart](https://docs.langchain.com/oss/python/langgraph/quickstart)). The quickstart also keeps an `llm_calls` counter in state, the same idea as the Copilot's `request_count` Request budget.
- **Workflow vs. agent.** "Workflows are systems where LLMs and tools are orchestrated through predefined code paths. Agents … dynamically direct their own processes and tool usage". Agents cost more and can compound errors, so test them in sandboxed environments with guardrails ([Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)). A middle option: a fixed workflow whose one step is a small, bounded agent loop. For example: gather (deterministic) → propose (agent loop with what-if tools) → validate (deterministic) → commit.
- **Recursion limit.**
  - `recursion_limit` caps super-steps per run and raises `GraphRecursionError`. The default is 10,007 from 1.1.4 on, and it is passed as a top-level config key ([Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)).
  - The `RemainingSteps` managed value lets a conditional edge route to a fallback node before the limit is hit. This is the proactive alternative to catching the error ([Control flow](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)).
  - The Copilot instead uses its own `request_count` budget edge, with `recursion_limit` as a backstop (`app/assistant_agent.py:1040-1050, 1125`). Either works.
- **Interrupts for approval.**
  - `interrupt(payload)` pauses the run. A checkpointer and a `thread_id` are required, and `Command(resume=value)` continues it ([Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts); [Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)).
  - On resume the *whole node re-runs from the start*. Do not create records before `interrupt`, and use upserts or idempotency keys instead. The docs' own bad example is an audit-log insert placed before the interrupt ([Interrupts, rules](https://docs.langchain.com/oss/python/langgraph/interrupts)).
  - The documented approve/edit pattern lets the human edit the arguments in the resume value. That matters for "modify" Decisions.
- **Checkpoints as history.** `get_state_history(config)` returns every `StateSnapshot`, newest first, with `metadata.writes` per step. Replay re-runs the nodes after a checkpoint, including LLM calls, so the results can differ ([Time travel](https://docs.langchain.com/oss/python/langgraph/use-time-travel)). Checkpoints are therefore a debugging aid, *not* an audit record. The Copilot deletes its checkpoint when a turn ends. The record of truth should stay as Exchanges plus Audit Events.

### B2. Guardrails for agents that propose financial actions

| Pattern | Source | What it means here |
|---|---|---|
| Tools compute every number | [PAL](https://arxiv.org/abs/2211.10435): LLMs make arithmetic errors even with a correct decomposition, and moving the computation into code fixes that | The model never writes pp, quantities, amounts or tax figures that end up in the result. It picks Insight ids, subjects, a direction and a confidence-bucket choice, and the tools return the numbers. The Grounded check already enforces this for prose. |
| Bounded action space | [Anthropic](https://www.anthropic.com/engineering/building-effective-agents): "Poka-yoke your tools. Change the arguments so that it is harder to make mistakes." | Tool arguments are enums or ids, not free floats. For example `propose_tilt(insight_id, size: "none" \| "small" \| "full")`, with the engine mapping size to pp. |
| Ground truth each step | Anthropic: agents need "ground truth" from the environment at each step | `evaluate_trades` returns post-trade drift, Suitability results, turnover and tax impact, so the model reacts to real figures |
| Validate-then-commit | Two-phase design; tool guardrails in [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/guardrails/) run before or after a tool and can block it or trip a wire (excerpt) | What-if tools never write anything. A single `submit_proposal` is validated deterministically (signs, bounds, `rebalance.validate`, Suitability Rules), and only a passing proposal is persisted |
| Post-hoc deterministic validator | The current `evaluate` + `validate`, and the Copilot's `validate` node | Keep it outside the model's control. On failure, either send the model the reasons once (as Self-correction does) or fall back |
| Budgets | Anthropic stopping conditions; LangGraph `recursion_limit` / `RemainingSteps` | Reuse the Request budget idea per tilt run (e.g. 6–10 requests). On exhaustion, fall back to the rule-based Recommendation |
| Fallback on failure | Current `research_tilt.assess` returns `status="failed"` and the plain Recommendation is drafted | Keep it: the agent is an enhancement, never a dependency of an Analysis Run |
| Structured final output | Current pipeline uses `with_structured_output(..., method="json_schema")` (`app/llm_graph.py:48`) | The final step is a schema-bound `submit_proposal` tool call or structured reply, not prose that gets parsed |
| Human approval for writes | FINRA 2026 agents section (secondary); LangGraph interrupts | A Recommendation is still pending advisor approval. In-loop interrupts are only needed if the agent is run from the Copilot |

### B3. Explainability, audit and evaluation

- **Per-call record.** The Exchange row already holds messages, raw reply, model, prompt version and Graph Node. A Trajectory lists the Exchanges plus the lookups between them, as defined in `GLOSSARY.md`. For tool calls, record name, arguments, a result digest and the call id; the Copilot's `TrajectoryStep` does this. Anchor the trajectory in a `research_tilt_proposed` Audit Event.
- **Trade Line lineage.** For each Trade Line, store its *cause*: a rebalance-to-target leg, a tilt on subject X with Insight ids, a lot selection, or a substitute. Do this at the engine level so lineage does not depend on reading the model's messages. Today `merge` nets the legs together and loses which leg each line came from. Keeping a `reasons: [{kind, insight_ids, tool_call_id}]` list per line, before netting, is what makes "every Trade Line traces to Insight(s)" true. This is a design inference, not sourced.
- **Regulatory angle.** FINRA expects logging of agent actions (2026 report, secondary). Reg BI's Care Obligation and the 2017 robo guidance both assume the firm can show why a recommendation suits a client. The Audit Event chain plus per-line reasons covers both.
- **Trajectory evaluation:**
  - agentevals offers `create_trajectory_match_evaluator(trajectory_match_mode="strict"|"unordered"|"subset"|"superset")`, plus LLM-as-judge trajectory evaluators. By default, tool calls match only on the same tool with the same arguments ([LangSmith trajectory evals](https://docs.langchain.com/langsmith/trajectory-evals); [agentevals](https://github.com/langchain-ai/agentevals)).
  - For this POC, "subset" fits a write-like rule: never call a tool outside the allowed set. "Superset" fits a must-check rule: `check_suitability` was called before `submit_proposal`.
  - τ-bench grades the **final database state** against a goal state and reports pass^k for consistency ([τ-bench](https://arxiv.org/abs/2406.12045)). Applied here: scripted `FakeChatModel` trajectories in pytest check the guardrails. A small live set of Portfolios plus approved Insights with gold allowed tilts and Trade Line properties, run k times, measures consistency. The repo's `LLM_LIVE=1` smoke tests are the place for it.

## Options for this POC

Candidate tools for the agent loop. Every one is deterministic and read-only unless marked. **Has** marks what the current code already provides.

| Tool | Returns | Exists today |
|---|---|---|
| `get_exposure(client_id)` | Asset-Class and look-through sector weights, targets, drift, bands | **Has**: `research_tilt.exposures`, `compute_drift`, Copilot `explain_drift` |
| `get_insights(subject?)` | Approved Insights only, with direction, confidence and citation | **Has**: `reports.approved_insights`, Copilot `list_approved_insights` |
| `get_client_constraints(client_id)` | Risk Profile, horizon, liquidity, Restrictions, account tax status, tilt bound, confidence→pp table | Partly: `recommendations.client_inputs` |
| `size_tilt(insight_id, size_bucket)` | Engine pp for that Insight (sign from direction, magnitude from confidence and bound) | No: new, replaces the model choosing `tilt_pp` |
| `evaluate_trades(tilts)` (what-if) | Proposed Trade Lines, post-trade drift, Suitability results, turnover, approval route, and, with lots, realised short/long gain | Mostly: `recommendations.draft` logic + `evaluate_lines`, minus persistence |
| `check_suitability(lines)` | SR-01..SR-07 results | **Has**: `suitability.evaluate`, Copilot `check_suitability` |
| `select_lots(account, symbol, qty, method)` | Lots consumed, gain split, wash-sale flag | No: needs lots |
| `find_substitute(symbol, reason)` | Allowed alternate from a fixed map | No |
| `submit_proposal(tilts, rationale_claims)` (terminal) | Validated outcome, or the reasons for rejection | Partly: `evaluate` + `rebalance.validate` |

**Guardrails to decide on:**

- an enum or size-bucket argument instead of a float `tilt_pp`;
- the engine re-runs every figure at submit time, ignoring anything the model "remembers";
- a Request budget per proposal, with fallback to the rule-based Recommendation;
- no write tools inside the loop; the Recommendation is persisted by the caller after validation;
- the Suitability Rules and approval routing are unchanged and never see the model;
- per-Trade-Line reasons kept through `merge`.

**Two shapes to choose between:**

- **(a) Fixed workflow with one bounded agent step.** Gather → agent loop over `size_tilt`/`evaluate_trades`/`check_suitability` → `submit_proposal` → deterministic validate → persist. Predictable and easy to test, and closest to today's ADR-0001 stance ("the LLM proposes, the engine disposes").
- **(b) Free agent over all the tools,** including a choice of which Portfolios to tilt. More "agentic", but harder to bound and to evaluate, and it raises the FINRA agent-autonomy questions.

## Open questions for the grilling

1. **Trigger:** may a Research Tilt alone cause a Recommendation for a Portfolio inside its Tolerance Bands? If so, above what threshold (e.g. allowed tilt ≥ band `warn`)? And is drift then measured against the tilted target or the real one? Today post-trade drift uses the real target.
2. **Sizing:** who owns the magnitude, the LLM (bounded float) or the engine (confidence table)? If the engine, what does the agent actually decide? Which Insights apply, net conflicts between Insights, and order of priority?
3. **Bound:** keep ±2 pp per subject, or make it per Risk Profile? Is there also a total active-risk cap across all subjects, such as a sum of |tilts| or a tracking-error proxy?
4. **Rebalance destination:** full to target, or to a destination inside the band (Vanguard 200/175)?
5. **Tax lots:** in scope? If so, which default selector (HIFO, FIFO, long-term-first)? Is short-term gain disallowed, budgeted, or only warned about? Does the seeder generate lot histories with dates?
6. **Wash sales:** check them, and against what history? There is no trade history today, since nothing is executed. Is a substitute map acceptable for the POC?
7. **Costs:** add a per-trade cost estimate, so the narrative can address the Reg BI "costs" factor?
8. **Regulatory frame:** is the Advisor a BD rep (Reg BI) or an IAR (fiduciary)? It changes the wording of rationale and memos, not the engine.
9. **Agent scope:** shape (a) or (b)? Does the agent run inside the Analysis Run (no human in the loop until the Decision) or from the Copilot (interrupt-gated)?
10. **Lineage:** must every Trade Line carry its reasons (Insight ids, tool call ids) after netting? What does the Advisor see for a line that nets a rebalance sell against a tilt buy?
11. **Failure policy:** if the agent exhausts its budget or fails validation, should it fall back silently to the plain Recommendation (today's behaviour), or should the Run Step end "completed with warnings"?
12. **Evaluation bar:** what pass^k on a gold set is good enough to ship the agent over the single-call proposer?

## Sources

Regulators and tax
- IRS Publication 550, Investment Income and Expenses: https://www.irs.gov/publications/p550 (fetched)
- IRS Topic 409, Capital gains and losses: https://www.irs.gov/taxtopics/tc409 (fetched)
- 17 CFR 240.15l-1 (Regulation Best Interest), eCFR: https://www.ecfr.gov/current/title-17/section-240.15l-1 (fetched)
- SEC Release 34-86031, Reg BI adopting release: https://www.SEC.gov/rules/final/2019/34-86031.pdf (not opened)
- Federal Register, Reg BI: https://www.govinfo.gov/content/pkg/FR-2019-07-12/html/2019-12164.htm (not opened)
- SEC IA-5248, Standard of Conduct for Investment Advisers: https://www.sec.gov/rules-regulations/2019/06/ia-5248 (summary only)
- SEC IM Guidance Update 2017-02, Robo-Advisers: https://www.sec.gov/investment/im-guidance-2017-02.pdf (fetch blocked; summaries)
- SEC press release 2017-52: https://www.sec.gov/newsroom/press-releases/2017-52
- FINRA Rule 2111: https://www.finra.org/rules-guidance/rulebooks/finra-rules/2111 (fetched)
- FINRA Regulatory Notice 24-09: https://www.finra.org/rules-guidance/notices/24-09 (fetched)
- FINRA 2026 Oversight Report press release: https://www.finra.org/media-center/newsreleases/2025/finra-publishes-2026-regulatory-oversight-report-empower-member-firm
- Mayer Brown summary of the 2026 report: https://www.mayerbrown.com/-/media/files/perspectives-events/publications/2025/12/finra-2026-regulatory-oversight-report.pdf%3Frev=-1 (secondary)
- Debevoise summary: https://www.debevoise.com/insights/publications/2025/12/finras-2026-regulatory-oversight-report-continued (secondary)
- Proskauer, SEC withdraws fourteen proposals: https://www.proskauer.com/alert/sec-withdraws-fourteen-rule-proposals (secondary)

Investment practice and research
- Vanguard, The Rebalancing Edge (2024): https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf (fetched)
- Vanguard, Rebalancing your portfolio: https://investor.vanguard.com/investor-resources-education/portfolio-management/rebalancing-your-portfolio (fetched)
- Vanguard, How asset location can boost after-tax returns: https://corporate.vanguard.com/content/corporatesite/us/en/corp/articles/how-asset-location-can-boost-after-tax-returns.html
- Vanguard, Asset location can lead to lower taxes: https://investor.vanguard.com/investor-resources-education/article/asset-location-can-lead-to-lower-taxes
- Leland (1999), Optimal Portfolio Management with Transactions Costs and Capital Gains Taxes: https://escholarship.org/content/qt0fw6k0hm/qt0fw6k0hm.pdf?t=krnd5c
- Leland (1996), Optimal Asset Rebalancing in the Presence of Transactions Costs: https://econwpa.ub.uni-muenchen.de/econ-wp/fin/papers/9610/9610004.pdf
- CFA Institute, Asset Allocation with Real-World Constraints: https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2025/asset-allocation-with-real-world-constraints
- CFA Institute, Enterprising Investor on TAA: https://rpc.cfainstitute.org/blogs/enterprising-investor/2022/tactical-asset-allocation-the-flexibility-advantage
- CFA Institute, technical appendix to Analysis of Active Portfolio Management: https://www.cfainstitute.org/-/media/documents/support/programs/cfa/technical-append-to-analysis-of-active-portfolio-mgmt.pdf
- Idzorek, A Step-by-Step Guide to the Black-Litterman Model: https://www.cis.upenn.edu/~mkearns/finread/idzorek.pdf (not opened)
- CalPERS LRS Fund policy: https://CalPERS.ca.gov/docs/policy-lrs-fund.pdf
- CalPERS Total Fund Investment Policy: https://www.calpers.ca.gov/documents/total-fund-investment-policy/download
- Morningstar, A Framework for Evaluating Model Portfolios: https://www.morningstar.com/content/dam/marketing/shared/research/foundational/A-Framework-for-Evaluating-Model-Portfolios.pdf
- Advisor Perspectives on BlackRock models (Nov 2026): https://www.advisorperspectives.com/articles/2026/11/16/blackrock-shifts-ai-bets-equity-risk-new-model-shakeup (secondary)
- Betterment, rebalancing methods: https://betterment.com/help/portfolio-rebalancing-methods (fetched)
- Betterment, rebalancing disclosure: https://www.betterment.com/legal/auto-adjust-disclosure
- Wealthfront, Tax-Loss Harvesting white paper: https://research.wealthfront.com/whitepapers/tax-loss-harvesting/
- Orion Eclipse release notes: https://orionadvisortech.com/?p=49178 (fetch blocked; search excerpt only)
- Orion household trading: https://orionadvisortech.com/blog/household-trading-orion-eclipse/amp/ (search excerpt only)
- Tamarac min/max rebalance: https://help.tamaracinc.com/help/content/tamarac_trading/rebalances_and_trades/start_a_rebalance/min-max_rebalance.htm
- MSCI, Drawdowns can have a silver lining for your taxes: https://www.msci.com/research-and-insights/quick-take/drawdowns-can-have-a-silver-lining-for-your-taxes
- AQR, The Tax Benefits of Direct Indexing: https://www.aqr.com:443/-/media/AQR/Documents/Journal-Articles/AQR-The-Tax-Benefits-of-Direct-Indexing.pdf?sc_lang=en

Agents, LangGraph and evaluation
- LangGraph, Workflows and agents: https://docs.langchain.com/oss/python/langgraph/workflows-agents (via Context7 `/websites/langchain_oss_python_langgraph`)
- LangGraph, Quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart
- LangGraph, Interrupts: https://docs.langchain.com/oss/python/langgraph/interrupts
- LangGraph, Checkpointers: https://docs.langchain.com/oss/python/langgraph/checkpointers
- LangGraph, Graph API (recursion limit, re-execution): https://docs.langchain.com/oss/python/langgraph/graph-api
- LangGraph, Control flow (RemainingSteps): https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow
- LangGraph, Time travel: https://docs.langchain.com/oss/python/langgraph/use-time-travel
- LangSmith, Trajectory evals: https://docs.langchain.com/langsmith/trajectory-evals
- agentevals: https://github.com/langchain-ai/agentevals
- Anthropic, Building effective agents: https://www.anthropic.com/engineering/building-effective-agents (fetched)
- OpenAI Agents SDK, Guardrails: https://openai.github.io/openai-agents-python/guardrails/ (excerpt)
- Gao et al., PAL: Program-aided Language Models: https://arxiv.org/abs/2211.10435
- Yao et al., τ-bench: https://arxiv.org/abs/2406.12045
