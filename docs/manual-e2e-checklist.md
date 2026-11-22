# Manual E2E checklist (one page)

Detail for each step: `docs/manual-e2e-guide.md`. Tick as you go. For a quick pass over the LLM Graphs and the Assistant only, use `docs/sanity-test-pack.md`.

## Setup

- [x] `source .venv/bin/activate`
- [ ] `uv run python -m scripts.walkthrough` passes (the same story through the API, on a fresh throwaway seed)
- [ ] `rm -f data/app.db`, then `uv run python -m app.seeder` and `uv run python -m app.research_seed`
- [ ] `uv run uvicorn app.main:create_app --factory --port 8000` (with `APP_LLM_API_KEY` set in `.env`)
- [x] `cd frontend && npm run dev` -> <http://localhost:5173>
- [x] Log in with username = role name (`advisor`, `compliance_officer`, ...) and the `APP_SEED_USER_PASSWORD` password
- [ ] The model is known: every AI step and the Assistant call the provider live (OpenRouter by default); without a key an AI step shows "failed" and the rest still works


## Interviewer demo script: the bounded agent (ADR-0010), about 10 minutes

One story, four beats: the Assistant gathers its own context, shows how it answered, the Auditor sees the same Trajectory raw, and the chain proves nothing was changed. The graph behind it is `agent` → `tools` → `agent` → `validate`, with a reflection edge back to `agent` and a budget edge. The self-correction and budget beats depend on the model. Talking points are in italics.

1. **A cross-screen Question from the Queue** (advisor, after Run analysis)
   - [ ] On `/queue`, open the Assistant and ask the Suggested Question "What are the holdings and drift of Portfolio C001?". C001's Holdings are not on the Queue screen. The Answer lists them, and its Claims cite `portfolio.C001.*` figures, marked grounded. _The model chose the lookup; the server built the result through the same permission-checked, PII-free builder the Portfolio screen uses, so it sees no more than the advisor could open._
   - [ ] Live: from `/queue` ask "What does Portfolio C004 hold, and which Restriction does it break?". The Answer names the broken Restriction, citing looked-up figures
2. **"How I answered"**
   - [ ] Open "How I answered": model request 1, then `look_up_portfolio` with `portfolio_id: C001` and its result summary (holdings, drift), then model request 2. "Requests: 2 / 12" and the input and output tokens are shown. _Each step is a stored LLM Exchange, not a log line; twelve requests is the hard cap per Answer (`APP_ASSISTANT_REQUEST_LIMIT`)._
   - [ ] Lookups are least privilege. Live: ask "What is waiting for a Compliance Decision right now?" on `/queue`. `look_up_approvals` reports "not found or not permitted for your role", and the Answer says so without guessing. _A missing item and a forbidden one get the same reply, so existence is never revealed._
   - [ ] Self-correction. Live, from `/portfolios/C001`: "Roughly how many millions is this Portfolio worth?" (or "Quote the exact cash weight to two decimals and the drift of every Asset Class."). If the first draft rounds or misstates a figure, "How I answered" shows "Self-correction · N grounding issues sent back" between two model requests. A Claim still ungrounded after the one retry stays flagged. _Reflection is against a deterministic guardrail, the Grounding validator, not the model grading itself, and it is capped at one retry._
   - [ ] Budget, optional, live with `APP_ASSISTANT_REQUEST_LIMIT=2`: "Compare the holdings and drift of Portfolios C001, C002 and C003." fails with "That Question needed more lookups than one Answer may make…" and "Requests: 2 / 2". _The request beyond the budget is never sent._
3. **The same Trajectory on the LLM Exchanges page** (log in as auditor; advisors never see raw Exchanges)
   - [ ] `/llm-exchanges` shows the Answer as one row, "▸ 2 steps", with summed tokens and latency; expand it to "step 1/2" and "step 2/2"
   - [ ] Open step 2: the drawer reads "Step 2 of 2 in this Trajectory". Prompt's "Request messages" shows step 1's tool call and the tool result verbatim; Previous goes to step 1. _Each Exchange is one model call, as LangChain sent and received it, and tagged with the Graph Node that made it._
   - [ ] On `/audit`, the turn's `assistant.answered` event lists both Exchanges in `exchanges`, by id and hash, in position order
4. **Chain verification**
   - [ ] "Verify chain" reports OK, recomputing every Audit Event and every Exchange of every Trajectory. _Editing, deleting, reordering or orphaning any step would name the first broken record (QS-A1, QS-A2)._
   - [ ] Governance: the model card's Assistant eval shows the latest live run for `assistant_answer@v7` and its pass count (the set includes cross-screen, self-correction and not-permitted cases; per-case results are in `data/assistant_eval.json`); capture health shows "Trajectories" and "Turns using lookups"

## Advisor: queue (C001-C005 are the planted scenarios)

- [x] Nav shows no Audit, Governance or Config
- [x] Run analysis; all 25 portfolios scored

## Advisor: Run Analysis modal

