"""Seam: the five client read Copilot Functions through the HTTP API with a scripted model (spec: The eight Copilot
Functions, Tools). Each acts on the Focused Client, shows a card whose figures match the Portfolio endpoint for the same
Client and run, refuses with a reason the model reads, and chains with the others inside the Request budget."""

import json

from tests.scripted import ScriptedModel, call, serve
from tests.test_ai_recommendations import ai, tilt_for  # noqa: F401 (imported fixtures)
from tests.test_assistant import answer, ask, events, model  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

COPILOT: dict = {"kind": "copilot", "entity_ids": {}, "selected_item": None}
CLIENT = "C004"  # planted: drift and a Suitability breach, but no Recommendation
REC_CLIENT = "C002"  # planted: a Recommendation whose post-trade Suitability still has a breach


def result_of(script, tool: str) -> dict:
    return json.loads(str(script.requests[-1].tool_returns[tool]).split("\n\nREPORT PASSAGES")[0])


def portfolio(advisor, client_id=CLIENT) -> dict:
    return advisor.get(f"/api/portfolios/{client_id}").json()


def test_explain_drift_shows_the_drift_and_tolerance_band_the_portfolio_endpoint_serves(app, login, model):
    advisor = login("advisor")
    drift = portfolio(advisor)["drift"]
    top = drift["asset_classes"][0]
    reply = answer("Equity drives it.")
    reply["claims"] = [
        {
            "text": f"{top['asset_class']} drifts {top['drift_pp']} pp.",
            "citations": [{"kind": "engine", "figure": f"portfolio.{CLIENT}.drift.{top['asset_class']}.drift_pp"}],
        }
    ]
    script = serve(app, ScriptedModel(call("focus_client", client_id=CLIENT), call("explain_drift"), reply))
    turn = ask(advisor, "Why has this Client drifted?", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]  # focus_client made no card: one Client matched
    assert card["kind"] == "explain_drift" and card["link"] == f"/portfolios/{CLIENT}"
    assert card["client_id"] == CLIENT and card["run_id"] == drift["run_id"]
    assert card["portfolio_drift_pp"] == drift["portfolio_drift_pp"]
    assert card["tolerance_band"] == drift["tolerance_band"]
    assert card["asset_classes"] == drift["asset_classes"]
    assert [c["grounded"] for c in turn["answer"]["claims"]] == [True]
    assert result_of(script, "explain_drift")["asset_class_drift"] == drift["asset_classes"]


def test_check_risk_shows_the_risk_component_exactly_as_the_queue_serves_it(app, login, model):
    advisor = login("advisor")
    row = next(r for r in advisor.get("/api/queue").json()["items"] if r["client_id"] == CLIENT)
    risk = next(c for c in row["components"] if c["name"] == "risk")
    reply = answer("Risk is a real part of the score.")
    reply["claims"] = [
        {
            "text": f"The risk component earns {risk['points']} points.",
            "citations": [{"kind": "engine", "figure": f"portfolio.{CLIENT}.risk.points"}],
        }
    ]
    serve(app, ScriptedModel(call("check_risk", client_id=CLIENT), reply))
    turn = ask(advisor, "How risky is C004?", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]
    assert card["kind"] == "check_risk" and card["risk"] == risk and card["score"] == row["score"]
    assert card["run_id"] == advisor.get("/api/queue").json()["run_id"] and card["label"] == row["label"]
    assert [c["grounded"] for c in turn["answer"]["claims"]] == [True]


def test_check_suitability_shows_each_rule_for_the_portfolio_and_post_trade_as_the_endpoint_serves_them(
    app, login, model
):
    advisor = login("advisor")
    detail = portfolio(advisor, REC_CLIENT)
    rec = detail["recommendation"]
    finding = next(f for r in detail["suitability"]["rules"] for f in r["findings"])
    rule = next(r for r in detail["suitability"]["rules"] if finding in r["findings"])
    reply = answer("A rule flags.")
    reply["claims"] = [
        {
            "text": f"The limit is {finding['limit']}.",
            "citations": [
                {
                    "kind": "engine",
                    "figure": f"portfolio.{REC_CLIENT}.suitability.{rule['rule_id']}.{finding['subject']}.limit",
                }
            ],
        }
    ]
    serve(app, ScriptedModel(call("focus_client", client_id=REC_CLIENT), call("check_suitability"), reply))
    turn = ask(advisor, "Is C002 suitable?", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]
    assert card["kind"] == "check_suitability" and card["portfolio"] == detail["suitability"]
    assert card["recommendation_id"] == rec["id"] and card["post_trade"] == rec["suitability"]
    assert [c["grounded"] for c in turn["answer"]["claims"]] == [True]


def test_propose_trade_lines_shows_the_recommendations_lines_and_post_trade_weights(app, login, model):
    advisor = login("advisor")
    rec = portfolio(advisor, REC_CLIENT)["recommendation"]
    serve(app, ScriptedModel(call("propose_trade_lines", client_id=REC_CLIENT), answer("Here are the lines.")))
    turn = ask(advisor, "What should I trade for C002?", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]
    assert card["kind"] == "propose_trade_lines" and card["recommendation_id"] == rec["id"]
    assert card["trade_lines"] == rec["trade_lines"] and card["post_trade_drift"] == rec["post_trade_drift"]
    assert card["turnover_pct"] == rec["turnover_pct"] and card["total_value"] == rec["total_value"]
    assert card["link"] == f"/portfolios/{REC_CLIENT}"


