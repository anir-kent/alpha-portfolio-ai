"""Seam: AI-assisted Recommendations through the HTTP API (ADR-0001). The Rebalancing Agent, a scripted tool loop on a fake
chat model, chooses skip, half or full per approved Insight; the engine sizes it from the Insight's confidence and holds
it to the Risk Profile's bound before it moves any Trade Line, and the narrative step writes rationale + memo that the
grounding validator holds to citations. Insight extraction answers from the recordings, the other steps are scripted;
the engine is real.

Planted C003 (conservative, ~$ millions): equity 20% (SPY 10, XLV 5, XLP 5) vs 20% target; cash 40% vs 15%; bonds 40% vs 65%.
Without a tilt there are no equity Trade Lines. The conservative bound defaults to 1.0 pp (spec): a full tilt on the high-confidence
technology Insight sizes to 2.0 pp and must trade ~1%; the medium-confidence equity Insight sizes to exactly 1.0 pp.
"""

import json
from collections.abc import Callable

import pytest
from sqlalchemy import select

from app import research_tilt
from app.db import AuditEventRow
from tests.fake_chat import ByTask, ChatRequest, DemoPipeline, FakeChatModel, Step, call, serve_chat
from tests.runs import run_and_wait
from tests.test_portfolio import url
from tests.test_queue import seeded  # noqa: F401  (fixture)
from tests.uploads import upload

EQUITY_FUNDS = {"SPY", "XLV", "XLP", "XLK", "XLI"}


SCRIPTED_STEPS = {
    "rebalancing_agent": "agent",
    "recommendation_narrative": "narrative",
    "priority_narrative": "priority_narrative",
}


class StubModel(ByTask):
    """Answers Insight extraction from the committed recordings; the agent is scripted by the test as a handler from the
    model request to its reply (a tool call), the narratives as a handler from the request payload to the reply. A step
    with no handler fails as an unreachable provider does."""

    agent: Callable[[ChatRequest], Step] | None = None
    narrative: Callable[[dict], dict] | None = None
    priority_narrative: Callable[[dict], dict] | None = None

    def script_for(self, task: str) -> FakeChatModel | None:
        if task not in SCRIPTED_STEPS:
            return None
        handler = getattr(self, SCRIPTED_STEPS[task])
        if handler is None:
            return FakeChatModel(ConnectionError(f"no stub for {task}"), model_name="stub-model-1")
        if task == "rebalancing_agent":  # many requests, each answered from the conversation so far
            return FakeChatModel(then=handler, model_name="stub-model-1")
        return FakeChatModel(lambda request: handler(request.payload), model_name="stub-model-1")


@pytest.fixture
def ai(app, login, seeded):  # noqa: F811
    """Approved Insights from the demo house view (Information Technology +, Utilities -, equity +) and a stub LLM."""
    analyst = login("research_analyst")
    report = upload(analyst).json()
    ids = {i["subject"]: i["id"] for i in report["insights"]}
    state = type("State", (), {})()
    state.ids, state.report_id, state.analyst, state.advisor = ids, report["id"], analyst, login("advisor")
    state.stub = serve_chat(app, StubModel(fallback=DemoPipeline()))

    def approve(*subjects):
        for s in subjects:
            assert (
                analyst.post(f"/api/insights/{ids[s]}/decision", json={"action": "approve", "note": "ok"}).status_code
                == 200
            )

    def run():
        run_and_wait(state.advisor)
        return state.advisor.get(url("C003")).json()["recommendation"]

    state.approve, state.run = approve, run
    return state


def claim_for(insight: dict) -> dict:
    """A justification that grounds: it quotes the Insight's own passage and carries no number."""
    return {
        "text": f"Research is {insight['direction']} on {insight['subject']}.",
        "asset": insight["subject"],
        "citations": [
            {
                "kind": "report",
                "report_id": insight["report_id"],
                "page": insight["page"],
                "quote": insight["passage"],
            }
        ],
    }


def scripted_agent(sizes: dict[str, str], justify: Callable[[dict], dict] = claim_for, **extra):
    """A Rebalancing Agent script: read the Insights, then submit a size per subject name (absent: skip) with a
    justification. `extra` fields are sent on every choice, as a model that adds its own would."""

    def reply(request: ChatRequest) -> Step:
        returned = request.tool_returns
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        tilts = [
            {
                "insight_id": i["id"],
                "size": sizes.get(i["subject"].replace(" ", "_"), "skip"),
                "justification": justify(i),
                **extra,
            }
            for i in offered
        ]
        return call("submit_plan", tilts=tilts)

    return reply


