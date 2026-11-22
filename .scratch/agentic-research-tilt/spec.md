Status: ready-for-agent

# Rebalancing Agent: an LLM agent that chooses the Research Tilt and the trade options, within engine bounds

Vocabulary follows `GLOSSARY.md`, in particular **Rebalancing Agent**, **Rebalancing Plan**, **Research Tilt**, **Tilted Target**, **Tax Lot**, **Recommendation**, **Trade Line**, **Insight**, **Tolerance Band**, **Analysis Run**, **Run Step**, **Request budget**, **LLM Trajectory**, **Claim** and **Grounded**. This repo keeps no ADRs (POC). The decisions below are the record; the grilling log is `decisions.md` and the background research is `research.md`, both in this folder.

## Problem Statement

An Advisor looking at a Recommendation cannot tell why it holds these Trade Lines and not others. The research behind it is thin and its logic is close to a placeholder:

- A Research Tilt alone can cause a trade only when it is material: a Portfolio inside its Tolerance Bands gets Trade Lines only if its largest allowed |tilt| reaches `tilt_trigger_pp`, and then only the tilt trades. Otherwise a Portfolio gets Trade Lines only when an Asset Class is in breach of its Tolerance Band, and approved research changes *where* it rebalances to.
- The LLM picks a tilt size freely, as a number, in one call. The Insight's confidence is shown to it but ignored by the engine.
- The LLM is shown every approved Insight, including ones on sectors the Portfolio does not hold, and a positive tilt on an unheld sector can buy into it. The priority score counts Opportunity only on held sectors, so the score and the trades can disagree.
- Trade Lines are built by one fixed rule: every class moves all the way to target, sells pro rata, whole units. There are no Tax Lots, no short- or long-term gains, no cost estimate, no minimum trade size and no choice of account.
- When buys and sells are netted, the record of which leg came from a tilt and which from rebalancing is lost. A tilt can be reported as applied while no trade resulted (a restricted sector, no fund to buy).

The team wants tilt and trade decisions to be made by an LLM agent that calls tools in a loop, with logic realistic enough to reflect how platforms actually do this, and with every choice explained.

## Solution

In each Analysis Run, a **Rebalancing Agent** runs for every Portfolio that is out of tolerance or holds a sector or Asset Class with a relevant approved Insight. It is a hand-built LangGraph tool loop on the platform's LLM layer.

The agent makes the choices; the engine computes every number and validates the result:

- For each approved Insight on a subject the Portfolio holds, the agent chooses **skip, half or full** and says why. The engine turns that into a Research Tilt: the sign from the Insight's direction, the size from a confidence table, netted per subject, clipped to the Risk Profile's bound and to a total cap. The tilts give the **Tilted Target**.
- The agent chooses among exactly five trade options: rebalance **destination** per Asset Class (full to target, or partial), **lot method** per sell (HIFO, FIFO, long-term first), **account** per buy, **defer** a sell that would realise short-term gain or break the short-term-gain budget, and **skip** a Trade Line below the minimum trade amount.
- It tries combinations with a what-if tool that writes nothing and returns the resulting Trade Lines, drift against both the Target Allocation and the Tilted Target, Suitability results, the short- and long-term gain split, cost and turnover.
- It ends by submitting a **Rebalancing Plan**. The engine re-runs everything from the plan's choices and validates it. A plan that fails gets its reasons back once for one resubmission.

A validated plan becomes the Portfolio's Recommendation: it supersedes the rule-based Recommendation the run drafted for an out-of-tolerance Portfolio, or it creates the first Recommendation for a Portfolio inside its bands whose largest allowed tilt reaches the trigger. If the agent fails (budget exhausted, unparseable reply, second validation failure), the rule-based Recommendation stays, or there is none for a Portfolio inside its bands. The Analysis Run never depends on the agent.

