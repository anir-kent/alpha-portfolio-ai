# Portfolio Rebalancing

An advisor-assist platform that detects portfolio drift, turns market research into portfolio-specific insights, and recommends explainable rebalancing actions that a human reviews and approves. It never executes trades.

## Language

### Clients and holdings

**Client**:
A person whose investments an advisor manages; carries a risk profile, objectives, horizon, liquidity needs and restrictions.
_Avoid_: Customer, account holder

**Portfolio**:
The set of holdings belonging to one Client, evaluated against one Target Allocation.
_Avoid_: Account, book

**Holding**:
A quantity of one Instrument held in a Portfolio.
_Avoid_: Position (except in "single-position limit")

**Tax Lot**:
One acquisition of an Instrument inside a Holding, with its date, quantity and cost per unit; a Holding is the sum of its Tax Lots.
_Avoid_: Lot (on its own), tranche

**Instrument**:
A tradable item in the asset universe (equity, fund, ETF, bond, cash, structured product) with an asset class, and sector exposure where applicable.
_Avoid_: Security, asset (ambiguous with Asset Class)

**Asset Class**:
A top-level category of Instruments (e.g. equity, bond, cash) used for allocation targets.

**Risk Profile**:
A Client's assessed risk tolerance band; determines default Target Allocation and suitability limits.

**Restriction**:
A Client-specific exclusion of an Instrument or sector.

### Drift

**Target Allocation**:
The intended weight of each Asset Class in a Portfolio, per Client's Risk Profile.
_Avoid_: Model portfolio, benchmark

**Asset-Class Drift**:
The absolute percentage-point deviation of an Asset Class's actual weight from its target weight.

**Tilted Target**:
The Target Allocation after the allowed Research Tilts are applied; the weights a Recommendation trades towards.
_Avoid_: Tactical target, adjusted target

**Tolerance Band**:
The warn and breach thresholds for Asset-Class Drift, configurable per Risk Profile.

**Portfolio Drift**:
Half the sum of absolute Asset-Class Drifts: the share of the Portfolio that would have to move to return to target.

### Analysis

**Analysis Run**:
One on-demand scoring of every Portfolio, ending completed, completed with warnings (an AI step failed after the results were recorded), failed or interrupted. The latest run with recorded results is current; only one can be in flight at a time.
_Avoid_: Job, batch, analysis (on its own)

**Run Step**:
One named stage of an Analysis Run, with an outcome of pending, running, done, failed or skipped.
_Avoid_: Phase, task, stage

### Research

**Report**:
A source document (research, house view, outlook) ingested into the platform.

**Insight**:
A cited, structured claim extracted from a Report (e.g. a sector view), always traceable to a Report passage.
_Avoid_: Signal, finding

**Insight Review**:
A Research Analyst's final approval or rejection of an Insight; an Insight not yet reviewed is awaiting review, and only approved Insights can inform a Research Tilt.
_Avoid_: Insight Decision, validation

**Research Tilt**:
A bounded adjustment to the weight of an Asset Class or sector, chosen by the Rebalancing Agent from approved Insights; the engine sizes it within configured bounds and validates it.

**Rebalancing Agent**:
The LLM agent that, for one Portfolio in an Analysis Run, chooses the Research Tilts and the trade options and submits its choices for the engine to validate.
_Avoid_: Tilt agent, recommendation agent, robo-adviser

**Rebalancing Plan**:
A Rebalancing Agent's submitted choices for one Portfolio: a size per offered Insight and its trade options. It becomes a Recommendation only once the engine validates it.
_Avoid_: Proposal, submission, draft

**Chunk**:
One retrievable piece of a Report produced by Docling's HybridChunker, with a stable uuid5 id, its page and its section headings. An Insight cites exactly one Chunk.
_Avoid_: Segment, passage (a passage is the quoted text inside a Chunk), document

**Report Index**:
A Report's Chunks: stored in SQLite as the record of truth and embedded in the vector store for retrieval. The vector store can always be rebuilt from SQLite.
_Avoid_: Vector DB, embeddings, collection (on their own)

**Retrieval Query**:
One fixed, versioned query per taxonomy subject used to retrieve candidate Chunks from a Report during Insight extraction.
_Avoid_: Prompt, search, question (a Question is asked of the Copilot)

**Retrieval Provenance**:
What retrieval did for one Insight extraction, recorded on its `insight_extracted` Audit Event: the Retrieval Queries, the retrieved and reranked Chunk ids with pages, scores and ranks, and the embedding, rerank and chunker versions.
_Avoid_: Trace, retrieval log

### Recommendation and decision

**Recommendation**:
The proposed set of Trade Lines for one Portfolio from one Analysis Run, with rationale and citations. Modifying it creates a new linked version.
_Avoid_: Advice, proposal, suggestion

**Trade Line**:
One proposed buy or sell of an Instrument within a Recommendation.
_Avoid_: Order, trade (nothing is executed)

**Suitability Rule**:
A deterministic check of a Recommendation or Portfolio against a Client's profile, limits and Restrictions; returns pass, warning or breach with the numbers behind it.

