"""Seam: the scripted end-to-end Conversation over the HTTP API with a scripted model (advisor-copilot spec: Testing
Decisions, the scripted end-to-end Conversation). It is also the demo walkthrough, so its seeded Client and figures stay
put: an Advisor with no Analysis Run asks who to call, approves a run, asks who needs attention now, focuses on Client
C002, proposes its Trade Lines and approves an advisor memo. Each step asserts the cards, the interrupts and the Audit
Events that an Advisor and an Auditor would see."""

from tests.scripted import call, serve
from tests.test_assistant import answer, ask  # noqa: F401 (imported fixtures)
from tests.test_copilot_interrupt import COPILOT, audit, memos, recommendation, resume
from tests.test_copilot_run_analysis import scripted
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

CLIENT = "C002"  # planted: a current Recommendation after any run, with Trade Lines


def test_the_demo_conversation_from_run_analysis_to_an_approved_memo(app, login, seeded):
    advisor = login("advisor")

    # 1. No Analysis Run yet: the Copilot proposes one and waits for the Advisor.
    serve(app, scripted(call("run_analysis"), answer("The analysis is done. Ask me who needs attention.")))
    paused = ask(advisor, "Who should I call today?", COPILOT).json()
    assert paused["outcome"] == "awaiting_approval" and paused["cards"] == []
    assert paused["pending_interrupt"]["function"] == "run_analysis"
    assert paused["pending_interrupt"]["summary"] == "Start an Analysis Run over 25 Portfolios"
    assert not audit(app, "analysis_run_started")  # nothing starts before the Advisor approves
    ran = resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve").json()
    assert ran["outcome"] == "answered" and [c["kind"] for c in ran["cards"]] == ["run_analysis"]
    [run_card] = ran["cards"]
    assert run_card["outcome"] == "completed"
    assert ran["workflow"]["analysis_run"] == {"id": run_card["run_id"], "status": "completed"}
    assert [(e["function"], e["channel"]) for _, e in audit(app, "assistant.approved")] == [("run_analysis", "copilot")]
    [(started, started_payload)] = audit(app, "analysis_run_started")
    assert started.actor_name == "advisor" and started_payload["channel"] == "copilot"

    # 2. Who needs attention now: the top of the Queue, exactly as the Queue serves it.
    queue = advisor.get("/api/queue").json()
    assert queue["run_id"] == run_card["run_id"]
    serve(app, scripted(call("who_needs_attention", top=3), answer("These three Clients lead the Queue.")))
    attention = ask(advisor, "Who needs attention now?", COPILOT).json()
    assert attention["outcome"] == "answered", attention
    [card] = attention["cards"]
    assert card["kind"] == "who_needs_attention" and card["run_id"] == run_card["run_id"]
    assert card["rows"] == queue["items"][:3] and card["total_clients"] == 25

    # 3. Focus a Client: no card, and the Focused Client is carried on the turn.
    serve(app, scripted(call("focus_client", client_id=CLIENT), answer(f"Now working on {CLIENT}.")))
    focused = ask(advisor, f"Let's look at {CLIENT}", COPILOT).json()
    assert focused["outcome"] == "answered" and focused["cards"] == []
    assert focused["workflow"]["focused_client"] == CLIENT

    # 4. Propose Trade Lines for the Focused Client: the Recommendation's lines, exactly as its screen serves them.
    rec = recommendation(advisor)
    serve(app, scripted(call("propose_trade_lines"), answer("Here are the proposed Trade Lines.")))
    trades = ask(advisor, "What should we trade?", COPILOT).json()
    assert trades["outcome"] == "answered", trades
    [card] = trades["cards"]
    assert card["kind"] == "propose_trade_lines" and card["recommendation_id"] == rec["id"]
    assert card["trade_lines"] == rec["trade_lines"] and card["post_trade_drift"] == rec["post_trade_drift"]
    assert card["link"] == f"/portfolios/{CLIENT}"

    # 5. Write the advisor memo: the turn pauses, and Approve appends a memo to the same Recommendation version.
    before = memos(app, rec["id"])
    serve(app, scripted(call("write_memo"), answer("The memo is ready.")))
    asked = ask(advisor, "Write the advisor memo", COPILOT).json()
    assert asked["outcome"] == "awaiting_approval"
    assert asked["pending_interrupt"]["function"] == "write_memo" and asked["pending_interrupt"]["client_id"] == CLIENT
    assert memos(app, rec["id"]) == before and not audit(app, "memo_generated")
    done = resume(advisor, asked["pending_interrupt"]["interrupt_id"], "approve").json()
    assert done["outcome"] == "answered" and [c["kind"] for c in done["cards"]] == ["write_memo"]
    assert done["cards"][0]["status"] == "complete" and done["cards"][0]["version"] == rec["version"]
    assert memos(app, rec["id"]) == before + 1
    [(memo_event, memo_payload)] = audit(app, "memo_generated")
    assert memo_event.actor_name == "advisor" and memo_payload["channel"] == "copilot"
    assert [e["function"] for _, e in audit(app, "assistant.approved")] == ["run_analysis", "write_memo"]

    # The whole Conversation is kept, card by card, and the Audit chain still verifies.
    turns = advisor.get("/api/copilot/conversation").json()["turns"]
    assert [[c["kind"] for c in t["cards"]] for t in turns] == [
        ["run_analysis"],
        ["who_needs_attention"],
        [],
        ["propose_trade_lines"],
        ["write_memo"],
    ]
    assert all(t["outcome"] == "answered" for t in turns)
    assert login("auditor").get("/api/audit/verify").json()["valid"] is True