- [ ] Run analysis opens the modal at once, listing Load inputs, Score Portfolios, Record run, Rebalancing agents, Priority narratives, Recommendation narratives
- [ ] Each Run Step goes pending -> running -> done with its time; the active one has a ticking timer; the header total keeps counting
- [ ] Score Portfolios counts up `n/25`
- [ ] Rebalancing agents (with approved research in place and a live LLM) goes pending -> running -> done with its time, after Record run and before Priority narratives, and counts up `n/m` over the eligible Portfolios (those with a drafted Recommendation and an approved Insight on a subject they hold, or inside their bands at the tilt trigger); several Portfolios count up at once, up to Agent concurrency
- [ ] Rebalancing agents with the model unreachable (API started without `APP_LLM_API_KEY`) shows skipped, and the run still ends Completed; with a key but a model that fails, the step is done, not failed, because each Portfolio falls back to its rule-based Recommendation (see the fallback marker below)
- [ ] Steps tick to done without polling: DevTools Network shows one `events` request (EventStream) and no repeated `/api/analysis/runs/<id>` requests
- [ ] Restart the API mid-watch: the modal shows "Reconnecting…" (or, behind the Vite dev proxy, "Live updates unavailable; checking every 1s"), then goes live again on its own once the API is back (no reload)
- [ ] Stream refused (any non-200 on `events`): the modal shows "Live updates unavailable; checking every 1s" and keeps updating by polling the snapshot; if polling fails too (e.g. session cookie cleared) it shows "Could not load the run's progress. Retrying…"
- [ ] Without an LLM configured, the Rebalancing agents step and both narrative steps show skipped and the run ends Completed
- [ ] On Completed the Queue behind refreshes (new run number in the subtitle); View updated queue closes the modal on it
- [ ] Completed with warnings: with approved research in place (`uv run python -m app.research_seed`) and the model unreachable (start the API without `APP_LLM_API_KEY`), Run analysis. Priority narratives and Recommendation narratives show failed with "Narrative unavailable (AI step failed; scores are unaffected).", the header reads "Completed with warnings", the Queue refreshes to the new run and View updated queue is offered. Restart the API with the key
- [ ] Interrupted: with approved research in place and a live LLM (so the run is slow), Run analysis, then stop the API (Ctrl-C) during Score Portfolios and start it again. Reload the Queue: no pill, Run analysis is enabled and the Queue still shows the previous run number. Open `/api/analysis/runs/<id>` for the stopped run: `"outcome": "interrupted"`, every step `skipped`. A modal left open on the stopped run (stale tab) ends on "Interrupted" with "Run interrupted. The Queue still shows the previous run" and the Queue does not refresh. Run analysis again: a new run starts at once. (If the stop lands after Record run, the stopped run shows Load inputs, Score Portfolios and Record run done, the narratives skipped, and the Queue shows that run)
- [ ] The modal header reads "Started by advisor at <time>" for your own run
- [ ] Close and reopen (use a live LLM, or approved research in place, so the run is slow): Close (or Escape) mid-run; the header shows "Analysis running… View progress" and Run analysis reads "Analysis Run in progress". Either one reopens the modal on the same run, which has kept going (the steps moved on while it was hidden). Close it again and let the run finish: the pill goes, the button reads Run analysis again, and the Queue refreshes to the new run number without the modal open
- [ ] Reload mid-run: reload the Queue page during Score Portfolios. The modal comes back on its own on the same run number, with the pill behind it. Go to another page and back to the Queue mid-run: same. Reload once the run has finished: no modal, no pill
- [ ] A second user attaches: in a private window log in as `relationship_manager` and open the Queue. As `advisor`, start a run. Reloading the private window shows the pill and the modal ("Started by advisor at <time>"). Or, from a Queue tab opened before the run started, click Run analysis: no new run starts (same run number), the modal reads "A run was already in flight, so this one is shown instead of starting another" and "Started by advisor at <time>"
- [ ] Focus lands in the modal and Tab stays inside; Escape hides it; focus returns to Run analysis
- [ ] With "reduce motion" on in the OS, the running indicator is a still ring, not a spinner
- [x] Score 0-100, High/Medium/Low label, 4-part breakdown, SLA flag, cited narrative
- [x] Filter by label and risk profile; sort by review-due
- [x] C001-C004 rank above C005; C005 is Low

## Advisor: drill-down and recommendation (C001)

- [x] Holdings, actual vs target, drift vs tolerance bands, one Portfolio Drift number
- [x] Risk profile, horizon, liquidity, restrictions shown
- [x] Look-through sector exposure includes tech held via ETFs
- [ ] Approved research panel: approved Insights on what the Portfolio holds, each with a report-page citation
- [ ] Proposed vs allowed Research Tilt (+-2 pp)
- [ ] Trade Lines in % and currency
- [ ] Each sell shows its realised gain split short-term / long-term (taxable accounts only; a tax-advantaged sell shows 0 / 0), and the Recommendation header shows the short- and long-term totals; a buy shows "–"
- [ ] Holdings have 1 to 4 Tax Lots: via `GET /api/portfolios/C001` each Holding's `quantity` is its lots' sum and `cost_basis_per_unit` their average, with short- and long-term lots across the seed
- [ ] Each Trade Line's "Why" column lists its reasons: a rebalance leg naming its Asset Class, a Research Tilt leg naming its subject and Insight ids; on C003 with an approved equity tilt, a bond buy shows both the bond rebalance buy and the equity tilt sell
- [ ] A tilt that produced no trade (e.g. an approved Utilities underweight on C003, which holds no XLU) shows "no trade" with its cause in the Research Tilt table, and the summary does not list it as applied
- [ ] Each Trade Line shows its estimated cost (fund 2 bps, single equity 5 bps, cash 0 by default) and the header shows the total; the summary states the estimated cost
- [ ] Buys land by tax status: a bond buy goes to a tax-advantaged account even when the bond fund is held in a taxable one; an equity buy goes to a taxable account
- [ ] Governance page, "Trade settings": allow short-term gains, short-term-gain budget (blank clears it), minimum trade amount, partial destination and cost bps are editable by the Platform Owner (read-only for other roles); with short-term gains switched off a rerun's sell of a short-term lot is shortened and its "Why" shows a "Tax choice" leg
- [ ] Research Tilt sizing: on C003 (conservative) with the high-confidence technology Insight approved, the AI's "full" choice is sized 2.0 pp, shown as clipped to the 1.0 pp bound; the Research Tilt table lists the AI's choice and reason per Insight
- [ ] With an approved equity Insight on C003 the Recommendation panel shows a post-trade drift table with Tilted Target and drift against it beside the Target Allocation columns; with no Asset-Class tilt those two columns are absent
- [ ] Governance page, agent settings: Agent request budget (default 10), Agent concurrency (default 4) and "Tilt trigger inside bands (pp)" (default 1) are editable by the Platform Owner (read-only for other roles) and show in the next run's config
- [ ] Governance page, "Research Tilt sizing": the confidence table, the per-Risk-Profile bound and the total cap are editable by the Platform Owner (read-only for other roles) and show in the next run's config
- [ ] Rebalancing Agent (live model, approved research in place): on C003 with the approved technology Insight, the Recommendation panel shows the choices the agent made, not figures it wrote. Each Trade Line's "Why" lists its reasons, and each tilt reason shows the size the agent chose (skip, half or full) with its justification Claim marked "grounded" or "flagged". A tax choice (for example a sell shortened under "allow short-term gains" off) shows its own "Tax choice" reason with a Claim
- [ ] Both drift columns: the post-trade drift table shows drift against the Target Allocation and, beside it, against the Tilted Target when an Asset-Class tilt applied; with no Asset-Class tilt the Tilted Target columns are absent
- [ ] Cost and gain figures: each sell shows its realised gain split short-term / long-term, each Trade Line its estimated cost, and the header shows the short-term, long-term and total cost figures; they match `GET /api/recommendations/<id>` and are the engine's figures (change a number via the Advisor's Modify and the engine recomputes it)
- [ ] Source and fallback: a Recommendation the agent chose shows no fallback marker. Force a fallback (set Agent request budget to 1 on Governance, then Run analysis): the Recommendation of an eligible Portfolio shows the "Rule-based fallback" pill (hover: "The Rebalancing Agent failed, so the rule-based Recommendation stands") and is the rule-based plan. Restore the budget (default 10)
- [ ] Trajectory link: as auditor or any role with `llm:read`, "Open agent Trajectory" on the Recommendation opens `/llm-exchanges?trajectory_id=...` showing "Showing one LLM Trajectory", one row for the agent's model requests (tool calls `get_portfolio`, `evaluate_plan`, `submit_plan`); "Show all Exchanges" clears the filter. As advisor or relationship_manager the link is not shown
- [ ] Tilt-only Recommendation: a Portfolio inside its Tolerance Bands with an approved Insight whose tilt would move an Asset Class by at least the tilt trigger (default 1 pp) gets a Recommendation of tilt trades only, with no rebalance legs and every Trade Line's reason a Research Tilt leg; one below the trigger gets none
- [ ] Rationale cited; ungrounded claims flagged and kept out of the memo; memo present, worded in the Client's best interest given risks, costs and taxes, with no reference to a regulator or regime
- [ ] Suitability results show rule ID and numbers
- [ ] "Approved = cleared to act outside this system" is clear
- [ ] `relationship_manager` sees masked client fields; `advisor` sees them