Every Trade Line carries its **reasons**, which survive netting: a rebalance leg, a tilt on a subject with its Insight ids, or a tax choice, each with the agent's justification as a Grounded Claim. The Advisor sees these on the Recommendation panel and on the Copilot's cards, with a link to the agent's LLM Trajectory.

The realism added: Tax Lots with dates on every Holding, a lot-aware taxable-gain Suitability Rule, a confidence-to-size table, rebalancing short of target, a minimum trade amount, a cost estimate per Trade Line, and choosing the buy account by tax status. All new numbers are settings, edited on the Governance page.

## User Stories

### Advisor: why these Trade Lines

1. As an Advisor, I want every Trade Line to show why it exists, so that I can explain each trade to the Client.
2. As an Advisor, I want a Trade Line that came from rebalancing to say which Asset Class it moves back towards target, so that I can tell rebalancing trades from research trades.
3. As an Advisor, I want a Trade Line that came from a Research Tilt to name the subject and the approved Insights behind it, so that I can trace it to research.
4. As an Advisor, I want a netted Trade Line (for example a rebalance sell partly offset by a tilt buy) to show both legs, so that netting does not hide either reason.
5. As an Advisor, I want each reason's justification to show whether it is grounded or flagged, so that I know what I can repeat as fact.
6. As an Advisor, I want a Trade Line shaped by a tax choice (lot method, a deferred sell) to say so, so that I can explain the tax treatment.
7. As an Advisor, I want to see, for each approved Insight the agent was offered, whether it chose skip, half or full and why, so that I can see which research was used and which was not.
8. As an Advisor, I want to see what the engine allowed for each tilt, including clipping by the bound or the total cap, so that I know the agent's choice was bounded.
9. As an Advisor, I want drift shown against both the Target Allocation and the Tilted Target, so that I can see how far research moved the aim.
10. As an Advisor, I want a link from the Recommendation to the agent's LLM Trajectory, so that I can see every step it took.
11. As an Advisor, I want to know when a Recommendation is the rule-based fallback because the agent failed, so that I don't read research reasoning into it.
12. As an Advisor, I want a Portfolio inside its Tolerance Bands to get a Recommendation when approved research supports a material tilt, so that research can prompt a conversation with the Client even without drift.
13. As an Advisor, I want no Recommendation for a Portfolio inside its bands when the tilt is below the trigger, with the agent's "no action" reasons recorded, so that small views don't create churn.
14. As an Advisor, I want the agent never to tilt into a sector or Asset Class the Client doesn't hold, so that trades match the priority score's Opportunity.
15. As an Advisor, I want Client Restrictions always respected, whatever the agent chose, so that I never see a trade in an excluded Instrument or sector.

### Advisor: realistic trades

16. As an Advisor, I want each sell's realised gain split into short- and long-term, so that I can discuss the tax impact.
17. As an Advisor, I want sells to use a lot method (HIFO by default), so that the tax result reflects which Tax Lots are sold.
18. As an Advisor, I want the agent able to defer a sell that would realise short-term gain, accepting some remaining drift, so that the Client avoids avoidable short-term tax.
19. As an Advisor, I want a rebalance that can stop short of target, so that the Client doesn't pay for trades that add little.
20. As an Advisor, I want Trade Lines below the minimum trade amount left out, so that I don't see trivial trades.
21. As an Advisor, I want buys placed in a suitable account (bonds in tax-advantaged accounts first, equity in taxable), so that the plan is tax-aware.
22. As an Advisor, I want an estimated cost per Trade Line and in total, so that I can address cost when discussing the Recommendation.
23. As an Advisor, I want the taxable-gain Suitability Rule to use the gain on the Tax Lots actually sold, so that its warning is accurate.

### Advisor: Copilot

24. As an Advisor, I want the Copilot's Suggest Research Tilt card to show the agent's choice and reason per offered Insight and what the engine allowed, so that the Copilot explains research the same way the screen does.
25. As an Advisor, I want the Copilot's Propose Trade Lines card to show each Trade Line's reasons and drift against both targets, so that I can review the trades without leaving the Copilot.
26. As an Advisor, I want the Copilot to answer "why this trade" from the stored reasons and figures only, so that it never invents an explanation.

