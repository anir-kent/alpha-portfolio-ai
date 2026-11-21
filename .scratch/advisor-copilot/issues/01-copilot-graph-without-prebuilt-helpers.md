# 01: Rebuild the Assistant graph as the Copilot graph, with no prebuilt helpers

**What to build:** A prefactor, with no behaviour change. The Assistant's agent graph is rebuilt by hand as the Copilot graph:
- a `copilot` LLM node with the role's tools bound,
- one named node per existing read-only lookup tool,
- a conditional edge that routes each tool call in the model's reply to its node, and goes to `validate` when there are no tool calls,
- every tool node routing back to `copilot`,
- `validate` (grounding, PII, one Self-correction loop) and `budget_exhausted` keeping today's behaviour.

LangGraph's prebuilt `ToolNode` and `tools_condition` are no longer used. When one reply contains several tool calls, they run in order through their nodes, on the turn's database session with capture intact (tools stay synchronous and run one at a time). The graph state gains a workflow-state section (current Analysis Run, Focused Client, result cards this turn, request count) that later tickets fill in. The Request budget default rises from 6 to 12.

See spec: `.scratch/advisor-copilot/spec.md` (LLM layer, Graph shape).

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] The compiled graph has one node per lookup tool plus `copilot`, `validate` and `budget_exhausted`, and does not use `ToolNode`, `tools_condition`, `create_react_agent` or `create_agent`
- [x] Multiple tool calls in one model reply execute in order, and each is captured in the turn's LLM Trajectory
- [x] Request budget default is 12 and is still a setting; exceeding it still fails the turn with `budget_exhausted`
- [x] Architecture guard test: any module other than the chat-model factory that imports a model provider SDK fails
- [x] Architecture guard test: the Copilot graph using LangGraph prebuilt agent helpers or LangChain agent constructors fails
- [x] All existing Assistant API, tool, lookup, budget and self-correction tests and the Assistant eval pass unchanged (apart from the budget default)