def test_suggest_research_tilt_shows_the_tilt_with_its_approved_insights_and_passages(app, login, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    script = serve(
        app, ScriptedModel(call("suggest_research_tilt", client_id="C003"), answer("Research favoured equity."))
    )
    turn = ask(ai.advisor, "How did research shape C003?", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]
    assert card["kind"] == "suggest_research_tilt" and card["recommendation_id"] == rec["id"]
    assert card["tilt"] == rec["research"]["tilt"]
    insight = next(i for i in card["insights"] if i["subject"] == "equity")
    assert insight["id"] in card["tilt"]["entries"][0]["insight_ids"] and insight["passage"]
    returned = str(script.requests[-1].tool_returns["suggest_research_tilt"])
    assert insight["passage"] in returned and "REPORT PASSAGES" in returned
    assert "allowed_pp" in returned


def test_with_no_approved_insight_the_function_says_a_research_analyst_has_to_approve_one(app, login, model):
    script = serve(
        app, ScriptedModel(call("suggest_research_tilt", client_id=REC_CLIENT), answer("Needs a Research Analyst."))
    )
    turn = ask(login("advisor"), "Show the Research Tilt for C002", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["cards"] == []
    result = result_of(script, "suggest_research_tilt")
    assert result["refusal"] == "no_approved_insight" and "Research Analyst" in result["message"]


def test_a_client_within_tolerance_has_no_recommendation_to_show(app, login, model):
    clean = "C005"
    assert portfolio(login("advisor"), clean)["recommendation"] is None
    tools = ["propose_trade_lines", "suggest_research_tilt"]
    script = serve(
        app, ScriptedModel(call(tools[0], client_id=clean), call(tools[1], client_id=clean), answer("None."))
    )
    turn = ask(login("advisor"), "Trades for C005?", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["cards"] == []
    assert [s["result_summary"] for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"] == [
        "refused: no_recommendation"
    ] * 2
    assert result_of(script, tools[1])["refusal"] == "no_recommendation"


def test_with_no_focused_client_and_none_given_each_function_refuses_and_the_turn_continues(app, login, model):
    tools = ["explain_drift", "check_risk", "check_suitability", "suggest_research_tilt", "propose_trade_lines"]
    serve(app, ScriptedModel(*[call(t) for t in tools], answer("Which Client?")))
    turn = ask(login("advisor"), "Check everything", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["cards"] == []
    steps = [s for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert [(s["name"], s["result_summary"]) for s in steps] == [(t, "refused: no_focused_client") for t in tools]


def test_with_no_current_run_the_run_dependent_functions_refuse(app, login, seeded):
    tools = ["explain_drift", "check_risk", "check_suitability"]
    script = serve(app, ScriptedModel(*[call(t, client_id=CLIENT) for t in tools], answer("Run the analysis first.")))
    turn = ask(login("advisor"), "Check C004", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["cards"] == []
    assert result_of(script, "check_suitability")["refusal"] == "no_current_run"
    steps = [s["result_summary"] for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert steps == ["refused: no_current_run"] * 3


def test_an_unknown_client_is_refused_like_one_the_user_may_not_read(app, login, model):
    script = serve(app, ScriptedModel(call("explain_drift", client_id="C999"), answer("Not found.")))
    turn = ask(login("advisor"), "Drift for C999", COPILOT).json()
    assert turn["cards"] == []
    assert str(script.requests[-1].tool_returns["explain_drift"]) == "not found or not permitted for your role"


def test_several_functions_chain_in_one_turn_and_every_card_comes_back_in_order(app, login, model):
    advisor = login("advisor")
    serve(
        app,
        ScriptedModel(
            call("focus_client", client_id=REC_CLIENT),
            call("explain_drift"),
            call("check_risk"),
            call("check_suitability"),
            call("propose_trade_lines"),
            answer("Here is the whole picture."),
        ),
    )
    turn = ask(advisor, "Walk me through C002", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    assert [c["kind"] for c in turn["cards"]] == [
        "explain_drift",
        "check_risk",
        "check_suitability",
        "propose_trade_lines",
    ]
    assert {c["client_id"] for c in turn["cards"]} == {REC_CLIENT}
    [reloaded] = advisor.get("/api/copilot/conversation").json()["turns"]
    assert reloaded["cards"] == turn["cards"]


def test_a_chain_past_the_request_budget_ends_with_budget_exhausted_and_keeps_its_cards(app, login, model, settings):
    settings.assistant_request_limit = 3
    serve(
        app,
        ScriptedModel(
            call("explain_drift", client_id=REC_CLIENT),
            call("check_risk", client_id=REC_CLIENT),
            then=call("propose_trade_lines", client_id=REC_CLIENT),
        ),
    )
    advisor = login("advisor")
    turn = ask(advisor, "Everything about C002", COPILOT).json()
    assert turn["outcome"] == "failed" and turn["trajectory"]["requests_used"] == 3, turn
    assert [c["kind"] for c in turn["cards"]] == ["explain_drift", "check_risk", "propose_trade_lines"]
    [event] = events(app, "assistant.failed")
    assert event["reason"] == "budget_exhausted"
    [reloaded] = advisor.get("/api/copilot/conversation").json()["turns"]
    assert reloaded["cards"] == turn["cards"] and reloaded["outcome"] == "failed"


def test_a_claim_whose_number_does_not_match_the_cards_figure_is_flagged(app, login, model):
    drift = portfolio(login("advisor"))["drift"]
    top = drift["asset_classes"][0]
    reply = answer("Drift is large.")
    reply["claims"] = [
        {
            "text": f"{top['asset_class']} drifts {top['drift_pp'] + 7.5} pp.",
            "citations": [{"kind": "engine", "figure": f"portfolio.{CLIENT}.drift.{top['asset_class']}.drift_pp"}],
        }
    ]
    serve(app, ScriptedModel(call("explain_drift", client_id=CLIENT), reply, reply))
    turn = ask(login("advisor"), "Drift?", COPILOT).json()
    assert [c["grounded"] for c in turn["answer"]["claims"]] == [False]