def tilt_for(ai, **sizes):
    """Script the agent to choose a size (skip, half or full) per subject name (equity="full", Information_Technology=...)."""
    ai.stub.agent = scripted_agent(sizes)


def equity_buy_pct(rec):
    return sum(
        line["pct_of_portfolio"]
        for line in rec["trade_lines"]
        if line["side"] == "buy" and line["symbol"] in EQUITY_FUNDS
    )


def entry(rec, subject):
    return next(e for e in rec["research"]["tilt"]["entries"] if e["subject"] == subject)


def audit_events(app, rec_id, *types):
    with app.state.session_factory() as db:
        return list(
            db.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.recommendation_id == str(rec_id), AuditEventRow.type.in_(types))
                .order_by(AuditEventRow.id)
            )
        )


# --- the clip: the safety-critical invariant ---------------------------------------------------------------------


@pytest.mark.parametrize("pp,bound,allowed", [(5.0, 2.0, 2.0), (-5.0, 2.0, -2.0), (1.5, 2.0, 1.5), (-0.5, 2.0, -0.5)])
def test_clip_never_exceeds_the_bound(pp, bound, allowed):
    assert research_tilt.clip_tilt(pp, bound) == allowed


# --- sizing, clipping and their record ----------------------------------------------------------------------------


def test_a_full_tilt_is_sized_by_confidence_and_clipped_to_the_risk_profile_bound(ai):
    ai.approve("Information Technology")  # high confidence: 2.0 pp at full; C003 is conservative: bound 1.0 pp
    tilt_for(ai, Information_Technology="full")
    rec = ai.run()
    e = entry(rec, "Information Technology")
    assert (e["sized_pp"], e["allowed_pp"], e["clipped"]) == (2.0, 1.0, True)
    assert rec["research"]["tilt"]["bound_pp"] == 1.0
    assert "clipped" in e["reason"]
    assert e["choices"] == [
        {
            "insight_id": ai.ids["Information Technology"],
            "direction": "positive",
            "confidence": "high",
            "size": "full",
            "reason": "Research is positive on Information Technology.",
            "pp": 2.0,
            "claim": {"text": "Research is positive on Information Technology.", "grounded": True, "issues": []},
        }
    ]
    xlk = next(line for line in rec["trade_lines"] if line["symbol"] == "XLK" and line["side"] == "buy")
    assert xlk["pct_of_portfolio"] == pytest.approx(1.0, abs=0.2)  # the engine traded the allowed 1 pp, not the sized 2


def test_the_tilted_target_is_stored_and_the_panel_data_shows_drift_against_both_targets(ai):
    ai.approve("equity")  # medium: 1.0 pp at full, inside the conservative bound
    tilt_for(ai, equity="full")
    rec = ai.run()
    assert rec["tilted_target"] == pytest.approx({"equity": 21.0, "bond": 64.19, "cash": 14.81}, abs=0.01)
    by_class = {d["asset_class"]: d for d in rec["post_trade_drift"]}
    assert by_class["equity"]["target_pct"] == 20.0 and by_class["equity"]["tilted_target_pct"] == 21.0
    assert by_class["equity"]["tilted_signed_pp"] == pytest.approx(by_class["equity"]["signed_pp"] - 1.0, abs=0.02)


def test_without_a_class_tilt_there_is_no_tilted_target(ai):
    ai.approve("Information Technology")
    tilt_for(ai, Information_Technology="half")
    rec = ai.run()
    assert rec["tilted_target"] is None and rec["post_trade_drift"][0]["tilted_target_pct"] is None


def test_without_a_tilt_the_rule_based_recommendation_has_no_equity_trades(ai):
    ai.approve("equity")
    tilt_for(ai, equity="skip")
    rec = ai.run()
    assert equity_buy_pct(rec) == 0 and [e["allowed_pp"] for e in rec["research"]["tilt"]["entries"]] == [0.0]


def test_a_figure_the_model_adds_is_ignored(ai):
    ai.approve("equity")
    ai.stub.agent = scripted_agent({"equity": "skip"}, tilt_pp=5.0)
    e = entry(ai.run(), "equity")
    assert (e["sized_pp"], e["allowed_pp"]) == (0.0, 0.0)