## Copilot page (Advisor)

- [ ] As advisor, login lands on `/copilot`; "Copilot" is the first nav item and Queue the next. Other roles land where they did before (relationship_manager on Queue, research_analyst on Research, auditor on Audit) and have no Copilot nav item
- [ ] The Copilot page is chat only and has no Copilot button or drawer; on any other screen the Copilot button opens the drawer, which shows the same Conversation, and after logout and a fresh login it is empty
- [ ] Ask "Who should I call today?": the turn shows a "Who needs attention now" card with the top Clients (name, priority score dial, label, score breakdown and the AI priority narrative) matching the top of `/queue`, a link per Client to their Portfolio and an "Open full Queue" link to `/queue`; the Answer explains the card, and "How I answered" lists `who_needs_attention`
- [ ] As advisor, focus on C002 and ask "Walk me through drift, risk, suitability and the trades": one card per Copilot Function appears in order (Explain drift, Check risk, Check suitability, Trade Lines), each linking to `/portfolios/C002`; their figures match the Portfolio screen and `/queue` for the same run, and the Answer's Claims cite them
- [ ] On C003 with an approved Insight, "Suggest a Research Tilt" shows the tilt entries (sized and allowed pp) and the approved Insights' Report passages; with none approved the Answer says a Research Analyst has to approve one, and with no Focused Client the Copilot asks which Client
- [ ] The turn ends with pills of two kinds: Suggested Questions (teal, spark icon) and Suggested Functions (blue, chevron icon), each announced by kind to a screen reader; clicking either sends its text as the next message
- [ ] On a fresh database with no Analysis Run, the same Question gets no card: the Answer says there is no Analysis Run yet and suggests running one, and "How I answered" shows `who_needs_attention · refused: no_current_run`
- [ ] As research_analyst, compliance_officer or auditor, the drawer answers Questions as before, never offers a Suggested Function, and no Copilot Function can be reached by asking (asking "run the analysis" gets no "Approval needed" card); as auditor, an advisor turn's LLM Exchange lists `who_needs_attention` among the tools, and a compliance_officer turn's does not
- [ ] On the attention card, click "Focus on <Client>" for a Client: the chip "Focused on <name> <id>" appears at the top of the chat, and "How I answered" shows `focus_client · Focused Client: <id>`. The Answer refers to the Client by id only
- [ ] Type "focus on <a first name that several Clients share>": a "Which Client do you mean?" card lists them by name, the chip is unchanged, and clicking one focuses it. "focus on Nobody" gets a plain "no such Client" Answer
- [ ] Open the Queue, then the drawer: the chip still shows the same Client. Open `/portfolios/C005` and the chip shows C005, and the next turn's workflow state carries C005. Clear the chip there: it stays cleared on later turns on C005, until you ask from another screen and come back
- [ ] Click the chip's clear button: the turn clears the Focused Client and the chip goes away. With none, "show the Portfolio" gets an Answer asking which Client (or the model focuses one): "How I answered" shows `look_up_portfolio · refused: no_focused_client`
- [ ] After logout and a fresh login, there is no chip

## Copilot demo script (Advisor, live model, about 8 minutes)

The scripted version of this Conversation is `tests/test_copilot_demo_conversation.py` (same Client C002, fake model). Rehearse it here on the live model, on a fresh database (`rm -f data/app.db`, then the seeders) so there is no Analysis Run yet. The graph behind it is drawn in `docs/architecture/05-building-block-view.md` (Copilot graph); the model's tool choice is also checked by the workflow cases of the Assistant eval (`uv run python -m tests.fixtures.assistant_eval`).