### Analysis Run

27. As an Advisor starting an Analysis Run, I want progress to show "Rebalancing agents: n of m Portfolios", so that I know the run is working through the agents.
28. As an Advisor, I want the run to finish with a count of agent fallbacks, so that I know how many Recommendations are rule-based.
29. As an Advisor, I want scoring and the rule-based Recommendations recorded before any agent runs, so that a slow or failing agent never blocks the queue.
30. As an Advisor, I want the narratives to describe whichever Recommendation is current after the agents run, so that the rationale matches the trades.
31. As an Advisor, I want agents for different Portfolios to run concurrently, so that a run with many eligible Portfolios finishes in reasonable time.

### Research Analyst

32. As a Research Analyst, I want only approved Insights to reach the agent, so that unreviewed research never shapes a trade.
33. As a Research Analyst, I want an Insight's confidence to set how large a tilt can be, so that my confidence rating has a predictable effect.
34. As a Research Analyst, I want a neutral Insight never to tilt, and the reason recorded as "neutral view", so that the record is accurate.
35. As a Research Analyst, I want conflicting approved Insights on one subject to net against each other, so that opposing views don't both trade in full.

### Compliance Officer

36. As a Compliance Officer, I want every Rebalancing Plan validated deterministically (bounds, executable Trade Lines, Suitability Rules re-run) before it becomes a Recommendation, so that the agent can never bypass a rule.
37. As a Compliance Officer, I want a Recommendation with a Suitability Rule breach to route to me as today, whether or not the agent made it, so that the approval flow is unchanged.
38. As a Compliance Officer, I want the agent never to make a Decision or execute anything, so that a human remains accountable for every Recommendation.
39. As a Compliance Officer, I want costs, taxes and the reason for each trade on record, so that the Recommendation is defensible as being in the Client's best interest.

### Auditor

40. As an Auditor, I want an Audit Event for each agent run recording its LLM Trajectory, its outcome (submitted, no action, fallback and why) and the Insights it was offered, so that agent activity is logged.
41. As an Auditor, I want an Audit Event for the engine's validation recording the allowed tilts, the chosen options and any rejection reasons, so that I can see what the engine changed or refused.
42. As an Auditor, I want lineage from Report to Insight approval to agent run to validation to Recommendation, so that every Trade Line traces back to its research.
43. As an Auditor, I want every model request the agent made captured as an LLM Exchange, so that the agent's reasoning can be replayed and inspected.
44. As an Auditor, I want each run's settings recorded with the run, so that I can see which bounds and tables applied.

### Platform Owner

45. As a Platform Owner, I want the confidence table, per-Risk-Profile tilt bound, total cap, tilt trigger, partial destination, minimum trade amount, tax switches, cost estimates, the agent's Request budget and concurrency to be settings on the Governance page, so that I can tune behaviour without code changes.
46. As a Platform Owner, I want tax policy switches (allow short-term gains, a short-term-gain budget) and a default lot method, so that tax behaviour is a policy choice.
47. As a Platform Owner, I want the agent to use the configured chat model, so that model choice stays in one place.
48. As a Platform Owner, I want an eval set I can run against the live model with a recorded result, so that I can decide whether the agent is good enough.

## Implementation Decisions

### Shape and placement

