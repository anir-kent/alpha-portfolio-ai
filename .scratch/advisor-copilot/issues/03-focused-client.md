# 03: Focused Client

**What to build:** The Advisor says "focus on Rahul" or clicks a "Focus on <Client>" pill from the attention card. The agent calls a `focus_client` tool, and that Client becomes the Conversation's **Focused Client**, shown as a chip at the top of the chat. The Advisor can change or clear it. Names are matched only among Clients the user can see. An ambiguous name returns the candidates as the tool result, and the agent asks the Advisor to choose. Opening the Copilot drawer from a Portfolio screen sets that Portfolio's Client as the Focused Client from the Screen Context. The Focused Client carries over between the Copilot page and the drawer, and later Client-level tools use it by default. A Client-level tool with no Focused Client and no explicit Client returns `no_focused_client`.

See spec: Focused Client stories, Tools.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] `focus_client` sets, changes and clears the Focused Client by id or name, and the turn's workflow state reflects it
- [ ] Name matching never returns a Client the user cannot see; ambiguous names return candidates
- [ ] A Portfolio Screen Context sets the Focused Client at the start of the turn
- [ ] The Focused Client persists across page and drawer within the Conversation and ends with it
- [ ] The chip shows the Focused Client and offers clear
- [ ] Focus changes are part of the Conversation record
- [ ] `no_focused_client` structured refusal is returned and the agent recovers by asking or by calling `focus_client`
- [ ] Tests on the HTTP API seam cover the above
