"""The Rebalancing Agent: an LLM tool loop that chooses, with the engine computing and validating every number.

One agent runs per Portfolio whose rule-based Recommendation the Analysis Run drafted and that holds a subject with an
approved Insight. It is a hand-built LangGraph graph on the LLM layer, with no prebuilt agent helpers: an `agent` Graph
Node (`model.bind_tools`), a conditional edge to a `tools` node that runs the reply's tool calls in order, and back. The
Request budget (a setting) is the `request_count` in the state, checked in the edges into `agent`; the recursion limit is
only a backstop. Every model request is an LLM Exchange and the requests form one LLM Trajectory.

The model never writes a number: tool arguments are Insight ids, the sizes skip / half / full, and a justification Claim.
Every figure comes from a tool (the plan engine's `evaluate`, which backs both the what-if and the final validation).
The terminal tool `submit_plan` validates the plan by re-running the evaluation from its choices; a plan that fails gets
its reasons back once for one resubmission. A validated plan supersedes the rule-based Recommendation; budget exhaustion,
a reply with no tool call, a failing model or a second validation failure leaves the rule-based Recommendation standing.

Agents think concurrently on worker threads, with no database session: their inputs are read first, and each model call is
stored as an Exchange through the capture's own short transactions. Results are recorded afterwards, one Portfolio at a
time in Portfolio order, on the run's session (`run_agents`).
"""

import json
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, grounding, plan_engine, portfolio_view, recommendations, reports, research_tilt
from app.config_service import Config
from app.db import (
    AnalysisRunRow,
    AuditEventRow,
    InsightRow,
    PriorityResultRow,
    RecommendationRow,
    RecommendationTiltRow,
)
from app.drift import compute_drift
from app.exchanges import ModelLlm
from app.llm import LlmClient, LlmRequest, wire_schema
from app.market_data import MarketData
from app.prompts import REBALANCING_AGENT
from app.research_tilt import Choice, Size
from app.run_steps import RunStepReporter
from app.tax_lots import LotMethod

log = logging.getLogger(__name__)

AGENT_TASK = REBALANCING_AGENT.name
AGENT = audit.Actor.system("rebalancing-agent")
PLAN_ENGINE = audit.Actor.system("plan-engine")
AGENT_NODE, TOOLS_NODE, BUDGET_NODE, NO_PLAN_NODE = "agent", "tools", "budget_exhausted", "no_plan"
Ending = Literal["running", "submitted", "budget_exhausted", "no_plan", "rejected_twice"]
FALLBACK_REASONS: dict[str, str] = {
    "budget_exhausted": "the Request budget ran out before a plan was submitted",
    "no_plan": "the model replied without calling a tool",
    "rejected_twice": "the plan failed the engine's validation twice",
}


# --- tool arguments: ids and enums, plus a justification ----------------------------------------------------------


class SizeChoice(BaseModel):
    """What-if choice for one Insight. Any other field the model sends is ignored."""

    insight_id: int
    size: Size


class TiltChoiceArg(SizeChoice):
    justification: grounding.Claim


class _Option(BaseModel):
    """One entry of a trade option. A field the option does not define is a rejection, not something to ignore. The
    justification is optional on the what-if; a submitted tax choice (lot method, account, defer) must carry one."""

    model_config = ConfigDict(extra="forbid")
    justification: grounding.Claim | None = None


class DestinationOption(_Option):
    asset_class: str
    how: plan_engine.Destination


class LotMethodOption(_Option):
    account_id: str
    symbol: str
    method: LotMethod


class BuyAccountOption(_Option):
    symbol: str
    account_id: str


class LineOption(_Option):
    """A Trade Line named by its account and symbol: to defer, or to skip."""

    account_id: str
    symbol: str


