# 10: Architecture docs and manual end-to-end checklist

**What to build:** The documentation matches the new design. The architecture rule "deterministic code computes every Trade Line; the LLM never produces one" is rewritten throughout the architecture document (crosscutting concepts, introduction and goals, appendices) as "the Rebalancing Agent makes the choices; the engine computes every number and validates the Rebalancing Plan". The building-block and runtime views describe the Rebalancing Agent and its Run Step, and the agent's graph appears in the diagrams. The architecture test and the diagram script are updated. The manual end-to-end checklist covers the Recommendation panel's reasons, both drift columns, cost and gain figures, the fallback marker and Trajectory link; the two Copilot cards; Run Analysis progress for the new step; and the new Governance settings. Rationale and memo wording stays regime-neutral.

See spec: Documentation; Testing Decisions (UI).

**Blocked by:** 06, 07, 08

**Status:** ready-for-agent

- [ ] No architecture document states that the engine computes every Trade Line or that the LLM never produces one
- [ ] The Rebalancing Agent, its Run Step and its graph are described and diagrammed
- [ ] The architecture test and diagram script pass with the changes
- [ ] The manual end-to-end checklist has steps for every screen change in this effort
