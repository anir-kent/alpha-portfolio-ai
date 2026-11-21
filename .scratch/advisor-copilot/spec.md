Status: ready-for-agent

# Advisor Copilot: an agentic, LangGraph-built copilot that drives the Advisor's workflow

Vocabulary follows `GLOSSARY.md`, in particular its **Copilot** section: **Copilot**, **Copilot Function**, **Conversation**, **Question**, **Answer**, **Screen Context**, **Focused Client**, **Suggested Question**, **Suggested Function** and **Out-of-Scope Refusal**. The Copilot is the evolved and renamed Assistant. This repo keeps no ADRs (POC); the decisions below are the record.

## Problem Statement

An Advisor's work today is spread across screens. To work out "which Client needs me, and why now", the Advisor opens the Queue. They start an Analysis Run from a standalone button and modal. Then they open a Portfolio to read drift, risk and suitability, open the Recommendation panel to see the Research Tilt and Trade Lines, and find the advisor memo somewhere else. The Assistant can explain what is on a screen, but it is read-only. It cannot do any of this work, and it never suggests what to do next.

The result is that the Advisor drives the whole workflow from memory. They have to know which step comes next, which prerequisites must be in place, and which screen holds each piece. The platform has every capability the Advisor needs, but no agent that works through the workflow with them.

## Solution

Advisors land on a full-page **Copilot** screen, a chat-only page that becomes their first screen in nav order. The Queue and every other screen stay reachable from the nav. The same Copilot is also available as the existing drawer on every other screen, and both share one Conversation per login.

The Copilot is an **agent**. An LLM reads the Advisor's message, the workflow state (current Analysis Run, Focused Client, what has been done so far in the Conversation) and the descriptions of its tools. It decides which tools to call, in what order, and when to stop. It can chain several tools in one turn, for example "There's no current run, so I'll run analysis, then show who needs attention, then explain drift for the top Client." It ends every turn with a grounded Answer, any result cards produced, and a row of pills: Suggested Questions and Suggested Functions it chose itself. Clicking a pill simply sends that request to the agent.

The agent's tools are the eight **Copilot Functions** plus the existing read-only lookups:

- Run Analysis
- Who needs attention now
- Explain drift
- Check risk
- Check suitability
- Suggest Research Tilt
- Propose Trade Lines
- Write advisor memo

When a tool cannot do what is asked, for example because there is no current Analysis Run, no Focused Client, or no approved Insight for this Client, it returns the reason. The agent then decides how to recover: it calls another tool, asks the Advisor, or explains that a Research Analyst must approve an Insight.

**Writes pause for the Advisor.** Run Analysis and Write advisor memo interrupt the graph and show a confirm card. Approve resumes the graph, and Reject tells the agent the Advisor declined. While Run Analysis runs, a live progress card streams Run Steps in the chat, and the agent continues with the results in the same turn.

The Copilot never makes a Decision or an Insight Review, never executes a trade, and never produces a figure the engine did not compute: every number comes from a tool, and every Answer is grounding-checked. Research Analysts, Compliance Officers and Auditors keep the drawer with Questions and Answers only, because the Copilot Function tools are not bound for their roles.

## User Stories

### Landing and layout

1. As an Advisor, I want to land on the Copilot page when I log in, so that my day starts from an agent rather than a table.
2. As an Advisor, I want the Copilot page to be chat-only, so that the copilot-first experience is not cluttered by a second Queue.
3. As an Advisor, I want "Copilot" as the first nav item, with Queue right after it, so that I can reach the full Queue in one click.
4. As an Advisor, I want the Copilot to greet me with pills suited to the current state, such as Run Analysis when there is no run, so that I know what I can do without typing.
5. As an Advisor, I want the Copilot drawer on every other screen to continue the same Conversation, so that I don't lose my place when I open a Portfolio.
6. As an Advisor, I want my Conversation to end at logout, as today, so that nothing from one session leaks into the next.
7. As a Research Analyst, Compliance Officer or Auditor, I want the drawer to keep answering my Questions as before, so that the Advisor-only change doesn't break my work.
8. As a non-Advisor, I want never to be offered Copilot Functions, so that I'm not offered work my role can't do.

