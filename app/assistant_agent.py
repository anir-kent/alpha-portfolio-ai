"""The Copilot graph and its safe, persisted per-turn Trajectory (ADR-0011; spec: LLM layer, Graph shape).

The graph is hand-built, with no prebuilt agent helpers: a `copilot` Graph Node (`model.bind_tools(tools)`), one named
Graph Node per lookup tool, and a conditional edge that routes each tool call of the model's reply to its tool's node,
or to `validate` when the reply made none. Several calls in one reply run in order, one node after the other, on the
turn's Session. Each tool node goes on to the next pending call's node, or back to `copilot`. `validate` checks the
candidate reply: it ends the turn, sends the model its ungrounded Claims once (the Self-correction edge
`validate -> copilot`), or rejects a PII reply. The Request budget is the `request_count` in the workflow state,
checked in the edges into `copilot`.

A Copilot Function that writes (`write_memo`) calls LangGraph's `interrupt()` before it does anything. The graph is
compiled with a checkpointer, one thread per Conversation, so the paused turn survives the request that paused it:
`run_assistant` raises `AwaitingApproval` with the confirm payload, and a later call resumes the thread with the
Advisor's decision. The checkpoint serves only that: it is deleted when the turn ends, whichever way.
"""

import contextvars
import json
import weakref
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, TypedDict

from langchain.tools import ToolRuntime, tool
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, grounding, narrative, screen_context
from app.copilot_cards import (
    CARDS,
    ClientCandidate,
    ClientChoiceCard,
    DriftCard,
    MemoCard,
    ResultCard,
    RiskCard,
    RunCard,
    SuitabilityCard,
    TiltCard,
    TiltInsight,
    TradeLinesCard,
    attention_card,
)
from app.copilot_runs import COPILOT_CHANNEL, CopilotRuns
from app.db import AnalysisRunRow, ClientRow, LlmExchangeRow, RecommendationRow, User
from app.exchanges import ModelLlm
from app.grounding import ClaimResult
from app.llm import LlmError, LlmRequest, parse_json_reply
from app.llm_graph import system_prompt
from app.market_data import MarketData
from app.rbac import PERMISSIONS, can_read_client_names
from app.routers.analysis import QueueFilters, queue_view
from app.routers.portfolios import PortfolioDetail, portfolio_detail
from app.screen_context import AuditFilters, ScreenContext, ScreenIdentity, ScreenKind, serialise
from app.settings import Settings

# Checks one candidate reply against the guardrails: raises PiiExposed, else returns its ungrounded Claims.
Review = Callable[["AssistantDeps", dict], list[ClaimResult]]

NOT_PERMITTED = "not found or not permitted for your role"

BUDGET_EXHAUSTED = "budget_exhausted"
COPILOT_NODE = "copilot"
VALIDATE = "validate"
MAX_CALLS_PER_REPLY = 32  # sizes the graph's recursion backstop only: the Request budget is what ends a turn


class TrajectoryStep(BaseModel):
    kind: Literal["model_request", "tool_call", "self_correction"]
    name: str | None = None
    arguments: dict[str, str] | None = None
    result_summary: str | None = None
    issue_count: int | None = None  # a self-correction: the grounding issues the rejected draft was told about


class Trajectory(BaseModel):
    steps: list[TrajectoryStep]
    requests_used: int
    request_limit: int
    input_tokens: int
    output_tokens: int

    def made_lookups(self) -> bool:
        """Whether the turn's model called at least one tool."""
        return any(step.kind == "tool_call" for step in self.steps)


class AnalysisRunRef(TypedDict):
    id: int
    status: str  # the run's outcome: completed | completed_with_warnings


class WorkflowState(BaseModel):
    """What the Copilot works on, as the prompt and the turn show it: the current Analysis Run (the latest completed
    one, whose Queue the screens serve) and the Focused Client's id."""

    analysis_run: AnalysisRunRef | None = None
    focused_client: str | None = None


def workflow_state(db: Session, focused_client: str | None = None) -> WorkflowState:
    """The workflow state a turn starts from: the current Analysis Run, and `focused_client`, as the Conversation's
    previous turn ended."""
    run = db.scalar(select(AnalysisRunRow).where(AnalysisRunRow.completed).order_by(AnalysisRunRow.id.desc()).limit(1))
    return WorkflowState(
        analysis_run=AnalysisRunRef(id=run.id, status=run.outcome or "completed") if run else None,
        focused_client=focused_client,
    )


class PausedState(BaseModel):
    """A paused turn's working state outside the graph: the figures the Answer may cite, the Trajectory's tool-call steps,
    the result cards so far and the workflow state."""

    figures: dict[str, float]
    steps: list[tuple[int, TrajectoryStep]]
    cards: list[dict]
    workflow: WorkflowState


