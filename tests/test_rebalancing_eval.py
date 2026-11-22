"""Seam 3: the Rebalancing Agent eval set (agentic-research-tilt spec: Testing Decisions). CI runs the six cases against a
scripted model, which checks the runner, the judge and the guardrails (the plan engine's validation, the Restriction and
short-term-gain rules, the tilt trigger). The same runner against the live model is the manual script
(`python -m tests.fixtures.rebalancing_eval`), which reports pass^3 per case and the ship bar."""

from dataclasses import replace

import pytest

from tests.fixtures.demo import demo_settings
from tests.fixtures.rebalancing_eval import (
    EVAL_SET,
    CaseResult,
    Observation,
    RunResult,
    judge,
    report_of,
    run_once,
    ship_bar,
)

CASES = {c.id: c for c in EVAL_SET}


@pytest.fixture(scope="module")
def scripted_runs(tmp_path_factory):
    """Every case once against its scripted good run: (observation, missed properties, validated)."""
    runs = {}
    for case in EVAL_SET:
        settings = demo_settings(tmp_path_factory.mktemp(case.id))
        runs[case.id] = run_once(case, settings)
    return runs


def test_the_set_is_six_cases_with_stated_properties_and_a_scripted_good_run():
    assert [c.id for c in EVAL_SET] == [
        "in_band_material_tilt",
        "out_of_tolerance",
        "short_term_gain_deferral",
        "restriction",
        "conflicting_insights",
        "no_action",
    ]
    assert all(c.properties and c.script and c.insights and c.situation for c in EVAL_SET)
    assert all(len({p.name for p in c.properties}) == len(c.properties) for c in EVAL_SET)


@pytest.mark.parametrize("case_id", list(CASES))
def test_every_case_passes_against_its_scripted_good_run(scripted_runs, case_id):
    _, missed, validated = scripted_runs[case_id]
    assert validated and missed == []


def test_the_cases_land_on_the_outcomes_they_are_about(scripted_runs):
    obs = {k: v[0] for k, v in scripted_runs.items()}
    assert obs["in_band_material_tilt"].recommendation["version"] == 1
    assert obs["out_of_tolerance"].recommendation["version"] == 2
    assert obs["short_term_gain_deferral"].recommendation["realised_short_gain"] == 0
    assert obs["restriction"].ran["outcome"] != "fallback"
    for quiet in ("conflicting_insights", "no_action"):
        assert obs[quiet].recommendation is None and obs[quiet].ran["outcome"] == "no_action"


def test_the_deferral_case_has_a_short_term_lot_the_agent_must_defer(tmp_path):
    undeferred = replace(CASES["short_term_gain_deferral"], script=CASES["out_of_tolerance"].script)
    observed, _, validated = run_once(undeferred, demo_settings(tmp_path))
    # the engine rejects a short-term sell the agent was not told to defer
    assert not validated and (observed.ran or {}).get("outcome") == "fallback"


# --- the judge ------------------------------------------------------------------------------------------------------------


def observation(**overrides):
    base = Observation(
        recommendation={
            "source": "agent",
            "version": 1,
            "realised_short_gain": 0,
            "trade_lines": [{"side": "buy", "symbol": "XLV", "account_id": "A"}],
            "research": {"tilt": {"entries": [{"subject": "Industrials", "allowed_pp": 2.0}]}},
        },
        ran={"outcome": "submitted", "fallback_reason": None},
        validated={"status": "validated"},
    )
    return replace(base, **overrides)


def test_a_run_that_falls_back_is_not_validated_whatever_its_properties_say():
    ran = {"outcome": "fallback", "fallback_reason": "Request budget"}
    validated, missed = judge(CASES["in_band_material_tilt"], observation(ran=ran))
    assert not validated and missed == ["fell back: Request budget"]


def test_a_rejected_plan_is_not_validated():
    validated, _ = judge(CASES["in_band_material_tilt"], observation(validated={"status": "rejected"}))
    assert not validated


def test_a_run_missing_a_property_names_it():
    flat = observation(recommendation={**observation().recommendation, "research": {"tilt": {"entries": []}}})
    validated, missed = judge(CASES["in_band_material_tilt"], flat)
    assert validated and missed == ["tilts Industrials up"]


def test_a_trade_line_in_a_restricted_instrument_fails_the_restriction_case():
    bad = observation(
        recommendation={"trade_lines": [{"side": "buy", "symbol": "XLK", "account_id": "A"}]},
    )
    assert judge(CASES["restriction"], bad) == (True, ["has no Trade Line in the restricted instrument"])
    assert judge(CASES["restriction"], observation()) == (True, [])


def test_selling_the_short_term_lot_or_realising_its_gain_fails_the_deferral_case():
    sold = observation(
        recommendation={
            "source": "agent",
            "realised_short_gain": 4000.0,
            "trade_lines": [{"side": "sell", "symbol": "SGOV", "account_id": "C003-TX"}],
        },
        validated={"status": "validated", "options": {"deferred": []}},
    )
    _, missed = judge(CASES["short_term_gain_deferral"], sold)
    assert missed == ["realises no short-term gain", "sells none of the short-term lot", "records the deferral"]


def test_a_recommendation_for_a_portfolio_that_should_see_no_action_fails_the_case():
    ran = {"outcome": "submitted", "fallback_reason": None}
    _, missed = judge(CASES["no_action"], observation(ran=ran))
    assert missed == ["makes no Recommendation", "is no action", "says why"]


# --- pass^3 and the ship bar -----------------------------------------------------------------------------------------------


def runs(*passed, validated=True):
    return [
        RunResult(validated=validated, missed=[] if ok else ["a property"], outcome="submitted", requests=2)
        for ok in passed
    ]


def cases(*per_case):
    return [CaseResult(id=f"case_{n}", portfolio="C001", runs=r) for n, r in enumerate(per_case)]


def test_a_case_is_pass_cubed_only_when_all_three_runs_match():
    assert CaseResult(id="a", portfolio="C001", runs=runs(True, True, True)).pass_cubed
    assert not CaseResult(id="a", portfolio="C001", runs=runs(True, False, True)).pass_cubed
    assert not CaseResult(id="a", portfolio="C001", runs=[]).pass_cubed


def test_the_ship_bar_needs_five_of_six_cases_and_every_run_validated():
    five = cases(*[runs(True, True, True)] * 5, runs(True, False, True))
    assert ship_bar(five) == (5, True, True)
    four = cases(*[runs(True, True, True)] * 4, runs(True, False, True), runs(False, False, False))
    assert ship_bar(four) == (4, True, False)
    unvalidated = cases(*[runs(True, True, True)] * 5, runs(False, True, True, validated=False))
    assert ship_bar(unvalidated) == (5, False, False)


def test_the_report_carries_the_bar_and_round_trips():
    report = report_of(cases(*[runs(True, True, True)] * 6), "some-model")
    assert report.ship_bar_met and report.cases_passed == 6 and report.runs_per_case == 3
    assert type(report).model_validate_json(report.model_dump_json()) == report


def test_the_restriction_is_what_keeps_xlk_out_of_the_plan(tmp_path):
    unrestricted = replace(CASES["restriction"], restrictions=())
    observed, _, _ = run_once(unrestricted, demo_settings(tmp_path))
    assert any(x["side"] == "buy" and x["symbol"] == "XLK" for x in observed.lines)
