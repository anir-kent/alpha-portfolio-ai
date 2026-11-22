"""Seam 1: the Rebalancing Agent through an Analysis Run on the HTTP API. The agent is a scripted tool loop on a fake chat
model (`tests.test_ai_recommendations.scripted_agent`); the plan engine, the Grounded check and the audit chain are real.

Planted C003 (conservative): equity 20% vs 20% target, cash 40% vs 15%, bonds 40% vs 65%, so the run drafts a rule-based
Recommendation for it. A full tilt on the medium-confidence equity Insight sizes to 1.0 pp, inside the bound."""

import json

import pytest
from sqlalchemy import select

from app.db import AnalysisRunRow, AuditEventRow, HoldingRow, LlmExchangeRow, RecommendationRow, TaxLotRow
from tests.fake_chat import ChatRequest, call
from tests.runs import start_and_wait
from tests.test_ai_recommendations import ai, audit_events, claim_for, equity_buy_pct, scripted_agent, tilt_for  # noqa: F401
from tests.test_portfolio import url
from tests.test_queue import seeded  # noqa: F401  (fixture)


def agent_step(snapshot: dict) -> dict:
    return next(s for s in snapshot["steps"] if s["key"] == "rebalancing_agents")


def run_c003(ai):
    """Run the analysis; the final snapshot and C003's current Recommendation."""
    snapshot = start_and_wait(ai.advisor)
    return snapshot, ai.advisor.get(url("C003")).json()["recommendation"]


def versions(app, client_id="C003"):
    with app.state.session_factory() as db:
        rows = db.scalars(
            select(RecommendationRow).where(RecommendationRow.client_id == client_id).order_by(RecommendationRow.id)
        ).all()
        return [(r.version, r.status, r.source, r.parent_id, r.id) for r in rows]


def trajectory_of(app, rec_id) -> tuple[dict, list[LlmExchangeRow]]:
    (ran,) = audit_events(app, rec_id, "rebalancing_agent_ran")
    payload = json.loads(ran.payload_json)
    with app.state.session_factory() as db:
        rows = list(
            db.scalars(
                select(LlmExchangeRow)
                .where(LlmExchangeRow.trajectory_id == payload["trajectory_id"])
                .order_by(LlmExchangeRow.trajectory_position)
            )
        )
    return payload, rows


# --- a validated plan supersedes the rule-based Recommendation -------------------------------------------------------


