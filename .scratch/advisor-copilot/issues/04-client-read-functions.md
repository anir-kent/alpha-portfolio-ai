# 04: Client read functions: drift, risk, suitability, Research Tilt, Trade Lines

**What to build:** With a Focused Client set, the Advisor can ask about any of five read Copilot Functions, and the agent chooses and chains them as it sees fit. Each has its own graph node and result card:
- **Explain drift**: Asset-Class Drift and Portfolio Drift against Tolerance Bands
- **Check risk**: the engine's risk component of priority
- **Check suitability**: each Suitability Rule's pass, warning or breach, with numbers, for the Portfolio and for its Recommendation post-trade
- **Suggest Research Tilt**: the Recommendation's Research Tilt with its approved Insights and Report passages
- **Propose Trade Lines**: the Recommendation's Trade Lines and post-trade weights

Each card links to its full screen. Tools return citable engine figures, so the Answer's Claims are grounded. Structured refusals: `no_current_run`, `no_focused_client`, `no_recommendation`, `no_approved_insight`. For a missing approved Insight, the agent explains that a Research Analyst has to approve one. Several tools can chain in one turn, and the Request budget ends a long chain with the cards already produced kept.

See spec: The eight Copilot Functions, Tools.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] Five tools, each with its own node and a description stating what it needs and what usually follows
- [ ] Each card's figures match the existing Portfolio or Recommendation endpoint for the same Client and run
- [ ] Each refusal reason is returned as a tool result and the turn continues
- [ ] A chain of several of these tools in one turn returns every card in order
- [ ] A chain exceeding the Request budget ends with `budget_exhausted` and keeps the cards produced
- [ ] Claims citing card figures are grounded; a mismatched figure is flagged
- [ ] Tests on the HTTP API seam with a scripted model cover the above
