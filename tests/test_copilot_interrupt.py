"""Seam: human approval of a Copilot write over the HTTP API with a scripted model (spec: Human-in-the-loop via
interrupts, Memo regeneration, Audit). `write_memo` pauses the turn with a confirm payload and writes nothing; Approve
resumes it and appends a memo for the current Recommendation version, Reject tells the model the Advisor declined. A
reload shows the same paused turn, a new message cancels it as rejected, a stale resume is refused, and every decision
and the memo write are Audit Events naming the Advisor and the Copilot channel."""

import json

from sqlalchemy import func, select

from app.db import AuditEventRow, RecommendationNarrativeRow
from tests.fake_chat import ByTask, FakeChatModel
from tests.scripted import ScriptedModel, call, serve
from tests.test_ai_recommendations import ai, tilt_for  # noqa: F401 (imported fixtures)
from tests.test_assistant import answer, ask, events, model  # noqa: F401 (imported fixtures)
from tests.test_queue import seeded  # noqa: F401 (imported fixtures)

COPILOT: dict = {"kind": "copilot", "entity_ids": {}, "selected_item": None}
REC_CLIENT = "C002"  # planted: a current Recommendation
NO_REC_CLIENT = "C004"  # planted: drift, but no Recommendation
MEMO_REPLY: dict = {"claims": []}  # the narrative step's reply: no cited claims, so the memo is engine figures only


def scripted(*steps) -> ByTask:
    """The Copilot's script, with the memo's narrative step answered from its own fake so the order of the two never
    matters."""
    return ByTask(ScriptedModel(*steps), recommendation_narrative=FakeChatModel(MEMO_REPLY))


def resume(advisor, interrupt_id, decision):
    return advisor.post(f"/api/copilot/interrupts/{interrupt_id}/resume", json={"decision": decision})


def audit(app, type_):
    with app.state.session_factory() as db:
        rows = db.scalars(select(AuditEventRow).where(AuditEventRow.type == type_).order_by(AuditEventRow.id)).all()
    return [(r, json.loads(r.payload_json)) for r in rows]


def memos(app, rec_id) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count()).where(RecommendationNarrativeRow.recommendation_id == rec_id)) or 0


def recommendation(advisor, client_id=REC_CLIENT) -> dict:
    return advisor.get(f"/api/portfolios/{client_id}").json()["recommendation"]


def pause(app, advisor, *rest, client_id=REC_CLIENT):
    """The advisor asks for a memo and the turn pauses. Returns the paused turn."""
    script = serve(app, scripted(call("write_memo", client_id=client_id), *rest))
    turn = ask(advisor, "Write me an up-to-date memo", COPILOT).json()
    assert turn["outcome"] == "awaiting_approval", turn
    return turn, script


def test_write_memo_pauses_the_turn_with_a_confirm_payload_and_writes_nothing(app, login, model):
    advisor = login("advisor")
    rec = recommendation(advisor)
    before = memos(app, rec["id"])
    turn, _ = pause(app, advisor, answer("Memo written."))
    confirm = turn["pending_interrupt"]
    assert confirm["function"] == "write_memo" and confirm["client_id"] == REC_CLIENT
    assert confirm["recommendation_id"] == rec["id"] and confirm["version"] == rec["version"]
    assert confirm["summary"].startswith("Write a new advisor memo for ")
    assert confirm["summary"].endswith(f"Recommendation v{rec['version']}")
    assert turn["answer"] is None and turn["seq"] == 1
    assert memos(app, rec["id"]) == before and not audit(app, "memo_generated")