- **One agent per eligible Portfolio, inside the Analysis Run.** Eligible means out of tolerance, or holding a sector or Asset Class that has a relevant approved Insight. The agent decides both the Research Tilt and the trade options.
- **A new AI Run Step, "Rebalancing agents",** runs after "Record run" and before the narratives. The scoring transaction (load inputs, score, record run) stays deterministic and unchanged, and still drafts today's rule-based Recommendation for every out-of-tolerance Portfolio as the safety net.
- **A validated Rebalancing Plan supersedes** that rule-based Recommendation using the existing supersede path, or creates the first Recommendation for a Portfolio inside its bands. A failure leaves the rule-based Recommendation (or nothing) in place. The step ends done with a fallback count, as narrative failures are counted today.
- **Concurrency:** agents for different Portfolios run concurrently, bounded by a setting (default 4). Progress reports Portfolios done out of eligible.
- **The narratives run on the current Recommendation** after the agents.
- **No memory across runs.** Each run starts from current Holdings, approved Insights and settings. Past Decisions are not shown to the agent.

### The agent (LLM layer)

- A hand-built LangGraph graph on the existing LLM layer: model node, conditional edge, tool node, loop; no prebuilt agent helpers; the model comes from the chat-model factory, every request is captured as an LLM Exchange, and the requests and tool calls form one LLM Trajectory. The Copilot graph is the pattern.
- **Request budget** per Portfolio, a setting (default 10), enforced by the graph's own budget edge with the recursion limit as backstop.
- **The model never writes a number** that reaches a Recommendation. Tool arguments are ids and enums: Insight ids, size (skip / half / full), destination (full / partial), lot method (HIFO / FIFO / long-term first), account ids, defer and skip flags. Every figure comes from a tool.
- **Tools** (read-only unless noted):
  - the Portfolio's exposure by Asset Class and look-through sector, Target Allocation, Tolerance Bands and drift;
  - the Client's constraints: Risk Profile, horizon, liquidity, Restrictions, accounts with tax status, the bound, confidence table and tax switches;
  - the approved Insights on subjects the Portfolio holds, with direction, confidence and citation (Insights on unheld subjects, unapproved Insights and neutral Insights' tilts never apply);
  - Holdings with Tax Lots;
  - the what-if evaluation of a candidate set of choices (writes nothing);
  - submit Rebalancing Plan (terminal): validated; returns the outcome or the rejection reasons.
- **Each choice carries a short justification,** written as a Claim with citations to an Insight passage or an engine figure. The Grounded check runs on these Claims; flagged ones stay visible, marked.
- **Resubmission:** a plan that fails validation gets its reasons back once; the agent may resubmit within budget. A second failure, budget exhaustion or an unparseable reply is a fallback.
- **"No action"** is a valid terminal outcome: the agent may submit a plan with every Insight skipped and no trade options, with reasons.
- **The single-call tilt proposer is removed,** with its prompt. Its deterministic parts (sign check, netting, clipping, Tilted Target) move into the plan engine.

### The plan engine (deterministic)

- **One pure evaluation** backs both the what-if tool and the final validation. Input: the Portfolio's Holdings with Tax Lots, Target Allocation, Tolerance Bands, Restrictions, accounts, the run's settings and a set of choices. Output: allowed tilts per subject (with clipping and conflict notes), the Tilted Target, Trade Lines with reasons, drift against both targets, Suitability results, realised short- and long-term gain, cost, turnover, approval route, and validation errors if any. The final validation re-runs it from the plan's choices, ignoring anything the model reports.
- **Tilt sizing:** sign from the Insight's direction; magnitude from the confidence table at "full" (defaults low 0.5, medium 1.0, high 2.0 pp), half of that at "half", nothing at "skip"; tilts on the same subject net; each subject is clipped to the Risk Profile's bound (defaults conservative 1.0, moderate 1.5, growth 2.0, aggressive 2.5 pp); the sum of |tilt| across subjects is capped at 2 × the bound. A neutral Insight never tilts and is recorded as a neutral view, not a direction conflict. A subject the Portfolio does not hold cannot be tilted.
- **Levels:** an Asset-Class tilt moves that class's weight in the Tilted Target, the other classes absorbing it pro rata; a sector tilt is a switch inside equity between the broad equity fund and the sector fund, as today.
- **Trigger:** for a Portfolio inside its bands, a validated plan becomes a Recommendation only if its largest allowed |tilt| reaches `tilt_trigger_pp` (default 1.0); otherwise the outcome is "no action".
- **Destination:** "full" moves a class to its Tilted Target; "partial" stops once the class is within half its warn threshold of the Tilted Target.
- **Minimum trade amount** (default $1,000) replaces the class-level de-minimis; the agent's "skip" option applies to lines below it.
- **Lots:** sells consume Tax Lots by the chosen method (default HIFO); each sell reports realised short- and long-term gain, holding period measured from the run's as-of date. "Defer" drops or shortens a sell that would realise short-term gain when short-term gains are not allowed or the short-term-gain budget would be exceeded.
- **Account placement:** a buy goes to the account the agent chose among the Client's accounts; the evaluation reports the asset-location consequence (bonds in tax-advantaged first, equity in taxable).
- **Cost:** an estimate per Trade Line from bps per Instrument kind (defaults 2 bps ETFs and funds, 5 bps single equities, 0 cash) and a total.
- **Reasons per Trade Line** are kept on every leg before netting and merged on the netted line: kind (rebalance, tilt, tax choice), subject, Insight ids, the agent's Claim, and the tool call that produced it.
- **Unchanged checks** wrap the plan: executable Trade Lines (known Instrument and account, positive whole quantity, no duplicates, no overselling), the Suitability Rules on post-trade Holdings, Restrictions, and approval routing (breach to Compliance, high turnover or large lines to committee).

### Data

- **Tax Lots:** a new record per acquisition within a Holding (date, quantity, cost per unit). A Holding's quantity is the sum of its lots and its cost basis the lot average. The seeder generates 1 to 4 lots per Holding with dates spread over the last three years, so short- and long-term lots exist. Applying Trade Lines consumes lots on sells and creates a lot on buys.
- **Taxable-gain Suitability Rule** becomes lot-aware: it uses the gain on the Tax Lots actually sold.
- **Recommendation records** gain: the Tilted Target, drift against it, per-Trade-Line reasons, per-line and total cost, realised short- and long-term gain, the outcome source (agent or rule-based fallback) and a reference to the agent run.
- **Research Tilt records** hold, per offered Insight, the agent's choice and its Claim, the engine's allowed tilt and its notes; per subject, the netted, clipped tilt.
- **Settings** (in Config, versioned in each run's recorded config, edited on the Governance page by the Platform Owner): confidence table, per-Risk-Profile bound, total cap multiple, tilt trigger, partial destination, minimum trade amount, allow short-term gains, short-term-gain budget, default lot method, cost bps per Instrument kind, the agent's Request budget, agent concurrency.

### Audit

- `rebalancing_agent_ran` (LLM actor, with model and prompt version): the LLM Trajectory reference, outcome (submitted, no action, fallback and its reason), Insights offered. Parents: the approval events of the Insights offered.
- `rebalancing_plan_validated` (engine actor): allowed tilts, chosen options, rejection reasons if any. Parent: the agent run event.
- The Recommendation's draft event has both as parents; superseding the rule-based Recommendation is audited as today.
- These replace the single-call tilt's proposed and applied events.

### API and screens

- The Recommendation read model returns per-Trade-Line reasons (with grounded or flagged status), drift against both targets, costs, the gain split, the outcome source, and the LLM Trajectory reference. The Research Tilt read model returns per offered Insight the choice, Claim and allowed tilt.
- **Recommendation panel:** reasons per Trade Line, both drift columns, cost and gain figures, a fallback marker, a Trajectory link.
- **Copilot:** Suggest Research Tilt and Propose Trade Lines cards and their Screen Contexts carry the same data and figures. No new Copilot Function.
- **Run Analysis progress:** the new Run Step with "n of m Portfolios" and the fallback count.
- **Governance page:** the new settings.

### Documentation

- The architecture rule "deterministic code computes every Trade Line; the LLM never produces one" is rewritten to "the Rebalancing Agent makes the choices; the engine computes every number and validates the Rebalancing Plan" in the architecture document (crosscutting concepts, introduction and goals, appendices), with the architecture test and diagram script updated.
- Wording in rationale and memos stays regime-neutral: "in the Client's best interest, given risks, costs and taxes".

## Testing Decisions

- **A good test drives the platform from outside** and asserts on what it exposes: HTTP responses, stored Recommendations and Trade Lines, Audit Events, LLM Exchanges, Run Step progress. It does not assert on graph internals, private helpers or prompt wording.
- **Seam 1 (primary): an Analysis Run through the HTTP API with a scripted fake chat model and the real engine.** The Rebalancing Agent's tool calls are scripted per test with the existing task-routing fake and tool-call helpers; the other AI steps use the existing fakes. Covers every guardrail and outcome:
  - a validated plan supersedes the rule-based Recommendation; a Portfolio inside its bands gets a first Recommendation at or above the trigger and "no action" below it;
  - sizing from the confidence table, netting of conflicting Insights, per-subject bound, total cap, neutral Insights, unheld subjects refused, unapproved Insights never offered;
  - only the five options accepted; a model-written number never reaches a Recommendation;
  - one resubmission after a failed validation; fallback on budget exhaustion, unparseable reply and second failure, with the fallback counted on the Run Step;
  - reasons surviving netting; Claims grounded or flagged;
  - Restrictions and Suitability Rules enforced and Compliance routing unchanged;
  - Audit Events and their parents; LLM Exchanges forming one Trajectory per agent run;
  - the Copilot cards' data matching the Recommendation panel.
  Prior art: the AI-recommendations seam test, the Analysis Run tests, the Copilot run-analysis and interrupt tests.
- **Seam 2: the plan engine's evaluation as a pure function.** Inputs and a set of choices in, the evaluation out. Covers the combinations too many for HTTP runs: lot methods on mixed short- and long-term lots, deferral against the short-term-gain budget and the allow-short-term switch, partial versus full destination, minimum trade amount, account placement, cost, Tilted Target arithmetic, and the lot-aware taxable-gain rule. Prior art: the existing rebalance, drift and suitability tests.
- **Seam 3: an eval set of six Portfolios,** following the Assistant eval pattern: a fixture eval set run by CI against a scripted model, and a manual live script running the same cases against the configured model, recording results in the data folder. Cases: inside the bands with a material tilt; out of tolerance; a short-term-gain deferral; a Restriction; conflicting Insights; no action. Each runs three times live. Ship bar: every run validates without fallback and matches the case's expected outcome properties on at least five of six (pass^3).
- **Tests that change meaning:** single-call tilt tests are rewritten against the agent; tests that assumed average-cost Holdings or full-to-target rebalancing are updated for Tax Lots and the new defaults.
- **The UI has no automated tests.** The Recommendation panel, Copilot cards, Run Analysis progress and Governance settings are added to the manual end-to-end checklist.

## Out of Scope

- Wash-sale checks and a substitute-fund map (there is no trade history; nothing is executed).
- Choosing Instruments other than the existing fund rules, and tilting into subjects the Portfolio does not hold.
- Loss harvesting, an optimiser (tracking error, tax and cost objective), and a turnover cap (committee routing already covers high turnover).
- A Copilot Function that re-runs the agent to make a new Recommendation version.
- Showing past Decisions to the agent, or any learning from them.
- Executing trades, or the agent making a Decision.
- Choosing a regulatory regime (broker-dealer or investment adviser).
- Fractional shares.

## Further Notes

- The agent is an enhancement the Analysis Run never depends on: scoring and the rule-based Recommendations are on record before any agent runs.
- All default numbers are illustrative and adjustable.
- The seed has 25 Clients, so a run can start up to 25 agents of up to 10 requests each; the concurrency setting and the Request budget keep cost and time bounded.
- Branch: `feature/rebalancing-agent`, cut from `development`, in the main checkout, one commit per ticket.