### Agent-driven workflow

9. As an Advisor, I want to say what I want in plain words ("who should I call today?") and have the Copilot work out which tools to use, so that I don't need to know the workflow.
10. As an Advisor, I want the Copilot to chain steps on its own when one leads naturally to the next, such as running analysis and then showing who needs attention, so that one request gets me to the answer.
11. As an Advisor, I want the Copilot to work out missing prerequisites (no run, no Focused Client) and either fix them with a tool or ask me, so that I'm never stuck on an error.
12. As an Advisor, I want to be told plainly when something only someone else can fix, such as a Research Analyst approving an Insight, so that I know a Research Tilt is blocked.
13. As an Advisor, I want each turn to end with the Copilot's suggested next steps as pills, so that the next step is one click away.
14. As an Advisor, I want the pill row to mix Suggested Questions and Suggested Functions, and to tell me which kind each pill is, so that I can tell asking from doing.
15. As an Advisor, I want clicking a pill to behave exactly like typing its text, so that pills are just shortcuts.
16. As an Advisor, I want to see which tools the Copilot used in each turn (its LLM Trajectory summary), so that I can follow how it reached the answer.
17. As an Advisor, I want a turn that runs out of Request budget to tell me so, with the cards it already produced kept, so that a long chain doesn't fail silently.

### Human approval of writes

18. As an Advisor, I want the Copilot to pause and show me a confirm card before it starts an Analysis Run or writes a memo, so that nothing changes without my say-so.
19. As an Advisor, I want the confirm card to say what will happen, for example "Start an Analysis Run over 40 Portfolios", so that I approve knowingly.
20. As an Advisor, I want Reject to tell the Copilot I declined, so that it carries on sensibly rather than retrying.
21. As an Advisor, I want a pending confirm card to survive a page reload, so that a refresh doesn't lose the paused turn.
22. As an Advisor, I want a stale confirm card to stop working once the Conversation has moved on, so that I can't approve something out of date.

### Result cards

23. As an Advisor, I want each tool's result shown as a structured card of engine figures, so that the numbers are exact and easy to scan.
24. As an Advisor, I want the Copilot's Answer to explain what the cards mean for this Client, so that I get the "so what".
25. As an Advisor, I want every figure in the Answer to be grounded in tool results, and anything ungrounded to be flagged, so that I can trust what the Copilot says.
26. As an Advisor, I want each card to link to the screen that holds the full detail, so that I can make a Decision there.

### Focused Client

27. As an Advisor, I want to say "focus on Rahul" or click a Client on the attention card and have that Client become the Focused Client, so that follow-up requests act on them.
28. As an Advisor, I want opening the Copilot from a Portfolio screen to make that Portfolio's Client the Focused Client, so that the drawer is already on the right Client.
29. As an Advisor, I want names matched only among Clients I can see, so that I never reach a Client outside my permissions.
30. As an Advisor, I want the Copilot to ask me to choose when a name matches several Clients, so that it doesn't guess.
31. As an Advisor, I want the Focused Client shown as a chip at the top of the chat, so that I always know who the Copilot is working on.
32. As an Advisor, I want to clear or change the Focused Client, so that I can move on to the next Client.
33. As an Advisor, I want the Focused Client to carry over between the Copilot page and the drawer, so that switching screens doesn't reset it.

### Run Analysis in the chat