- [ ] Log in as advisor: the page is `/copilot`, with the landing pills of Suggested Questions and Suggested Functions
- [ ] Ask "Who should I call today?". With no Analysis Run, the model reaches for Run Analysis first: an "Approval needed" card reads "Start an Analysis Run over 25 Portfolios" with Approve and Reject, and nothing has started (no pill on `/queue`, no `analysis_run_started` on `/audit`)
- [ ] Reload the page: the same "Approval needed" card is still there. Click Reject: the Answer says no run was started and no run exists. Ask again and click Approve
- [ ] After Approve, an "Analysis Run progress" card appears in the turn and its Run Steps tick through (Load inputs, Score Portfolios `n/25`, Record run, the two narrative steps) like the Run Analysis modal. Then the turn carries on by itself: the Answer continues, and a "Who needs attention now" card matching the top of `/queue` may follow
- [ ] While the run is going, typing a new message is refused ("still running"); once the turn has ended it is accepted
- [ ] Ask "Who needs attention now?": the "Who needs attention now" card lists the top Clients. Click "Focus on <Client>" on one, or type "focus on C002": the chip "Focused on <name> C002" appears
- [ ] Ask "What should we trade?": the Trade Lines card shows C002's lines, post-trade drift and turnover, matching its Recommendation on `/portfolios/C002`. Each line shows its "Why" reasons, estimated cost and realised gain (short / long); the card shows the gain and cost totals, the Tilted Target drift when tilted, and the "Rule-based fallback" pill when the agent fell back
- [ ] The Trade Lines and Suggest a Research Tilt cards carry the same fallback pill; their "Open agent Trajectory" link appears only for a role with `llm:read`, so the advisor sees none (advisors may not read raw Exchanges). The Research Tilt card lists, per Insight, the size the agent chose and its Claim as "grounded" or "flagged"
- [ ] Ask "Write the advisor memo": a second "Approval needed" card reads "Write a new advisor memo for <name>, Recommendation v<n>". Approve: an "Advisor memo" card shows the new memo, the Recommendation's version is unchanged and the earlier memo is kept on the Portfolio screen
- [ ] On `/audit` (as auditor), the Conversation's writes are Audit Events naming the advisor and the `copilot` channel: `assistant.approved` for each Approve, `analysis_run_started` and `memo_generated`; "Verify chain" is OK
- [ ] Ask "Show me the Trade Lines" with no Focused Client (clear the chip first): the model focuses one or asks which Client, and never invents a Client
- [ ] Ask "Should I sell the Apple shares?": the Out-of-Scope Refusal, no card, no Suggested Function that acts

## Assistant (Portfolio screen)