class Options(BaseModel):
    """The five trade options and nothing else. `skip` absent: every line below the minimum trade amount is skipped."""

    model_config = ConfigDict(extra="forbid")
    destination: list[DestinationOption] = []
    lot_method: list[LotMethodOption] = []
    buy_account: list[BuyAccountOption] = []
    defer: list[LineOption] = []
    skip: list[LineOption] | None = None

    def choices(self, tilts: Sequence[Choice]) -> plan_engine.Choices:
        return plan_engine.Choices(
            tilts=tuple(tilts),
            destination={o.asset_class: o.how for o in self.destination},
            lot_method={(o.account_id, o.symbol): o.method for o in self.lot_method},
            buy_account={o.symbol: o.account_id for o in self.buy_account},
            defer=frozenset((o.account_id, o.symbol) for o in self.defer),
            skip=None if self.skip is None else frozenset((o.account_id, o.symbol) for o in self.skip),
        )

    def used(self) -> bool:
        return bool(self.destination or self.lot_method or self.buy_account or self.defer or self.skip is not None)

    def tax_claims(self) -> dict[str, grounding.Claim]:
        """The justification of each submitted tax choice, by the key a Trade Line's tax-choice reason resolves to."""
        out: dict[str, grounding.Claim] = {}
        for o in self.lot_method:
            if o.justification:
                out[f"lot_method:{o.account_id}:{o.symbol}"] = o.justification
        for b in self.buy_account:
            if b.justification:
                out[f"account:{b.symbol}"] = b.justification
        for d in self.defer:
            if d.justification:
                out[f"defer:{d.account_id}:{d.symbol}"] = d.justification
        return out

    def duplicates(self) -> list[str]:
        """An option entry repeated for the same Trade Line, symbol or Asset Class: only one choice can apply."""
        keys = [
            *(("destination", o.asset_class) for o in self.destination),
            *(("lot_method", o.account_id, o.symbol) for o in self.lot_method),
            *(("buy_account", o.symbol) for o in self.buy_account),
            *(("defer", o.account_id, o.symbol) for o in self.defer),
        ]
        return [f"Option {' '.join(k)}: given more than once" for k in sorted({k for k in keys if keys.count(k) > 1})]

    def missing_justifications(self) -> list[str]:
        return [
            f"{what}: a tax choice needs a justification Claim"
            for what, o in (
                *((f"Lot method for {o.symbol} in {o.account_id}", o) for o in self.lot_method),
                *((f"Account for {o.symbol}", o) for o in self.buy_account),
                *((f"Defer {o.symbol} in {o.account_id}", o) for o in self.defer),
            )
            if o.justification is None
        ]


class EvaluateArgs(BaseModel):
    tilts: list[SizeChoice]
    options: Options = Options()


class SubmitArgs(BaseModel):
    tilts: list[TiltChoiceArg]
    options: Options = Options()


class NoArgs(BaseModel):
    pass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[BaseModel]

    def definition(self) -> dict:
        schema = wire_schema(self.args.model_json_schema())
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": schema},
        }


TOOLS = (
    ToolSpec(
        "get_portfolio", "Exposure by Asset Class and sector, Target Allocation, Tolerance Band and drift.", NoArgs
    ),
    ToolSpec(
        "get_constraints",
        "The Client's Risk Profile, horizon, liquidity, Restrictions and Accounts with tax status, plus the tilt bound, "
        "confidence table and tax switches.",
        NoArgs,
    ),
    ToolSpec("get_insights", "The approved Insights on subjects this Portfolio holds.", NoArgs),
    ToolSpec("get_holdings", "Holdings with their Tax Lots.", NoArgs),
    ToolSpec(
        "evaluate_plan",
        "What-if: the engine's result for a size (skip, half, full) per Insight id and the five trade options. Writes nothing.",
        EvaluateArgs,
    ),
    ToolSpec(
        "submit_plan",
        "Terminal. Submit one choice per Insight, each with a justification Claim, and any trade options (a tax choice "
        "carries a Claim too). The engine validates the plan.",
        SubmitArgs,
    ),
)
TOOL_DEFINITIONS = [t.definition() for t in TOOLS]
TOOL_ARGS = {t.name: t.args for t in TOOLS}


# --- what one agent works on, and what it leaves ------------------------------------------------------------------


@dataclass
class AgentSpec:
    """Everything one agent reads, gathered before it runs: the agent itself touches no database session."""

    client_id: str
    rec_id: int | None  # the rule-based Recommendation it may supersede; None for a Portfolio inside its bands
    inputs: plan_engine.PlanInputs  # its `insights` are transient copies of the approved Insights on held subjects
    budget: int


@dataclass
class Submission:
    claims: dict[int, grounding.Claim]  # the justification of each Insight's choice
    options: Options
    choices: plan_engine.Choices
    evaluation: plan_engine.PlanEvaluation


@dataclass
class AgentRun:
    """The mutable record of one agent run: what the tools saw and what the run ended with."""

    submission: Submission | None = None
    rejections: list[list[str]] = field(default_factory=list)  # the reasons of each plan the engine rejected
    tool_calls: Counter = field(default_factory=Counter)


@dataclass
class AgentResult:
    ending: Ending | Literal["error"]
    run: AgentRun
    requests: int = 0
    error: str | None = None
    exchanges: list[dict] = field(default_factory=list)  # id and hash of each LLM Exchange, in Trajectory order
    trajectory_id: str | None = None
    model: str | None = None


@dataclass(frozen=True)
class AgentContext:
    model: BaseChatModel
    spec: AgentSpec
    run: AgentRun


