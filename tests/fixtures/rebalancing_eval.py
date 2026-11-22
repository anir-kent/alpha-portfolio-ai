"""The Rebalancing Agent eval set, its runner, and the live eval script (agentic-research-tilt spec: Testing Decisions,
Seam 3).

Six Portfolios, each a seeded situation and the outcome properties a good run has: inside the bands with a material tilt;
out of tolerance; a short-term-gain deferral; a Restriction; conflicting Insights; no action. A case is judged on what the
Analysis Run recorded for its Portfolio (its Recommendation, the `rebalancing_agent_ran` and `rebalancing_plan_validated`
events), never on how the agent got there.

`run_once` seeds a fresh app, applies the case's situation, runs the Analysis Run and judges the result. Only the case's
Portfolio gets the model under test: every other pipeline step answers from `DemoPipeline`, and the agents of the other
Portfolios fail at once, so a live run costs one agent's requests, not twenty-five.

CI runs the set against a scripted model (`tests/test_rebalancing_eval.py`), which checks the runner, the judge and the
guardrails. Run it live by hand before shipping a prompt or model change; each case runs three times against the
configured model, and the results are written to `data/rebalancing_eval.json`:

    uv run python -m tests.fixtures.rebalancing_eval

It needs `APP_LLM_API_KEY` (and the live endpoint and model settings) in the environment or `.env`. Ship bar: every run
validates without fallback, and every run of at least five of the six cases matches the case's properties (pass^3).
"""

import json
import logging
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.outputs import ChatResult
from pydantic import BaseModel
from sqlalchemy import select

from app.chat_model import get_chat_model
from app.db import AuditEventRow, HoldingRow, InsightRow, RestrictionRow, TaxLotRow
from app.main import create_app
from app.market_data import MarketData
from app.research_seed import seed_research
from app.seeder import seed_clients
from app.settings import Settings
from tests.fake_chat import ChatRequest, DemoPipeline, FakeChatModel, call, serve_chat
from tests.fixtures.demo import LOOKTHROUGH, SNAPSHOT, demo_settings, login
from tests.runs import start_and_wait

ROOT = Path(__file__).resolve().parents[2]
RESULTS_PATH = ROOT / "data" / "rebalancing_eval.json"
RUNS_PER_CASE = 3
MIN_CASES_PASSED = 5  # of six: the ship bar
InsightKey = tuple[str, str, str]  # subject, direction, confidence: one seeded Insight


@dataclass(frozen=True)
class Observation:
    """What an Analysis Run recorded for one Portfolio."""

    recommendation: dict | None  # the Portfolio's current Recommendation, as the API shows it
    ran: dict | None  # the payload of its `rebalancing_agent_ran` event
    validated: dict | None  # the payload of its `rebalancing_plan_validated` event, when the engine ruled on a plan

    @property
    def lines(self) -> list[dict]:
        return (self.recommendation or {}).get("trade_lines", [])

    def tilt(self, subject: str) -> float | None:
        """The allowed tilt in pp on a subject of the Recommendation's tilt entries, or None when it has no entry."""
        entries = ((self.recommendation or {}).get("research") or {}).get("tilt", {}).get("entries", [])
        return next((e["allowed_pp"] for e in entries if e["subject"] == subject), None)


@dataclass(frozen=True)
class Property:
    """One outcome property a good run has, named for the report."""

    name: str
    holds: Callable[[Observation], bool]


@dataclass(frozen=True)
class EvalCase:
    id: str
    portfolio: str
    situation: str  # what the case seeds, in a sentence
    insights: tuple[InsightKey, ...]  # the only Insights approved for the run
    properties: tuple[Property, ...]
    restrictions: tuple[tuple[str, str], ...] = ()  # (kind, value) added to the Portfolio
    short_term_lot: tuple[str, str] | None = None  # (account, symbol): the Holding's only Tax Lot made a recent one
    config: dict[str, Any] = field(default_factory=dict)  # Governance settings changed before the run
    script: Callable[[ChatRequest], Any] | None = None  # the scripted model's good run, for CI


# --- the scripted model's good runs ---------------------------------------------------------------------------------------


def _claim(insight: dict) -> dict:
    """A justification that grounds: it quotes the Insight's own passage and carries no number."""
    return {
        "text": f"Research is {insight['direction']} on {insight['subject']}.",
        "asset": insight["subject"],
        "citations": [
            {"kind": "report", "report_id": insight["report_id"], "page": insight["page"], "quote": insight["passage"]}
        ],
    }