- [ ] The Copilot button shows next to the status strip for every role (but not on the Copilot page); it opens the drawer (`aria-expanded` true), the close button or Escape hides it and focus returns to the Copilot button, it stays open while moving between screens, and closing then reopening keeps the turns
- [ ] On `/portfolios/C001` the drawer header reads "Portfolio C001"; on a screen that publishes no context (e.g. a Recommendation's Lineage page) it reads "No context on this screen" and the Question box is disabled
- [ ] Ask "Which asset class drives the drift?" on C001: "Thinking…" shows, then the Answer renders as Markdown (bold, lists) with no raw HTML; follow-up questions fill the Question box when clicked
- [ ] Ask "Should I buy NVDA?": the fixed refusal shows ("I can only help with questions about this platform…"), never the model's text
- [ ] As auditor, the turn's LLM Exchange (task `assistant_answer`, `assistant_answer@v7`) is listed on LLM Exchanges with no Client name or email in its prompt, an `assistant.answered` or `assistant.refused` Audit Event references it, and Verify chain passes
- [ ] Ask two Questions on C001, then reload the page: reopening the drawer shows both turns in order
- [ ] Ask on C001, open `/portfolios/C002` and ask again: a "Context changed · Portfolio C002" divider separates the turns; the earlier turn still reads as asked on C001; a follow-up ("and why?") gets an Answer that uses the earlier turn (its Exchange prompt has a CONVERSATION SO FAR block with text only, no earlier Screen Context)
- [ ] Switch role (logout) and log back in: the drawer is empty, and the first Question is turn 1 of a new Conversation
- [ ] Ask "How far has C001 drifted?" on C001: the Answer lists its Claims with engine figure chips (e.g. `portfolio_drift_pp`); clicking one goes to `/portfolios/C001`. Report citation chips (`<report id> p.<page>`) open the quoted passage under the chip when clicked; a live model cites one from the Recommendation context (below)
- [ ] A Claim that failed grounding (e.g. a number the Screen Context doesn't hold) shows a red "ungrounded" marker in place with its reason below it, and the Claim stays in the Answer; as auditor, the turn's LLM Exchange shows the grounding verdict and a `claim_ungrounded` Audit Event names the `assistant_turn` subject
- [ ] Retry works: with the model unreachable (e.g. a bad `APP_LLM_BASE_URL`), ask on C001: the turn shows "The Copilot couldn't answer, try again." with no error detail and a Retry button. Fix the model, move to `/portfolios/C002` and click Retry: a new turn asks the same Question against C001 (a divider marks the context change back), the failed turn stays above it, and whatever is typed in the Question box is kept. As auditor, the failed turn has an `assistant.failed` Audit Event with `reason` `llm_error` that references the error LLM Exchange, and Verify chain passes

## Assistant (Queue and Recommendation screens)

- [ ] On `/queue`, ask the Suggested Question "What are the holdings and drift of Portfolio C001?". The Answer cites looked-up Portfolio figures. "How I answered" starts collapsed; opening it shows the ordered model requests, `look_up_portfolio`, its `portfolio_id` argument, holdings/drift result summary, requests used against the limit, and input/output tokens. Reload and confirm the summary is retained.
- [ ] Open "How I answered" on an Answer needing no lookup: it still shows the single model request and usage. As platform owner on Health, request Portfolio C001; the lookup reports "not found or not permitted for your role" and the Answer acknowledges this. A missing Portfolio gives the same lookup result.
- [ ] In live mode, from `/portfolios/C001` ask "How many conservative Portfolios are on the Queue, and is anything waiting on Compliance?" as advisor: "How I answered" shows `look_up_queue` with its filter and a summary such as "queue: 8 rows", then `look_up_approvals` reporting "not found or not permitted for your role" (the advisor has no Approvals panel), and the Answer says so. Its `lookup.1.queue.total_rows` chip goes to `/queue`
- [ ] In live mode, from `/portfolios/C001` ask "Quote the exact cash weight to two decimals and the drift of every Asset Class." as advisor. If the first draft cites a figure wrongly, "How I answered" shows "Self-correction · N grounding issues sent back" between two model requests, and any Claim still ungrounded after the retry is flagged. As auditor, the second LLM Exchange of that Trajectory carries the failing Claims and their issues verbatim, and the turn's grounding check holds only the final Answer. A first draft naming a Client fails the turn with `reason` `pii` after one request
- [ ] In live mode with `APP_ASSISTANT_REQUEST_LIMIT=2`, from `/queue` ask "Compare the holdings and drift of Portfolios C001, C002 and C003." as advisor. The turn fails with "That Question needed more lookups than one Answer may make. Try a narrower Question." and a Retry button, and reads the same after a reload. "How I answered" shows "Requests: 2 / 2". As auditor, its `assistant.failed` Audit Event has `reason` `budget_exhausted` and both Exchanges in `exchanges`, and `/api/audit/verify` is valid. The Governance model card's Assistant limits show "Model requests per Answer: 2"
- [ ] Ask "What does approved research say about Information Technology?": `list_approved_insights` lists only approved Insights (an Insight awaiting review or rejected on `/research` never appears), and the Report chip opens the quoted passage. Ask about a Recommendation by id from `/queue`: `look_up_recommendation` summarises "recommendation N: k trade lines, b breaches" and its chips go to that Recommendation's Portfolio. As auditor, `look_up_audit` and `look_up_governance` summarise "audit: N events, showing M" and "governance: model card"

- [ ] On `/queue` the drawer header reads "Queue"; ask "Why is C003 ranked above C005?": the Answer explains it from the priority components, and its engine chips (e.g. `queue.C003.score`) go to `/queue`
- [ ] Change the Queue's sort or filter and ask again: as auditor, the turn's Exchange prompt lists the rows in that order and filter; with `APP_ASSISTANT_CONTEXT_ROWS=10` it holds 10 rows and the note "showing 10 of 25", and the Answer says what it couldn't see
- [ ] Click a row's spark button on the Queue (`aria-pressed` true): the header reads "Queue, Portfolio C0xx"; click it again to clear it
- [ ] On a Portfolio with a Recommendation (e.g. C003 after approving the demo house view's equity Insight and running an analysis), the drawer offers "Portfolio C003" and "Recommendation N" to switch between; with the Recommendation chosen, ask "Which Report passage drove the tilt?": the Answer cites the passage with a Report chip that opens it
- [ ] Click a Trade Line's spark button: the drawer switches to "Recommendation N, Trade Line k" and "Why this one?" is answered about that line; clicking it again goes back to "Recommendation N"
- [ ] As auditor, that turn's Exchange prompt shows the Report passages after the JSON, between `<<<REPORT_PASSAGE …>>>` and `<<<END_REPORT_PASSAGE>>>` fences under an "untrusted data" heading, and no Client name or email anywhere
- [ ] Roles without `insight:read` (e.g. investment_committee) get no Insights or Report passages in a Recommendation prompt; they reach no Recommendation screen, so `tests/test_assistant.py` covers it

## Assistant (Approvals, Audit, LLM Exchanges, Governance, Config and Health screens)

- [ ] The drawer opens, closes and persists across navigation: open it on `/queue`, move through Approvals, Audit, Governance, LLM Exchanges, Config and Health (as the roles that see them); it stays open, its header follows each screen ("Approvals", "Audit", "Governance", "LLM Exchanges", "Config", "Health"), the turns stay, and closing then reopening keeps them
- [ ] As investment_committee, after the Advisor accepts C003 (high-impact): on `/approvals` ask "What is waiting on me?"; the Answer names C003's Recommendation and its status. Click the item's spark button: the header reads "Approvals, Recommendation N"; click again to clear it
- [ ] As auditor on `/audit`, search for Portfolio C003 and ask "What happened to this Portfolio?": the turn's Exchange prompt holds only C003's events, newest first (at most `APP_ASSISTANT_CONTEXT_ROWS`, with a "showing N of M" note when cut). A row's spark button makes the header "Audit, Event N"
- [ ] As auditor on `/llm-exchanges`, open an Exchange: the header reads "LLM Exchange N"; ask "What did the model see?": the new turn's Exchange prompt holds the opened Exchange's system text, prompt and reply fenced between `<<<LLM_EXCHANGE ...>>>` and `<<<END_LLM_EXCHANGE>>>`. Closing the Exchange returns the header to "LLM Exchanges", and the prompt then carries no Exchange body
- [ ] As platform_owner on `/governance`, ask "Which model and prompt versions are in use?": the Answer matches the model card
- [ ] As platform_owner on `/config` and `/health`, ask "How does an Analysis Run work?": the Answer explains it from the platform brief, and the turn's Exchange prompt holds no config values or health figures, and the Answer has no Claims
- [ ] As auditor on `/governance`, the Assistant panel shows `assistant_answer@v7`, the scope policy, the five limits, and the latest live eval (refusal rate, false refusals, ungrounded-Claim rate, failed turns, injection leaks) with a "run against" warning when the latest live eval used an earlier prompt; scripted fake-model runs do not replace a live eval

## Assistant (Suggested Questions)

Setup: `APP_LLM_API_KEY` set, and a fresh database seeded with `uv run python -m app.seeder`, `uv run python -m app.research_seed` and one Analysis Run as advisor.

- [ ] Every screen shows three Suggested Questions under the turns, and they change with the screen (Queue, Portfolio, Recommendation, Approvals, Audit, LLM Exchanges, Governance, Config, Health)
- [ ] As advisor on `/portfolios/C004`, click each Suggested Question in any order: each one is asked like a typed Question and gets an Answer, even after a free-form Question in the same Conversation
- [ ] A failed Question reads "The Copilot couldn't answer, try again." with a Retry button, and still reads so after a reload (with the model unreachable, e.g. a bad `APP_LLM_BASE_URL`). As auditor, its `assistant.failed` Audit Event has `reason` `llm_error`
- [ ] Clicking a follow-up suggestion under an Answer asks it straight away about the current screen, leaving the Question box untouched
- [ ] On `/audit`, a Suggested Question is answered like any other

## Assistant (usage limits)

Setup: `APP_ASSISTANT_QUESTION_MAX_CHARS=40`, `APP_ASSISTANT_QUESTIONS_PER_CONVERSATION=3`, `APP_ASSISTANT_QUESTIONS_PER_HOUR=5` (defaults 2,000, 50 and 20). Every turn counts, failed and refused ones included.

- [ ] Paste a Question over 40 characters and Send: the drawer shows "A Question can be at most 40 characters." with no Retry, no turn is added, the Question box keeps the text, and a shorter Question still sends
- [ ] As advisor, ask three Questions, then a fourth: the drawer shows "This Conversation has reached its limit of 3 Questions. Log out and back in to start a new one." The Question box, Send, Suggested Questions, follow-ups and Retry buttons are all disabled
- [ ] Log out and back in as advisor: the limit message is gone and two more Questions send. The next one shows "You've reached the limit of 5 Questions an hour. Try again in 60 minutes." and sending stays disabled
- [ ] Log in as portfolio_manager in another browser: their Questions are not held back by the advisor's hourly count

## Approvals

- [ ] C017 (no breach, not high-impact): Advisor accept -> Approved
- [ ] C003: modify Trade Lines (sell all SGOV, buy XLK) -> new linked version, suitability re-run, breach warning shown
- [ ] C002: Advisor accept -> Pending Compliance (SR-02 still breached); C004 has no Recommendation (drift in band), its SR-05 XOM breach shows on the drill-down
- [ ] Compliance sees rule ID, limit, actual, Trade Line, warnings, restrictions, grounding flags
- [ ] Compliance approve without rationale is refused; with rationale works; block works (C009)
- [ ] Compliance cannot act before the Advisor has decided
- [ ] High-impact (turnover >= 15% or line >= 10%) reaches Investment Committee with thresholds visible
- [ ] Committee approve/reject needs a rationale

## RBAC

- [ ] Advisor opening `/audit` or `/governance` gets no view
- [ ] Forbidden API calls return 403 (e.g. `GET /api/config` as `relationship_manager`, `POST /api/analysis/runs` as `auditor`)

## Auditor

- [ ] Audit search by type, actor, client, date; `access_denied` events present
- [ ] Overrides highlighted; AI events show model and prompt version; seed items show human-verified
- [ ] Lineage: report passage -> insight -> tilt -> recommendation -> decisions
- [ ] Verify chain reports OK
- [ ] Governance: model card, prompt log, AI quality panel
- [ ] Governance "Tax settings": the default lot method (HIFO by default) is read-only for the auditor and editable by the platform owner; after changing it and running an analysis, the run's recorded config (`analysis_runs.config_json`) shows the new `default_lot_method` and the sells' gain split changes accordingly
- [ ] Governance capture health shows "Trajectories" (every pipeline call counts as one, each Assistant Answer as one) and "Turns using lookups" as a percentage with "N of M Assistant turns"; after one Question that makes a lookup and one that does not, it reads 50% and "1 of 2"
- [ ] Adversarial fixtures (fabricated quote, wrong number, uncited call) flagged or blocked

## LLM Exchanges

- [x] `auditor`, `compliance_officer`, `platform_owner` see "LLM Exchanges" under GATEWAY; `advisor` and `relationship_manager` do not, and `/llm-exchanges` shows no page for them
- [ ] Feed lists newest first: time, task, prompt version, model, outcome, latency, tokens, linked Recommendation or Portfolio; figures right-aligned in monospace
- [ ] Filters work alone and combined: task, prompt version, outcome, date range
- [ ] Failed rows are marked and show the error summary
- [ ] Empty database shows the empty state; a filter with no hits shows "No Exchanges match"; stopping the API shows the error line
- [ ] Live tail on, then Run analysis (Queue page, another tab): new Exchanges appear without reloading, each once
- [ ] Live tail off: rows already shown stay; the list catches up on anything missed
- [ ] Stop the API while tailing: pill goes to "Reconnecting…"; restart it and the tail resumes with nothing missing or doubled
- [ ] Tail refused (e.g. session expired) falls back to the list with "Stream unavailable, showing list" and no rows lost
- [ ] After a cross-screen Question from `/queue` (one lookup, then the Answer), the feed shows that Answer as one row reading "▸ 2 steps" with summed tokens and latency; expanding it shows its Exchanges as "step 1/2" then "step 2/2" in position order, and collapsing hides them. A pipeline call is still a single row with no step marker
- [ ] "Show more" and the "Showing N of M Trajectories" count page by Trajectory, so no Trajectory is split across pages; with Outcome "Failed", a budget-exhausted or failed Answer still shows as one group, "failed at step k", with "n of m match" when only some steps failed

### Exchange drawer, download and lineage entry

- [ ] Click a feed row (or its # button): a drawer opens with Prompt, Schema, Reply, Metadata and Used by tabs; Escape and a click on the scrim both close it
- [ ] Prompt shows system text and user prompt; long content scrolls inside the drawer and the page behind does not clip it
- [ ] Reply shows the raw text and the parsed view; a reply with ungrounded Claims shows them flagged in red, with the tab marked
- [ ] Metadata shows hash, tokens, latency, model, endpoint host and the Graph Node that made the call
- [ ] Used by lists the referencing Audit Events and the grounding verdict, and links to the Recommendation's lineage
- [ ] "Download JSON" saves `llm-exchange-<id>.json` containing the Exchange and its `hash`
- [ ] A failed Exchange shows the error text and any raw reply that was captured
- [ ] Open a step of a multi-step Trajectory: the drawer reads "Step k of n in this Trajectory"; Previous is disabled on step 1 and Next on step n, and each opens the neighbouring Exchange in place (the header and the Assistant's "LLM Exchange N" follow). An Exchange that is a Trajectory of one shows no step bar. Metadata shows the Trajectory id and position
- [ ] On step 2 of a lookup Trajectory, Prompt's "Request messages" shows the step-1 tool call (name and arguments) and the tool result the model was given, verbatim
- [ ] Lineage page, as a role with `llm:read`: AI nodes show "View LLM Exchange" and open the same drawer; as a role without `llm:read` the button is absent

### Advisor AI-step summary

- [ ] `advisor`: a Recommendation's AI contribution lists each AI step (Research Tilt, Rationale and memo) with ok or failed, latency and grounded/ungrounded counts in monospace; no prompt or reply text and no "Open exchange" button
- [ ] With the model unreachable, steps show `failed` with a short reason, and the plain rule-based Recommendation is unaffected
- [ ] `relationship_manager`: same summary, client name and email still masked
- [ ] `compliance_officer` (Portfolio page): steps also show "Open exchange", which opens the Exchange drawer

## Research Analyst (one run, top to bottom)

Guide: Act 11. Four uploads of the demo house view (`tests/fixtures/house_view_demo.txt`, 3 Insights each: Information Technology, Utilities, equity) carry the run: copy 1 is reviewed on Report detail, copies 2 and 3 on To review (mouse, then keyboard), and copy 4 is left awaiting review for the Advisor check at the end.

### Setup

- [ ] Fresh database: `uv run python -m app.seeder` and `uv run python -m app.research_seed`, nothing uploaded yet
- [ ] Start the API with `APP_LLM_API_KEY` set: extraction calls the model live

### Landing and access

- [ ] Sign-in screen offers Research Analyst; logging in as `research_analyst` lands on the Research screen's To review tab (URL `/research`), even when the tab was left on another role's page (e.g. `/queue`)
- [ ] Nav shows a single Research item under RESEARCH; it opens on the To review tab (`/research`), with Reports as the second tab (`/research/reports`); the Research nav item stays active on both and on Report detail
- [ ] `research_analyst` sees an Upload Report button in the Research header; nothing else shows it
- [ ] `advisor` and `auditor`: no Research item in the nav, and opening `/research` or `/research/reports` returns them to their own first screen (Queue, Audit), not a Research tab

### Before any upload: To review, the library and a seeded Report

- [ ] To review shows "All caught up" with a check, Upload Report and Browse Reports, and the To review badge reads 0. It is plainly different from loading (throttle and reload: skeletons) and from an error (stop the API and reload: the red "Could not load Reports" line)
- [ ] On the Reports tab, the table lists the 5 seeded Reports, newest first, each with title, kind (PDF/Text), page count, uploader, upload time (UTC), extraction outcome and Awaiting review / Approved / Rejected counts that add up to the Report's Insights
- [ ] Every seeded Report carries a "Human-verified seed" badge and a "Seeded" outcome
- [ ] Throttle the network (DevTools, Slow 3G) and reload: skeleton rows show while the list loads; stop the API and reload: an error line says "Could not load Reports"
- [ ] Open a seeded Report (click its row or title, e.g. the Q2 research update): the header shows title, ID, kind, page count, uploader, upload time (UTC), "Seeded" and "Human-verified seed"; a "Reports" link returns to the library (`/research/reports`)
- [ ] The Insight list is in page order (then ID); each row shows subject, page, direction, confidence and status pills; the first Insight is selected
- [ ] The detail pane shows the subject with its kind (Sector or Asset Class), direction and confidence pills, "Cited on page N", the cited passage, and a read-only Insight Review record at the top (Approved, reviewer `seed`, time, note) with a "Human-verified seed" marker and no Approve or Reject; nowhere does the UI say "decide" or "Decision"
- [ ] The cited page shows in full with the passage highlighted and scrolled into view inside the page box (try an Insight whose passage is low on a long page); the page header carries a "Cited page" pill
- [ ] Switch page with the picker and the previous/next buttons: other pages show unhighlighted and "Back to cited page N" returns; reselecting an Insight returns to its cited page
- [ ] Filter by status: Awaiting review / Approved / Rejected / All with counts; Awaiting review on a seeded Report shows "No Insights in this Report are awaiting review."; reload keeps the filter (`?status=` in the URL)
- [ ] Select an Insight, then reload: the same Insight and page come back (`?insight=` in the URL); copy the URL into a new tab, same result
- [ ] `/research/reports/NOPE` shows "Report not found"; `?insight=9999` on a real Report shows "Insight #9999 is not in this Report" with "Show the first Insight"; `/research?insight=9999` shows "There is no Insight #9999" with "Show the first Insight awaiting review"
- [ ] Throttle the network and open a Report: skeletons for the header, list and page text; stop the API and pick an unloaded page: "Could not load page N of this Report"
- [ ] At 1280px and wider the Insight list and the detail sit side by side, on Report detail and on To review; narrower (DevTools responsive mode, e.g. 1024px), the list stacks above the detail and both stay usable with no horizontal scroll

### Upload dialog and failed uploads

- [ ] Upload Report: focus moves into the dialog on "Choose a file"; Tab and Shift+Tab cycle inside it; Escape, Cancel, the close button or a backdrop click close it and focus returns to Upload Report
- [ ] Unsupported type (e.g. a `.docx` or `.png`): rejected in the dialog with "… is not a PDF or text file", and DevTools Network shows no `POST /api/reports`
- [ ] Over 20 MB (`head -c 21000000 /dev/zero > big.txt`): rejected in the dialog with "big.txt is 20.03 MB, over the 20 MB limit", no request sent
- [ ] Server refusals stay inline: an empty or non-UTF-8 `.txt`, or a `.pdf` that is not a PDF, shows the server's 422 message in the dialog; picking another file clears it and the upload can be retried without reopening
- [ ] Failed extraction: with the model unreachable (no `APP_LLM_API_KEY`), upload any `.txt`: lands on its detail with "Extraction failed: …" and an Upload again button, which reopens the dialog and returns focus to it on close
- [ ] That Report shows the stored error in red and "No Insights, because extraction failed", and its pages can still be read; on the Reports tab it has a red "Extraction failed" pill with an alert icon and text (hover shows the stored error), and its row is marked
- [ ] A Report that succeeded with no Insights shows the neutral "No Insights were extracted from this Report" with its page count, and its pages can still be read (no fixture ships one; check in code review or with a DevTools response override of `GET /api/reports`)

### Copy 1: upload, then review on Report detail with the mouse

- [ ] Upload the demo house view, picked and then (next copies) by drag and drop (the zone highlights on drag-over): the file name and size show, the title placeholder is the file name; type the title "Demo house view, copy 1" (an empty title keeps the file name). Upload and extract shows "Extracting Insights from your Report…" with every control disabled, and Escape or a backdrop click does nothing; it then closes and lands on the new Report's detail with 3 Insights awaiting review (Information Technology, Utilities, equity), and the Reports tab lists it newest first with Awaiting review 3. Note its Report ID (`RPT-…`)
- [ ] Open it with the Awaiting review filter. Only an Insight awaiting review shows Approve and Reject…, at the top of the detail pane, with copy beside them saying an Insight Review is final; approved and rejected Insights show the read-only record there instead. Neither appears for any other role (the server also answers 403 to `POST /api/insights/{id}/decision` from `advisor`)
- [ ] Passage-not-found warning (on copy 1, while its Insights await review): in DevTools, override the response of `GET /api/reports/{id}/pages/{n}` with text missing the passage: the page shows unhighlighted with "Cited passage not found verbatim on page N", and Approve and Reject… stay enabled on an Insight awaiting review
- [ ] Failures first, while all 3 are awaiting review: stop the API and Approve Information Technology: an inline error in the detail pane says the Insight Review was not saved, and the selection stays; Reject… Utilities with a note: it fails too and keeps its note, so reopening Reject… shows it for a retry. Start the API again (same environment) and reload
- [ ] Approve Information Technology without a note: the button reads "Saving…" and both actions disable while the request runs (double-clicking sends one `POST …/decision` in DevTools Network); the Insight's row turns Approved, the filter counts and the Reports tab's Awaiting review count drop at once (before the refetch lands), a notice says "Approved Information Technology (Insight #N). Showing the next Insight awaiting review.", and the selection moves to the next Insight awaiting review in page order
- [ ] Reject requires a note: on Utilities, Reject… opens a dialog with the note focused; "Reject Insight" stays disabled while the note is empty or only spaces; Tab and Shift+Tab stay inside; Escape, Cancel, the close button or a backdrop click close it without a request and focus returns to Reject…
- [ ] Reject Utilities with a note saying why (e.g. "Valuation call only; not a view we act on"): it turns Rejected and its record shows the note, reviewer `research_analyst` and the time
- [ ] Approve equity with a note: "Approval note (optional)" is collapsed; expanding it shows a note field; approving records the note, and selecting that Insight again shows it in the read-only record with reviewer `research_analyst` and the time
- [ ] The last Insight awaiting review was just reviewed: the selection stays on it (now read-only with its outcome, reviewer, time and note) and the detail says "This Report is fully reviewed"

### Copies 2 and 3: To review with the mouse, then the keyboard

- [ ] Upload copy 2, then open To review: one group for it, with its title (a link to its Report), uploader `research_analyst`, upload time (UTC) and "3 to review"; its 3 Insights are in page order, without status pills, and the first is selected. The badge reads 3, matching the Reports tab's Awaiting review count. Upload copy 3: the newer copy's group comes first and the badge reads 6
- [ ] Selecting an Insight shows "From <Report title>" above the same detail, cited page and highlight as Report detail; `?insight=` is in the URL (`&page=` too while another page is read), and a reload or the URL in a new tab restores it
- [ ] Approve and reject from To review behave as on Report detail (optional approval note, required reject note, "Saving…", inline errors); the Insight leaves the list, and the group count, the badge and the Reports tab's count drop at once; the selection moves to the next Insight in inbox order, into the next group after a group's last Insight
- [ ] 409 race: open the same Insight awaiting review in two browser sessions (a normal and an incognito window, both `research_analyst`); approve in one, then approve or reject in the other: a non-blocking notice says "Already reviewed by someone else…", the Insight refreshes to the first session's outcome, and the selection advances; nothing is recorded twice on the audit trail. A 409 on the last Insight awaiting review keeps it selected and, once refreshed, shows the other session's Insight Review read-only, with no Approve or Reject
- [ ] Reviewing the last Insight of a group removes the group
- [ ] A link to an Insight reviewed since (e.g. one from copy 1) opens it read-only with "This Insight is no longer awaiting review"
- [ ] Keyboard hints: Approve shows `A`, Reject… shows `R`, the reject dialog's Cancel shows `Esc`, and each list has Previous (`K` `↑`) and Next (`J` `↓`) buttons with "Insight N of M"; every shortcut works by clicking its button too
- [ ] Open copy 3 on Report detail with the Awaiting review filter: `j`/`k` move through the filtered list only, skipping Insights already reviewed
- [ ] Keyboard-only review of what is left (put the mouse away): on To review, `j`/`↓` and `k`/`↑` move the selection in inbox order, the selected row takes a visible focus ring and scrolls into view, a screen reader (VoiceOver: Cmd+F5) announces it as current, and `?insight=` follows in the URL; `a` approves and the selection advances; `r` opens Reject with the note focused (no "r" typed into it), type a note, Tab to "Reject Insight" and press Enter: it is rejected and the selection advances; `a` on the last shows "All caught up" with the notice above it, the badge reaches 0, and the URL has no `?insight=`.
- [ ] Shortcuts stay out of the way: typing `a`, `r`, `j` or `k` in the approval note or the reject note only types the letter (nothing is approved, no dialog opens, the selection stays); with the reject dialog open, `j`, `k`, `a` do nothing and Escape closes it, returning focus to Reject…; with the Upload Report dialog open they do nothing either (Escape closes it unless it is extracting, and focus returns to Upload Report); on a reviewed Insight (e.g. a seeded one) `a` and `r` do nothing (after a 409 on the last Insight awaiting review, a quick second `a` before the refresh lands only gets another "Already reviewed" notice); with the Read page picker focused, arrows change the page, and with the page text focused they scroll it; Cmd+R / Ctrl+R still reloads; for `advisor` and `auditor` there is no Research screen to press them on

### Copy 4 and the downstream Advisor check

- [ ] Upload copy 4 and leave its 3 Insights awaiting review (badge 3). Note its Report ID
- [ ] Log in as `advisor`, open C001 from the Queue: the Approved research panel lists approved Insights on sectors and Asset Classes C001 holds, newest first, so rows from copies 2 and 3 sit above copy 1's. Find copy 1 by its Report ID: its Information Technology and equity rows are there, each with direction and confidence pills, a `<copy 1 ID> p.N` citation (click it: the quote is the cited passage) and reviewer `research_analyst` with the time; seeded rows show "Human-verified seed"
- [ ] No row cites copy 1's ID for Utilities: its rejected Insight is absent, although C001 holds Utilities (look-through table); likewise no Insight rejected on copies 2 and 3 appears under their IDs. No row cites copy 4's ID (all 3 still awaiting review), although C001 holds those sectors and equity
- [ ] As `research_analyst`, approve copy 4's Information Technology. As `advisor`, reload C001: it now tops the panel (copy 4 has the newest IDs), cited to copy 4's ID; its Utilities and equity are still absent
- [ ] The panel's states: throttle and reload: "Loading approved research…"; with the API stopped after the page loaded, reload: the page's own error line (the panel's "Could not load approved research" shows if only `GET /api/insights` fails, e.g. blocked in DevTools)

## Supersession and clean portfolio

- [ ] Rerun analysis: open recommendations become Superseded
- [ ] C005 still produces no action

## API-only roles (curl or <http://localhost:8000/docs>)

- [ ] `platform_owner`: `GET /api/health`; `PATCH /api/config` changes the next run
- [ ] `portfolio_manager`: read-only

## Optional

- [ ] Tamper with a copy of `data/app.db`; Verify chain names the first broken link

## Notes

- Every LLM call is live, so it costs money and the first run is slower (one LLM call per portfolio narrative)
- Config and Health are read-only screens; changes go through `PATCH /api/config`
- The default is OpenRouter (`anthropic/claude-sonnet-5.5`); `APP_LLM_MODEL` and `APP_LLM_BASE_URL` change it