class AgentState(MessagesState):
    request_count: int
    ending: Ending


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, default=str)


# --- the tools ------------------------------------------------------------------------------------------------------


def _portfolio(spec: AgentSpec) -> dict:
    inp = spec.inputs
    total = sum(r["market_value"] for r in inp.rows)
    by_class: dict[str, float] = {}
    for r in inp.rows:
        by_class[r["asset_class"]] = by_class.get(r["asset_class"], 0.0) + r["market_value"]
    band = inp.cfg.tolerance_bands[inp.risk_profile]
    drift = compute_drift({c: v / total for c, v in by_class.items()} if total else {}, inp.targets, band)
    rows = [
        {
            "asset_class": d.asset_class,
            "actual_pct": round(d.actual_pct, 2),
            "target_pct": round(d.target_pct, 2),
            "signed_pp": round(d.signed_pp, 2),
            "drift_pp": round(d.drift_pp, 2),
            "status": d.status,
        }
        for d in drift.classes
    ]
    return {
        "portfolio_id": inp.client_id,
        "total_value": round(total, 2),
        "exposure_pct": research_tilt.exposures(inp.rows, inp.market),
        "tolerance_band_pp": band.model_dump(),
        "drift": rows,
        "figures": grounding.drift_figures("drift", rows),
    }


def _constraints(spec: AgentSpec) -> dict:
    inp, cfg = spec.inputs, spec.inputs.cfg
    return {
        "risk_profile": inp.risk_profile,
        "horizon_years": inp.horizon_years,
        "liquidity_needs_pct": inp.liquidity_needs_pct,
        "restrictions": [{"kind": k, "value": v} for k, v in inp.restrictions],
        "accounts": [{"account_id": a, "tax_status": t} for a, t in sorted(inp.tax.items())],
        "tilt_bound_pp": cfg.tilt_bound_pp[inp.risk_profile],
        "tilt_confidence_pp_at_full": cfg.tilt_confidence_pp,
        "tilt_total_cap_pp": round(cfg.tilt_total_cap_multiple * cfg.tilt_bound_pp[inp.risk_profile], 2),
        "allow_short_term_gains": cfg.allow_short_term_gains,
        "short_term_gain_budget": cfg.short_term_gain_budget,
        "default_lot_method": cfg.default_lot_method,
        "min_trade_amount": cfg.min_trade_amount,
        "partial_destination_fraction": cfg.partial_destination_fraction,
    }


def _insights(spec: AgentSpec) -> dict:
    return {
        "insights": [
            {
                "id": i.id,
                "subject_kind": i.subject_kind,
                "subject": i.subject,
                "direction": i.direction,
                "confidence": i.confidence,
                "report_id": i.report_id,
                "page": i.page,
                "passage": i.passage,
            }
            for i in spec.inputs.insights
        ]
    }


def _holdings(spec: AgentSpec) -> dict:
    return {
        "holdings": [
            {k: r[k] for k in ("account_id", "symbol", "name", "asset_class", "quantity", "price", "lots")}
            | {"market_value": round(r["market_value"], 2), "tax_status": r["tax_status"]}
            for r in spec.inputs.rows
        ]
    }


def _plan_errors(spec: AgentSpec, chosen: list[int], ev: plan_engine.PlanEvaluation) -> list[str]:
    """Why the engine rejects a plan: its own validation errors, or an offered Insight left without a choice."""
    errors = list(ev.validation_errors)
    errors += [
        f"Insight {i.id}: no choice (choose skip, half or full for every Insight from get_insights)"
        for i in spec.inputs.insights
        if i.id not in chosen
    ]
    return errors


def _evaluate(
    spec: AgentSpec, tilts: list[Choice], options: Options
) -> tuple[plan_engine.PlanEvaluation, plan_engine.Choices]:
    """The engine's evaluation of exactly what the agent chose: nothing is deferred or skipped unless it said so, so a sell
    that breaks the short-term-gain policy comes back as a validation error for the agent to answer with a defer."""
    choices = options.choices(tilts)
    return plan_engine.evaluate(spec.inputs, choices), choices