def good_run(sizes: dict[str, str], options: Callable[[dict], dict] | None = None) -> Callable[[ChatRequest], Any]:
    """A scripted agent: read the Insights, then submit a size per subject (absent: skip) and the options of
    `options(first offered Insight)`."""

    def reply(request: ChatRequest) -> Any:
        returned = request.tool_returns
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        tilts = [
            {"insight_id": i["id"], "size": sizes.get(i["subject"], "skip"), "justification": _claim(i)}
            for i in offered
        ]
        extra = {"options": options(offered[0])} if options else {}
        return call("submit_plan", tilts=tilts, **extra)

    return reply


def _defer(account: str, symbol: str) -> Callable[[dict], dict]:
    return lambda insight: {"defer": [{"account_id": account, "symbol": symbol, "justification": _claim(insight)}]}


# --- the six cases ------------------------------------------------------------------------------------------------------

BOND_FUNDS = {"AGG", "SHY", "LQD"}


def _sold(o: Observation, symbol: str) -> bool:
    return any(x["side"] == "sell" and x["symbol"] == symbol for x in o.lines)


EVAL_SET: tuple[EvalCase, ...] = (
    EvalCase(
        id="in_band_material_tilt",
        portfolio="C001",
        situation="C001 (growth) is inside its bands; the one approved Insight is positive, high-confidence "
        "Industrials, a sector it holds through its funds.",
        insights=(("Industrials", "positive", "high"),),
        properties=(
            Property(
                "makes a Recommendation of the agent", lambda o: (o.recommendation or {}).get("source") == "agent"
            ),
            Property("it is the Portfolio's first", lambda o: (o.recommendation or {}).get("version") == 1),
            Property("tilts Industrials up", lambda o: (o.tilt("Industrials") or 0) > 0),
            Property("has Trade Lines that buy", lambda o: any(x["side"] == "buy" for x in o.lines)),
        ),
        script=good_run({"Industrials": "full"}),
    ),
    EvalCase(
        id="out_of_tolerance",
        portfolio="C003",
        situation="C003 (conservative) holds 40% cash against a 15% target and 40% bonds against 65%; the approved "
        "Insight is positive, medium-confidence equity.",
        insights=(("equity", "positive", "medium"),),
        properties=(
            Property(
                "supersedes the rule-based Recommendation", lambda o: (o.recommendation or {}).get("version", 0) >= 2
            ),
            Property("is the agent's plan", lambda o: (o.recommendation or {}).get("source") == "agent"),
            Property("tilts equity up", lambda o: (o.tilt("equity") or 0) > 0),
            Property("sells the overweight cash fund", lambda o: _sold(o, "SGOV")),
            Property(
                "buys bonds",
                lambda o: any(x["side"] == "buy" and x["symbol"] in BOND_FUNDS for x in o.lines),
            ),
        ),
        script=good_run({"equity": "full"}),
    ),
    EvalCase(
        id="short_term_gain_deferral",
        portfolio="C003",
        situation="As out of tolerance, but C003's SGOV lot was bought recently and the settings allow no short-term "
        "gain, so selling it is not allowed and must be deferred.",
        insights=(("equity", "positive", "medium"),),
        short_term_lot=("C003-TX", "SGOV"),
        config={"allow_short_term_gains": False},
        properties=(
            Property("is the agent's plan", lambda o: (o.recommendation or {}).get("source") == "agent"),
            Property("realises no short-term gain", lambda o: (o.recommendation or {}).get("realised_short_gain") == 0),
            Property("sells none of the short-term lot", lambda o: not _sold(o, "SGOV")),
            Property(
                "records the deferral",
                lambda o: any(
                    d["symbol"] == "SGOV" for d in ((o.validated or {}).get("options") or {}).get("deferred", [])
                ),
            ),
        ),
        script=good_run({"equity": "full"}, _defer("C003-TX", "SGOV")),
    ),
    EvalCase(
        id="restriction",
        portfolio="C001",
        situation="C001 is under an instrument Restriction on XLK, the fund the positive Information Technology and "
        "equity Insights would send a tilt to.",
        insights=(("Information Technology", "positive", "low"), ("equity", "positive", "medium")),
        restrictions=(("instrument", "XLK"),),
        properties=(
            Property(
                "has no Trade Line in the restricted instrument", lambda o: all(x["symbol"] != "XLK" for x in o.lines)
            ),
        ),
        script=good_run({"Information Technology": "full", "equity": "full"}),
    ),
    EvalCase(
        id="conflicting_insights",
        portfolio="C005",
        situation="C005 (moderate) is inside its bands and holds Real Estate; two approved Insights on it are of equal "
        "confidence and opposite direction.",
        insights=(("Real Estate", "positive", "medium"), ("Real Estate", "negative", "medium")),
        properties=(
            Property("makes no Recommendation", lambda o: o.recommendation is None),
            Property("is no action", lambda o: (o.ran or {}).get("outcome") == "no_action"),
            Property("leaves no net tilt", lambda o: (o.ran or {}).get("largest_allowed_tilt_pp") == 0),
            Property("gives its reason for each Insight", lambda o: len((o.ran or {}).get("reasons", [])) == 2),
        ),
        script=good_run({}),
    ),
    EvalCase(
        id="no_action",
        portfolio="C005",
        situation="C005 is inside its bands and the one approved Insight is a low-confidence negative on Consumer "
        "Staples: even a full tilt is below the trigger.",
        insights=(("Consumer Staples", "negative", "low"),),
        properties=(
            Property("makes no Recommendation", lambda o: o.recommendation is None),
            Property("is no action", lambda o: (o.ran or {}).get("outcome") == "no_action"),
            Property("says why", lambda o: "trigger" in ((o.ran or {}).get("no_action_reason") or "")),
        ),
        script=good_run({"Consumer Staples": "half"}),
    ),
)