def test_a_validated_plan_supersedes_the_rule_based_recommendation(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    snapshot, rec = run_c003(ai)
    assert versions(app) == [
        (1, "superseded", "rule_based", None, rec["parent_id"]),
        (2, "pending_advisor", "agent", rec["parent_id"], rec["id"]),
    ]
    assert rec["source"] == "agent" and rec["version"] == 2 and rec["run_id"] == snapshot["run_id"]
    assert equity_buy_pct(rec) > 0  # the agent's tilt moved trades the rule-based plan did not have
    step = agent_step(snapshot)
    assert step["outcome"] == "done" and step["done"] == step["total"] >= 1 and step["fallbacks"] == 0


def test_the_narrative_runs_on_the_current_recommendation(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    ai.stub.narrative = lambda payload: {"claims": []}
    _, rec = run_c003(ai)
    assert rec["research"]["narrative"]["status"] == "complete"
    old = ai.advisor.get(f"/api/recommendations/{rec['parent_id']}").json()
    assert old["status"] == "superseded" and old["research"] is None


def test_a_no_action_plan_still_records_its_reasons(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="skip")
    _, rec = run_c003(ai)
    (ran,) = audit_events(app, rec["id"], "rebalancing_agent_ran")
    assert json.loads(ran.payload_json)["outcome"] == "no_action"
    assert rec["source"] == "agent" and equity_buy_pct(rec) == 0


# --- every failure mode leaves the rule-based Recommendation in place ---------------------------------------------------


def never_submits(request: ChatRequest):
    return call("get_portfolio")


@pytest.mark.parametrize(
    "script,reason",
    [
        (never_submits, "Request budget"),
        (lambda request: "I would buy more equity.", "without calling a tool"),
        (lambda request: ConnectionError("provider unavailable"), "provider unavailable"),
    ],
    ids=["budget_exhausted", "unparseable_reply", "model_error"],
)
def test_each_failure_leaves_the_rule_based_recommendation_and_is_counted(app, ai, script, reason):
    ai.approve("equity")
    ai.stub.agent = script
    snapshot, rec = run_c003(ai)
    assert rec["version"] == 1 and rec["source"] == "rule_based_fallback" and rec["status"] == "pending_advisor"
    assert rec["research"]["tilt"]["status"] == "failed" and reason in rec["research"]["tilt"]["error"]
    step = agent_step(snapshot)
    assert step["outcome"] == "done" and step["fallbacks"] == step["total"] >= 1
    (ran,) = audit_events(app, rec["id"], "rebalancing_agent_ran")
    assert (
        json.loads(ran.payload_json)["outcome"] == "fallback"
        and reason in json.loads(ran.payload_json)["fallback_reason"]
    )


def test_the_request_budget_is_a_setting_and_ends_the_agent(app, ai, login):
    ai.approve("equity")
    assert login("platform_owner").patch("/api/config", json={"agent_request_budget": 3}).status_code == 200
    ai.stub.agent = never_submits
    _, rec = run_c003(ai)
    payload, exchanges = trajectory_of(app, rec["id"])
    assert payload["requests"] == 3 and len(exchanges) == 3 and rec["source"] == "rule_based_fallback"


def test_the_budget_and_concurrency_are_governance_settings_with_defaults(login):
    owner = login("platform_owner")
    cfg = owner.get("/api/config").json()
    assert (cfg["agent_request_budget"], cfg["agent_concurrency"]) == (10, 4)
    assert owner.patch("/api/config", json={"agent_concurrency": 2}).json()["agent_concurrency"] == 2
    for body in ({"agent_request_budget": 0}, {"agent_concurrency": 0}):
        assert owner.patch("/api/config", json=body).status_code == 422
    assert login("advisor").patch("/api/config", json={"agent_concurrency": 1}).status_code == 403


# --- resubmission after a failed validation -----------------------------------------------------------------------------


def bad_then_good(request: ChatRequest):
    """First submission leaves an Insight id the agent was never offered in; after the engine's reasons, it fixes it."""
    returned = request.tool_returns
    if "get_insights" not in returned:
        return call("get_insights")
    offered = json.loads(str(returned["get_insights"]))["insights"]
    tilts = [{"insight_id": i["id"], "size": "full", "justification": claim_for(i)} for i in offered]
    if "submit_plan" not in returned:
        tilts.append({"insight_id": 987654, "size": "full", "justification": claim_for(offered[0])})
    return call("submit_plan", tilts=tilts)


def test_a_failed_validation_returns_its_reasons_once_and_a_resubmission_can_succeed(app, ai):
    ai.approve("equity")
    seen = []

    def agent(request):
        seen.append(request.tool_returns.get("submit_plan"))
        return bad_then_good(request)

    ai.stub.agent = agent
    _, rec = run_c003(ai)
    assert rec["source"] == "agent"
    rejection = next(json.loads(str(x)) for x in seen if x)
    assert rejection["accepted"] is False and any("987654" in r for r in rejection["reasons"])
    payload, exchanges = trajectory_of(app, rec["id"])
    assert payload["requests"] == len(exchanges) == 3  # get_insights, the rejected submit, the corrected submit
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert json.loads(validated.payload_json)["rejection_reasons"][0][0].startswith("Insight 987654")


def test_a_second_failed_validation_is_a_fallback_with_the_rejections_on_record(app, ai):
    ai.approve("equity")

    def always_bad(request):
        returned = request.tool_returns
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        return call(
            "submit_plan", tilts=[{"insight_id": 987654, "size": "full", "justification": claim_for(offered[0])}]
        )

    ai.stub.agent = always_bad
    _, rec = run_c003(ai)
    assert rec["version"] == 1 and rec["source"] == "rule_based_fallback"
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    payload = json.loads(validated.payload_json)
    assert payload["status"] == "rejected" and len(payload["rejection_reasons"]) == 2


def test_the_resubmission_must_fit_the_budget(app, ai, login):
    ai.approve("equity")
    assert login("platform_owner").patch("/api/config", json={"agent_request_budget": 2}).status_code == 200
    ai.stub.agent = bad_then_good  # needs three requests: it runs out before the corrected plan
    _, rec = run_c003(ai)
    assert rec["source"] == "rule_based_fallback"


# --- the agent's arguments are ids and enums -----------------------------------------------------------------------------


def test_a_size_outside_the_three_is_an_error_the_agent_reads_and_corrects(ai):
    ai.approve("equity")
    seen = []

    def agent(request):
        returned = request.tool_returns
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        size = "full" if "submit_plan" in returned else "1.5pp"
        seen.append(returned.get("submit_plan"))
        return call(
            "submit_plan", tilts=[{"insight_id": i["id"], "size": size, "justification": claim_for(i)} for i in offered]
        )

    ai.stub.agent = agent
    _, rec = run_c003(ai)
    assert any("invalid arguments" in str(x) for x in seen if x)
    assert rec["source"] == "agent" and rec["research"]["tilt"]["entries"][0]["allowed_pp"] == 1.0


# --- Claims: grounded or flagged, on the Trade Line reasons ---------------------------------------------------------------


def test_choice_claims_show_grounded_or_flagged_on_the_trade_line_reasons(ai):
    ai.approve("equity", "Information Technology")

    def justify(insight):
        claim = claim_for(insight)
        if insight["subject"] == "Information Technology":
            return {**claim, "text": "Technology will return 40% next year.", "citations": claim["citations"][:0]}
        return claim

    ai.stub.agent = scripted_agent({"equity": "full", "Information_Technology": "half"}, justify)
    _, rec = run_c003(ai)
    claims = {
        c["insight_id"]: c
        for line in rec["trade_lines"]
        for r in line["reasons"]
        if r["kind"] == "tilt"
        for c in r["claims"]
    }
    equity, tech = (claims[ai.ids["equity"]], claims[ai.ids["Information Technology"]])
    assert equity["grounded"] is True and equity["issues"] == []
    assert tech["grounded"] is False and tech["size"] == "half" and tech["issues"]  # flagged, still shown
    choices = {c["insight_id"]: c for e in rec["research"]["tilt"]["entries"] for c in e["choices"]}
    assert choices[ai.ids["Information Technology"]]["claim"]["grounded"] is False


# --- audit chain and the LLM Trajectory ------------------------------------------------------------------------------------


def test_one_trajectory_per_agent_run_is_anchored_by_its_event_and_the_chain_verifies(app, ai, login):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    _, rec = run_c003(ai)
    payload, exchanges = trajectory_of(app, rec["id"])
    assert len(exchanges) == payload["requests"] == 2  # get_insights, then submit_plan
    assert [e["exchange_id"] for e in payload["exchanges"]] == [x.id for x in exchanges]
    assert {x.task for x in exchanges} == {"rebalancing_agent"} and {x.graph_node for x in exchanges} == {"agent"}
    assert login("auditor").get("/api/audit/verify").json()["valid"] is True


def test_the_agent_events_are_parents_of_the_draft_and_trace_back_to_the_insight_approval(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    _, rec = run_c003(ai)
    (ran,) = audit_events(app, rec["id"], "rebalancing_agent_ran")
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    (drafted,) = audit_events(app, rec["id"], "recommendation_drafted")
    assert {ran.id, validated.id} == set(json.loads(drafted.parent_ids_json))
    with app.state.session_factory() as db:
        approvals = {e.id for e in db.scalars(select(AuditEventRow).where(AuditEventRow.type == "insight_approved"))}
    parents = set(json.loads(ran.parent_ids_json))
    assert parents and parents <= approvals  # the approvals of the Insights it was offered
    (superseded,) = audit_events(app, rec["parent_id"], "recommendation_superseded")
    assert validated.id in json.loads(superseded.parent_ids_json)


def test_the_old_single_call_tilt_step_is_gone(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    run_c003(ai)
    assert "research_tilt" not in ai.stub.tasks
    with app.state.session_factory() as db:
        types = set(db.scalars(select(AuditEventRow.type)))
    assert not types & {"research_tilt_proposed", "research_tilt_applied"}


# --- the five trade options ---------------------------------------------------------------------------------------------
#
# C003's plan (growth-style drift): sell SGOV in C003-TX (cash, one long-term lot), buy AGG and SHY in C003-TA (bonds).


def options_agent(options, *, what_if=None, sizes=None, justify=claim_for):
    """A Rebalancing Agent script: read the Insights, optionally run a what-if of `what_if` options (kept in `seen`), then
    submit `options` with a size per subject. `options` may be a function of the offered Insights, to attach Claims. The
    script runs for every Portfolio the run gives an agent, so what it saw is kept per Portfolio id in `seen`."""
    seen: dict = {}

    def reply(request: ChatRequest):
        returned = request.tool_returns
        if "get_portfolio" not in returned:
            return call("get_portfolio")
        mine = seen.setdefault(json.loads(str(returned["get_portfolio"]))["portfolio_id"], {})
        if "get_insights" not in returned:
            return call("get_insights")
        offered = json.loads(str(returned["get_insights"]))["insights"]
        tilts = [
            {"insight_id": i["id"], "size": (sizes or {}).get(i["subject"].replace(" ", "_"), "skip")} for i in offered
        ]
        if what_if is not None and "evaluate_plan" not in returned:
            return call("evaluate_plan", tilts=tilts, options=what_if)
        if "evaluate_plan" in returned:
            mine["what_if"] = json.loads(str(returned["evaluate_plan"]))
        submitted = [{**t, "justification": justify(i)} for t, i in zip(tilts, offered, strict=True)]
        return call("submit_plan", tilts=submitted, options=options(offered[0]) if callable(options) else options)

    reply.seen = seen  # type: ignore[attr-defined]
    return reply


def line_of(rec, symbol, account="C003-TX"):
    return next((x for x in rec["trade_lines"] if x["symbol"] == symbol and x["account_id"] == account), None)


def tax_reasons(line):
    return [r for r in line["reasons"] if r["kind"] == "tax_choice"]


def set_lot(app, account, symbol, acquired, cost):
    """Make a Holding's only Tax Lot a recent one, so selling it realises short-term gain."""
    with app.state.session_factory() as db:
        holding = db.scalars(
            select(HoldingRow).where(HoldingRow.account_id == account, HoldingRow.symbol == symbol)
        ).one()
        lot = db.scalars(select(TaxLotRow).where(TaxLotRow.holding_id == holding.id)).one()
        lot.acquired, lot.cost_per_unit = acquired, cost
        db.commit()


def test_a_partial_destination_trades_less_than_full_and_the_what_if_shows_it_first(app, ai):
    ai.approve("equity")
    partial = {"destination": [{"asset_class": "bond", "how": "partial"}, {"asset_class": "cash", "how": "partial"}]}
    script = options_agent(partial, what_if=partial)
    ai.stub.agent = script
    _, rec = run_c003(ai)
    full = script.seen["C003"]["what_if"]
    assert rec["source"] == "agent" and full["validation_errors"] == []
    sold = line_of(rec, "SGOV")
    assert sold["amount"] == next(x for x in full["trade_lines"] if x["symbol"] == "SGOV")["amount"]  # what-if = result
    assert sold["amount"] < 937_514.05  # the full move to target was 937,514
    bond = next(d for d in rec["post_trade_drift"] if d["asset_class"] == "bond")
    assert abs(bond["signed_pp"]) > 0.5  # a partial destination stops short of the target, inside the band


def test_a_lot_method_choice_is_a_tax_choice_reason_with_its_claim_on_the_sell(app, ai):
    ai.approve("equity")
    ai.stub.agent = options_agent(
        lambda insight: {
            "lot_method": [
                {"account_id": "C003-TX", "symbol": "SGOV", "method": "fifo", "justification": claim_for(insight)}
            ]
        }
    )
    _, rec = run_c003(ai)
    (reason,) = tax_reasons(line_of(rec, "SGOV"))
    assert reason["choice"] == "lot_method:fifo" and reason["side"] == "sell"
    assert reason["claims"][0]["grounded"] is True and reason["claims"][0]["issues"] == []
    assert rec["realised_long_gain"] > 0 and rec["realised_short_gain"] == 0  # the gain split is the engine's
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    options = json.loads(validated.payload_json)["options"]
    assert options["lot_method"] == [{"account_id": "C003-TX", "symbol": "SGOV", "method": "fifo"}]


def test_a_buy_account_choice_moves_the_buy_and_a_flagged_claim_stays_visible(ai):
    ai.approve("equity")

    def option(insight):
        weak = {**claim_for(insight), "text": "Taxable is better by 12%.", "citations": []}
        return {"buy_account": [{"symbol": "SHY", "account_id": "C003-TX", "justification": weak}]}

    ai.stub.agent = options_agent(option)
    _, rec = run_c003(ai)
    assert line_of(rec, "SHY", "C003-TA") is None  # moved out of the tax-advantaged account
    moved = line_of(rec, "SHY", "C003-TX")
    assert moved["side"] == "buy"
    (reason,) = tax_reasons(moved)
    assert reason["choice"] == "account:C003-TX"
    assert reason["claims"][0]["grounded"] is False and reason["claims"][0]["issues"]


def test_a_short_term_gain_over_the_budget_is_deferred_by_shortening_the_sell_and_leaves_drift(app, ai, login):
    ai.approve("equity")
    set_lot(app, "C003-TX", "SGOV", "2026-09-01", 90.0)  # gain 10.43 a unit, all short-term
    assert login("platform_owner").patch("/api/config", json={"short_term_gain_budget": 50_000}).status_code == 200
    sells = lambda insight: {  # noqa: E731
        "defer": [{"account_id": "C003-TX", "symbol": "SGOV", "justification": claim_for(insight)}]
    }
    script = options_agent(sells, what_if={})
    ai.stub.agent = script
    _, rec = run_c003(ai)
    assert any("defer it" in e for e in script.seen["C003"]["what_if"]["validation_errors"])  # told, not silently fixed
    assert rec["source"] == "agent" and rec["realised_short_gain"] <= 50_000
    sold = line_of(rec, "SGOV")
    assert 0 < sold["quantity"] < 9335  # shortened
    (reason,) = tax_reasons(sold)
    assert reason["choice"] == "defer" and reason["claims"][0]["grounded"] is True
    cash = next(d for d in rec["post_trade_drift"] if d["asset_class"] == "cash")
    assert cash["status"] != "ok"  # the deferred units leave cash overweight


def test_a_short_term_sell_the_agent_does_not_defer_is_rejected_not_silently_fixed(app, ai, login):
    ai.approve("equity")
    set_lot(app, "C003-TX", "SGOV", "2026-09-01", 90.0)
    assert login("platform_owner").patch("/api/config", json={"allow_short_term_gains": False}).status_code == 200
    ai.stub.agent = options_agent({})
    _, rec = run_c003(ai)
    assert rec["source"] == "rule_based_fallback"  # the rule-based plan defers; the undeferred agent plan failed twice
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    reasons = json.loads(validated.payload_json)["rejection_reasons"]
    assert len(reasons) == 2 and any("defer it" in r for batch in reasons for r in batch)


def test_dropping_a_sell_wholly_is_a_valid_deferral_recorded_on_the_event(app, ai, login):
    ai.approve("equity")
    set_lot(app, "C003-TX", "SGOV", "2026-09-01", 90.0)
    assert login("platform_owner").patch("/api/config", json={"allow_short_term_gains": False}).status_code == 200
    ai.stub.agent = options_agent(
        lambda insight: {"defer": [{"account_id": "C003-TX", "symbol": "SGOV", "justification": claim_for(insight)}]}
    )
    _, rec = run_c003(ai)
    assert rec["source"] == "agent" and line_of(rec, "SGOV") is None and rec["realised_short_gain"] == 0
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    (deferred,) = json.loads(validated.payload_json)["options"]["deferred"]
    assert (deferred["symbol"], deferred["kept"], deferred["cause"]) == ("SGOV", 0, "short-term gain")


def test_skip_chooses_which_lines_below_the_minimum_trade_amount_go_untraded(app, ai, login):
    ai.approve("equity")
    # 400,000 makes the 351,337 SHY buy a "small" line; absent a skip option it is skipped, an empty one trades it
    assert login("platform_owner").patch("/api/config", json={"min_trade_amount": 400_000}).status_code == 200
    ai.stub.agent = options_agent({}, what_if={})
    _, default = run_c003(ai)
    assert line_of(default, "SHY", "C003-TA") is None
    ai.stub.agent = options_agent({"skip": []})
    _, kept = run_c003(ai)
    assert line_of(kept, "SHY", "C003-TA") is not None


@pytest.mark.parametrize(
    "bad,reason",
    [
        ({"leverage": [{"symbol": "SPY"}]}, "Option leverage"),
        ({"destination": [{"asset_class": "bond", "how": "quarter"}]}, "Option destination.0.how"),
        ({"lot_method": [{"account_id": "C003-TX", "symbol": "SGOV", "method": "lifo"}]}, "Option lot_method.0.method"),
        ({"defer": [{"account_id": "C003-TX", "symbol": "SGOV", "amount": 5}]}, "Option defer.0.amount"),
    ],
    ids=["unknown_option", "bad_destination", "bad_lot_method", "unknown_field"],
)
def test_an_unknown_option_or_value_is_rejected_with_a_reason_and_uses_the_resubmission(app, ai, bad, reason):
    ai.approve("equity")
    attempts = []

    def agent(request):
        attempts.append(request.tool_returns.get("submit_plan"))
        good = request.tool_returns.get("submit_plan") is not None
        return options_agent({} if good else bad)(request)

    ai.stub.agent = agent
    _, rec = run_c003(ai)
    rejection = next(json.loads(str(x)) for x in attempts if x)
    assert rejection["accepted"] is False and rejection["reasons"][0].startswith(reason)
    assert rec["source"] == "agent"  # the resubmission was the one it was allowed
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert json.loads(validated.payload_json)["rejection_reasons"][0][0].startswith(reason)


def test_two_rejected_option_submissions_are_a_fallback(app, ai):
    ai.approve("equity")
    ai.stub.agent = options_agent({"destination": [{"asset_class": "bond", "how": "quarter"}]})
    _, rec = run_c003(ai)
    assert rec["source"] == "rule_based_fallback"
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert len(json.loads(validated.payload_json)["rejection_reasons"]) == 2


def test_a_tax_choice_without_a_justification_is_rejected(app, ai):
    ai.approve("equity")
    ai.stub.agent = options_agent({"lot_method": [{"account_id": "C003-TX", "symbol": "SGOV", "method": "fifo"}]})
    _, rec = run_c003(ai)
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert "needs a justification" in json.loads(validated.payload_json)["rejection_reasons"][0][0]


def test_an_option_naming_something_that_is_not_in_the_plan_is_a_validation_reason(app, ai):
    ai.approve("equity")
    ai.stub.agent = options_agent(
        lambda insight: {
            "lot_method": [
                {"account_id": "C003-TX", "symbol": "NOPE", "method": "fifo", "justification": claim_for(insight)}
            ]
        }
    )
    _, rec = run_c003(ai)
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert "NOPE" in json.loads(validated.payload_json)["rejection_reasons"][0][0]


def test_an_option_given_twice_for_the_same_target_is_rejected(app, ai):
    ai.approve("equity")
    twice = [{"asset_class": "bond", "how": "partial"}, {"asset_class": "bond", "how": "full"}]
    ai.stub.agent = options_agent({"destination": twice})
    _, rec = run_c003(ai)
    (validated,) = audit_events(app, rec["id"], "rebalancing_plan_validated")
    assert "given more than once" in json.loads(validated.payload_json)["rejection_reasons"][0][0]


# --- Portfolios inside their bands: a tilt alone can create a Recommendation ------------------------------------------
#
# C001 (growth, bound 2.0 pp) is inside its bands, so the run drafts no rule-based Recommendation for it. A full tilt on the
# medium-confidence equity Insight sizes to 1.0 pp, a half tilt to 0.5 pp; the trigger default is 1.0 pp.


def c001(ai):
    return ai.advisor.get(url("C001")).json()["recommendation"]


def agent_events(app, client_id, *types):
    with app.state.session_factory() as db:
        return [
            json.loads(e.payload_json)
            for e in db.scalars(
                select(AuditEventRow).where(AuditEventRow.client_id == client_id, AuditEventRow.type.in_(types))
            )
        ]


def test_an_in_band_portfolio_with_a_tilt_at_the_trigger_gets_its_first_recommendation(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    snapshot, _ = run_c003(ai)
    rec = c001(ai)
    assert rec["source"] == "agent" and rec["version"] == 1 and rec["parent_id"] is None
    assert rec["status"] == "pending_advisor" and rec["run_id"] == snapshot["run_id"]
    assert equity_buy_pct(rec) > 0 and rec["research"]["tilt"]["status"] == "ok"
    assert versions(app, "C001") == [(1, "pending_advisor", "agent", None, rec["id"])]
    (ran,) = audit_events(app, rec["id"], "rebalancing_agent_ran")
    assert json.loads(ran.payload_json)["outcome"] == "submitted"
    assert audit_events(app, rec["id"], "rebalancing_plan_validated", "recommendation_drafted")


def test_a_tilt_below_the_trigger_is_no_action_with_the_agents_reasons_and_no_recommendation(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="half")
    snapshot, _ = run_c003(ai)
    assert c001(ai) is None and versions(app, "C001") == []
    (ran,) = agent_events(app, "C001", "rebalancing_agent_ran")
    assert ran["outcome"] == "no_action" and ran["largest_allowed_tilt_pp"] == 0.5
    assert "trigger" in ran["no_action_reason"] and ran["reasons"][0]["size"] == "half" and ran["reasons"][0]["text"]
    step = agent_step(snapshot)
    assert step["outcome"] == "done" and step["fallbacks"] == 0


def test_skipping_every_insight_is_no_action_for_an_in_band_portfolio(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="skip")
    run_c003(ai)
    assert c001(ai) is None and versions(app, "C001") == []
    (ran,) = agent_events(app, "C001", "rebalancing_agent_ran")
    assert ran["outcome"] == "no_action" and ran["largest_allowed_tilt_pp"] == 0 and ran["reasons"][0]["size"] == "skip"


def test_a_failing_agent_for_an_in_band_portfolio_makes_no_recommendation_and_counts_as_a_fallback(app, ai):
    ai.approve("equity")
    ai.stub.agent = lambda request: ConnectionError("provider unavailable")
    snapshot, rec = run_c003(ai)
    assert c001(ai) is None and versions(app, "C001") == []
    (ran,) = agent_events(app, "C001", "rebalancing_agent_ran")
    assert ran["outcome"] == "fallback" and "provider unavailable" in ran["fallback_reason"]
    step = agent_step(snapshot)
    assert step["fallbacks"] == step["total"] > 1 and rec["source"] == "rule_based_fallback"


def test_only_in_band_portfolios_holding_a_subject_with_an_approved_insight_are_given_an_agent(app, ai):
    tilt_for(ai, equity="full")
    snapshot, _ = run_c003(ai)  # no Insight approved: no agent at all
    assert agent_step(snapshot)["total"] == 0 and versions(app, "C001") == []


def test_the_trigger_is_a_governance_setting_recorded_in_the_runs_config(app, ai, login):
    ai.approve("equity")
    owner = login("platform_owner")
    assert owner.get("/api/config").json()["tilt_trigger_pp"] == 1.0
    assert owner.patch("/api/config", json={"tilt_trigger_pp": -1}).status_code == 422
    assert login("advisor").patch("/api/config", json={"tilt_trigger_pp": 2}).status_code == 403
    assert owner.patch("/api/config", json={"tilt_trigger_pp": 2.0}).json()["tilt_trigger_pp"] == 2.0
    tilt_for(ai, equity="full")  # 1.0 pp is now below the trigger
    snapshot, _ = run_c003(ai)
    assert c001(ai) is None
    with app.state.session_factory() as db:
        run = db.get_one(AnalysisRunRow, snapshot["run_id"])
        assert json.loads(run.config_json)["tilt_trigger_pp"] == 2.0
