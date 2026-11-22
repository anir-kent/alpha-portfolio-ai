"""Seam: Run Analysis inside a turn over the HTTP API with a scripted model (advisor-copilot spec: Run Analysis inside a
turn). `run_analysis` pauses the turn before anything starts, Reject starts no run, and Approve starts the run through
the run service, waits for it, updates the workflow state and lets the turn carry on. While the turn waits, the running
turn exposes its run id so the progress card can attach to the existing run stream."""

import json
import threading
import time

import pytest
from sqlalchemy import func, select

from app import analysis_runs
from app.db import AnalysisRunRow, AuditEventRow
from tests.fake_chat import ByTask, FakeChatModel
from tests.runs import RUNS, run_and_wait, wait_for_outcome
from tests.scripted import ScriptedModel, call, serve
from tests.test_assistant import answer, ask  # noqa: F401 (imported fixtures)
from tests.test_copilot_interrupt import COPILOT, resume
from tests.test_queue import rows, seeded  # noqa: F401 (imported fixtures)

CURRENT = "/api/copilot/run"
NARRATIVE: dict = {"claims": []}


def scripted(*steps) -> ByTask:
    """The Copilot's script, with the run's own narrative steps answered from fakes so the two never share a script."""
    return ByTask(
        ScriptedModel(*steps),
        priority_narrative=FakeChatModel(NARRATIVE),
        recommendation_narrative=FakeChatModel(NARRATIVE),
    )


def runs_started(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count()).select_from(AnalysisRunRow)) or 0


def audit(app, type_):
    with app.state.session_factory() as db:
        found = db.scalars(select(AuditEventRow).where(AuditEventRow.type == type_).order_by(AuditEventRow.id)).all()
    return [(r, json.loads(r.payload_json)) for r in found]


def pause(app, advisor, *rest):
    """The advisor asks who to call, with no run yet, and the turn pauses on `run_analysis`."""
    script = serve(app, scripted(call("run_analysis"), *rest))
    turn = ask(advisor, "Who should I call today?", COPILOT).json()
    assert turn["outcome"] == "awaiting_approval", turn
    return turn, script


@pytest.fixture
def gated(monkeypatch):
    """Holds every background run at its start until the test opens the gate, so the turn is seen while it waits."""
    gate = threading.Event()
    real = analysis_runs.run_analysis

    def held(*args, **kwargs):
        assert gate.wait(30), "the test never opened the gate"
        return real(*args, **kwargs)

    monkeypatch.setattr(analysis_runs, "run_analysis", held)
    return gate


def in_thread(fn):
    """Runs `fn` in a thread; returns (thread, box) whose `box['value']` is its result once the thread is done."""
    box: dict = {}
    thread = threading.Thread(target=lambda: box.update(value=fn()), daemon=True)
    thread.start()
    return thread, box


def wait_for(read, timeout=30):
    deadline = time.monotonic() + timeout
    while (value := read()) is None:
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)
    return value


def test_run_analysis_pauses_the_turn_with_a_confirm_payload_and_starts_nothing(app, login, seeded):
    advisor = login("advisor")
    turn, _ = pause(app, advisor, answer("unused"))
    confirm = turn["pending_interrupt"]
    assert confirm["function"] == "run_analysis"
    assert confirm["summary"] == "Start an Analysis Run over 25 Portfolios"
    assert turn["answer"] is None and runs_started(app) == 0 and not audit(app, "analysis_run_started")


def test_reject_starts_no_run_and_tells_the_model_the_advisor_declined(app, login, seeded):
    advisor = login("advisor")
    turn, script = pause(app, advisor, answer("Understood, no run."))
    done = resume(advisor, turn["pending_interrupt"]["interrupt_id"], "reject").json()
    assert done["outcome"] == "answered" and done["answer"]["markdown"] == "Understood, no run."
    assert done["cards"] == [] and done["workflow"]["analysis_run"] is None
    assert "declined" in str(script.fallback.requests[-1].tool_returns["run_analysis"])
    assert runs_started(app) == 0 and not audit(app, "analysis_run_started")


def test_approve_runs_the_analysis_and_the_turn_carries_on_with_the_new_current_run(app, login, seeded):
    advisor = login("advisor")
    paused, script = pause(app, advisor, call("who_needs_attention", top=3), answer("Start with the top Client."))
    r = resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve")
    assert r.status_code == 200, r.text
    turn = r.json()
    assert turn["outcome"] == "answered" and turn["answer"]["markdown"] == "Start with the top Client."
    [run_card, attention] = turn["cards"]
    assert run_card["kind"] == "run_analysis" and run_card["outcome"] == "completed"
    assert [s["key"] for s in run_card["steps"]] == [
        "load_inputs",
        "score_portfolios",
        "record_run",
        "rebalancing_agents",
        "priority_narratives",
        "recommendation_narratives",
    ]
    assert attention["kind"] == "who_needs_attention" and attention["run_id"] == run_card["run_id"]
    assert turn["workflow"]["analysis_run"] == {"id": run_card["run_id"], "status": "completed"}
    returned = json.loads(str(script.fallback.requests[1].tool_returns["run_analysis"]))
    assert returned["run_id"] == run_card["run_id"] and returned["outcome"] == "completed"
    assert returned["portfolios"] == 25
    assert advisor.get("/api/copilot/conversation").json()["turns"][0]["cards"][0]["kind"] == "run_analysis"
    assert advisor.get(CURRENT).status_code == 204  # nothing left running