def test_approve_appends_a_memo_for_the_current_version_and_keeps_the_old_ones(app, login, ai):
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    advisor = ai.advisor
    assert memos(app, rec["id"]) == 1  # the run's own memo
    script = serve(app, scripted(call("write_memo", client_id="C003"), answer("A new memo is ready.")))
    paused = ask(advisor, "Write me an up-to-date memo", COPILOT).json()
    r = resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve")
    assert r.status_code == 200, r.text
    turn = r.json()
    assert turn["outcome"] == "answered", events(app, "assistant.failed")
    assert turn["seq"] == 1 and turn["pending_interrupt"] is None
    assert turn["answer"]["markdown"] == "A new memo is ready."
    [card] = turn["cards"]
    assert card["kind"] == "write_memo" and card["recommendation_id"] == rec["id"] and card["version"] == rec["version"]
    assert card["status"] == "complete" and f"Recommendation version {rec['version']}" in card["memo"]
    after = recommendation(advisor, "C003")
    assert (after["id"], after["version"]) == (rec["id"], rec["version"])  # no new Recommendation version
    assert memos(app, rec["id"]) == 2  # appended, the earlier one kept
    assert advisor.get("/api/copilot/conversation").json()["turns"][0]["cards"][0]["kind"] == "write_memo"
    assert "memo_id" in json.loads(str(script.fallback.requests[-1].tool_returns["write_memo"]))


def test_reject_tells_the_model_the_advisor_declined_and_the_turn_completes(app, login, model):
    advisor = login("advisor")
    rec = recommendation(advisor)
    turn, script = pause(app, advisor, answer("Understood, no memo."))
    r = resume(advisor, turn["pending_interrupt"]["interrupt_id"], "reject")
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["outcome"] == "answered" and done["answer"]["markdown"] == "Understood, no memo."
    assert done["cards"] == [] and done["pending_interrupt"] is None
    assert "declined" in str(script.fallback.requests[-1].tool_returns["write_memo"])
    assert memos(app, rec["id"]) == 0 and not audit(app, "memo_generated")


def test_a_reload_while_paused_shows_the_same_confirm_card_and_resuming_still_works(app, login, model):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Memo written."))
    conversation = advisor.get("/api/copilot/conversation").json()
    [shown] = conversation["turns"]
    assert shown["outcome"] == "awaiting_approval" and shown["pending_interrupt"] == paused["pending_interrupt"]
    assert shown["question"] == "Write me an up-to-date memo"
    done = resume(advisor, shown["pending_interrupt"]["interrupt_id"], "approve").json()
    assert done["outcome"] == "answered" and [c["kind"] for c in done["cards"]] == ["write_memo"]
    [final] = advisor.get("/api/copilot/conversation").json()["turns"]
    assert final["outcome"] == "answered" and final["pending_interrupt"] is None


def test_a_new_message_while_paused_cancels_the_interrupt_as_rejected(app, login, model):
    advisor = login("advisor")
    rec = recommendation(advisor)
    paused, _ = pause(app, advisor, answer("unused"))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    serve(app, scripted(answer("Hello again.")))
    next_turn = ask(advisor, "Never mind, hello", COPILOT).json()
    assert next_turn["outcome"] == "answered" and next_turn["seq"] == 2
    first, second = advisor.get("/api/copilot/conversation").json()["turns"]
    assert first["outcome"] == "failed" and "cancel" in first["message"].lower()
    assert second["seq"] == 2 and second["pending_interrupt"] is None
    [(_, rejected)] = audit(app, "assistant.rejected")
    assert rejected["interrupt_id"] == interrupt_id and rejected["reason"] == "superseded"
    assert memos(app, rec["id"]) == 0
    assert resume(advisor, interrupt_id, "approve").status_code == 409


def test_a_resume_for_an_unknown_or_already_resolved_interrupt_is_refused(app, login, model):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    assert resume(advisor, "no-such-interrupt", "approve").status_code == 404
    assert resume(advisor, interrupt_id, "reject").status_code == 200
    assert resume(advisor, interrupt_id, "approve").status_code == 409
    assert len(audit(app, "assistant.rejected")) == 1 and not audit(app, "assistant.approved")


def test_another_user_cannot_resume_a_paused_turn(app, login, model):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    assert resume(login("research_analyst"), interrupt_id, "approve").status_code == 403  # no Copilot Functions
    assert resume(login("advisor"), interrupt_id, "approve").status_code == 404  # another login session's Conversation
    assert resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve").status_code == 200