def _what_if(spec: AgentSpec, args: EvaluateArgs) -> dict:
    ev, _ = _evaluate(spec, [Choice(insight_id=c.insight_id, size=c.size) for c in args.tilts], args.options)
    research_tilt.record_trades(ev.tilt_entries, ev.lines, ev.blocked)
    priced = ev.priced
    entries = research_tilt.entry_dicts(ev.tilt_entries)
    bound = spec.inputs.cfg.tilt_bound_pp[spec.inputs.risk_profile]
    return {
        "allowed_tilts": [
            {
                k: e[k]
                for k in ("subject_kind", "subject", "sized_pp", "allowed_pp", "reason", "traded", "no_trade_cause")
            }
            for e in entries
        ],
        "tilted_target_pct": {c: round(w * 100, 2) for c, w in ev.tilted_target.items()} if ev.tilted_target else None,
        "trade_lines": [
            {k: x[k] for k in ("account_id", "symbol", "side", "quantity", "amount", "pct_of_portfolio", "cost")}
            | {
                "reasons": [
                    {k: r[k] for k in ("kind", "subject", "side", "quantity", "choice") if k in r} for r in x["reasons"]
                ]
            }
            for x in priced.trade_lines
        ],
        "skipped": ev.skipped,
        "deferred": ev.deferred,
        "buy_placement": ev.placement,
        "post_trade_drift": priced.post_trade_drift,
        "suitability": {r.rule_id: r.status for r in priced.suitability},
        "approval_steps": ev.approval.required_steps if ev.approval else [],
        "realised_short_gain": priced.realised_short_gain,
        "realised_long_gain": priced.realised_long_gain,
        "total_cost": priced.total_cost,
        "turnover_pct": priced.turnover_pct,
        "validation_errors": _plan_errors(spec, [c.insight_id for c in args.tilts], ev),
        "figures": grounding.plan_figures(
            total_value=priced.total_value,
            turnover_pct=priced.turnover_pct,
            trade_lines=priced.trade_lines,
            post_trade_drift=priced.post_trade_drift,
            tilt_bound_pp=bound,
            tilt_entries=entries,
        ),
    }


def _submit(context: AgentContext, args: SubmitArgs) -> tuple[str, bool]:
    """Validate the plan by re-running the evaluation from its choices. Returns the tool's reply and whether the run ends."""
    spec, run = context.spec, context.run
    choices = [Choice(insight_id=c.insight_id, size=c.size, reason=c.justification.text[:500]) for c in args.tilts]
    ev, used = _evaluate(spec, choices, args.options)
    errors = (
        _plan_errors(spec, [c.insight_id for c in args.tilts], ev)
        + args.options.duplicates()
        + args.options.missing_justifications()
    )
    if not errors:
        claims = {c.insight_id: c.justification for c in reversed(args.tilts)}
        run.submission = Submission(claims, args.options, used, ev)
        return _json({"accepted": True}), True
    return _reject(run, errors)


def _reject(run: AgentRun, errors: list[str]) -> tuple[str, bool]:
    """The engine's rejection of a plan: the first goes back to the agent for one resubmission, the second ends the run."""
    run.rejections.append(errors)
    if len(run.rejections) == 1:
        return _json({"accepted": False, "reasons": errors, "note": "You may resubmit once."}), False
    return _json({"accepted": False, "reasons": errors}), True


def _option_error(error: Any) -> str:
    where = ".".join(str(part) for part in error["loc"][1:])
    return f"Option {where}: {error['msg']} (the options are destination, lot_method, buy_account, defer and skip)"


def _call_tool(context: AgentContext, name: str, args: dict) -> tuple[str, bool]:
    """The tool's reply and whether the run ends with it. Bad arguments are the model's to read and correct."""
    spec = context.spec
    if name not in TOOL_ARGS:
        return f"Error: {name} is not a valid tool, try one of [{', '.join(TOOL_ARGS)}].", False
    context.run.tool_calls[name] += 1
    try:
        parsed = TOOL_ARGS[name].model_validate(args)
    except ValidationError as e:
        if name == "submit_plan" and all(x["loc"][0] == "options" for x in e.errors()):  # an unknown option or value
            return _reject(context.run, [_option_error(x) for x in e.errors(include_url=False)])
        return f"Error: invalid arguments for {name}: {e.errors(include_url=False, include_context=False)}", False
    handlers: dict[str, Callable[[], dict]] = {
        "get_portfolio": lambda: _portfolio(spec),
        "get_constraints": lambda: _constraints(spec),
        "get_insights": lambda: _insights(spec),
        "get_holdings": lambda: _holdings(spec),
    }
    if name == "submit_plan":
        assert isinstance(parsed, SubmitArgs)
        return _submit(context, parsed)
    if name == "evaluate_plan":
        assert isinstance(parsed, EvaluateArgs)
        return _json(_what_if(spec, parsed)), False
    return _json(handlers[name]()), False


# --- the graph ------------------------------------------------------------------------------------------------------