34. As an Advisor, I want Run Analysis to be something the Copilot does rather than a standalone button and modal, so that the whole workflow lives in one place.
35. As an Advisor, I want Run Step progress (Load inputs, Score Portfolios, Record run, Priority narratives, Recommendation narratives) to stream as a live card in the chat, so that I can watch the run without leaving the Conversation.
36. As an Advisor, I want the run card to show the final outcome (completed, completed with warnings, failed or interrupted), so that I know whether the results can be trusted.
37. As an Advisor, I want the Copilot to continue in the same turn once the run finishes, for example by showing who needs attention, so that the flow feels continuous.
38. As an Advisor, I want the Copilot not to start a second run while one is in flight, and to tell me so, so that runs don't collide.
39. As an Advisor, I want reloading during a run to reattach to the live progress, so that a refresh doesn't lose the run card.

### The eight Copilot Functions

40. As an Advisor, I want **Who needs attention now** to show the top Clients from the current run's Queue with their Opportunity Score and priority narrative, so that I can answer "which Client, and why now".
41. As an Advisor, I want the attention card to end with an "Open full Queue" link, so that I can see everyone.
42. As an Advisor, I want **Explain drift** to show the Focused Client's Asset-Class Drift and Portfolio Drift against their Tolerance Bands, so that I see what is out of line.
43. As an Advisor, I want **Check risk** to show the Focused Client's risk figures as the engine scores them, so that I understand the urgency.
44. As an Advisor, I want **Check suitability** to show each Suitability Rule's pass, warning or breach result with the numbers behind it, for the Portfolio and for its Recommendation, so that I spot any Suitability Exception.
45. As an Advisor, I want **Suggest Research Tilt** to show the Research Tilt with the approved Insights and Report passages behind it, so that I see how research shaped the proposal.
46. As an Advisor, I want **Propose Trade Lines** to show the Recommendation's Trade Lines and post-trade weights, so that I can review the rebalance.
47. As an Advisor, I want **Write advisor memo** to generate a new memo for the current Recommendation version, so that I have an up-to-date write-up.
48. As an Advisor, I want earlier memos kept, so that the audit trail shows every version.

### Boundaries

49. As an Advisor, I want the Copilot to refuse to make a Decision for me, so that accept, modify and reject stay my call.
50. As an Advisor, I want an Out-of-Scope Refusal for investment advice or market predictions, as today, so that the Copilot stays inside the platform's domain.
51. As a Compliance Officer, I want Suitability Exceptions to still reach me through Approvals, so that the Copilot cannot bypass sign-off.
52. As a Research Analyst, I want the Copilot never to approve or reject an Insight, so that Insight Review stays a human step.

### Glass box and audit

53. As an Auditor, I want every write to be recorded as an Audit Event with the Advisor as actor and the Copilot as channel, so that I can tell what was done through the Copilot.
54. As an Auditor, I want each Advisor approval or rejection at an interrupt to be recorded, so that the human-in-the-loop moment is auditable.
55. As an Auditor, I want every model call in a turn captured as an LLM Exchange in one LLM Trajectory anchored in the audit chain, so that every tool choice the agent made is inspectable.
56. As an Auditor, I want an Analysis Run started from the Copilot to produce the same results as one started any other way, so that the channel doesn't change the numbers.

### Demo

57. As the demo presenter, I want the compiled Copilot graph rendered as a diagram (nodes per Copilot Function), so that I can show the agent's architecture.
58. As the demo presenter, I want a scripted Conversation (Run Analysis → Who needs attention now → focus a Client → Propose Trade Lines → Write advisor memo) that runs end to end on the fake chat model, so that I can walk an interviewer through the flow reliably.
59. As the demo presenter, I want the manual e2e checklist updated for the Copilot flow, so that I can rehearse it on the live model.

## Implementation Decisions

### LLM layer (hard rule)

- Every agent and every model call goes through the existing LLM layer. Models are LangChain chat models from the existing chat-model factory on the captured transport, tools are LangChain tool definitions, and the agent's control flow is a hand-built LangGraph state graph.
- Not used: LangChain's agent constructors (such as `create_agent`) and LangGraph's prebuilt agent helpers (`ToolNode`, `tools_condition`, `create_react_agent`). Routing and tool execution are explicit graph nodes and edges.
- No new code calls a model provider's SDK or HTTP API directly. The chat-model factory is the only module allowed to import a provider SDK, and an architecture guard test enforces this.
- Capture, LLM Exchanges, LLM Trajectories, the Request budget, grounding and Self-correction keep working as they do for the Assistant today.

