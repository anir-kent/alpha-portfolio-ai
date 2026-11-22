"""Seam 2: the engine's sizing of the model's skip / half / full choices, as a pure function (no database, no model)."""

import pytest

from app.config_service import Config
from app.db import InsightRow
from app.research_tilt import Choice, TiltProposal, offered, size_tilts

CFG = Config()
EXPOSURE = {"asset_class": {"equity": 20.0, "bond": 60.0}, "sector": {"Information Technology": 3.0, "Utilities": 1.0}}


def insight(id, subject, direction, confidence, kind="sector") -> InsightRow:
    return InsightRow(id=id, subject_kind=kind, subject=subject, direction=direction, confidence=confidence)


def size(insights, choices, profile="moderate"):
    proposal = TiltProposal(choices=[Choice(insight_id=i, size=s, reason="r") for i, s in choices])
    return size_tilts(
        proposal,
        insights,
        EXPOSURE,
        bound_pp=CFG.tilt_bound_pp[profile],
        confidence_pp=CFG.tilt_confidence_pp,
        cap_multiple=CFG.tilt_total_cap_multiple,
    )


def allowed(entries):
    return {e.subject: e.allowed_pp for e in entries}


@pytest.mark.parametrize(
    "confidence,size_,direction,pp",
    [
        ("low", "full", "positive", 0.5),
        ("medium", "full", "positive", 1.0),
        ("high", "half", "positive", 1.0),
        ("low", "half", "negative", -0.25),
        ("medium", "skip", "positive", 0.0),
    ],
)
def test_size_comes_from_confidence_direction_and_choice(confidence, size_, direction, pp):
    entries, _ = size([insight(1, "Utilities", direction, confidence)], [(1, size_)], profile="aggressive")
    assert entries[0].sized_pp == entries[0].allowed_pp == pp


def test_a_number_in_the_reply_is_ignored():
    proposal = TiltProposal.model_validate({"choices": [{"insight_id": 1, "size": "skip", "tilt_pp": 9.0}]})
    entries, _ = size_tilts(
        proposal,
        [insight(1, "Utilities", "positive", "high")],
        EXPOSURE,
        bound_pp=2.0,
        confidence_pp=CFG.tilt_confidence_pp,
        cap_multiple=2.0,
    )
    assert entries[0].allowed_pp == 0.0


def test_conflicting_insights_on_one_subject_net():
    ins = [insight(1, "Utilities", "positive", "high"), insight(2, "Utilities", "negative", "medium")]
    (entry,), _ = size(ins, [(1, "full"), (2, "full")], profile="aggressive")
    assert (entry.sized_pp, entry.allowed_pp) == (1.0, 1.0)
    assert "conflicting" in entry.reason and entry.insight_ids == [1, 2]


@pytest.mark.parametrize(
    "profile,bound", [("conservative", 1.0), ("moderate", 1.5), ("growth", 2.0), ("aggressive", 2.5)]
)
def test_each_subject_is_clipped_to_the_risk_profile_bound(profile, bound):
    ins = [insight(i, "Utilities", "positive", "high") for i in (1, 2)]  # 4.0 pp sized
    (entry,), _ = size(ins, [(1, "full"), (2, "full")], profile=profile)
    assert (entry.sized_pp, entry.allowed_pp, entry.clipped) == (4.0, bound, True)
    assert f"{bound:g} pp bound" in entry.reason


def test_the_total_of_all_tilts_is_held_to_the_cap_by_scaling_every_subject():
    ins = [
        insight(1, "Utilities", "positive", "high"),
        insight(2, "Information Technology", "positive", "high"),
        insight(3, "equity", "negative", "high", kind="asset_class"),
    ]
    entries, _ = size(ins, [(1, "full"), (2, "full"), (3, "full")], profile="conservative")  # 1.0 each, cap 2.0
    out = allowed(entries)
    assert sum(abs(v) for v in out.values()) <= 2.0 + 1e-9 and sum(abs(v) for v in out.values()) > 1.95
    assert out["equity"] < 0 < out["Utilities"] and all(e.clipped for e in entries)
    assert all("cap" in e.reason for e in entries)


def test_a_neutral_insight_never_tilts_and_is_recorded_as_a_neutral_view():
    (entry,), _ = size([insight(1, "Utilities", "neutral", "high")], [(1, "full")])
    assert (entry.sized_pp, entry.allowed_pp, entry.neutral, entry.clipped) == (0.0, 0.0, True, False)
    assert "neutral view" in entry.reason and "conflict" not in entry.reason


def test_a_choice_for_an_insight_not_offered_is_dropped():
    entries, dropped = size([insight(1, "Utilities", "positive", "low")], [(1, "full"), (7, "full"), (1, "half")])
    assert allowed(entries) == {"Utilities": 0.5}
    assert [d["insight_id"] for d in dropped] == [7, 1]


def test_only_insights_on_held_subjects_are_offered():
    ins = [insight(1, "Utilities", "positive", "low"), insight(2, "Energy", "positive", "low")]
    assert [i.id for i in offered(ins, EXPOSURE)] == [1]