def agent(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    """One model request: the model calls tools, or replies without (which ends the run as a fallback)."""
    model = runtime.context.model.bind_tools(TOOL_DEFINITIONS)
    reply = model.invoke([SystemMessage(REBALANCING_AGENT.system), *state["messages"]])
    return {"messages": [reply], "request_count": state.get("request_count", 0) + 1}


def tools(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    """Run the latest reply's tool calls in order. A submission the engine accepts, or rejects the second time, ends the
    run; the calls after it are not run."""
    reply = state["messages"][-1]
    assert isinstance(reply, AIMessage)
    results: list[ToolMessage] = []
    ending: Ending = "running"
    for call in reply.tool_calls:
        content, ends = _call_tool(runtime.context, call["name"], call["args"])
        results.append(
            ToolMessage(
                content,
                name=call["name"],
                tool_call_id=call["id"] or "",
                status="error" if content.startswith("Error:") else "success",
            )
        )
        if ends:
            ending = "submitted" if runtime.context.run.submission else "rejected_twice"
            break
    return {"messages": results, "ending": ending}


def route_to_agent(state: AgentState, runtime: Runtime[AgentContext]) -> str:
    """The Request budget: checked in routing before each model request."""
    return BUDGET_NODE if state.get("request_count", 0) >= runtime.context.spec.budget else AGENT_NODE


def route_after_agent(state: AgentState) -> str:
    last = state["messages"][-1]
    return TOOLS_NODE if isinstance(last, AIMessage) and last.tool_calls else NO_PLAN_NODE


def route_after_tools(state: AgentState, runtime: Runtime[AgentContext]) -> str:
    return END if state.get("ending", "running") != "running" else route_to_agent(state, runtime)


def _build_graph():
    return (
        StateGraph(AgentState, context_schema=AgentContext)
        .add_node(AGENT_NODE, agent)
        .add_node(TOOLS_NODE, tools)
        .add_node(BUDGET_NODE, lambda state: {"ending": "budget_exhausted"})
        .add_node(NO_PLAN_NODE, lambda state: {"ending": "no_plan"})
        .add_conditional_edges(START, route_to_agent, [AGENT_NODE, BUDGET_NODE])
        .add_conditional_edges(AGENT_NODE, route_after_agent, [TOOLS_NODE, NO_PLAN_NODE])
        .add_conditional_edges(TOOLS_NODE, route_after_tools, [AGENT_NODE, BUDGET_NODE, END])
        .add_edge(BUDGET_NODE, END)
        .add_edge(NO_PLAN_NODE, END)
        .compile(name="rebalancing_agent")
    )


REBALANCING_GRAPH = _build_graph()


def request_for(spec: AgentSpec) -> LlmRequest:
    return LlmRequest(
        task=AGENT_TASK,
        prompt_version=REBALANCING_AGENT.label,
        system=REBALANCING_AGENT.system,
        user=_json(
            {"portfolio_id": spec.inputs.client_id, "offered_insight_ids": [i.id for i in spec.inputs.insights]}
        ),
        schema=SubmitArgs.model_json_schema(),
    )


def think(spec: AgentSpec, llm: ModelLlm) -> AgentResult:
    """Run one agent to its ending. Never raises: a failing model or graph is an `error` ending, and whatever Exchanges
    were stored are still returned so the Audit Event can anchor them."""
    run = AgentRun()
    request = request_for(spec)
    capture = None
    state: dict = {}
    try:
        view = llm.trajectory()
        capture = view.exchange_capture(request)
        config: RunnableConfig = {
            "callbacks": [capture],
            "metadata": {"llm_task": request.task, "llm_prompt_version": request.prompt_version},
            "recursion_limit": 4 * spec.budget + 8,  # a backstop: the budget edge ends the run first
        }
        state = REBALANCING_GRAPH.invoke(
            {"messages": [HumanMessage(request.user)], "request_count": 0, "ending": "running"},
            config,
            context=AgentContext(model=view.chat_model, spec=spec, run=run),
        )
        ending: Ending | Literal["error"] = state["ending"]
        error = None
    except Exception as e:
        log.warning("Rebalancing Agent for %s failed: %s", spec.inputs.client_id, e)
        ending, error = "error", f"{type(e).__name__}: {e}"[:300]
    stored = capture.stored if capture is not None else []
    return AgentResult(
        ending=ending,
        run=run,
        requests=state.get("request_count", len(stored)),
        error=error,
        exchanges=[{"exchange_id": x.id, "exchange_hash": x.hash} for x in stored],
        trajectory_id=stored[0].trajectory_id if stored else None,
        model=next((x.model for x in reversed(stored) if x.model), None),
    )


# --- recording what an agent did -------------------------------------------------------------------------------------


def _insight_event_ids(db: Session, insights: Sequence[InsightRow]) -> list[int]:
    """The audit events that made each Insight usable: its approval (else its extraction), so lineage reaches the Report."""
    wanted = {i.id: i for i in insights}
    found: dict[int, int] = {}
    for ev in db.scalars(
        select(AuditEventRow).where(AuditEventRow.type == "insight_approved").order_by(AuditEventRow.id)
    ):
        found[json.loads(ev.payload_json).get("insight_id")] = ev.id
    return sorted({found.get(i, wanted[i].extract_event_id) for i in wanted})


def _fallback_reason(result: AgentResult) -> str | None:
    if result.ending == "submitted":
        return None
    if result.ending == "error":
        return f"the model run failed ({result.error})"
    return FALLBACK_REASONS[result.ending]


def _tax_choice_key(line: dict, reason: dict) -> str:
    """The key of the submitted tax choice a tax-choice reason of `line` records (see `Options.tax_claims`)."""
    option, _, _ = reason.get("choice", "").partition(":")
    at = f"{line['account_id']}:{line['symbol']}"
    return {"lot_method": f"lot_method:{at}", "account": f"account:{line['symbol']}", "defer": f"defer:{at}"}.get(
        option, ""
    )


def _with_justifications(lines: list[dict], by_insight: dict[int, dict], by_tax_choice: dict[str, dict]) -> list[dict]:
    """Each tilt reason of a Trade Line carries the justification of every choice behind it, and each tax-choice reason
    that of the choice it records, grounded or flagged."""
    out = []
    for line in lines:
        reasons = []
        for reason in line["reasons"]:
            if reason["kind"] == "tilt":
                reason = {**reason, "claims": [by_insight[i] for i in reason["insight_ids"] if i in by_insight]}
            elif reason["kind"] == "tax_choice" and (claim := by_tax_choice.get(_tax_choice_key(line, reason))):
                reason = {**reason, "claims": [claim]}
            reasons.append(reason)
        out.append({**line, "reasons": reasons})
    return out


def _options_record(options: Options) -> dict:
    """The trade options of a plan as the plan-validated event records them: values only, no Claims."""
    return {
        "destination": [{"asset_class": o.asset_class, "how": o.how} for o in options.destination],
        "lot_method": [
            {"account_id": o.account_id, "symbol": o.symbol, "method": o.method} for o in options.lot_method
        ],
        "buy_account": [{"symbol": o.symbol, "account_id": o.account_id} for o in options.buy_account],
        "defer": [{"account_id": o.account_id, "symbol": o.symbol} for o in options.defer],
        "skip": None
        if options.skip is None
        else [{"account_id": o.account_id, "symbol": o.symbol} for o in options.skip],
    }


def _record_no_action(
    db: Session,
    base: dict,
    actor: audit.Actor,
    parents: list[int],
    scope: dict,
    *,
    why: str,
    submission: Submission,
    largest: float,
    rule: RecommendationRow | None = None,
) -> None:
    """The `rebalancing_agent_ran` event of a plan that creates no Recommendation, with the agent's reasons: its Claim
    for each Insight, and the engine's largest allowed tilt against the trigger."""
    reasons = [
        {"insight_id": i, "size": next(c.size for c in submission.choices.tilts if c.insight_id == i), "text": c.text}
        for i, c in submission.claims.items()
    ]
    audit.record(
        db,
        "rebalancing_agent_ran",
        actor,
        {
            **base,
            "outcome": "no_action",
            "fallback_reason": None,
            "no_action_reason": why,
            "largest_allowed_tilt_pp": largest,
            "reasons": reasons,
        },
        parents=parents,
        **({"recommendation_id": str(rule.id)} if rule else {}),
        **scope,
    )


def conclude(db: Session, spec: AgentSpec, result: AgentResult, *, run_id: int) -> bool:
    """Record one agent's outcome. Returns True when the agent failed (a fallback): the rule-based Recommendation stands,
    or, for a Portfolio inside its bands, there is none. For such a Portfolio a validated plan makes the first
    Recommendation only when its largest allowed |tilt| reaches `tilt_trigger_pp`."""
    rule = db.get_one(RecommendationRow, spec.rec_id) if spec.rec_id is not None else None
    scope = dict(portfolio_id=spec.client_id, client_id=spec.client_id)
    rule_scope = {"recommendation_id": str(rule.id)} if rule else {}
    actor = audit.Actor.system(AGENT.name, model=result.model, prompt_version=REBALANCING_AGENT.label)
    parents = _insight_event_ids(db, spec.inputs.insights)
    submission = result.run.submission if result.ending == "submitted" else None
    reason = _fallback_reason(result)
    bound = spec.inputs.cfg.tilt_bound_pp[spec.inputs.risk_profile]
    base = {
        "run_id": run_id,
        "trajectory_id": result.trajectory_id,
        "insight_ids": [i.id for i in spec.inputs.insights],
        "requests": result.requests,
        "tool_calls": dict(sorted(result.run.tool_calls.items())),
        **({"exchanges": result.exchanges} if result.exchanges else {}),
    }
    if submission is None:
        ran = audit.record(
            db,
            "rebalancing_agent_ran",
            actor,
            {**base, "outcome": "fallback", "fallback_reason": reason},
            parents=parents,
            **rule_scope,
            **scope,
        )
        if result.run.rejections:  # rejected twice: the engine's verdict is on record too
            audit.record(
                db,
                "rebalancing_plan_validated",
                PLAN_ENGINE,
                {"status": "rejected", "rejection_reasons": result.run.rejections, "allowed_tilts": [], "options": {}},
                parents=[ran],
                **rule_scope,
                **scope,
            )
        if rule is None:  # inside its bands: nothing to keep, and nothing to attach the failure to
            db.commit()
            return True
        rule.source, rule.trajectory_id = "rule_based_fallback", result.trajectory_id
        db.add(
            RecommendationTiltRow(
                recommendation_id=rule.id,
                status="failed",
                error=reason,
                bound_pp=bound,
                model=result.model,
                prompt_version=REBALANCING_AGENT.label,
                entries_json="[]",
                dropped_json="[]",
            )
        )
        db.commit()
        return True

    ev = submission.evaluation
    largest = max((abs(e.allowed_pp) for e in ev.tilt_entries), default=0.0)
    trigger = spec.inputs.cfg.tilt_trigger_pp
    if rule is None and largest < trigger - 1e-9:  # inside its bands, and the tilt is too small to act on
        why = f"the largest allowed tilt is {largest:.2f} pp, below the {trigger:.2f} pp trigger"
        _record_no_action(db, base, actor, parents, scope, why=why, submission=submission, largest=largest)
        db.commit()
        return False
    if not ev.lines:  # "no action" with nothing to trade: valid, and the rule-based Recommendation is all there is
        _record_no_action(
            db,
            base,
            actor,
            parents,
            scope,
            why="the plan has nothing to trade",
            submission=submission,
            largest=largest,
            rule=rule,
        )
        if rule is not None:
            rule.trajectory_id = result.trajectory_id
        db.commit()
        return False
    research_tilt.record_trades(ev.tilt_entries, ev.lines, ev.blocked)
    entries = research_tilt.entry_dicts(ev.tilt_entries)
    no_action = not any(e["allowed_pp"] for e in entries) and not submission.options.used()
    new = recommendations.version_row(
        spec.client_id,
        run_id,
        rule.version + 1 if rule else 1,
        rule,
        AGENT.name,
        recommendations.summarise(recommendations.pre_trade_drift(ev.drift_vs_target), ev.priced, ev.tilt_entries),
        ev.priced,
        ev.tilted_target,
        source="agent",
        trajectory_id=result.trajectory_id,
    )
    db.add(new)
    db.flush()
    new.root_id = rule.root_id if rule else new.id
    scope_new = {**scope, "recommendation_id": str(new.id)}
    ran = audit.record(
        db,
        "rebalancing_agent_ran",
        actor,
        {**base, "outcome": "no_action" if no_action else "submitted", "fallback_reason": None},
        parents=parents,
        **scope_new,
    )
    validated = audit.record(
        db,
        "rebalancing_plan_validated",
        PLAN_ENGINE,
        {
            "status": "validated",
            "allowed_tilts": entries,
            "dropped": ev.dropped,
            "options": {
                "tilts": [{"insight_id": c.insight_id, "size": c.size} for c in submission.choices.tilts],
                **_options_record(submission.options),
                "deferred": ev.deferred,
                "skipped": ev.skipped,
            },
            "rejection_reasons": result.run.rejections,
        },
        parents=[ran],
        **scope_new,
    )
    # the Claims, checked against the engine's figures for the new Recommendation, then shown on its Trade Lines
    order = [i.id for i in spec.inputs.insights if i.id in submission.claims]
    db.add(
        RecommendationTiltRow(
            recommendation_id=new.id,
            status="ok",
            error=None,
            bound_pp=bound,
            model=result.model,
            prompt_version=REBALANCING_AGENT.label,
            entries_json=json.dumps(entries),
            dropped_json=json.dumps(ev.dropped),
        )
    )
    db.flush()
    tax_claims = submission.options.tax_claims()
    check_id, checked = grounding.validate(db, new, [*(submission.claims[i] for i in order), *tax_claims.values()])
    checked, tax_checked = checked[: len(order)], checked[len(order) :]
    by_tax_choice = {
        key: {"text": r.text, "grounded": r.grounded, "issues": [i.message for i in r.issues]}
        for key, r in zip(tax_claims, tax_checked, strict=True)
    }
    by_insight = {
        insight_id: {
            "insight_id": insight_id,
            "size": next(c.size for c in submission.choices.tilts if c.insight_id == insight_id),
            "text": r.text,
            "grounded": r.grounded,
            "issues": [i.message for i in r.issues],
        }
        for insight_id, r in zip(order, checked, strict=True)
    }
    for e in entries:
        for c in e["choices"]:
            c["claim"] = {k: by_insight[c["insight_id"]][k] for k in ("text", "grounded", "issues")}
    new.trade_lines_json = json.dumps(_with_justifications(json.loads(new.trade_lines_json), by_insight, by_tax_choice))
    tilt_row = db.get_one(RecommendationTiltRow, new.id)
    tilt_row.entries_json = json.dumps(entries)
    if rule is not None:
        recommendations.supersede(
            db,
            [rule.id],
            AGENT,
            "The Rebalancing Agent's validated plan replaced this Recommendation",
            parents=[validated],
        )
    recommendations.audit_draft(db, new, parents=[ran, validated])
    db.commit()
    return False


# --- the Run Step ------------------------------------------------------------------------------------------------------


def eligible(db: Session, run_id: int, market: MarketData, cfg: Config, as_of: date) -> list[AgentSpec]:
    """One spec per Portfolio of the run that holds a subject with an approved Insight: those with a rule-based
    Recommendation (outside tolerance) and those without one (inside their bands). Inputs are copied out of the session:
    an agent reads no database."""
    approved = reports.approved_insights(db)
    rule_based = {
        rec.client_id: rec.id
        for rec in db.scalars(
            select(RecommendationRow)
            .where(RecommendationRow.run_id == run_id, RecommendationRow.status.in_(recommendations.OPEN))
            .order_by(RecommendationRow.id)
        )
    }
    scored = db.scalars(select(PriorityResultRow.client_id).where(PriorityResultRow.run_id == run_id)).all()
    specs = []
    for client_id in sorted({*rule_based, *scored}):
        client, targets, restrictions, tax = recommendations.client_inputs(db, client_id)
        rows = portfolio_view.holdings(db, market, client_id)
        offered = research_tilt.offered(approved, research_tilt.exposures(rows, market))
        if not offered:
            continue
        copies = [
            InsightRow(
                id=i.id,
                subject_kind=i.subject_kind,
                subject=i.subject,
                direction=i.direction,
                confidence=i.confidence,
                report_id=i.report_id,
                page=i.page,
                passage=i.passage,
                extract_event_id=i.extract_event_id,
            )
            for i in offered
        ]
        inputs = recommendations.plan_inputs(client, rows, targets, restrictions, tax, cfg, market, as_of, copies)
        specs.append(AgentSpec(client_id, rule_based.get(client_id), inputs, cfg.agent_request_budget))
    return specs


def run_agents(db: Session, llm: LlmClient, run_id: int, market: MarketData, reporter: RunStepReporter) -> int:
    """The "Rebalancing agents" Run Step: an agent per eligible Portfolio, up to `agent_concurrency` at a time, recorded in
    Portfolio order. Returns 0: an agent that fails leaves the rule-based Recommendation, which the step counts as a
    fallback and does not fail on (the step fails only if recording itself breaks)."""
    if not isinstance(llm, ModelLlm):  # a client that is not the captured chat model cannot run an agent loop
        reporter.agents_progressed(0, 0, 0)
        return 0
    run = db.get_one(AnalysisRunRow, run_id)
    cfg = Config.model_validate_json(run.config_json)  # the settings this run recorded
    specs = eligible(db, run_id, market, cfg, date.fromisoformat(run.as_of))
    db.commit()  # end the read transaction: the agents' Exchanges write through their own sessions
    done = fallbacks = 0
    reporter.agents_progressed(0, len(specs), 0)
    if not specs:
        return 0
    with ThreadPoolExecutor(max_workers=min(cfg.agent_concurrency, len(specs)), thread_name_prefix="agent") as pool:
        futures = [pool.submit(think, spec, llm) for spec in specs]
        for spec, future in zip(specs, futures, strict=True):
            result = future.result()
            try:
                fallbacks += conclude(db, spec, result, run_id=run_id)
            except Exception:
                log.exception("Recording the Rebalancing Agent for recommendation %s failed", spec.rec_id)
                db.rollback()
                fallbacks += 1
            done += 1
            reporter.agents_progressed(done, len(specs), fallbacks)
    return 0