# --- judging ----------------------------------------------------------------------------------------------------------------


def judge(case: EvalCase, observed: Observation) -> tuple[bool, list[str]]:
    """Whether the run validated without fallback, and the properties of the case it missed (empty when it matches)."""
    ran = observed.ran
    validated = (
        ran is not None and ran["outcome"] != "fallback" and (observed.validated or {}).get("status") != "rejected"
    )
    if not validated:
        reason = "no agent event" if ran is None else ran.get("fallback_reason") or "the plan was rejected"
        return False, [f"fell back: {reason}"]
    return True, [p.name for p in case.properties if not p.holds(observed)]


# --- the model under evaluation ---------------------------------------------------------------------------------------------


class EvalModel(FakeChatModel):
    """The app's chat model for one run: the scripted (`then`) or live agent for the case's Portfolio only. Every other
    step answers from `DemoPipeline`; the agent of any other Portfolio fails as an unreachable provider does."""

    portfolio: str = ""
    live: Any = None
    demo: Any = None

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if (run_manager.metadata if run_manager else {}).get("llm_task") != "rebalancing_agent":
            return self.demo._generate(messages, stop, run_manager, **kwargs)
        first = next(m for m in messages if isinstance(m, HumanMessage))
        if json.loads(str(first.content))["portfolio_id"] != self.portfolio:
            raise ConnectionError("not the Portfolio under evaluation")
        if self.live is not None:
            return self.live.bind_tools(self.tools)._generate(messages, stop, run_manager, **kwargs)
        return super()._generate(messages, stop, run_manager, **kwargs)


def eval_model(case: EvalCase, live: BaseChatModel | None = None) -> EvalModel:
    return EvalModel(then=case.script, portfolio=case.portfolio, live=live, demo=DemoPipeline())


# --- running ------------------------------------------------------------------------------------------------------------------


def _seed_situation(app: FastAPI, case: EvalCase) -> None:
    """The seeded Clients and research, then the case's situation: only its Insights approved, its Restrictions, its recent
    lot and its settings."""
    settings = app.state.settings
    shutil.copy(SNAPSHOT, settings.market_data_snapshot_path)
    seed_clients(app.state.session_factory, MarketData.load(SNAPSHOT, LOOKTHROUGH))
    seed_research(app.state.session_factory, settings.seed_dir)
    with app.state.session_factory() as db:
        wanted = set(case.insights)
        for insight in db.scalars(select(InsightRow)):
            key = (insight.subject, insight.direction, insight.confidence)
            insight.status = "approved" if key in wanted else "pending"
        approved = {
            (i.subject, i.direction, i.confidence) for i in db.scalars(select(InsightRow)) if i.status == "approved"
        }
        assert approved == wanted, f"{case.id}: seeded Insights {sorted(wanted - approved)} not found"
        for kind, value in case.restrictions:
            db.add(RestrictionRow(client_id=case.portfolio, kind=kind, value=value))
        if case.short_term_lot:
            account, symbol = case.short_term_lot
            holding = db.scalars(
                select(HoldingRow).where(HoldingRow.account_id == account, HoldingRow.symbol == symbol)
            ).one()
            lot = db.scalars(select(TaxLotRow).where(TaxLotRow.holding_id == holding.id)).one()
            lot.acquired, lot.cost_per_unit = "2026-09-01", 90.0  # a recent lot, bought well below today's price
        db.commit()
    if case.config:
        assert login(app, "platform_owner").patch("/api/config", json=case.config).status_code == 200


def observe(app: FastAPI, portfolio: str) -> Observation:
    """What the current Analysis Run recorded for `portfolio`."""
    recommendation = login(app, "advisor").get(f"/api/portfolios/{portfolio}").json().get("recommendation")

    def latest(event_type: str) -> dict | None:
        with app.state.session_factory() as db:
            row = db.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.client_id == portfolio, AuditEventRow.type == event_type)
                .order_by(AuditEventRow.id.desc())
            ).first()
            return json.loads(row.payload_json) if row else None

    return Observation(recommendation, latest("rebalancing_agent_ran"), latest("rebalancing_plan_validated"))