def test_choice_and_allowed_tilt_are_in_the_audit_chain(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    ran, validated = audit_events(app, rec["id"], "rebalancing_agent_ran", "rebalancing_plan_validated")
    assert (ran.actor_kind, ran.model, ran.prompt_version) == ("system", "scripted", "rebalancing_agent@v1")
    assert json.loads(ran.payload_json)["outcome"] == "submitted"
    payload = json.loads(validated.payload_json)
    assert payload["status"] == "validated" and payload["rejection_reasons"] == []
    assert payload["options"]["tilts"] == [{"insight_id": ai.ids["equity"], "size": "full"}]
    assert payload["allowed_tilts"][0]["sized_pp"] == 1.0 and payload["allowed_tilts"][0]["allowed_pp"] == 1.0
    assert json.loads(validated.parent_ids_json) == [ran.id]
    drafted = audit_events(app, rec["id"], "recommendation_drafted")[0]
    assert {ran.id, validated.id} == set(json.loads(drafted.parent_ids_json))


def test_the_bound_and_the_confidence_table_are_configurable(login, ai):
    owner = login("platform_owner")
    body = {"tilt_bound_pp": {"conservative": 0.4}, "tilt_confidence_pp": {"medium": 0.8}}
    assert owner.patch("/api/config", json=body).status_code == 200
    cfg = owner.get("/api/config").json()
    assert cfg["tilt_bound_pp"] == {"conservative": 0.4, "moderate": 1.5, "growth": 2.0, "aggressive": 2.5}
    assert cfg["tilt_confidence_pp"] == {"low": 0.5, "medium": 0.8, "high": 2.0}
    ai.approve("equity")
    tilt_for(ai, equity="full")
    e = entry(ai.run(), "equity")
    assert (e["sized_pp"], e["allowed_pp"]) == (0.8, 0.4)


# --- sector tilt: look-through exposure and the sector sleeve --------------------------------------------------------


def test_sector_tilt_within_bound_switches_spy_into_the_sector_etf(ai):
    ai.approve("Information Technology")
    tilt_for(ai, Information_Technology="half")  # high: 2.0 pp at full, 1.0 at half
    rec = ai.run()
    e = entry(rec, "Information Technology")
    assert (e["sized_pp"], e["allowed_pp"], e["clipped"], e["subject_kind"]) == (1.0, 1.0, False, "sector")
    assert e["exposure_pct"] == pytest.approx(0.10 * 0.31 * 100, abs=0.5)  # C003 holds 10% SPY; SPY is ~31% technology
    buys = {line["symbol"]: line for line in rec["trade_lines"] if line["side"] == "buy"}
    sells = {line["symbol"]: line for line in rec["trade_lines"] if line["side"] == "sell"}
    assert buys["XLK"]["pct_of_portfolio"] == pytest.approx(1.0, abs=0.2)
    assert sells["SPY"]["pct_of_portfolio"] == pytest.approx(1.0, abs=0.2)
    assert not ({line["symbol"] for line in rec["trade_lines"] if line["side"] == "buy"} & {"SPY"})


def test_pending_and_rejected_insights_cannot_influence_a_tilt(app, ai):
    ai.approve("Information Technology")  # Utilities (pending) and equity (pending) are not approved
    shown = []

    def agent(request):
        returned = request.tool_returns
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        shown.append({i["id"] for i in offered})
        tilts = [{"insight_id": i["id"], "size": "half", "justification": claim_for(i)} for i in offered]
        if "submit_plan" not in returned:  # first try: also choose for the Insights it was never offered
            unoffered = [ai.ids["Utilities"], ai.ids["equity"]]
            tilts += [{"insight_id": n, "size": "full", "justification": claim_for(offered[0])} for n in unoffered]
        return call("submit_plan", tilts=tilts)

    ai.stub.agent = agent
    rec = ai.run()
    assert shown[0] == {ai.ids["Information Technology"]}  # the agent is only shown approved Insights
    assert [e["subject"] for e in rec["research"]["tilt"]["entries"]] == ["Information Technology"]
    assert equity_buy_pct(rec) < 1.2  # the equity choice never applied, only the 1 pp technology switch remains
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    reasons = json.loads(validated.payload_json)["rejection_reasons"]
    assert {ai.ids["Utilities"], ai.ids["equity"]} == {
        int(r.split()[1].rstrip(":")) for r in reasons[0] if r.startswith("Insight")
    }


def test_no_llm_call_without_approved_insights(ai):
    rec = ai.run()
    assert set(ai.stub.tasks) <= {"insight_extraction"}
    assert rec["research"] is None


# --- LLM failure falls back to the plain rule-based Recommendation ---------------------------------------------------


def test_agent_failure_falls_back_to_the_rule_based_recommendation_and_is_audited(app, ai):
    ai.approve("equity")
    ai.stub.agent = None  # the provider is unreachable
    rec = ai.run()
    assert equity_buy_pct(rec) == 0 and rec["research"]["tilt"]["status"] == "failed"
    assert rec["source"] == "rule_based_fallback" and rec["trade_lines"], "the Recommendation still exists"
    (failed,) = audit_events(app, rec["id"], "rebalancing_agent_ran")
    assert json.loads(failed.payload_json)["outcome"] == "fallback"
    assert not audit_events(app, rec["id"], "rebalancing_plan_validated")


# --- rationale and memo: engine numbers, grounded claims only --------------------------------------------------------


def narrative_reply(payload):
    """A model that writes one faithful claim and three the validator must catch."""
    f = payload["figures"]
    equity = next(i for i in payload["insights"] if i["subject"] == "equity")
    report = {"kind": "report", "report_id": equity["report_id"], "page": equity["page"], "quote": equity["passage"]}
    return {
        "claims": [
            {
                "text": f"Research favours equity, so the engine allowed a {f['tilt.equity.allowed_pp']:.1f} pp tilt.",
                "asset": "equity",
                "citations": [report, {"kind": "engine", "figure": "tilt.equity.allowed_pp"}],
            },
            {
                "text": "Equities will return 40% next year.",
                "asset": "equity",
                "citations": [{**report, "quote": "Equities will return 40% next year."}],
            },
            {
                "text": "Turnover is 99.9% of the Portfolio.",
                "citations": [{"kind": "engine", "figure": "turnover_pct"}],
            },
            {"text": "Bonds look unattractive.", "asset": "bond", "citations": []},
        ]
    }


@pytest.fixture
def written(ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    ai.stub.narrative = narrative_reply
    return ai.run()


def test_rationale_shows_every_claim_with_flags_and_the_memo_keeps_only_grounded_ones(written):
    n = written["research"]["narrative"]
    assert [c["grounded"] for c in n["claims"]] == [True, False, False, False]
    assert [c["memo_eligible"] for c in n["claims"]] == [True, False, False, False]
    assert {"quote_not_found", "number_mismatch"} <= {i["code"] for i in n["claims"][1]["issues"]}
    assert "number_mismatch" in {i["code"] for i in n["claims"][2]["issues"]}
    assert "uncited" in {i["code"] for i in n["claims"][3]["issues"]}
    assert n["claims"][0]["citations"][0]["kind"] == "report"  # citations survive to the Advisor
    memo = n["memo"]
    assert n["claims"][0]["text"] in memo
    for bad in ("40%", "99.9", "unattractive"):
        assert bad not in memo


def test_memo_numbers_come_from_the_engine(written):
    memo = written["research"]["narrative"]["memo"]
    assert f"{written['turnover_pct']:.1f}%" in memo
    assert "sized at +1.0 pp" in memo and "engine allowed +1.0 pp" in memo


def test_memo_generation_and_flags_are_audited_with_model_and_prompt_version(app, written):
    (memo,) = audit_events(app, written["id"], "memo_generated")
    assert (memo.actor_kind, memo.model, memo.prompt_version) == (
        "system",
        "stub-model-1",
        "recommendation_narrative@v1",
    )
    payload = json.loads(memo.payload_json)
    assert payload["status"] == "complete" and payload["summary"] == {"total": 4, "grounded": 1, "ungrounded": 3}
    assert len(audit_events(app, written["id"], "claim_ungrounded")) == 3
    assert audit_events(app, written["id"], "grounding_checked")


def test_tilt_figures_are_citable_engine_figures(ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    seen = []

    def reply(p):
        seen.append(p)
        return {"claims": []}

    ai.stub.narrative = reply
    ai.run()
    figures = seen[0]["figures"]
    assert figures["tilt.equity.sized_pp"] == 1.0 and figures["tilt.equity.allowed_pp"] == 1.0
    assert "turnover_pct" in figures and seen[0]["tilts"][0]["subject"] == "equity"


def test_narrative_failure_keeps_the_recommendation_and_is_audited(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    ai.stub.narrative = None
    rec = ai.run()
    assert rec["trade_lines"] and rec["research"]["narrative"]["status"] == "failed"
    assert rec["research"]["narrative"]["memo"] is None and rec["research"]["narrative"]["claims"] == []
    (event,) = audit_events(app, rec["id"], "memo_generated")
    assert json.loads(event.payload_json)["status"] == "failed"


def test_no_target_moves_more_than_the_bound_even_when_tilts_stack():
    targets = {"equity": 0.20, "bond": 0.65, "cash": 0.15}
    for tilts in (
        {"equity": 2.0, "bond": 2.0},
        {"equity": 2.0},
        {"equity": 2.0, "cash": -2.0},
        {"equity": 2.0, "bond": 2.0, "cash": 2.0},
    ):
        out = research_tilt.tilted_targets(targets, tilts, 2.0)
        assert sum(out.values()) == pytest.approx(1.0)
        assert all(abs(out[c] - targets[c]) <= 0.02 + 1e-9 for c in targets), (tilts, out)
