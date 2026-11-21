"""Seam: the Copilot through the HTTP API with a scripted model (spec: Testing Decisions). The Focused Client: set,
changed and cleared by `focus_client`, by id or by a name matched among the Clients the user can see, set from a Portfolio
Screen Context, carried over the Conversation's turns, and the Client-level tools' default."""

import json

from app import rbac
from tests.scripted import ScriptedModel, call, serve
from tests.test_assistant import answer, ask, model  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

COPILOT: dict = {"kind": "copilot", "entity_ids": {}, "selected_item": None}


def result_of(script, tool: str) -> dict:
    """What `tool` returned to the model, as the model's last request carried it."""
    return json.loads(str(script.requests[-1].tool_returns[tool]))


def test_focus_client_by_id_makes_that_client_the_focused_client(app, login, model):
    script = serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    turn = ask(login("advisor"), "Focus on C003", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    assert turn["workflow"]["focused_client"] == "C003"
    assert result_of(script, "focus_client")["focused_client"]["id"] == "C003"


QUEUE: dict = {"kind": "queue", "entity_ids": {}, "selected_item": None}


def test_the_focused_client_carries_over_from_the_page_to_the_drawer_and_ends_with_the_conversation(app, login, model):
    advisor = login("advisor")
    serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    ask(advisor, "Focus on C003", COPILOT)
    script = serve(app, ScriptedModel(answer("Still C003.")))
    turn = ask(advisor, "Who am I working on?", QUEUE).json()  # the drawer, on the Queue screen
    assert turn["workflow"]["focused_client"] == "C003"
    assert '"focused_client":"C003"' in script.requests[0].user_prompt
    advisor.post("/api/auth/logout")
    serve(app, ScriptedModel(answer("Hello.")))
    assert ask(login("advisor"), "Hello", COPILOT).json()["workflow"]["focused_client"] is None


def test_focus_client_changes_and_clears_the_focused_client_and_each_change_is_in_the_conversation(app, login, model):
    advisor = login("advisor")
    for client_id in ("C003", "C005"):
        serve(app, ScriptedModel(call("focus_client", client_id=client_id), answer(f"Now on {client_id}.")))
        ask(advisor, f"Focus on {client_id}", COPILOT)
    serve(app, ScriptedModel(call("focus_client", clear=True), answer("Cleared.")))
    assert ask(advisor, "Clear the Focused Client", COPILOT).json()["workflow"]["focused_client"] is None
    turns = advisor.get("/api/copilot/conversation").json()["turns"]
    assert [t["workflow"]["focused_client"] for t in turns] == ["C003", "C005", None]
    summaries = [s["result_summary"] for t in turns for s in t["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert summaries == ["Focused Client: C003", "Focused Client: C005", "Focused Client cleared"]


def clients_by_first_name(advisor) -> dict[str, list[dict]]:
    """The Queue's Clients, with their names as an Advisor sees them, by first name."""
    by_first: dict[str, list[dict]] = {}
    for row in advisor.get("/api/queue").json()["items"]:
        by_first.setdefault(row["client_name"].split()[0], []).append(row)
    return by_first


def test_a_name_matching_one_client_focuses_that_client_and_the_model_never_reads_the_name(app, login, model):
    advisor = login("advisor")
    first, [row] = next((k, v) for k, v in clients_by_first_name(advisor).items() if len(v) == 1)
    script = serve(app, ScriptedModel(call("focus_client", name=first.lower()), answer("Focused.")))
    turn = ask(advisor, f"Focus on {first}", COPILOT).json()
    assert turn["workflow"]["focused_client"] == row["portfolio_id"]
    assert row["client_name"] not in str(script.requests[-1].tool_returns["focus_client"])


def test_an_ambiguous_name_returns_the_candidates_and_leaves_the_focused_client_unchanged(app, login, model):
    advisor = login("advisor")
    first, rows = next((k, v) for k, v in clients_by_first_name(advisor).items() if len(v) > 1)
    serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    ask(advisor, "Focus on C003", COPILOT)
    script = serve(app, ScriptedModel(call("focus_client", name=first), answer("Which one do you mean?")))
    turn = ask(advisor, f"Focus on {first}", COPILOT).json()
    assert turn["workflow"]["focused_client"] == "C003"
    expected = sorted(r["portfolio_id"] for r in rows)
    assert [c["id"] for c in result_of(script, "focus_client")["candidates"]] == expected
    [card] = turn["cards"]  # the Advisor picks among them by name
    assert card["kind"] == "client_choice"
    assert [(c["client_id"], c["name"]) for c in card["candidates"]] == sorted(
        (r["portfolio_id"], r["client_name"]) for r in rows
    )
    assert all(r["client_name"] not in str(script.requests[-1].tool_returns["focus_client"]) for r in rows)


def test_a_name_matching_no_client_refuses_with_a_reason_and_the_turn_completes(app, login, model):
    script = serve(app, ScriptedModel(call("focus_client", name="Nobody Atall"), answer("I found no such Client.")))
    turn = ask(login("advisor"), "Focus on Nobody Atall", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    assert result_of(script, "focus_client")["refusal"] == "no_matching_client"
    assert turn["workflow"]["focused_client"] is None


def test_names_are_matched_only_among_clients_whose_names_the_user_may_read(app, login, model, monkeypatch):
    advisor = login("advisor")
    first = next(iter(clients_by_first_name(advisor)))
    monkeypatch.setitem(rbac.PERMISSIONS, "advisor", rbac.PERMISSIONS["advisor"] - {"client:pii"})
    script = serve(app, ScriptedModel(call("focus_client", name=first), answer("I found no such Client.")))
    turn = ask(advisor, f"Focus on {first}", COPILOT).json()
    assert result_of(script, "focus_client")["refusal"] == "no_matching_client"
    assert turn["workflow"]["focused_client"] is None and turn["cards"] == []


def test_a_client_the_user_cannot_open_is_never_focused_and_looks_like_one_that_does_not_exist(
    app, login, model, monkeypatch
):
    advisor = login("advisor")
    monkeypatch.setitem(rbac.PERMISSIONS, "advisor", rbac.PERMISSIONS["advisor"] - {"portfolio:read"})
    results = []
    for client_id in ("C003", "C999"):
        script = serve(app, ScriptedModel(call("focus_client", client_id=client_id), answer("Not available.")))
        turn = ask(advisor, f"Focus on {client_id}", COPILOT).json()
        assert turn["workflow"]["focused_client"] is None
        results.append(script.requests[-1].tool_returns["focus_client"])
    assert results[0] == results[1]


def portfolio(portfolio_id: str) -> dict:
    return {"kind": "portfolio", "entity_ids": {"portfolio_id": portfolio_id}, "selected_item": None}


def test_asking_from_a_portfolio_screen_makes_its_client_the_focused_client_from_the_start_of_the_turn(
    app, login, model
):
    advisor = login("advisor")
    serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    ask(advisor, "Focus on C003", COPILOT)
    script = serve(app, ScriptedModel(answer("This Portfolio drifts.")))
    turn = ask(advisor, "Why does this Portfolio drift?", portfolio("C005")).json()
    assert '"focused_client":"C005"' in script.requests[0].user_prompt
    assert turn["workflow"]["focused_client"] == "C005"
    serve(app, ScriptedModel(answer("Still C005.")))
    assert ask(advisor, "And now?", COPILOT).json()["workflow"]["focused_client"] == "C005"


def test_a_portfolio_screen_the_user_cannot_read_leaves_the_focused_client_alone(app, login, model):
    advisor = login("advisor")
    serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    ask(advisor, "Focus on C003", COPILOT)
    turn = ask(advisor, "Why does this Portfolio drift?", portfolio("C999")).json()
    assert turn["outcome"] == "refused" and turn["workflow"]["focused_client"] == "C003"


def test_a_client_level_lookup_acts_on_the_focused_client_unless_given_another(app, login, model):
    advisor = login("advisor")
    serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    ask(advisor, "Focus on C003", COPILOT)
    script = serve(app, ScriptedModel(call("look_up_portfolio"), answer("Here it is.")))
    ask(advisor, "Show the Portfolio", COPILOT)
    assert result_of(script, "look_up_portfolio")["portfolio_id"] == "C003"
    script = serve(app, ScriptedModel(call("look_up_portfolio", portfolio_id="C005"), answer("Here it is.")))
    turn = ask(advisor, "Show C005's Portfolio", COPILOT).json()
    assert result_of(script, "look_up_portfolio")["portfolio_id"] == "C005"
    assert turn["workflow"]["focused_client"] == "C003"  # an explicit Client does not move the focus


def test_with_no_focused_client_a_client_level_lookup_refuses_and_the_copilot_recovers_by_focusing(app, login, model):
    script = serve(
        app,
        ScriptedModel(
            call("look_up_portfolio"),
            call("focus_client", client_id="C003"),
            call("look_up_portfolio"),
            answer("Here is C003's Portfolio."),
        ),
    )
    turn = ask(login("advisor"), "Show C003's Portfolio", COPILOT).json()
    assert turn["outcome"] == "answered", turn
    assert json.loads(str(script.requests[1].tool_returns["look_up_portfolio"]))["refusal"] == "no_focused_client"
    assert result_of(script, "look_up_portfolio")["portfolio_id"] == "C003"
    steps = [s["result_summary"] for s in turn["trajectory"]["steps"] if s["kind"] == "tool_call"]
    assert steps[:2] == ["refused: no_focused_client", "Focused Client: C003"]
    assert turn["workflow"]["focused_client"] == "C003"


def test_the_turn_names_the_focused_client_for_the_chip_and_a_reload_keeps_it(app, login, model):
    advisor = login("advisor")
    name = advisor.get("/api/portfolios/C003").json()["client"]["name"]
    script = serve(app, ScriptedModel(call("focus_client", client_id="C003"), answer("Now on C003.")))
    turn = ask(advisor, "Focus on C003", COPILOT).json()
    assert turn["focused_client"] == {"client_id": "C003", "name": name}
    assert name not in script.requests[-1].user_prompt  # the prompt's workflow state carries the id only
    [reloaded] = advisor.get("/api/copilot/conversation").json()["turns"]
    assert reloaded["focused_client"] == turn["focused_client"]


def test_a_focus_cleared_or_changed_on_a_portfolio_screen_stays_so_until_the_advisor_opens_another_screen(
    app, login, model
):
    advisor = login("advisor")
    serve(app, ScriptedModel(answer("This Portfolio drifts.")))
    assert ask(advisor, "Why does it drift?", portfolio("C005")).json()["workflow"]["focused_client"] == "C005"
    serve(app, ScriptedModel(call("focus_client", clear=True), answer("Cleared.")))
    ask(advisor, "Clear the Focused Client", portfolio("C005"))
    serve(app, ScriptedModel(answer("No Focused Client.")))
    assert ask(advisor, "Who am I on?", portfolio("C005")).json()["workflow"]["focused_client"] is None
    serve(app, ScriptedModel(answer("Hello."), answer("Back on C005.")))
    ask(advisor, "Hello", COPILOT)
    assert ask(advisor, "And here?", portfolio("C005")).json()["workflow"]["focused_client"] == "C005"


def test_with_no_focused_client_the_copilot_can_recover_by_asking_the_advisor_which_client(app, login, model):
    script = serve(app, ScriptedModel(call("look_up_portfolio"), answer("Which Client do you mean?")))
    turn = ask(login("advisor"), "Show the Portfolio", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["answer"]["markdown"] == "Which Client do you mean?"
    assert result_of(script, "look_up_portfolio")["refusal"] == "no_focused_client"
    assert turn["workflow"]["focused_client"] is None