@dataclass
class AssistantDeps:
    user: User
    db: Session
    market: MarketData
    settings: Settings
    figures: dict[str, float]
    exchanges: list[LlmExchangeRow]  # the turn's stored Exchanges, appended to by the capture callback
    steps: list[tuple[int, TrajectoryStep]] = field(default_factory=list)  # each after the model request it followed
    cards: list[ResultCard] = field(default_factory=list)  # the result cards the turn's Copilot Functions produced
    workflow: WorkflowState = field(default_factory=WorkflowState)  # at the start of the turn, then as it ended
    llm: ModelLlm | None = None  # the pipeline's LLM, for the Copilot Functions that run a pipeline step (write_memo)
    runs: CopilotRuns | None = None  # the run service, for the Copilot Function that starts an Analysis Run
    thread_id: str = "turn"  # the Conversation's thread, which names the run a running turn waits on

    def paused_state(self) -> "PausedState":
        """What a resume needs of the turn so far, which the graph's own state does not hold."""
        return PausedState(
            figures=self.figures,
            steps=self.steps,
            cards=[card.model_dump(mode="json") for card in self.cards],
            workflow=self.workflow,
        )

    def restore(self, state: "PausedState") -> None:
        """Carries on a paused turn: its figures, steps and workflow state as they were when it paused."""
        self.figures.update(state.figures)
        self.steps[:] = state.steps
        self.workflow = state.workflow

    def add_step(self, step: TrajectoryStep) -> None:
        """`step` follows the latest model request in the summary."""
        self.steps.append((len(self.exchanges), step))

    def summary(self) -> Trajectory:
        steps = []
        input_tokens = output_tokens = 0
        for n, row in enumerate(self.exchanges, start=1):
            steps.append(TrajectoryStep(kind="model_request"))
            steps.extend(step for after, step in self.steps if after == n)
            usage = json.loads(row.usage_json or "{}")
            input_tokens += usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
            output_tokens += usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
        return Trajectory(
            steps=steps,
            requests_used=len(self.exchanges),
            request_limit=self.settings.assistant_request_limit,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


@dataclass(frozen=True)
class AssistantContext:
    """Runtime context of one turn's graph run: the chat model and the turn's state the tools read and extend."""

    model: BaseChatModel
    deps: AssistantDeps
    request: LlmRequest
    review: Review  # the guardrails `validate` applies to a candidate reply


def _screen(
    deps: AssistantDeps, kind: ScreenKind, entity_ids: dict[str, str], prefix: str = ""
) -> ScreenContext | None:
    """The Screen Context of `kind` as the asking user would see it, its figures named with `prefix`."""
    screen = ScreenIdentity(kind=kind, entity_ids=entity_ids)
    return screen_context.build(deps.db, deps.market, deps.user, screen, deps.settings, figure_prefix=prefix)


def _record(deps: AssistantDeps, name: str, arguments: dict[str, str], summary: str) -> None:
    """A tool call's step, placed after the model request that made it."""
    deps.add_step(TrajectoryStep(kind="tool_call", name=name, arguments=arguments, result_summary=summary))


def _arguments(filters: BaseModel | dict | None) -> dict[str, str]:
    """The filters the model gave, as the screen's query string would carry them."""
    if isinstance(filters, BaseModel):
        given = filters.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    else:
        given = filters or {}
    return {key: json.dumps(value) if isinstance(value, bool) else str(value) for key, value in given.items()}


def _result(
    deps: AssistantDeps,
    name: str,
    arguments: dict[str, str],
    context: ScreenContext | None,
    summarise: Callable[[dict], str],
) -> str:
    """What the tool returns: the serialised, fenced context, whose figures join the turn's citable set. A screen the
    user may not open and an entity that does not exist give the same result."""
    if context is None:
        _record(deps, name, arguments, NOT_PERMITTED)
        return NOT_PERMITTED
    deps.figures.update(context.figures)
    data, _ = json.JSONDecoder().raw_decode(context.text)  # fenced passages may follow the JSON
    _record(deps, name, arguments, summarise(data))
    return context.text


def _lookup_prefix(runtime: ToolRuntime[AssistantContext]) -> str:
    """Filtered views differ in their totals, so each such lookup names its figures by its place in the turn: the
    position of its call among the turn's tool calls, which is fixed before the calls of one reply run in parallel."""
    ids = [c["id"] for m in runtime.state["messages"] if isinstance(m, AIMessage) for c in m.tool_calls]
    return f"lookup.{ids.index(runtime.tool_call_id) + 1}."


def _counted(screen: str, total: int, shown: int, noun: str) -> str:
    return f"{screen}: {total} {noun}" + (f", showing {shown}" if shown < total else "")


@tool
def look_up_queue(runtime: ToolRuntime[AssistantContext], filters: QueueFilters | None = None) -> str:
    """Look up the prioritised Queue as the Queue screen shows it, optionally filtered and sorted like that screen.
    Figures are named `lookup.<n>.queue...`, where n is this lookup's place in the turn."""

    def summarise(data: dict) -> str:
        if not isinstance(data["rows"], list):
            return "queue: no completed Analysis Run"
        return _counted("queue", data["total_rows"], len(data["rows"]), "rows")

    deps, arguments = runtime.context.deps, _arguments(filters)
    context = _screen(deps, "queue", arguments, _lookup_prefix(runtime))
    return _result(deps, "look_up_queue", arguments, context, summarise)


NO_FOCUSED_CLIENT = (
    "There is no Focused Client and no Client was given. Ask the Advisor which Client they mean, or call focus_client."
)


@tool
def look_up_portfolio(runtime: ToolRuntime[AssistantContext], portfolio_id: str | None = None) -> str:
    """Look up a Portfolio's permission-checked, PII-free Screen Context and citable engine figures. A Portfolio's id
    is its Client's id. Without `portfolio_id` it looks up the Focused Client's Portfolio, and with neither it refuses
    with `no_focused_client`."""
    deps = runtime.context.deps
    portfolio_id = portfolio_id or deps.workflow.focused_client
    if portfolio_id is None:
        return _refusal(deps, "look_up_portfolio", {}, "no_focused_client", NO_FOCUSED_CLIENT)

    def summarise(data: dict) -> str:
        summary = f"Portfolio {portfolio_id}: {len(data['holdings'])} holdings"
        drift = data["portfolio_drift_pp"]
        return summary + (f", drift {drift} pp" if drift is not None else "")

    arguments = {"portfolio_id": portfolio_id}
    context = _screen(deps, "portfolio", arguments, f"portfolio.{portfolio_id}.")
    return _result(deps, "look_up_portfolio", arguments, context, summarise)


@tool
def look_up_recommendation(recommendation_id: str, runtime: ToolRuntime[AssistantContext]) -> str:
    """Look up one Recommendation's rationale as its screen shows it: Trade Lines, post-trade Suitability, the
    Research Tilt with its Report passages (for roles that may read Insights) and grounded Claims. Figures are named
    `portfolio.<Portfolio>.recommendation.<Recommendation>...`."""

    def summarise(data: dict) -> str:
        lines = len(data["trade_lines"])
        breaches = sum(rule["status"] == "breach" for rule in data["post_trade_suitability"]["rules"])
        return (
            f"recommendation {recommendation_id}: {lines} trade lines, {breaches} breach{'' if breaches == 1 else 'es'}"
        )

    deps = runtime.context.deps
    prefix = screen_context.recommendation_figure_prefix(deps.db, recommendation_id)
    arguments = {"recommendation_id": recommendation_id}
    context = _screen(deps, "recommendation", arguments, prefix)
    return _result(deps, "look_up_recommendation", arguments, context, summarise)


@tool
def look_up_approvals(runtime: ToolRuntime[AssistantContext]) -> str:
    """Look up the items waiting on the steps the user decides, as the Approvals panel lists them."""

    def summarise(data: dict) -> str:
        return _counted("approvals", data["total_items"], len(data["items"]), "items")

    deps = runtime.context.deps
    return _result(deps, "look_up_approvals", {}, _screen(deps, "approvals", {}), summarise)


@tool
def look_up_audit(runtime: ToolRuntime[AssistantContext], filters: AuditFilters | None = None) -> str:
    """Look up Audit Events, newest first, searched like the Audit screen. Figures are named `lookup.<n>.audit...`,
    where n is this lookup's place in the turn."""

    def summarise(data: dict) -> str:
        return _counted("audit", data["total_events"], len(data["events"]), "events")

    deps, arguments = runtime.context.deps, _arguments(filters)
    context = _screen(deps, "audit", arguments, _lookup_prefix(runtime))
    return _result(deps, "look_up_audit", arguments, context, summarise)


@tool
def look_up_governance(runtime: ToolRuntime[AssistantContext]) -> str:
    """Look up the governance model card: models, prompt versions, controls and the Assistant's limits."""
    deps = runtime.context.deps
    context = _screen(deps, "governance", {})
    return _result(deps, "look_up_governance", {}, context, lambda data: "governance: model card")


@tool
def list_approved_insights(runtime: ToolRuntime[AssistantContext], sector: str | None = None) -> str:
    """List research Insights whose Insight Review approved them, optionally for one sector (e.g. "Energy"), each
    with its Report id, page and passage. Quote a passage verbatim, with its Report id and page, to cite it."""

    def summarise(data: dict) -> str:
        return f"insights{f' ({sector})' if sector is not None else ''}: {data['total_insights']} approved"

    deps = runtime.context.deps
    arguments = {"sector": sector} if sector is not None else {}
    context = screen_context.approved_insights(deps.db, deps.user, sector)
    return _result(deps, "list_approved_insights", arguments, context, summarise)


def _refusal(deps: AssistantDeps, name: str, arguments: dict[str, str], reason: str, message: str) -> str:
    """A Copilot Function that cannot do its job says why, as its result: the model decides how to recover."""
    _record(deps, name, arguments, f"refused: {reason}")
    return serialise({"refusal": reason, "message": message})


ATTENTION_MAX = 10


@tool
def who_needs_attention(runtime: ToolRuntime[AssistantContext], top: int = 5) -> str:
    """Copilot Function "Who needs attention now": the top Clients on the current Analysis Run's Queue, by priority
    score, each with its score, label, priority components and "why this Client, why now" priority narrative. The
    Advisor is shown them as a card with an "Open full Queue" link, so explain what the card means rather than repeat
    it. Use it when the Advisor asks whom to call, who needs them, or where to start the day. `top` is how many Clients
    to show (1 to 10, default 5).
    Needs a current Analysis Run: without one it refuses with `no_current_run`, so tell the Advisor and suggest Run
    Analysis. Usually followed by looking at one of these Clients, e.g. their Portfolio's drift and Suitability.
    Figures are named `attention.queue.<Portfolio>...`."""
    deps = runtime.context.deps
    top = min(max(top, 1), ATTENTION_MAX)
    arguments = {"top": str(top)}
    if "queue:read" not in PERMISSIONS[deps.user.role]:
        _record(deps, "who_needs_attention", arguments, NOT_PERMITTED)
        return NOT_PERMITTED
    queue = queue_view(deps.db, deps.user, QueueFilters())
    if queue.run_id is None:
        message = "No Analysis Run has completed yet, so there is no Queue to rank Clients by."
        return _refusal(deps, "who_needs_attention", arguments, "no_current_run", message)
    card = attention_card(queue, top)
    deps.cards.append(card)
    context = screen_context.attention(card.run_id, card.as_of, card.total_clients, card.rows)
    deps.figures.update(context.figures)
    _record(deps, "who_needs_attention", arguments, f"attention: top {len(card.rows)} of {card.total_clients} Clients")
    return context.text


def _client_brief(client: ClientRow) -> dict:
    """A Client as the model reads it: the id stands in for the name, and name and email are never included."""
    return {
        "id": client.id,
        "risk_profile": client.risk_profile,
        "objective": client.objective,
        "horizon_years": client.horizon_years,
        "review_due": client.review_due,
    }


def _visible_client(deps: AssistantDeps, client_id: str) -> ClientRow | None:
    """The Client the user may open the Portfolio of, or None, whether it does not exist or is not permitted."""
    if "portfolio:read" not in PERMISSIONS[deps.user.role]:
        return None
    return deps.db.get(ClientRow, client_id)


def _name_matches(name: str, query: str) -> bool:
    """Whether each word of `query` starts a word of `name`, in any case: "rahul" and "Rahul S" match "Rahul Sharma"."""
    words = name.casefold().split()
    return all(any(word.startswith(part) for word in words) for part in query.casefold().split())


def _clients_named(deps: AssistantDeps, name: str) -> list[ClientRow]:
    """The Clients the user can see whose name matches `name`, only those whose names the user may read: a full name
    the user typed picks that Client alone. Never a Client outside the user's permissions."""
    if not can_read_client_names(deps.user) or "portfolio:read" not in PERMISSIONS[deps.user.role]:
        return []
    clients = deps.db.scalars(select(ClientRow).order_by(ClientRow.id)).all()
    exact = [c for c in clients if c.name.casefold() == name.strip().casefold()]
    return exact or [c for c in clients if name.strip() and _name_matches(c.name, name)]


def _set_focus(deps: AssistantDeps, client_id: str | None) -> None:
    deps.workflow = deps.workflow.model_copy(update={"focused_client": client_id})


@tool
def focus_client(
    runtime: ToolRuntime[AssistantContext],
    client_id: str | None = None,
    name: str | None = None,
    clear: bool = False,
) -> str:
    """Set, change or clear the Focused Client: the Client the Advisor is working on, whom Client-level lookups and
    Copilot Functions act on unless given another. Give `client_id` (e.g. "C003", a Client id is also its Portfolio id) or the `name` the
    Advisor used (e.g. "Rahul"), or `clear=true` to clear it. Use it when the Advisor says "focus on ...", picks a Client,
    or asks about a Client by name.
    A name matching several Clients returns their `candidates` and changes nothing: ask the Advisor which one they mean
    (they are shown the candidates by name). A name matching none refuses with `no_matching_client`. Never repeat a
    Client's name in the Answer: refer to the Client by id. Usually followed by a lookup or Copilot Function on that Client."""
    deps = runtime.context.deps
    arguments = {
        key: value
        for key, value in {"client_id": client_id, "name": name, "clear": "true" if clear else None}.items()
        if value is not None
    }
    if clear:
        _set_focus(deps, None)
        _record(deps, "focus_client", arguments, "Focused Client cleared")
        return serialise({"focused_client": None})
    if client_id is not None:
        client = _visible_client(deps, client_id)
        if client is None:
            _record(deps, "focus_client", arguments, NOT_PERMITTED)
            return NOT_PERMITTED
        matches = [client]
    elif name is not None:
        matches = _clients_named(deps, name)
    else:
        return _refusal(deps, "focus_client", arguments, "no_client_given", "Give a client_id or a name, or clear.")
    if not matches:
        message = "No Client you can see has that name. Ask the Advisor for the Client's name or id."
        return _refusal(deps, "focus_client", arguments, "no_matching_client", message)
    if len(matches) > 1:
        pii = can_read_client_names(deps.user)
        deps.cards.append(
            ClientChoiceCard(
                candidates=[
                    ClientCandidate(client_id=c.id, name=c.name if pii else None, risk_profile=c.risk_profile)
                    for c in matches
                ]
            )
        )
        _record(deps, "focus_client", arguments, f"ambiguous: {len(matches)} candidates")
        return serialise(
            {
                "candidates": [_client_brief(c) for c in matches],
                "message": "Several Clients match. Ask the Advisor which one they mean; the Focused Client is unchanged.",
            }
        )
    [client] = matches
    _set_focus(deps, client.id)
    _record(deps, "focus_client", arguments, f"Focused Client: {client.id}")
    return serialise({"focused_client": _client_brief(client)})


def _client_detail(
    runtime: ToolRuntime[AssistantContext], name: str, client_id: str | None, *permissions: str
) -> tuple[PortfolioDetail, dict[str, str]] | str:
    """The Portfolio of the Client a Client-level Copilot Function acts on, as the Portfolio screen serves it: the given
    Client, else the Focused Client. Otherwise the tool's result: a refusal with no Client, or the same
    not-permitted result for a Client that does not exist and one the user may not read."""
    deps = runtime.context.deps
    client_id = client_id or deps.workflow.focused_client
    if client_id is None:
        return _refusal(deps, name, {}, "no_focused_client", NO_FOCUSED_CLIENT)
    arguments = {"client_id": client_id}
    allowed = all(p in PERMISSIONS[deps.user.role] for p in ("portfolio:read", *permissions))
    detail = portfolio_detail(deps.db, deps.market, client_id, deps.user) if allowed else None
    if detail is None:
        _record(deps, name, arguments, NOT_PERMITTED)
        return NOT_PERMITTED
    return detail, arguments


def _function_result(
    deps: AssistantDeps, name: str, arguments: dict[str, str], card: ResultCard, context, summary: str
) -> str:
    """A Client-level Copilot Function's success: its card for the Advisor, and the context and figures for the model."""
    deps.cards.append(card)
    deps.figures.update(context.figures)
    _record(deps, name, arguments, summary)
    return context.text


def _no_current_run(deps: AssistantDeps, name: str, arguments: dict[str, str]) -> str:
    """The `no_current_run` refusal of a Client-level function whose figures come from an Analysis Run."""
    message = "No Analysis Run has completed yet for this Client. Suggest Run Analysis."
    return _refusal(deps, name, arguments, "no_current_run", message)


def _no_recommendation(deps: AssistantDeps, name: str, arguments: dict[str, str]) -> str:
    """The `no_recommendation` refusal: the Client has no current Recommendation."""
    message = (
        "This Client has no current Recommendation: the Portfolio is within tolerance, or no run has produced one."
    )
    return _refusal(deps, name, arguments, "no_recommendation", message)


_CLIENT_ARGUMENT = (
    "`client_id` is optional: without it the Focused Client is used, and with neither it refuses with "
    "`no_focused_client`, so ask the Advisor which Client or call focus_client."
)


@tool
def explain_drift(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Explain drift": the Client's Asset-Class Drift and Portfolio Drift, in percentage points,
    against the Tolerance Band of their risk profile, from the current Analysis Run. The Advisor is shown a card that
    links to the Portfolio, so explain what is out of line rather than repeat the table. Use it when the Advisor asks
    why a Client drifted or which asset class is off. {client_arg}
    Needs a current Analysis Run: without one it refuses with `no_current_run`. Usually followed by Check suitability
    or Propose Trade Lines. Figures are named `portfolio.<Portfolio>.drift...`."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "explain_drift", client_id)
    if isinstance(found, str):
        return found
    detail, arguments = found
    if detail.drift is None:
        return _no_current_run(deps, "explain_drift", arguments)
    drift = detail.drift
    card = DriftCard(
        client_id=detail.portfolio_id,
        run_id=drift.run_id,
        as_of=drift.as_of,
        portfolio_drift_pp=drift.portfolio_drift_pp,
        tolerance_band=drift.tolerance_band,
        asset_classes=drift.asset_classes,
        link=f"/portfolios/{detail.portfolio_id}",
    )
    summary = f"drift {card.portfolio_drift_pp} pp over {len(card.asset_classes)} asset classes"
    return _function_result(deps, "explain_drift", arguments, card, screen_context.explain_drift(card), summary)


@tool
def check_risk(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Check risk": the risk component of the Client's priority as the engine scores it (raw value,
    weight and points), with the priority score and label it feeds, from the current Analysis Run. The Advisor is shown a
    card, so explain what the risk figure says about urgency. Use it when the Advisor asks how risky a Client is or why
    their priority is high. {client_arg}
    Needs a current Analysis Run: without one it refuses with `no_current_run`. Usually followed by Explain drift.
    Figures are named `portfolio.<Portfolio>.risk...` and `portfolio.<Portfolio>.priority.score`."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "check_risk", client_id, "queue:read")
    if isinstance(found, str):
        return found
    detail, arguments = found
    queue = queue_view(deps.db, deps.user, QueueFilters())
    row = next((r for r in queue.items if r.client_id == detail.portfolio_id), None)
    if queue.run_id is None or row is None:
        return _no_current_run(deps, "check_risk", arguments)
    card = RiskCard(
        client_id=row.client_id,
        run_id=queue.run_id,
        as_of=queue.as_of,
        risk_profile=row.risk_profile,
        score=row.score,
        label=row.label,
        risk=next(c for c in row.components if c.name == "risk"),
        link=f"/portfolios/{row.client_id}",
    )
    summary = f"risk {card.risk.raw} raw, {card.risk.points} points of {card.score}"
    return _function_result(deps, "check_risk", arguments, card, screen_context.check_risk(card), summary)


@tool
def check_suitability(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Check suitability": each Suitability Rule's pass, warning or breach with the numbers behind it
    (actual against limit), for the Client's Portfolio and, when there is one, for its Recommendation post-trade. The
    Advisor is shown a card, so explain which rules flag and why. Use it when the Advisor asks whether a Client is
    suitable or whether a rebalance breaks a rule. {client_arg}
    Needs a current Analysis Run: without one it refuses with `no_current_run`. Without a Recommendation only the
    Portfolio's rules are shown. A rule in breach means a Compliance Officer must sign off the Recommendation.
    Usually followed by Propose Trade Lines. Figures are named `portfolio.<Portfolio>.suitability...` and
    `portfolio.<Portfolio>.recommendation.<Recommendation>.suitability...`."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "check_suitability", client_id)
    if isinstance(found, str):
        return found
    detail, arguments = found
    if detail.suitability is None:
        return _no_current_run(deps, "check_suitability", arguments)
    rec = detail.recommendation if "recommendation:read" in PERMISSIONS[deps.user.role] else None
    card = SuitabilityCard(
        client_id=detail.portfolio_id,
        run_id=detail.suitability.run_id,
        portfolio=detail.suitability,
        recommendation_id=rec.id if rec else None,
        post_trade=rec.suitability if rec else None,
        link=f"/portfolios/{detail.portfolio_id}",
    )
    post = f", post-trade {card.post_trade.status}" if card.post_trade else ""
    summary = f"suitability: portfolio {card.portfolio.status}{post}"
    return _function_result(deps, "check_suitability", arguments, card, screen_context.check_suitability(card), summary)


@tool
def suggest_research_tilt(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Suggest Research Tilt": the Client's current Recommendation's Research Tilt, per sector or asset
    class what the AI proposed and what the engine allowed within its bound, with the approved Insights and Report
    passages behind it. Quote a passage verbatim, with its Report id and page, to cite it. The Advisor is shown a card.
    Use it when the Advisor asks how research shaped the proposal. {client_arg}
    Needs a current Recommendation (else `no_recommendation`) and at least one approved Insight (else
    `no_approved_insight`: only a Research Analyst can approve one, so tell the Advisor to ask them).
    Usually followed by Propose Trade Lines. Figures are named
    `portfolio.<Portfolio>.recommendation.<Recommendation>.tilt...`."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "suggest_research_tilt", client_id, "recommendation:read")
    if isinstance(found, str):
        return found
    detail, arguments = found
    rec = detail.recommendation
    if rec is None:
        return _no_recommendation(deps, "suggest_research_tilt", arguments)
    tilt = rec.research.tilt if rec.research else None
    if tilt is None:
        message = (
            "No approved Insight shaped this Recommendation. A Research Analyst has to approve an Insight, then an "
            "Analysis Run can tilt on it. The Advisor cannot do this."
        )
        return _refusal(deps, "suggest_research_tilt", arguments, "no_approved_insight", message)
    insights = screen_context.tilt_insights(deps.db, deps.user, tilt)
    card = TiltCard(
        client_id=detail.portfolio_id,
        recommendation_id=rec.id,
        version=rec.version,
        tilt=tilt,
        source=rec.source,
        trajectory_id=rec.trajectory_id,
        insights=[
            TiltInsight(
                id=i.id,
                report_id=i.report_id,
                page=i.page,
                subject_kind=i.subject_kind,
                subject=i.subject,
                direction=i.direction,
                confidence=i.confidence,
                passage=i.passage,
            )
            for i in insights
        ],
        link=f"/portfolios/{detail.portfolio_id}",
    )
    context = screen_context.suggest_research_tilt(deps.db, card, insights)
    summary = f"research tilt: {len(tilt.entries)} entries from {len(insights)} Insights"
    return _function_result(deps, "suggest_research_tilt", arguments, card, context, summary)


@tool
def propose_trade_lines(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Propose Trade Lines": the Client's current Recommendation's Trade Lines (buy or sell, quantity,
    amount, share of the Portfolio), its turnover and the post-trade weights against target. The Advisor is shown a card
    that links to the Recommendation. Use it when the Advisor asks what to trade or what the rebalance looks like.
    {client_arg}
    Needs a current Recommendation: without one it refuses with `no_recommendation`. Usually followed by Check
    suitability, or by writing the Advisor memo. Figures are named
    `portfolio.<Portfolio>.recommendation.<Recommendation>.trade_line...`."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "propose_trade_lines", client_id, "recommendation:read")
    if isinstance(found, str):
        return found
    detail, arguments = found
    rec = detail.recommendation
    if rec is None:
        return _no_recommendation(deps, "propose_trade_lines", arguments)
    card = TradeLinesCard(
        client_id=detail.portfolio_id,
        recommendation_id=rec.id,
        version=rec.version,
        status=rec.status,
        run_id=rec.run_id,
        total_value=rec.total_value,
        turnover_pct=rec.turnover_pct,
        trade_lines=rec.trade_lines,
        realised_short_gain=rec.realised_short_gain,
        realised_long_gain=rec.realised_long_gain,
        total_cost=rec.total_cost,
        post_trade_drift=rec.post_trade_drift,
        tilted_target=rec.tilted_target,
        source=rec.source,
        trajectory_id=rec.trajectory_id,
        link=f"/portfolios/{detail.portfolio_id}",
    )
    summary = f"{len(card.trade_lines)} trade lines, turnover {card.turnover_pct}%"
    context = screen_context.propose_trade_lines(deps.db, card)
    return _function_result(deps, "propose_trade_lines", arguments, card, context, summary)


@tool
def write_memo(runtime: ToolRuntime[AssistantContext], client_id: str | None = None) -> str:
    """Copilot Function "Write advisor memo": writes a new advisor memo for the Client's current Recommendation version,
    through the same memo step and grounding a run uses. It makes no new Recommendation version, and earlier memos are
    kept. It is a write, so it pauses for the Advisor, who is shown a confirm card and approves or rejects: nothing is
    written before they approve. If they reject, the result says they declined: carry on without the memo and do not
    ask again unless they do. If they approve, the Advisor is shown the memo as a card, so say it is ready and what
    stands out rather than repeat it. Use it when the Advisor asks for a memo or write-up of a Recommendation. {client_arg}
    Needs a current Recommendation: without one it refuses with `no_recommendation`. Usually follows Propose Trade
    Lines."""
    deps = runtime.context.deps
    found = _client_detail(runtime, "write_memo", client_id, "recommendation:read")
    if isinstance(found, str):
        return found
    detail, arguments = found
    rec = detail.recommendation
    if rec is None:
        return _no_recommendation(deps, "write_memo", arguments)
    # The graph pauses here, before anything is written. A resume runs this node again from its start, so nothing above
    # may change anything.
    decision = interrupt(
        {
            "function": "write_memo",
            "client_id": detail.portfolio_id,
            "recommendation_id": rec.id,
            "version": rec.version,
        }
    )
    if decision.get("decision") != "approve":
        _record(deps, "write_memo", arguments, "declined by the Advisor")
        return serialise({"declined": True, "message": "The Advisor declined. Nothing was written."})
    row, llm = deps.db.get(RecommendationRow, rec.id), deps.llm
    if row is None or llm is None:
        raise RuntimeError("write_memo needs the Recommendation's row and the pipeline's LLM")
    # The memo step is its own LLM Graph run, with its own Trajectory anchored by its own Audit Event. It runs in an empty
    # context so that this turn's capture callback, which the graph run's config hands down, does not record it too.
    memo = contextvars.Context().run(
        narrative.generate,
        deps.db,
        llm.bind(deps.db),
        row,
        actor=audit.Actor.user(deps.user.username, deps.user.role),
        channel=COPILOT_CHANNEL,
    )
    if memo.status != "complete":
        message = "The memo step failed, so no memo was written. Tell the Advisor, who can ask again."
        return _refusal(deps, "write_memo", arguments, "memo_failed", message)
    claims = grounding.summarise(grounding.results_for(deps.db, memo.check_id)) if memo.check_id else {}
    card = MemoCard(
        client_id=detail.portfolio_id,
        recommendation_id=rec.id,
        version=rec.version,
        memo_id=memo.id,
        status="complete",
        memo=memo.memo,
        created_at=memo.created_at,
        claims_total=claims.get("total", 0),
        claims_grounded=claims.get("grounded", 0),
        link=f"/portfolios/{detail.portfolio_id}",
    )
    deps.cards.append(card)
    _record(deps, "write_memo", arguments, f"memo written for Recommendation v{rec.version}")
    return serialise(
        {
            "memo_id": memo.id,
            "recommendation_version": rec.version,
            "status": memo.status,
            "claims": claims,
            "memo_chars": len(memo.memo or ""),
        }
    )


@tool
def run_analysis(runtime: ToolRuntime[AssistantContext]) -> str:
    """Copilot Function "Run Analysis": starts an Analysis Run over every Portfolio, the same run the Queue is built
    from, and waits for it to finish. It is a write, so it pauses for the Advisor, who is shown a confirm card and
    approves or rejects: nothing starts before they approve. If they reject, the result says they declined: carry on
    without a run and do not ask again unless they do. If they approve, the Advisor watches the run's progress as a
    card, and when the result comes back the run is the current Analysis Run: usually follow with who_needs_attention.
    Use it when the Advisor asks to run the analysis, or asks whom to call and there is no current Analysis Run.
    If a run is already going it refuses with `run_in_flight`: tell the Advisor, who can ask again once it ends. The
    result's `outcome` is completed, completed_with_warnings (a narrative step failed, the scores are fine), failed or
    interrupted: say so plainly when a run did not complete."""
    deps = runtime.context.deps
    if "analysis:run" not in PERMISSIONS[deps.user.role]:
        _record(deps, "run_analysis", {}, NOT_PERMITTED)
        return NOT_PERMITTED
    if deps.runs is None:
        raise RuntimeError("run_analysis needs the run service")
    if deps.runs.in_flight():
        return _run_in_flight(deps)
    # The graph pauses here, before anything starts. A resume runs this node again from its start, so nothing above may
    # change anything.
    decision = interrupt(
        {
            "function": "run_analysis",
            "portfolio_count": deps.db.scalar(select(func.count()).select_from(ClientRow)) or 0,
        }
    )
    if decision.get("decision") != "approve":
        _record(deps, "run_analysis", {}, "declined by the Advisor")
        return serialise({"declined": True, "message": "The Advisor declined. No run was started."})
    deps.db.commit()  # the run's scoring transaction takes the write lock: this turn's session holds no open transaction
    final = deps.runs.start_and_wait(
        deps.thread_id, deps.market, audit.Actor.user(deps.user.username, deps.user.role), deps.llm
    )
    if final is None:  # one started between the pause and the approval
        return _run_in_flight(deps)
    scored = next(step for step in final.steps if step.key == "score_portfolios")
    assert final.outcome is not None  # `start_and_wait` returns the snapshot with the outcome
    deps.cards.append(
        RunCard(
            run_id=final.run_id,
            outcome=final.outcome,
            started_at=final.started_at,
            finished_at=final.finished_at,
            portfolios=scored.total,
            steps=final.steps,
        )
    )
    deps.workflow = deps.workflow.model_copy(
        update={"analysis_run": workflow_state(deps.db, deps.workflow.focused_client).analysis_run}
    )
    _record(deps, "run_analysis", {}, f"Analysis Run {final.run_id}: {final.outcome}")
    return serialise(
        {
            "run_id": final.run_id,
            "outcome": final.outcome,
            "portfolios": scored.total,
            "steps": {step.key: step.outcome for step in final.steps},
            "current_analysis_run": deps.workflow.analysis_run,
        }
    )


def _run_in_flight(deps: AssistantDeps) -> str:
    message = (
        "An Analysis Run is already in flight, and only one runs at a time. Tell the Advisor to ask again once it ends."
    )
    return _refusal(deps, "run_analysis", {}, "run_in_flight", message)


for _function in (
    explain_drift,
    check_risk,
    check_suitability,
    suggest_research_tilt,
    propose_trade_lines,
    write_memo,
):
    _function.description = _function.description.replace("{client_arg}", _CLIENT_ARGUMENT)


LOOKUP_TOOLS = (
    look_up_queue,
    look_up_portfolio,
    look_up_recommendation,
    look_up_approvals,
    look_up_audit,
    look_up_governance,
    list_approved_insights,
)
COPILOT_FUNCTIONS = (
    run_analysis,
    who_needs_attention,
    focus_client,
    explain_drift,
    check_risk,
    check_suitability,
    suggest_research_tilt,
    propose_trade_lines,
    write_memo,
)
ASSISTANT_TOOLS = (*LOOKUP_TOOLS, *COPILOT_FUNCTIONS)
TOOLS_BY_NAME = {lookup.name: lookup for lookup in ASSISTANT_TOOLS}


def has_copilot_functions(user: User) -> bool:
    """Whether the user's role may have the Copilot run Copilot Functions (`copilot:act`, Advisors only)."""
    return "copilot:act" in PERMISSIONS[user.role]


def tools_for(user: User) -> tuple[BaseTool, ...]:
    """The tools bound for the user's role: Copilot Functions for Advisors, the read-only lookups for everyone. A
    security guardrail, not workflow logic: each tool still checks the user's permissions."""
    return ASSISTANT_TOOLS if has_copilot_functions(user) else LOOKUP_TOOLS


class CopilotState(MessagesState):
    """The Conversation's messages, the workflow state and what the routing edges read.

    The workflow state is what the Copilot works on: the current Analysis Run, the Focused Client, the result cards
    produced this turn and the model requests made (the Request budget). The routing edges also read whether the
    Self-correction retry was used, and how the turn ended (`answer` until a node ends it another way)."""

    analysis_run: AnalysisRunRef | None
    focused_client: str | None  # the Focused Client's id
    result_cards: list[dict]
    request_count: int
    retried: bool
    ending: Literal["answer", "pii", "budget_exhausted"]


class PiiExposed(Exception):
    """A candidate reply named a Client. The run ends here: the draft is never coached, retried, stored or shown."""


class BudgetExhausted(Exception):
    """The turn used its request budget (`APP_ASSISTANT_REQUEST_LIMIT`) without a final reply."""


def copilot(state: CopilotState, runtime: Runtime[AssistantContext]) -> dict:
    """One model request: the model decides to call tools or to reply. A call to a tool the model was not given is
    answered here, with the error the model sees, so the reply's other calls still run through their nodes."""
    context = runtime.context
    tools = {bound.name: bound for bound in tools_for(context.deps.user)}
    model = context.model.bind_tools(list(tools.values()))
    reply = model.invoke([SystemMessage(system_prompt(context.request)), *state["messages"]])
    unknown = [
        ToolMessage(
            f"Error: {tool_call['name']} is not a valid tool, try one of [{', '.join(tools)}].",
            name=tool_call["name"],
            tool_call_id=tool_call["id"],
            status="error",
        )
        for tool_call in reply.tool_calls
        if tool_call["name"] not in tools
    ]
    return {"messages": [reply, *unknown], "request_count": state.get("request_count", 0) + 1}


def _pending_calls(state: CopilotState) -> list[ToolCall]:
    """The latest model reply's tool calls that have no result after it yet, in the order the model made them. Call
    ids need not be unique (a model may reuse one, within a reply or across replies), so results are counted per id
    after the reply: calls run in order, so the first n calls with an id are the ones its n results answer."""
    messages = state["messages"]
    reply_at = max(n for n, message in enumerate(messages) if isinstance(message, AIMessage))
    reply = messages[reply_at]
    assert isinstance(reply, AIMessage)
    results = Counter(message.tool_call_id for message in messages[reply_at + 1 :] if isinstance(message, ToolMessage))
    pending = []
    for tool_call in reply.tool_calls:
        call_id = tool_call["id"] or ""
        if results[call_id]:
            results[call_id] -= 1
        else:
            pending.append(tool_call)
    return pending


def _tool_node(lookup: BaseTool) -> Callable[..., dict]:
    """The Graph Node that runs the next pending call, which is a call of `lookup`, on the turn's Session. A tool that
    raises fails the turn (no tool retries)."""

    def run_lookup(state: CopilotState, runtime: Runtime[AssistantContext], config: RunnableConfig) -> dict:
        call = _pending_calls(state)[0]
        tool_runtime = ToolRuntime(
            state=state,
            context=runtime.context,
            config=config,
            stream_writer=runtime.stream_writer,
            tool_call_id=call["id"],
            store=runtime.store,
        )
        cards_before = len(runtime.context.deps.cards)
        result = lookup.invoke({**call, "args": {**call["args"], "runtime": tool_runtime}}, config)
        deps = runtime.context.deps
        produced = [card.model_dump(mode="json") for card in deps.cards[cards_before:]]
        return {
            "messages": [result],
            "result_cards": [*state.get("result_cards", []), *produced],
            "focused_client": deps.workflow.focused_client,  # as `focus_client` left it
            "analysis_run": deps.workflow.analysis_run,  # as `run_analysis` left it
        }

    return run_lookup


def route_tool_calls(state: CopilotState, runtime: Runtime[AssistantContext]) -> str:
    """`copilot` and each tool node: on to the node of the next pending tool call, so a reply's calls run in order.
    With none pending, a tool node goes back to `copilot` (if the Request budget allows) and `copilot`, whose reply
    then made no call, goes to `validate`."""
    pending = _pending_calls(state)
    if pending:
        return pending[0]["name"]
    if isinstance(state["messages"][-1], ToolMessage):  # also a reply whose only calls were to tools it was not given
        return route_to_copilot(state, runtime)
    return VALIDATE


def retry_message(failing: list[ClaimResult]) -> str:
    """What the model is told about a rejected draft: each failing Claim and its issues."""
    lines = [f'- Claim {r.index} "{r.text}": ' + "; ".join(f"{i.code}: {i.message}" for i in r.issues) for r in failing]
    return (
        "These Claims are not grounded. Fix or remove each one: cite only figures named in the Screen Context or a "
        "lookup, with the number as the figure shows it, and quote Reports verbatim.\n" + "\n".join(lines)
    )


def validate(state: CopilotState, runtime: Runtime[AssistantContext]) -> dict:
    """The evaluator of the evaluator-optimizer loop: checks the candidate reply against the deterministic guardrails.
    A reply naming a Client ends the turn (`pii`). Ungrounded Claims send the model their list once; after that retry
    they are kept (the caller flags them). A reply that is not a JSON object passes, for the caller to fail."""
    context = runtime.context
    final = state["messages"][-1]
    try:
        content = parse_json_reply(str(final.text))
    except LlmError:
        return {}
    try:
        failing = context.review(context.deps, content)
    except PiiExposed:
        return {"ending": "pii"}
    if failing and not state.get("retried") and not budget_spent(state, context):  # no request left: keep the draft
        context.deps.add_step(TrajectoryStep(kind="self_correction", issue_count=sum(len(r.issues) for r in failing)))
        return {"messages": [HumanMessage(retry_message(failing))], "retried": True}
    return {}


def route_validate(state: CopilotState, runtime: Runtime[AssistantContext]) -> str:
    """`validate -> END` (accepted, retry already used, or PII rejected), or back to `copilot` with the feedback, if
    the request budget allows another run."""
    if state.get("ending") != "pii" and isinstance(state["messages"][-1], HumanMessage):  # the Self-correction feedback
        return route_to_copilot(state, runtime)
    return END


def budget_spent(state: CopilotState, context: AssistantContext) -> bool:
    return state.get("request_count", 0) >= context.deps.settings.assistant_request_limit


def route_to_copilot(state: CopilotState, runtime: Runtime[AssistantContext]) -> str:
    """The request budget: checked in routing before each `copilot` run."""
    if budget_spent(state, runtime.context):
        return BUDGET_EXHAUSTED
    return COPILOT_NODE


def budget_exhausted(state: CopilotState) -> dict:
    return {"ending": "budget_exhausted"}


def _build_graph(checkpointer: BaseCheckpointSaver | None = None):
    lookups = list(TOOLS_BY_NAME)
    graph = StateGraph(CopilotState, context_schema=AssistantContext).add_node(COPILOT_NODE, copilot)
    for lookup in ASSISTANT_TOOLS:
        graph.add_node(lookup.name, _tool_node(lookup))
        graph.add_conditional_edges(lookup.name, route_tool_calls, [*lookups, COPILOT_NODE, BUDGET_EXHAUSTED])
    return (
        graph.add_node(VALIDATE, validate)
        .add_node(BUDGET_EXHAUSTED, budget_exhausted)
        .add_conditional_edges(START, route_to_copilot, [COPILOT_NODE, BUDGET_EXHAUSTED])
        .add_conditional_edges(COPILOT_NODE, route_tool_calls, [*lookups, VALIDATE, COPILOT_NODE, BUDGET_EXHAUSTED])
        .add_conditional_edges(VALIDATE, route_validate, [COPILOT_NODE, BUDGET_EXHAUSTED, END])
        .add_edge(BUDGET_EXHAUSTED, END)
        .compile(name="copilot", checkpointer=checkpointer)
    )


COPILOT = _build_graph()  # without a checkpointer: the graph as the diagram shows it
_GRAPHS: weakref.WeakKeyDictionary[BaseCheckpointSaver, object] = weakref.WeakKeyDictionary()


def copilot_graph(checkpointer: BaseCheckpointSaver):
    """The Copilot graph compiled with `checkpointer`, which a paused turn resumes from. Compiled once per checkpointer."""
    if checkpointer not in _GRAPHS:
        _GRAPHS[checkpointer] = _build_graph(checkpointer)
    return _GRAPHS[checkpointer]


@dataclass(frozen=True)
class Confirm:
    """What a paused turn asks the Advisor to approve: LangGraph's interrupt id and the payload the node paused with."""

    interrupt_id: str
    payload: dict


class AwaitingApproval(Exception):
    """The turn paused at a write. Its state is in the checkpoint, and `deps` holds what it had produced so far."""

    def __init__(self, confirm: Confirm):
        super().__init__(confirm.interrupt_id)
        self.confirm = confirm


def run_assistant(
    model: BaseChatModel,
    request: LlmRequest,
    deps: AssistantDeps,
    callbacks: list[BaseCallbackHandler],
    review: Review,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    thread_id: str = "turn",
    resume: dict | None = None,
) -> dict:
    """The reply object the Assistant graph ends the turn with, which has passed `review` or is the second draft (its
    ungrounded Claims are for the caller to flag). Raises PiiExposed, or BudgetExhausted when the request budget ran
    out, or AwaitingApproval when a write paused the turn. `callbacks` see every model call, and each call's Graph Node.

    A new turn starts clean on `thread_id`. With `resume` (the Advisor's decision) the paused turn on that thread
    carries on instead, with its Request budget and state as they were. The thread's checkpoint is deleted when the
    turn ends, but not when it pauses."""
    checkpointer = checkpointer or InMemorySaver()
    graph = copilot_graph(checkpointer)
    config: RunnableConfig = {
        "callbacks": callbacks,
        "metadata": {"llm_task": request.task, "llm_prompt_version": request.prompt_version},
        "configurable": {"thread_id": thread_id},
        # A backstop only: the budget edge ends the turn first. Each model request is one `copilot` step, one step
        # per tool call it makes, and `validate`.
        "recursion_limit": (3 + MAX_CALLS_PER_REPLY) * deps.settings.assistant_request_limit + 5,
    }
    paused = False
    try:
        if resume is None:
            checkpointer.delete_thread(thread_id)  # nothing of an earlier turn carries into this one
            graph_input: dict | Command = {
                "messages": [HumanMessage(request.user)],
                "analysis_run": deps.workflow.analysis_run,
                "focused_client": deps.workflow.focused_client,
                "result_cards": [],
                "request_count": 0,
                "retried": False,
                "ending": "answer",
            }
        else:
            graph_input = Command(resume=resume)
        state = graph.invoke(
            graph_input, config, context=AssistantContext(model=model, deps=deps, request=request, review=review)
        )
        paused = "__interrupt__" in state
    finally:
        if not paused:
            checkpointer.delete_thread(thread_id)
    deps.cards = CARDS.validate_python(state["result_cards"])
    deps.workflow = WorkflowState(analysis_run=state["analysis_run"], focused_client=state["focused_client"])
    if paused:
        [pending, *_] = state["__interrupt__"]
        raise AwaitingApproval(Confirm(interrupt_id=pending.id, payload=pending.value))
    if state["ending"] == "pii":
        raise PiiExposed
    if state["ending"] == "budget_exhausted":
        raise BudgetExhausted
    final = state["messages"][-1]
    if not isinstance(final, AIMessage):
        raise LlmError("the Assistant graph did not end on a model reply")
    return parse_json_reply(str(final.text))