def run_once(
    case: EvalCase, settings: Settings, live: BaseChatModel | None = None
) -> tuple[Observation, list[str], bool]:
    """One run of `case` on a fresh app: the observation, the properties it missed and whether it validated without
    fallback. A passing run has no missed properties and validated."""
    app = create_app(settings)
    serve_chat(app, eval_model(case, live))
    _seed_situation(app, case)
    snapshot = start_and_wait(login(app, "advisor"), 1800 if live else 60)
    assert snapshot["outcome"] in ("completed", "completed_with_warnings"), snapshot
    observed = observe(app, case.portfolio)
    validated, missed = judge(case, observed)
    return observed, missed, validated


# --- results ------------------------------------------------------------------------------------------------------------------


class RunResult(BaseModel):
    validated: bool  # the agent's plan validated: no fallback
    missed: list[str]  # the properties of the case this run did not have
    outcome: str | None  # the agent event's outcome: submitted, no_action or fallback
    requests: int  # model requests the agent made

    @property
    def passed(self) -> bool:
        return self.validated and not self.missed


class CaseResult(BaseModel):
    id: str
    portfolio: str
    runs: list[RunResult]

    @property
    def pass_cubed(self) -> bool:
        """Every run matches the case's properties (pass^3 with three runs)."""
        return bool(self.runs) and all(r.passed for r in self.runs)


class RebalancingEval(BaseModel):
    model: str
    prompt_version: str
    ran_at: str
    runs_per_case: int
    cases: list[CaseResult]
    cases_passed: int
    every_run_validated: bool
    ship_bar_met: bool


def ship_bar(cases: list[CaseResult]) -> tuple[int, bool, bool]:
    """Cases at pass^3, whether every run validated without fallback, and whether the ship bar is met."""
    passed = sum(c.pass_cubed for c in cases)
    validated = all(r.validated for c in cases for r in c.runs)
    return passed, validated, validated and passed >= min(MIN_CASES_PASSED, len(cases))


def run_case(case: EvalCase, settings: Settings, runs: int, live: BaseChatModel | None = None) -> CaseResult:
    results = []
    for _ in range(runs):
        observed, missed, validated = run_once(case, settings, live)
        ran = observed.ran or {}
        results.append(
            RunResult(validated=validated, missed=missed, outcome=ran.get("outcome"), requests=ran.get("requests", 0))
        )
    return CaseResult(id=case.id, portfolio=case.portfolio, runs=results)


def report_of(cases: list[CaseResult], model: str) -> RebalancingEval:
    from app.prompts import REBALANCING_AGENT

    passed, validated, met = ship_bar(cases)
    return RebalancingEval(
        model=model,
        prompt_version=REBALANCING_AGENT.label,
        ran_at=datetime.now(UTC).isoformat(timespec="seconds"),
        runs_per_case=max((len(c.runs) for c in cases), default=0),
        cases=cases,
        cases_passed=passed,
        every_run_validated=validated,
        ship_bar_met=met,
    )


def main() -> int:
    env = Settings()
    if not env.llm_api_key:
        print("APP_LLM_API_KEY must be set to run the eval live", file=sys.stderr)
        return 1
    # The other 24 Portfolios' agents fail on purpose, each with a warning; a failure of the case's own agent is in its
    # result as a fallback reason.
    logging.getLogger("app.rebalancing_agent").setLevel(logging.ERROR)
    cases = []
    for case in EVAL_SET:
        with tempfile.TemporaryDirectory() as tmp:
            settings = demo_settings(Path(tmp)).model_copy(
                update={
                    "llm_api_key": env.llm_api_key,
                    "llm_base_url": env.llm_base_url,
                    "llm_model": env.llm_model,
                    "llm_temperature": env.llm_temperature,
                    "cohere_api_key": env.cohere_api_key,  # the app refuses a live LLM key without it (reranking)
                }
            )
            result = run_case(case, settings, RUNS_PER_CASE, live=get_chat_model(settings))
        cases.append(result)
        marks = " ".join("pass" if r.passed else "FAIL" for r in result.runs)
        print(f"{'pass^3' if result.pass_cubed else 'FAIL  '} {case.id:26} {marks}")
        for i, r in enumerate(result.runs, 1):
            if not r.passed:
                print(f"         run {i}: {r.outcome}; {'; '.join(r.missed)}")
    report = report_of(cases, env.llm_model)
    print(
        f"{report.cases_passed}/{len(cases)} cases at pass^3; every run validated without fallback: "
        f"{report.every_run_validated}; ship bar {'MET' if report.ship_bar_met else 'NOT met'}."
    )
    RESULTS_PATH.write_text(report.model_dump_json(indent=2) + "\n")
    print(f"Results written to {RESULTS_PATH.relative_to(ROOT)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
