"""Seam: the Copilot graph (spec: LLM layer, Graph shape). It is hand-built: a `copilot` LLM node, one named node per
lookup tool, `validate` and `budget_exhausted`. A conditional edge routes each tool call in a model reply to its node,
and several calls in one reply run in order through their nodes."""

from pathlib import Path

from app.assistant_agent import COPILOT_FUNCTIONS
from scripts.architecture_doc import render_region
from tests.scripted import ScriptedModel, call, serve
from tests.test_assistant import answer, ask, model  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

QUEUE = {"kind": "queue", "entity_ids": {"sort": "score"}, "selected_item": None}
LOOKUPS = {
    "look_up_queue",
    "look_up_portfolio",
    "look_up_recommendation",
    "look_up_approvals",
    "look_up_audit",
    "look_up_governance",
    "list_approved_insights",
}


def test_the_graph_has_a_node_per_lookup_and_copilot_function_plus_copilot_validate_and_budget_exhausted():
    from app.assistant_agent import COPILOT

    nodes = set(COPILOT.get_graph().nodes) - {"__start__", "__end__"}
    functions = {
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
    assert nodes == LOOKUPS | functions | {"copilot", "validate", "budget_exhausted"}


def test_several_tool_calls_in_one_reply_run_in_order_and_each_is_in_the_trajectory(app, login, model):
    calls = [
        call("look_up_governance"),
        call("look_up_portfolio", portfolio_id="C001"),
        call("look_up_approvals"),
        call("look_up_queue"),
    ]
    script = serve(app, ScriptedModel(calls, answer("Looked up.")))
    advisor = login("advisor")
    turn = ask(advisor, "Look it all up", QUEUE).json()
    assert turn["outcome"] == "answered", turn
    steps = turn["trajectory"]["steps"]
    assert [(s["kind"], s["name"]) for s in steps] == [
        ("model_request", None),
        ("tool_call", "look_up_governance"),
        ("tool_call", "look_up_portfolio"),
        ("tool_call", "look_up_approvals"),
        ("tool_call", "look_up_queue"),
        ("model_request", None),
    ]
    # each call's result is handed back to the model, in the order the calls were made
    assert list(script.requests[1].tool_returns) == [c.tool_calls[0]["name"] for c in calls]
    # the queue lookup was the fourth call of the turn, and its figures are named by that place
    assert "lookup.4.queue" in str(script.requests[1].tool_returns["look_up_queue"])


def test_a_call_to_a_tool_that_does_not_exist_is_told_so_and_the_model_goes_on(app, login, model):
    script = serve(app, ScriptedModel(call("look_up_exchanges"), answer("Sorry.")))
    turn = ask(login("advisor"), "Look it up", QUEUE).json()
    assert turn["outcome"] == "answered", turn
    assert "look_up_exchanges is not a valid tool" in str(script.requests[1].tool_returns["look_up_exchanges"])


def test_the_architecture_doc_shows_the_compiled_graph_with_a_node_per_copilot_function():
    doc = (Path(__file__).resolve().parents[1] / "docs/architecture/05-building-block-view.md").read_text()
    assert (
        render_region("copilot-graph") in doc
    )  # regenerate with `uv run python -m scripts.architecture_doc regenerate`
    for function in COPILOT_FUNCTIONS:
        assert f"    {function.name}[{function.name}]" in doc