### Agent-driven, not deterministic routing

- The LLM decides which tools to call, with what arguments, in what order, and when to stop, using the tool descriptions and the workflow state. No code decides workflow order, checks prerequisites up front, or filters suggestions.
- Pills are quick replies. Clicking one sends its text as an Advisor message, and the agent decides what to do with it.
- The LLM chooses the Suggested Questions and Suggested Functions as part of its structured Answer.
- Tool descriptions carry the workflow knowledge: what each tool does, when it applies, what it needs (for example "needs a current Analysis Run and a Focused Client") and what usually follows it. Prompt and description quality is the main lever for behaviour.

### Graph shape

The Copilot graph is the Assistant graph evolved. Its state is the Conversation's messages plus the **workflow state**: current Analysis Run (id, status), Focused Client, the result cards produced this turn, the pending interrupt, and the request count.

Nodes:
- **`copilot`**: the LLM node. The model has the role's tool set bound, and its prompt contains the workflow state.
- **One node per Copilot Function**: `run_analysis`, `who_needs_attention`, `explain_drift`, `check_risk`, `check_suitability`, `suggest_research_tilt`, `propose_trade_lines`, `write_memo`. There is also one node each for `focus_client` and the read-only lookups. Each node executes its tool call, appends the tool result and any result card to state, and updates the workflow state.
- **`validate`**: grounding and PII checks on the candidate Answer, with one Self-correction loop back to `copilot`.
- **`budget_exhausted`**: ends the turn when the Request budget is spent, keeping the cards already produced.

Edges:
- `START → copilot`, or `budget_exhausted` when over budget.
- `copilot →` a conditional edge on the model's tool calls, routing each call to its named node. With no tool calls, it goes to `validate`.
- Every tool node `→ copilot`, or `budget_exhausted` when over budget.
- `validate → END`, or back to `copilot` for Self-correction.

- If a model reply contains several tool calls, they are executed in order through their nodes. Parallel calls can be handled sequentially, because tools share the turn's database session.
- The compiled graph can be rendered as a diagram for the demo.
- Request budget default rises from 6 to 12, still a setting.

### Tools

- One tool set: the eight Copilot Functions, `focus_client` (set, change or clear by Client id or name), and the existing read-only lookups. It is bound per role. Advisors get all of it, and other roles get only the read-only lookups. Role filtering is a security guardrail, not workflow logic.
- Each tool calls the same services and view builders the screens use, so its figures match the screens. Each returns citable engine figures for grounding, plus a result card payload.
- Tools take a Client from the Focused Client unless the model passes one explicitly. Every Client lookup is permission-checked, and name matching covers only Clients the user can see. An ambiguous name returns the candidates, and the agent asks the Advisor.
- A tool that cannot do its job returns a structured refusal with a reason, such as `no_current_run`, `no_focused_client`, `no_approved_insight`, `no_recommendation` or `run_in_flight`. It does not raise. The agent decides how to recover.
- The eight functions map to existing capabilities:

  | Function | Kind | Backed by |
  |---|---|---|
  | Run Analysis | write | the existing run service |
  | Who needs attention now | read | the current run's Queue, top N, with priority narratives |
  | Explain drift | read | the engine's drift figures |
  | Check risk | read | the risk component of priority |
  | Check suitability | read | Portfolio and post-trade Recommendation Suitability results |
  | Suggest Research Tilt | read | the Recommendation's Research Tilt with approved Insights and passages |
  | Propose Trade Lines | read | the Recommendation's Trade Lines and post-trade weights |
  | Write advisor memo | write | the existing narrative LLM Graph step, producing a new memo for the current Recommendation version |

### Human-in-the-loop via interrupts

