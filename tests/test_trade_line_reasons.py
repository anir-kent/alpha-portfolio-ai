"""Seam 1: Trade Line reasons survive netting, through an Analysis Run over the HTTP API (scripted model, real engine).

Planted C003 (conservative): equity 20% vs 20% target, cash 40% vs 15%, bonds 40% vs 65%, so it is out of tolerance
and rebalances cash into bonds. An equity tilt adds equity buys and lowers the bond target the bonds are bought to.
"""

from app.db import RestrictionRow
from tests.runs import run_and_wait
from tests.test_ai_recommendations import ai, tilt_for  # noqa: F401  (fixture)
from tests.test_portfolio import url
from tests.test_queue import seeded  # noqa: F401  (fixture)

ASSET_CLASS = {"SPY": "equity", "XLV": "equity", "XLP": "equity", "AGG": "bond", "SHY": "bond", "SGOV": "cash"}


def legs(line: dict, kind: str) -> list[dict]:
    return [r for r in line["reasons"] if r["kind"] == kind]


def net_quantity(line: dict) -> int:
    """The line's quantity, rebuilt from its legs: a leg on the other side counts against it."""
    return sum(r["quantity"] if r["side"] == line["side"] else -r["quantity"] for r in line["reasons"])


def by_symbol(rec: dict, side: str) -> dict[str, dict]:
    return {line["symbol"]: line for line in rec["trade_lines"] if line["side"] == side}


def test_a_rebalance_only_line_names_the_asset_class_it_moves_towards_target(login, seeded):  # noqa: F811
    advisor = login("advisor")
    run_and_wait(advisor)
    rec = advisor.get(url("C003")).json()["recommendation"]
    assert rec["trade_lines"]
    for line in rec["trade_lines"]:
        (reason,) = line["reasons"]
        assert reason["kind"] == "rebalance" and reason["subject_kind"] == "asset_class"
        assert reason["subject"] == ASSET_CLASS[line["symbol"]]
        assert (reason["side"], reason["quantity"], reason["insight_ids"]) == (line["side"], line["quantity"], [])


def test_a_tilt_only_line_names_the_subject_and_its_approved_insights(ai):  # noqa: F811
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    equity_buys = [line for line in rec["trade_lines"] if ASSET_CLASS[line["symbol"]] == "equity"]
    assert equity_buys, "equity is at target, so only the tilt buys it"
    for line in equity_buys:
        (reason,) = line["reasons"]
        assert (reason["kind"], reason["subject_kind"], reason["subject"]) == ("tilt", "asset_class", "equity")
        assert (reason["side"], reason["quantity"]) == ("buy", line["quantity"])
        assert reason["insight_ids"] == [ai.ids["equity"]]


def test_a_netted_line_keeps_the_rebalance_leg_and_the_tilt_leg_it_nets(ai):  # noqa: F811
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    for line in (line for line in rec["trade_lines"] if ASSET_CLASS[line["symbol"]] == "bond"):
        (rebalance,) = legs(line, "rebalance")
        (tilt,) = legs(line, "tilt")
        assert (rebalance["subject"], rebalance["side"]) == ("bond", "buy")  # bonds are 40% against a 65% target
        assert (tilt["subject"], tilt["side"], tilt["insight_ids"]) == ("equity", "sell", [ai.ids["equity"]])
        assert rebalance["quantity"] > line["quantity"] > 0 and net_quantity(line) == line["quantity"]


def test_a_sector_switch_netted_against_an_asset_class_buy_keeps_both_tilt_legs(ai):  # noqa: F811
    ai.approve("equity", "Information Technology")
    tilt_for(ai, equity="full", Information_Technology="half")
    rec = ai.run()
    spy = next(line for line in rec["trade_lines"] if line["symbol"] == "SPY")
    sides = {r["subject"]: r["side"] for r in spy["reasons"]}
    assert sides == {"equity": "buy", "Information Technology": "sell"}
    assert net_quantity(spy) == spy["quantity"]
    (xlk,) = by_symbol(rec, "buy")["XLK"]["reasons"]
    assert (xlk["subject_kind"], xlk["subject"], xlk["insight_ids"]) == (
        "sector",
        "Information Technology",
        [ai.ids["Information Technology"]],
    )


def tilt_entry(rec: dict, subject: str) -> dict:
    return next(e for e in rec["research"]["tilt"]["entries"] if e["subject"] == subject)


def tilt_subjects(rec: dict) -> set[str]:
    return {r["subject"] for line in rec["trade_lines"] for r in legs(line, "tilt")}


def test_a_tilt_with_no_fund_to_sell_is_recorded_as_no_trade_and_not_described_as_applied(ai):  # noqa: F811
    ai.approve("Utilities")  # the Report is negative on Utilities; C003 holds Utilities only inside SPY
    tilt_for(ai, Utilities="full")
    rec = ai.run()
    e = tilt_entry(rec, "Utilities")
    assert e["allowed_pp"] == -1.0 and e["traded"] is False
    assert "XLU" in e["no_trade_cause"]
    assert "Utilities" not in tilt_subjects(rec)
    assert "Research Tilt on Utilities (" not in rec["summary"] and "no research tilt applied" in rec["summary"]
    assert "Utilities produced no trade" in rec["summary"]


def test_a_tilt_on_a_restricted_sector_is_recorded_as_no_trade_with_the_restriction(app, ai):  # noqa: F811
    with app.state.session_factory() as db:
        db.add(RestrictionRow(client_id="C003", kind="sector", value="Information Technology"))
        db.commit()
    ai.approve("equity", "Information Technology")
    tilt_for(ai, equity="full", Information_Technology="half")
    rec = ai.run()
    e = tilt_entry(rec, "Information Technology")
    assert e["traded"] is False and "Restriction" in e["no_trade_cause"]
    assert tilt_subjects(rec) == {"equity"} and tilt_entry(rec, "equity")["traded"] is True
    assert "equity (+1.0 pp)" in rec["summary"] and "Information Technology (+1.0 pp)" not in rec["summary"]


def test_every_trade_line_of_a_new_recommendation_has_a_reason(ai):  # noqa: F811
    ai.approve("equity", "Information Technology", "Utilities")
    tilt_for(ai, equity="full", Information_Technology="half", Utilities="full")
    run_and_wait(ai.advisor)
    queue = ai.advisor.get("/api/queue").json()
    recs = [ai.advisor.get(url(item["portfolio_id"])).json()["recommendation"] for item in queue["items"]]
    lines = [line for rec in recs if rec for line in rec["trade_lines"]]
    assert lines and all(line["reasons"] and net_quantity(line) == line["quantity"] for line in lines)


def test_an_asset_class_tilt_with_every_fund_restricted_is_recorded_as_no_trade_with_the_restriction(app, ai):  # noqa: F811
    with app.state.session_factory() as db:
        db.add_all(RestrictionRow(client_id="C003", kind="instrument", value=s) for s in ("SPY", "XLV", "XLP"))
        db.commit()
    ai.approve("equity")
    tilt_for(ai, equity="full")
    rec = ai.run()
    e = tilt_entry(rec, "equity")
    assert e["traded"] is False and "Restriction" in e["no_trade_cause"] and "SPY" in e["no_trade_cause"]
    assert "equity" not in tilt_subjects(rec)