def test_the_decision_and_the_memo_write_are_audit_events_naming_the_advisor_and_the_copilot_channel(app, login, model):
    advisor = login("advisor")
    rec = recommendation(advisor)
    paused, _ = pause(app, advisor, answer("Memo written."))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    assert resume(advisor, interrupt_id, "approve").status_code == 200
    [(approved, payload)] = audit(app, "assistant.approved")
    assert (approved.actor_kind, approved.actor_name, approved.actor_role) == ("user", "advisor", "advisor")
    assert payload["channel"] == "copilot" and payload["interrupt_id"] == interrupt_id
    assert payload["function"] == "write_memo" and payload["recommendation_id"] == rec["id"]
    [(memo, memo_payload)] = audit(app, "memo_generated")
    assert (memo.actor_kind, memo.actor_name, memo.actor_role) == ("user", "advisor", "advisor")
    assert memo.recommendation_id == str(rec["id"]) and memo.model and memo.prompt_version
    assert memo_payload["channel"] == "copilot" and memo_payload["status"] == "complete"
    assert [e["seq"] for e in events(app, "assistant.answered")] == [1]
    assert memo.id > approved.id  # the decision came first


def test_the_exchanges_across_the_pause_are_one_trajectory_anchored_in_the_chain(app, login, model):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Memo written."))
    resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve")
    [answered] = events(app, "assistant.answered")
    assert len(answered["exchanges"]) == 2  # the request before the pause and the one after it
    assert login("auditor").get("/api/audit/verify").json()["valid"] is True


def test_the_request_budget_spans_the_pause(app, login, model):
    app.state.settings.assistant_request_limit = 1
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("never reached"))
    done = resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve").json()
    assert done["outcome"] == "failed" and "more lookups" in done["message"]
    assert [c["kind"] for c in done["cards"]] == ["write_memo"]  # the card it already produced is kept


def test_with_no_focused_client_write_memo_refuses_and_does_not_pause(app, login, model):
    script = serve(app, scripted(call("write_memo"), answer("Which Client?")))
    turn = ask(login("advisor"), "Write the memo", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["pending_interrupt"] is None
    assert json.loads(str(script.fallback.requests[-1].tool_returns["write_memo"]))["refusal"] == "no_focused_client"


def test_a_client_with_no_recommendation_refuses_and_does_not_pause(app, login, model):
    script = serve(app, scripted(call("write_memo", client_id=NO_REC_CLIENT), answer("No Recommendation.")))
    turn = ask(login("advisor"), "Write the memo for C004", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["pending_interrupt"] is None
    assert json.loads(str(script.fallback.requests[-1].tool_returns["write_memo"]))["refusal"] == "no_recommendation"


def test_write_memo_is_bound_for_advisors_only(app, login, model):
    script = serve(app, ScriptedModel(answer("Hello.")))
    ask(login("advisor"), "Hello", COPILOT)
    assert "write_memo" in {t["function"]["name"] if isinstance(t, dict) else t.name for t in script.requests[0].tools}
    script = serve(app, ScriptedModel(answer("Hello.")))
    ask(login("research_analyst"), "Hello", COPILOT)
    assert "write_memo" not in {
        t["function"]["name"] if isinstance(t, dict) else t.name for t in script.requests[0].tools
    }


def test_a_database_that_keyed_memos_by_recommendation_keeps_them_and_takes_a_second(tmp_path):
    """An existing database has one memo per Recommendation (its key). Opening it rebuilds the table so a Recommendation
    can have several, the old memo as it was."""
    from sqlalchemy import create_engine, text

    from app.db import make_session_factory

    path = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE recommendation_narratives (recommendation_id INTEGER PRIMARY KEY, status VARCHAR NOT NULL, "
                "error TEXT, check_id VARCHAR, memo TEXT, model VARCHAR, prompt_version VARCHAR, created_at VARCHAR NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO recommendation_narratives (recommendation_id, status, memo, created_at) "
                "VALUES (7, 'complete', 'the old memo', '2026-01-01T00:00:00.000000Z')"
            )
        )
    engine.dispose()
    factory = make_session_factory(f"sqlite:///{path}")
    with factory() as db:
        db.add(RecommendationNarrativeRow(recommendation_id=7, status="complete", memo="new", created_at="2026-02-01"))
        db.commit()
        rows = db.scalars(select(RecommendationNarrativeRow).order_by(RecommendationNarrativeRow.id)).all()
    assert [r.memo for r in rows] == ["the old memo", "new"]