- The `run_analysis` and `write_memo` nodes call LangGraph `interrupt()` with a confirm payload (what will happen, and for which Client or how many Portfolios) before doing anything.
- The graph is compiled with a SQLite-backed LangGraph checkpointer, with one thread per Conversation, so a paused turn survives reloads and is resumable.
- Resuming takes Approve or Reject. Approve runs the write. Reject returns a "declined by the Advisor" tool result, and the agent continues.
- Each resume decision is recorded as an Audit Event.
- A Conversation with a pending interrupt accepts only a resume decision for that interrupt until it is resolved. A new message cancels the pending interrupt as rejected.

### Run Analysis inside a turn

- After approval, `run_analysis` starts the run through the existing run service and waits for it to finish. The single-run-in-flight rule is unchanged.
- The UI shows the live progress card from the existing run progress stream, using the run id that the turn exposes as soon as the run starts.
- When the run finishes, the node returns its outcome and updates the workflow state, and the agent continues in the same turn, typically with `who_needs_attention`.
- The standalone Run Analysis button and modal are removed for Advisors. Any other role that may start runs keeps them.

### Memo regeneration

- `write_memo` produces a new memo for the current Recommendation version through the existing narrative step and grounding, with no new Recommendation version. Earlier memos stay append-only, the newest is shown, and the Audit Event records the Copilot as channel.

### API

- The existing Conversation and Question endpoints are kept, renamed or aliased to the Copilot. A turn's response carries:
  - the Answer (Claims, Suggested Questions, Suggested Functions),
  - the result cards produced, in order,
  - the LLM Trajectory summary (tools called),
  - the workflow state (Focused Client, current run),
  - any pending interrupt's confirm payload.
- New operations:
  - **Resume a pending interrupt** with Approve or Reject.
  - **Get a running turn's run id or progress**, so the progress card can attach while the turn is still waiting on the run.
- Opening the Copilot from a Portfolio screen passes that Screen Context, and the turn sets the Focused Client from it.
- Every operation is permission-checked. Frontend API types are regenerated from the OpenAPI schema, as today.

### Audit

- Writes triggered by the Copilot carry a Copilot channel marker on their existing Audit Events (the run's events and the memo's event). The actor stays the Advisor.
- Interrupt Approve and Reject decisions are new Audit Events.
- Each turn's LLM Trajectory, including every tool-choosing model call, is anchored as Answers are today.

### Frontend

- A new Copilot route, first in nav order for Advisors, so it becomes their landing screen through the existing "first visible nav item" rule.
- The page is chat-only. Its building blocks are message list, pill row, result cards, confirm card (bound to the pending interrupt), run progress card, Focused Client chip and trajectory summary, and the drawer reuses the same ones.
- Result cards reuse existing presentation components where they exist, and each links to its full screen.
- The frontend's Assistant components and copy are renamed to Copilot.

### Glossary

- `GLOSSARY.md` records: Assistant → Copilot, Copilot Function (chosen by the Copilot, refuses with a reason, writes wait for approval), Suggested Function (a shortcut for asking), Focused Client.

## Testing Decisions

