"""Seam: the Copilot through the HTTP API with a scripted model (spec: Testing Decisions). "Who needs attention now"
is the tracer-bullet Copilot Function: bound for Advisors only, its card matches the Queue endpoint, and with no
current Analysis Run it refuses with a reason the model reads."""

import json

import pytest

from tests.scripted import ScriptedModel, call, serve
from tests.test_assistant import answer, ask, model  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

COPILOT: dict = {"kind": "copilot", "entity_ids": {}, "selected_item": None}
LOOKUPS = {
    "look_up_queue",
    "look_up_portfolio",
    "look_up_recommendation",
    "look_up_approvals",
    "look_up_audit",
    "look_up_governance",
    "list_approved_insights",
}


def test_an_advisors_model_requests_carry_the_copilot_function_tools_with_their_descriptions(app, login, model):
    script = serve(app, ScriptedModel(answer("Hello.")))
    turn = ask(login("advisor"), "Who should I call today?", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    tools = {tool.name: tool for tool in script.requests[0].tools}
    assert set(tools) == LOOKUPS | {
        "who_needs_attention",
        "focus_client",
        "explain_drift",
        "check_risk",
        "check_suitability",
        "suggest_research_tilt",
        "propose_trade_lines",
        "write_memo",
        "run_analysis",
    }
    description = tools["who_needs_attention"].description
    assert "Needs a current Analysis Run" in description and "Usually followed by" in description


@pytest.mark.parametrize("role", ["research_analyst", "compliance_officer", "auditor"])
def test_other_roles_model_requests_carry_only_the_read_only_lookups(app, login, model, role):
    script = serve(app, ScriptedModel(answer("Hello.")))
    screen: dict = {"kind": "governance" if role == "auditor" else "copilot", "entity_ids": {}, "selected_item": None}
    turn = ask(login(role), "What can you do?", screen).json()
    assert turn["outcome"] == "answered", turn
    assert {tool.name for tool in script.requests[0].tools} == LOOKUPS


def test_who_needs_attention_shows_the_top_of_the_queue_as_a_card_that_matches_the_queue_endpoint(app, login, model):
    advisor = login("advisor")
    queue = advisor.get("/api/queue").json()
    top = queue["items"][:3]
    reply = answer("These three Clients lead the Queue.")
    reply["claims"] = [
        {
            "text": f"The top Portfolio scores {top[0]['score']}.",
            "citations": [{"kind": "engine", "figure": f"attention.queue.{top[0]['portfolio_id']}.score"}],
        }
    ]
    script = serve(app, ScriptedModel(call("who_needs_attention", top=3), reply))
    turn = ask(advisor, "Who should I call today?", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    [card] = turn["cards"]
    assert card["kind"] == "who_needs_attention" and card["link"] == "/queue"
    assert card["run_id"] == queue["run_id"] and card["total_clients"] == len(queue["items"])
    assert card["rows"] == top  # score, label, components and priority narrative, exactly as the Queue serves them
    assert [c["grounded"] for c in turn["answer"]["claims"]] == [True]
    # the model reads the same rows without Client names
    result = json.loads(str(script.requests[1].tool_returns["who_needs_attention"]))
    assert [row["portfolio_id"] for row in result["rows"]] == [row["portfolio_id"] for row in top]
    assert all(row["client_name"] not in json.dumps(result) for row in top if row["client_name"])
    steps = [s for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert [(s["name"], s["result_summary"]) for s in steps] == [
        ("who_needs_attention", f"attention: top 3 of {len(queue['items'])} Clients")
    ]


def test_the_card_is_kept_with_the_turn_when_the_conversation_is_reloaded(app, login, model):
    advisor = login("advisor")
    serve(app, ScriptedModel(call("who_needs_attention"), answer("Here they are.")))
    asked = ask(advisor, "Who needs me?", COPILOT).json()
    [reloaded] = advisor.get("/api/copilot/conversation").json()["turns"]
    assert reloaded["cards"] == asked["cards"] and len(asked["cards"]) == 1


def test_with_no_current_run_the_function_refuses_with_a_reason_the_model_reads_and_the_turn_completes(
    app,
    login,
    seeded,
):
    script = serve(app, ScriptedModel(call("who_needs_attention"), answer("There is no Analysis Run yet.")))
    turn = ask(login("advisor"), "Who should I call today?", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    assert turn["cards"] == []
    assert json.loads(str(script.requests[1].tool_returns["who_needs_attention"]))["refusal"] == "no_current_run"
    [step] = [s for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert step["result_summary"] == "refused: no_current_run"


def test_the_answer_carries_the_suggested_questions_and_functions_the_model_chose(app, login, model):
    reply = answer("Start with the top Client.", follow_ups=["Why is the top Client first?"])
    reply["suggested_functions"] = ["Show who needs attention now"]
    script = serve(app, ScriptedModel(reply))
    turn = ask(login("advisor"), "Where do I start?", COPILOT).json()
    assert turn["answer"]["follow_up_questions"] == ["Why is the top Client first?"]
    assert turn["answer"]["suggested_functions"] == ["Show who needs attention now"]
    assert "suggested_functions" in script.requests[0].schema["required"]


def test_a_role_without_copilot_functions_is_never_offered_one(app, login, model):
    reply = answer("Here is how the platform works.")
    reply["suggested_functions"] = ["Show who needs attention now"]
    serve(app, ScriptedModel(reply))
    turn = ask(login("research_analyst"), "What can you do?", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    assert turn["answer"]["suggested_functions"] == []


def test_the_turn_and_the_prompt_carry_the_workflow_state(app, login, model):
    advisor = login("advisor")
    run_id = advisor.get("/api/queue").json()["run_id"]
    script = serve(app, ScriptedModel(answer("Hello.")))
    turn = ask(advisor, "Hello", COPILOT).json()
    assert turn["workflow"] == {"analysis_run": {"id": run_id, "status": "completed"}, "focused_client": None}
    assert "WORKFLOW STATE" in script.requests[0].user_prompt
    assert f'"analysis_run":{{"id":{run_id},"status":"completed"}}' in script.requests[0].user_prompt


def test_with_no_run_the_workflow_state_says_so(app, login, seeded):
    serve(app, ScriptedModel(answer("No run yet.")))
    turn = ask(login("advisor"), "Hello", COPILOT).json()
    assert turn["workflow"] == {"analysis_run": None, "focused_client": None}
