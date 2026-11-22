"""Seam 1: the Copilot cards and Screen Contexts carry the Rebalancing Agent's work, matching the stored Recommendation
(agentic-research-tilt spec: API and screens). Cards and Screen Contexts are checked through the HTTP API."""

import json
from typing import Any

from tests.fake_chat import call
from tests.scripted import ScriptedModel, serve
from tests.test_ai_recommendations import ai, audit_events, tilt_for  # noqa: F401 (imported fixtures)
from tests.test_assistant import AnsweringModel, answer, ask, events, model, rec_screen  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

COPILOT: dict = {"kind": "copilot", "entity_ids": {}, "selected_item": None}


def card_for(app, user, tool: str) -> tuple[dict, ScriptedModel]:
    script = serve(app, ScriptedModel(call(tool, client_id="C003"), answer("Done.")))
    turn = ask(user, "Tell me about C003", COPILOT).json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    [card] = turn["cards"]
    return card, script


def returned(script: ScriptedModel, tool: str) -> dict:
    return json.loads(str(script.requests[-1].tool_returns[tool]).split("\n\nREPORT PASSAGES")[0])


def trajectory_id(app, rec_id: int) -> str:
    (ran,) = audit_events(app, rec_id, "rebalancing_agent_ran")
    return json.loads(ran.payload_json)["trajectory_id"]


def test_the_recommendation_read_model_references_the_agents_trajectory(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    assert rec["source"] == "agent" and rec["trajectory_id"] == trajectory_id(app, rec["id"])


def test_the_tilt_card_shows_each_choice_its_claim_status_and_the_allowed_tilt(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    card, script = card_for(app, ai.advisor, "suggest_research_tilt")
    assert card["source"] == "agent" and card["trajectory_id"] == rec["trajectory_id"]
    entry = card["tilt"]["entries"][0]
    [choice] = entry["choices"]
    assert choice["size"] == "full" and choice["claim"]["grounded"] is True
    assert entry["allowed_pp"] == rec["research"]["tilt"]["entries"][0]["allowed_pp"]
    context = returned(script, "suggest_research_tilt")
    assert context["research_tilt"]["entries"] == rec["research"]["tilt"]["entries"]
    assert context["source"] == "agent"


def test_the_trade_lines_card_shows_reasons_both_drifts_cost_and_the_gain_split(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    card, script = card_for(app, ai.advisor, "propose_trade_lines")
    assert card["trade_lines"] == rec["trade_lines"]
    assert any(r["kind"] == "tilt" for line in card["trade_lines"] for r in line["reasons"])
    assert card["post_trade_drift"] == rec["post_trade_drift"]
    assert card["tilted_target"] == rec["tilted_target"] and rec["tilted_target"] is not None
    assert all(d["tilted_target_pct"] is not None for d in card["post_trade_drift"])
    for key in ("realised_short_gain", "realised_long_gain", "total_cost"):
        assert card[key] == rec[key]
    assert card["source"] == "agent" and card["trajectory_id"] == rec["trajectory_id"]
    context = returned(script, "propose_trade_lines")
    for key in ("realised_short_gain", "realised_long_gain", "total_cost", "tilted_target", "source", "trade_lines"):
        expected: Any = rec[key] if key != "trade_lines" else [{"line": n, **x} for n, x in enumerate(rec[key], 1)]
        assert context[key] == expected, key


def test_the_recommendation_screen_context_carries_the_same_figures_as_the_panel(app, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    fake = serve(app, AnsweringModel(answer()))
    turn = ask(ai.advisor, "Why this trade?", rec_screen(rec["id"])).json()
    assert turn["outcome"] == "answered"
    prompt = fake.requests[0].user_prompt
    for key in ("realised_short_gain", "realised_long_gain", "total_cost"):
        assert f'"{key}":{json.dumps(rec[key])}' in prompt, key
    assert (
        '"source":"agent"' in prompt and "trajectory_id" not in prompt
    )  # a random id: kept out of the model's context
    assert json.dumps(rec["tilted_target"], separators=(",", ":")) in prompt
    reason = next(r for line in rec["trade_lines"] for r in line["reasons"] if r["kind"] == "tilt")
    assert json.dumps(reason["claims"][0]["text"]) in prompt  # the stored reasons travel with the lines


def test_a_fallback_recommendation_is_marked_on_the_card_with_its_trajectory(app, ai):
    ai.approve("equity")
    ai.stub.agent = lambda request: call("get_portfolio")  # never submits: the budget ends the run
    rec = ai.run()
    assert rec["source"] == "rule_based_fallback"
    card, _ = card_for(app, ai.advisor, "propose_trade_lines")
    assert card["source"] == "rule_based_fallback" and card["trajectory_id"] == rec["trajectory_id"]
    assert rec["trajectory_id"] is not None


def test_a_rule_based_recommendation_has_no_trajectory(app, ai):
    rec = ai.run()
    assert rec["source"] == "rule_based" and rec["trajectory_id"] is None