- **What makes a good test:** it exercises external behaviour through the public HTTP API and asserts on what the Advisor, an Auditor, or the recorded model requests would observe: the tools exposed to the model, tool results, cards, Audit Events. It never asserts on private state or internal helpers.
- **One seam: the Copilot over the HTTP API, with a scripted model behind the real capture.** This is the existing Assistant seam. The scripted model plays the LLM's part by returning chosen tool calls and final Answers, so tests drive the agent's decisions deterministically while every node, interrupt, tool, capture and audit path runs for real. Through this seam, the tests cover:
  - **tool binding:** Advisors' model requests carry every Copilot Function tool with its description, and other roles' carry only the read-only lookups;
  - **each of the eight functions:** when the scripted model calls the tool, it returns a card whose engine figures match the existing screen endpoints for the same Portfolio or Recommendation;
  - **structured refusals:** each reason returns as a tool result to the model and the turn continues, with no exception;
  - **chaining:** several tool calls in one turn run in order, each card appears in the response, and the Request budget ends a long chain with the cards kept;
  - **interrupts:** `run_analysis` and `write_memo` pause and return a confirm payload, Approve runs the write, Reject returns "declined" to the model, a reload resumes the same paused turn, a new message cancels the pending interrupt, and each decision is audited;
  - **Run Analysis in a turn:** the run starts after approval, its progress is visible on the existing stream during the turn, the turn continues after completion with the updated workflow state, and `run_in_flight` is returned when a run is already going;
  - **Focused Client:** set by tool, by Screen Context and by name among visible Clients only, ambiguous names returning candidates, and carrying over between page and drawer;
  - **memo regeneration:** a new memo is appended, the old one kept, and the Copilot channel recorded;
  - **guardrails:** grounding, Self-correction and PII checks still hold, and Out-of-Scope Refusal still works;
  - **audit:** writes name the Advisor and the Copilot channel, and every model call of a turn is in its anchored LLM Trajectory.
- **The scripted end-to-end Conversation** (Run Analysis → Who needs attention now → focus a Client → Propose Trade Lines → Write advisor memo) is one test on the same seam.
- **Architecture guards:**
  - Any module other than the chat-model factory importing a model provider SDK fails a test.
  - The Copilot graph using LangGraph's prebuilt agent helpers or LangChain agent constructors fails a test.
- **Agent quality is not unit-tested.** Whether the live LLM picks sensible tools is a prompt and description concern. It is covered by extending the existing Assistant eval with a few workflow cases (for example "who should I call today?" with no run leads to `run_analysis`, and "show Trade Lines" with no Focused Client leads to `focus_client` or a question) and by the manual e2e checklist.
- **Not tested again:** engine numbers, which the existing drift, priority, suitability and recommendation tests already cover.
- **Prior art:** the Assistant API tests (scripted model, Conversation, refusal, PII), the Assistant tool, lookup, budget and self-correction tests, the analysis run and run stream tests with their run helpers, the AI recommendations and priority narrative tests, and the Assistant eval.
- **Frontend:** the repo has no frontend tests, so the Copilot page, pills, confirm card, run card, Focused Client chip and trajectory summary are covered by the updated manual e2e checklist.

## Out of Scope

- Deterministic workflow routing, up-front prerequisite checks and suggestion filtering. The agent decides all of these.
- Navigation guidance, meaning step-by-step instructions on how to use the app. Cards may still link to their detail screens.
- What-if or modification from the chat, such as changing a Research Tilt, editing Trade Lines or creating a modified Recommendation version.
- Making Decisions, Insight Reviews or Compliance sign-off from the Copilot.
- Executing trades, which the platform never does.
- Copilot Functions for roles other than Advisor.
- Supervisor or sub-agent architectures, and LangChain agent constructors or LangGraph prebuilt agent helpers.
- Recomputing engine figures outside an Analysis Run, and any "stale run" rule.
- Streaming Answer tokens. Only Run Analysis progress streams.
- The Copilot driving the UI (clicking, filling forms).
- Removing old `ADR-00NN` citations from code comments.

## Further Notes

- Moving from the prebuilt `ToolNode` and `tools_condition` to per-tool nodes must keep today's guarantee that tools run on the turn's database session with capture intact. The tools are synchronous LangChain `@tool` functions, and each tool node runs its call on the graph's thread, one call at a time. Keep them that way: a tool must not run concurrently with another or off the turn's Session.
- The checkpointer adds persisted graph state alongside the existing Conversation records. Keep the Conversation and Audit Event records as the record of truth. The checkpoint exists only to pause and resume.
- The Request budget counts model requests across an interrupt: the turn before the pause and the turn after resume share one budget.
- The standalone Run Analysis entry point is removed only for Advisors. Check which other roles hold run permission before removing the modal component altogether.
- The scripted end-to-end Conversation is also the interview walkthrough, so keep its seeded Client and figures stable.