def test_the_results_are_those_of_a_run_started_another_way(app, login, seeded):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve")
    via_copilot = rows(advisor)
    assert len(via_copilot) == 25
    run_and_wait(advisor)
    assert rows(advisor) == via_copilot  # same engine figures and order, whichever path started the run


def test_the_running_turn_exposes_its_run_id_and_the_existing_stream_serves_it(app, login, seeded, gated):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    assert advisor.get(CURRENT).status_code == 204  # paused, nothing running yet
    thread, box = in_thread(lambda: resume(advisor, interrupt_id, "approve"))
    run_id = wait_for(
        lambda: advisor.get(CURRENT).json()["run_id"] if advisor.get(CURRENT).status_code == 200 else None
    )
    snapshot = advisor.get(f"{RUNS}/{run_id}").json()
    assert snapshot["outcome"] is None  # in flight: the progress card attaches to this run
    assert advisor.get(f"{RUNS}/current").json()["run_id"] == run_id
    assert login("research_analyst").get(CURRENT).status_code == 403
    gated.set()
    thread.join(60)
    assert box["value"].json()["outcome"] == "answered"
    assert wait_for_outcome(advisor, run_id)["outcome"] == "completed"
    assert advisor.get(CURRENT).status_code == 204


def test_a_new_question_while_the_turn_waits_on_its_run_is_refused(app, login, seeded, gated):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    thread, box = in_thread(lambda: resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve"))
    wait_for(lambda: advisor.get(CURRENT).json()["run_id"] if advisor.get(CURRENT).status_code == 200 else None)
    r = ask(advisor, "Hello?", COPILOT)
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    gated.set()
    thread.join(60)
    assert box["value"].json()["outcome"] == "answered"
    serve(app, scripted(answer("Hi.")))
    assert ask(advisor, "Hello again", COPILOT).status_code == 200  # allowed once the turn has ended


def test_with_a_run_already_in_flight_the_function_says_so_and_does_not_pause(app, login, seeded, gated):
    advisor = login("advisor")
    started = advisor.post(RUNS)
    assert started.status_code == 202
    script = serve(app, scripted(call("run_analysis"), answer("A run is already going.")))
    turn = ask(advisor, "Run the analysis", COPILOT).json()
    assert turn["outcome"] == "answered" and turn["pending_interrupt"] is None
    returned = json.loads(str(script.fallback.requests[-1].tool_returns["run_analysis"]))
    assert returned["refusal"] == "run_in_flight"
    assert runs_started(app) == 1  # the single-run rule is unchanged
    gated.set()
    wait_for_outcome(advisor, started.json()["run_id"])


def test_a_run_that_starts_between_the_pause_and_the_approval_is_still_one_run(app, login, seeded, gated):
    advisor = login("advisor")
    paused, script = pause(app, advisor, answer("A run is already going."))
    started = advisor.post(RUNS)
    assert started.status_code == 202
    done = resume(advisor, paused["pending_interrupt"]["interrupt_id"], "approve").json()
    assert done["outcome"] == "answered" and done["cards"] == []
    assert json.loads(str(script.fallback.requests[-1].tool_returns["run_analysis"]))["refusal"] == "run_in_flight"
    assert runs_started(app) == 1
    gated.set()
    wait_for_outcome(advisor, started.json()["run_id"])


def test_the_run_and_the_decision_are_audit_events_naming_the_advisor_and_the_copilot_channel(app, login, seeded):
    advisor = login("advisor")
    paused, _ = pause(app, advisor, answer("Done."))
    interrupt_id = paused["pending_interrupt"]["interrupt_id"]
    resume(advisor, interrupt_id, "approve")
    [(approved, decision)] = audit(app, "assistant.approved")
    assert (approved.actor_name, approved.actor_role) == ("advisor", "advisor")
    assert decision["function"] == "run_analysis" and decision["channel"] == "copilot"
    assert decision["interrupt_id"] == interrupt_id and "recommendation_id" not in decision
    [(started, payload)] = audit(app, "analysis_run_started")
    assert (started.actor_kind, started.actor_name, started.actor_role) == ("user", "advisor", "advisor")
    assert payload["channel"] == "copilot" and payload["portfolios"] == 25
    assert started.id > approved.id  # the decision came first
    assert login("auditor").get("/api/audit/verify").json()["valid"] is True


def test_a_run_started_from_the_button_carries_no_channel(app, login, seeded):
    run_and_wait(login("advisor"))
    [(_, payload)] = audit(app, "analysis_run_started")
    assert "channel" not in payload


@pytest.mark.parametrize("role", ["relationship_manager", "research_analyst", "auditor"])
def test_run_analysis_is_bound_for_advisors_only(app, login, seeded, role):
    script = serve(app, ScriptedModel(answer("Hello.")))
    ask(login(role), "Hello", COPILOT)
    assert "run_analysis" not in {
        t["function"]["name"] if isinstance(t, dict) else t.name for t in script.requests[0].tools
    }
    assert login(role).get(CURRENT).status_code == 403


def test_run_analysis_is_bound_for_advisors(app, login, seeded):
    script = serve(app, ScriptedModel(answer("Hello.")))
    ask(login("advisor"), "Hello", COPILOT)
    assert "run_analysis" in {
        t["function"]["name"] if isinstance(t, dict) else t.name for t in script.requests[0].tools
    }