**Suitability Exception**:
A Recommendation with a Suitability Rule breach that needs Compliance sign-off to proceed.

**Decision**:
A human's accept, modify or reject of a Recommendation, with captured rationale.
_Avoid_: Approval (only one outcome of a Decision)

**Audit Event**:
An append-only, hash-chained record of an Insight, Recommendation, Suitability result or Decision, linked to its lineage.
_Avoid_: Log entry

### Grounding

**Claim**:
One statement an LLM makes about a Portfolio, Recommendation or asset, with its citations.

**Grounded**:
A Claim whose Report citations quote a real Report page (or, for an Insight, its cited Chunk) verbatim, whose engine citations name real engine figures, and whose numbers all match those figures. Anything else is flagged ungrounded: kept out of memos but still shown to the Advisor.

### Transparency

**LLM Exchange**:
One model call and its reply: the messages sent, reply schema, raw reply, model, prompt version, timing, token counts, outcome and the Graph Node that made the call. Every Exchange is a live call; rows written before recorded mode was removed keep the label they were written with. An Audit Event can point to the Exchange that produced it.
_Avoid_: Log entry, trace, transcript

**LLM Trajectory**:
The ordered LLM Exchanges, with the lookups the model asked for between them, that together produce one outcome such as one Answer; a single-call step is a Trajectory of one Exchange.
_Avoid_: Trace, run, session, chain

**LLM Graph**:
The compiled LangGraph graph of named nodes and edges that is one LLM step's control flow, such as the pipeline graph every Analysis Run and Report step calls through. Its topology is code, versioned with the step's prompt.
_Avoid_: Chain, agent

**Graph Node**:
One named node of an LLM Graph, such as `generate` in the pipeline graph. Each LLM Exchange records the Graph Node that made its call.
_Avoid_: Step (a Run Step is something else), stage

**Request budget**:
The most model requests one Answer's LLM Trajectory may make, lookups and Self-correction included (a setting, default 6). A Trajectory that would go over it fails the turn with reason `budget_exhausted`; every Exchange it made stays anchored.
_Avoid_: Step limit, max iterations, quota

**Self-correction**:
The one retry an Answer's first draft gets when grounding rejects some of its Claims: the model is told each failing Claim and its issues, and Claims still ungrounded in the second draft are kept, flagged. A draft exposing PII is never self-corrected.
_Avoid_: Reflection, repair, regeneration

### Copilot

**Copilot**:
The conversational helper available on every screen. For every role it answers Questions about the platform's own data and workings, using only what the asking user is permitted to see. For an Advisor it also nudges towards Copilot Functions and runs one only when the Advisor picks it. It may prepare and save work, such as starting an Analysis Run, but never makes a Decision or an Insight Review, never executes a trade, and never produces figures the engine did not compute.
_Avoid_: Assistant, chatbot, agent

**Copilot Function**:
One named operation the Copilot can choose to run for an Advisor, such as Run Analysis or proposing Trade Lines, described so the Copilot can tell when it applies. It refuses, with the reason, when it cannot be done, for example when there is no current Analysis Run. A Copilot Function that changes something waits for the Advisor's approval and is recorded as an Audit Event.
_Avoid_: Tool, command, skill, action

**Conversation**:
The sequence of Questions and Answers one user has with the Copilot during one login session; it ends at logout or session expiry and cannot be resumed.
_Avoid_: Chat, thread, session

**Question**:
One message a user sends to the Copilot, together with the Screen Context current when it was asked.
_Avoid_: Prompt, query

**Answer**:
The Copilot's reply to one Question, made of Claims that are grounding-checked like any other LLM output.
_Avoid_: Response, completion

**Screen Context**:
The data and metadata behind the screen the user is on, rebuilt by the server from the screen's identity and the user's permissions, never taken from what the browser displays.
_Avoid_: Page data, context window

**Suggested Question**:
A predefined Question offered on a screen. A shortcut: asking one is asking an ordinary Question, and the Copilot answers it live like any other.
_Avoid_: Canned question, FAQ

**Focused Client**:
The one Client a Conversation's Copilot Functions currently act on, set when the Advisor picks or names a Client, or opens the Copilot from that Client's Portfolio. A Conversation has at most one at a time.
_Avoid_: Selected client, current client, active account

**Suggested Function**:
A next step the Copilot offers the Advisor alongside an Answer. Picking one is a shortcut for asking for it; the Copilot then decides what to run.
_Avoid_: Button, action, shortcut

**Result Card**:
The structured view of one Copilot Function's result shown beside the Answer, holding the engine's figures exactly as the screen it links to shows them.
_Avoid_: Widget, tile

**Workflow State**:
What the Copilot works on within a Conversation: the current Analysis Run and the Focused Client. The Copilot reads it with every Question.
_Avoid_: Session state, context

**Out-of-Scope Refusal**:
The fixed Answer given to a Question outside the platform's domain, such as general investment advice, market predictions or Clients the user cannot see.
_Avoid_: Rejection, block
