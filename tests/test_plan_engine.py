"""Seam 2: the plan engine's evaluation as a pure function (no database, no model, nothing written).

One Portfolio of about $1M in a taxable account T and a tax-advantaged account A: 75% equity (SPY in T, three Tax Lots:
two long-term, one short-term and the costliest), 19% bonds (AGG) and 6% cash (SGOV) against a moderate 55/35/10 target,
so equity is in breach and the default plan sells SPY and buys bonds and cash.
"""

import copy
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from app.config_service import Config
from app.db import InsightRow
from app.market_data import MarketData
from app.plan_engine import Choices, PlanInputs, evaluate, with_required_deferrals
from app.research_tilt import Choice

DATA = Path(__file__).resolve().parent.parent / "data"
MARKET = MarketData.load(DATA / "market_snapshot.json", DATA / "fund_lookthrough.json")
AS_OF = date(2026, 6, 30)
TAX = {"T": "taxable", "A": "tax_advantaged"}
TARGETS = {"equity": 0.55, "bond": 0.35, "cash": 0.10}
SPY_LOTS = [
    {"acquired": "2023-01-10", "quantity": 400, "cost_per_unit": 400.0},  # long-term, gain 352 a unit
    {"acquired": "2026-03-01", "quantity": 300, "cost_per_unit": 700.0},  # short-term, gain 52 a unit, highest cost
    {"acquired": "2024-05-01", "quantity": 300, "cost_per_unit": 650.0},  # long-term, gain 102 a unit
]


def holding(symbol, account, lots):
    inst = MARKET.instrument(symbol)
    quantity = sum(x["quantity"] for x in lots)
    return {
        "symbol": symbol,
        "name": inst.name,
        "asset_class": inst.asset_class,
        "kind": inst.kind,
        "account_id": account,
        "tax_status": TAX[account],
        "quantity": quantity,
        "price": inst.price,
        "market_value": quantity * inst.price,
        "cost_basis_per_unit": sum(x["quantity"] * x["cost_per_unit"] for x in lots) / quantity,
        "lots": copy.deepcopy(lots),
    }


def lot(quantity, cost=90.0, acquired="2024-01-01"):
    return [{"acquired": acquired, "quantity": quantity, "cost_per_unit": cost}]


ROWS = [holding("SPY", "T", SPY_LOTS), holding("AGG", "A", lot(2000)), holding("SGOV", "A", lot(560, 100.0))]


def insight(id, subject, direction, confidence, kind="asset_class"):
    return InsightRow(id=id, subject_kind=kind, subject=subject, direction=direction, confidence=confidence)


def inputs(rows=ROWS, targets=TARGETS, insights=(), **config) -> PlanInputs:
    cfg = Config(**config)
    return PlanInputs("C1", "moderate", 15, 5.0, rows, targets, [], TAX, cfg, MARKET, AS_OF, insights)


def by_symbol(ev, side):
    return {x.symbol: x for x in ev.lines if x.side == side}


def line(ev, symbol):
    return next(x for x in ev.priced.trade_lines if x["symbol"] == symbol)


def legs(trade_line, kind):
    return [r for r in trade_line.reasons if r.kind == kind]


def net(trade_line):
    return sum(r.quantity if r.side == trade_line.side else -r.quantity for r in trade_line.reasons)


# --- the defaults, and what the evaluation returns -------------------------------------------------------------------


def test_the_default_evaluation_returns_every_output_and_writes_nothing():
    before = copy.deepcopy(ROWS)
    ev = evaluate(inputs())
    assert before == ROWS  # the Holdings and their lots are untouched
    assert set(by_symbol(ev, "sell")) == {"SPY"} and set(by_symbol(ev, "buy")) == {"AGG", "SGOV"}
    assert ev.validation_errors == [] and ev.tilt_entries == [] and ev.tilted_target is None
    p = ev.priced
    assert p.turnover_pct == pytest.approx(20.2, abs=0.3)
    assert [r.rule_id for r in p.suitability] == [f"SR-0{n}" for n in range(1, 8)]
    assert {d["asset_class"]: d["status"] for d in ev.drift_vs_target.classes and p.post_trade_drift} == {
        "bond": "ok",
        "cash": "ok",
        "equity": "ok",
    }
    assert ev.drift_vs_target.classes[2].status == "breach"  # equity, before the trades
    assert ev.approval is not None and ev.approval.high_impact  # a 20% turnover goes to the committee
    assert p.realised_short_gain == pytest.approx(sum(x["realised_short_gain"] for x in p.trade_lines))
    for tl in ev.lines:
        assert net(tl) == tl.quantity and tl.reasons


def test_evaluating_twice_gives_the_same_plan():
    assert evaluate(inputs()).priced.trade_lines == evaluate(inputs()).priced.trade_lines


def test_inside_the_bands_there_is_nothing_to_do():
    rows = [holding("SPY", "T", lot(731)), holding("AGG", "A", lot(3638)), holding("SGOV", "A", lot(995, 100.0))]
    assert evaluate(inputs(rows)).lines == []


def test_inside_the_bands_an_allowed_tilt_trades_only_the_tilt_and_leaves_the_drift_inside_the_bands_alone():
    rows = [holding("SPY", "T", lot(740)), holding("AGG", "A", lot(3638)), holding("SGOV", "A", lot(985, 100.0))]
    ins = [insight(1, "equity", "positive", "medium")]  # 1.0 pp of about $1M, drifted slightly off target
    ev = evaluate(inputs(rows, insights=ins), Choices(tilts=(Choice(insight_id=1, size="full", reason="r"),)))
    buys, sells = by_symbol(ev, "buy"), by_symbol(ev, "sell")
    total = sum(r["market_value"] for r in rows)
    assert list(buys) == ["SPY"] and set(sells) <= {"AGG", "SGOV"}  # the other classes absorb the tilt
    assert buys["SPY"].quantity * MARKET.instrument("SPY").price == pytest.approx(0.01 * total, rel=0.05)
    assert {r.kind for x in ev.lines for r in x.reasons} == {"tilt"}  # no rebalance leg: the in-band drift is untouched
    assert not ev.validation_errors


# --- lot methods ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("method,short", [("hifo", True), ("fifo", False), ("long_term_first", False)])
def test_the_lot_method_of_a_sell_decides_its_realised_gain_split(method, short):
    ev = evaluate(inputs(), Choices(lot_method={("T", "SPY"): method}))
    spy = line(ev, "SPY")
    assert (spy["realised_short_gain"] > 0) is short and (spy["realised_long_gain"] > 0) is (not short)
    assert ev.validation_errors == []


def test_the_default_lot_method_is_the_configured_one_and_a_choice_overrides_it():
    default = line(evaluate(inputs(default_lot_method="fifo")), "SPY")
    assert default["realised_short_gain"] == 0 and default["realised_long_gain"] > 0
    chosen = line(evaluate(inputs(default_lot_method="fifo"), Choices(lot_method={("T", "SPY"): "hifo"})), "SPY")
    assert chosen["realised_short_gain"] > 0


def test_a_lot_method_for_something_that_is_not_a_sell_is_an_error():
    ev = evaluate(inputs(), Choices(lot_method={("A", "AGG"): "fifo"}))
    assert any("Lot method for AGG" in e for e in ev.validation_errors)


# --- defer: the short-term-gain switch and budget ------------------------------------------------------------------------


def test_short_term_gain_is_allowed_by_default_and_realised_by_a_hifo_sell():
    ev = evaluate(inputs())
    assert line(ev, "SPY")["realised_short_gain"] > 0 and ev.short_term_excess == []


def test_with_short_term_gains_not_allowed_the_undeferred_sell_is_an_error_naming_the_sell():
    ev = evaluate(inputs(allow_short_term_gains=False))
    assert ev.short_term_excess == [("T", "SPY")]
    assert any("SPY in T realises short-term gain" in e and "defer" in e for e in ev.validation_errors)


def test_deferring_drops_a_sell_whose_first_lot_is_short_term_when_gains_are_not_allowed():
    ev = evaluate(inputs(allow_short_term_gains=False), Choices(defer=frozenset({("T", "SPY")})))
    assert "SPY" not in by_symbol(ev, "sell") and ev.validation_errors == []
    (d,) = ev.deferred
    assert (d["symbol"], d["kept"]) == ("SPY", 0) and d["deferred"] > 0
    assert ev.priced.realised_short_gain == 0


def test_deferring_with_long_term_first_keeps_the_sell_and_it_realises_no_short_term_gain():
    choices = Choices(defer=frozenset({("T", "SPY")}), lot_method={("T", "SPY"): "long_term_first"})
    ev = evaluate(inputs(allow_short_term_gains=False), choices)
    spy = line(ev, "SPY")
    assert spy["realised_short_gain"] == 0 and spy["realised_long_gain"] > 0
    assert ev.deferred == [] and ev.validation_errors == []  # the long-term lots covered it: nothing to defer


def test_deferring_against_the_budget_shortens_the_sell_to_what_the_budget_allows():
    full = evaluate(inputs()).lines
    sell_qty = next(x.quantity for x in full if x.symbol == "SPY")
    ev = evaluate(inputs(short_term_gain_budget=5000.0), Choices(defer=frozenset({("T", "SPY")})))
    spy = by_symbol(ev, "sell")["SPY"]
    assert spy.quantity == int(5000 / (MARKET.instrument("SPY").price - 700)) and spy.quantity < sell_qty
    assert 0 < ev.priced.realised_short_gain <= 5000.0 and ev.validation_errors == []
    (tax_leg,) = legs(spy, "tax_choice")
    assert (tax_leg.side, tax_leg.quantity) == ("buy", sell_qty - spy.quantity) and net(spy) == spy.quantity
    (d,) = ev.deferred
    assert (d["kept"], d["deferred"]) == (spy.quantity, sell_qty - spy.quantity)


def test_over_budget_without_a_defer_is_an_error_and_a_sell_that_fits_is_left_alone():
    assert any("over budget" in e for e in evaluate(inputs(short_term_gain_budget=5000.0)).validation_errors)
    roomy = evaluate(inputs(short_term_gain_budget=1e6), Choices(defer=frozenset({("T", "SPY")})))
    assert roomy.deferred == [] and roomy.validation_errors == []
    assert by_symbol(roomy, "sell")["SPY"].quantity == by_symbol(evaluate(inputs()), "sell")["SPY"].quantity


def test_the_rule_based_path_defers_whatever_the_policy_requires():
    ev, choices = with_required_deferrals(inputs(allow_short_term_gains=False), Choices())
    assert choices.defer == {("T", "SPY")} and ev.validation_errors == [] and ev.priced.realised_short_gain == 0
    same, unchanged = with_required_deferrals(inputs(), Choices())
    assert unchanged == Choices() and same.deferred == []


def test_a_sell_in_a_tax_advantaged_account_has_no_taxable_gain_to_defer():
    rows = [holding("SPY", "A", SPY_LOTS), holding("AGG", "T", lot(2000)), holding("SGOV", "T", lot(560, 100.0))]
    ev = evaluate(inputs(rows, allow_short_term_gains=False), Choices(defer=frozenset({("A", "SPY")})))
    assert by_symbol(ev, "sell")["SPY"].quantity > 0 and ev.deferred == [] and ev.validation_errors == []


# --- destination: full or partial ----------------------------------------------------------------------------------------


def test_full_destination_returns_each_class_to_its_target():
    drift = {d["asset_class"]: d["drift_pp"] for d in evaluate(inputs()).priced.post_trade_drift}
    assert all(v < 0.5 for v in drift.values())


def test_partial_destination_stops_within_half_the_warn_threshold_of_the_target():
    ev = evaluate(inputs(), Choices(destination={"equity": "partial"}))
    drift = {d["asset_class"]: d["signed_pp"] for d in ev.priced.post_trade_drift}
    half = Config().tolerance_bands["moderate"].warn / 2  # 1.5 pp
    assert drift["equity"] == pytest.approx(half, abs=0.3)
    full = evaluate(inputs())
    assert ev.priced.turnover_pct < full.priced.turnover_pct
    sold = by_symbol(ev, "sell")["SPY"].quantity
    assert sold < by_symbol(full, "sell")["SPY"].quantity
    bought = sum(x.quantity * MARKET.instrument(x.symbol).price for x in ev.lines if x.side == "buy")
    assert bought <= sold * MARKET.instrument("SPY").price  # the buys are funded by the sells


def test_the_partial_share_is_a_setting():
    wide = evaluate(inputs(partial_destination_fraction=1.0), Choices(destination={"equity": "partial"}))
    drift = {d["asset_class"]: d["signed_pp"] for d in wide.priced.post_trade_drift}
    assert drift["equity"] == pytest.approx(3.0, abs=0.3)  # the moderate warn threshold


def test_a_class_already_within_the_gap_does_not_trade_when_partial():
    # equity 5.5 pp over (a breach), bonds only 1.1 pp under: inside the 3 pp gap, so a partial bond destination holds still
    near = [holding("SPY", "T", lot(804)), holding("AGG", "A", lot(3525)), holding("SGOV", "A", lot(558, 100.0))]
    ev = evaluate(inputs(near, partial_destination_fraction=1.0), Choices(destination={"bond": "partial"}))
    assert "AGG" not in {x.symbol for x in ev.lines if x.side == "buy"}  # within the 3 pp gap: no move


def test_a_destination_for_a_class_the_portfolio_does_not_have_is_an_error():
    ev = evaluate(inputs(), Choices(destination={"commodities": "partial"}))
    assert any("commodities" in e for e in ev.validation_errors)


# --- minimum trade amount and skip -------------------------------------------------------------------------------------


def test_a_line_below_the_minimum_trade_amount_is_skipped_by_default():
    base = evaluate(inputs())
    smallest = min(base.priced.trade_lines, key=lambda x: x["amount"])
    ev = evaluate(inputs(min_trade_amount=smallest["amount"] + 1))
    assert smallest["symbol"] not in {x.symbol for x in ev.lines}
    assert [(s["symbol"], s["cause"]) for s in ev.skipped] == [(smallest["symbol"], "below the minimum trade amount")]


def test_the_agent_may_keep_a_line_below_the_minimum_and_may_skip_only_such_lines():
    base = evaluate(inputs())
    smallest = min(base.priced.trade_lines, key=lambda x: x["amount"])
    key = (smallest["account_id"], smallest["symbol"])
    cfg = {"min_trade_amount": smallest["amount"] + 1}
    kept = evaluate(inputs(**cfg), Choices(skip=frozenset()))
    assert smallest["symbol"] in {x.symbol for x in kept.lines} and kept.skipped == []
    explicit = evaluate(inputs(**cfg), Choices(skip=frozenset({key})))
    assert smallest["symbol"] not in {x.symbol for x in explicit.lines}
    other = next(x for x in base.priced.trade_lines if x["symbol"] != smallest["symbol"])
    bad = evaluate(inputs(**cfg), Choices(skip=frozenset({(other["account_id"], other["symbol"])})))
    assert any("not a Trade Line below the minimum" in e for e in bad.validation_errors)


def test_the_default_minimum_is_a_thousand_dollars_and_replaces_the_class_level_de_minimis():
    assert Config().min_trade_amount == 1000.0
    rows = [holding("SPY", "T", lot(731)), holding("AGG", "A", lot(1800)), holding("SGOV", "A", lot(995, 100.0))]
    ev = evaluate(inputs(rows, targets={"equity": 0.5, "bond": 0.4, "cash": 0.1}))
    assert all(x["amount"] >= 1000 for x in ev.priced.trade_lines)  # nothing under the minimum is traded


# --- account placement and asset location ------------------------------------------------------------------------------


def test_buys_are_placed_by_tax_status_bonds_to_tax_advantaged_and_equity_to_taxable():
    rows = [holding("SPY", "A", lot(400)), holding("AGG", "T", lot(1000)), holding("SGOV", "T", lot(560, 100.0))]
    ev = evaluate(inputs(rows, targets={"equity": 0.75, "bond": 0.2, "cash": 0.05}))
    buys = by_symbol(ev, "buy")
    assert buys["SPY"].account_id == "T" and all(p["as_preferred"] for p in ev.placement)
    bond_rows = [holding("SPY", "T", lot(900)), holding("AGG", "T", lot(500)), holding("SGOV", "A", lot(500, 100.0))]
    ev = evaluate(inputs(bond_rows, targets={"equity": 0.55, "bond": 0.35, "cash": 0.10}))
    assert by_symbol(ev, "buy")["AGG"].account_id == "A"  # held in T, but a bond belongs in the tax-advantaged account


def test_an_account_choice_moves_the_buy_and_the_evaluation_reports_the_asset_location_cost():
    ev = evaluate(inputs(), Choices(buy_account={"AGG": "T"}))
    assert by_symbol(ev, "buy")["AGG"].account_id == "T"
    agg = next(p for p in ev.placement if p["symbol"] == "AGG")
    assert (agg["tax_status"], agg["preferred_status"], agg["as_preferred"]) == ("taxable", "tax_advantaged", False)
    assert ev.validation_errors == []


def test_an_account_choice_for_an_unknown_account_or_an_unbought_symbol_is_an_error():
    ev = evaluate(inputs(), Choices(buy_account={"AGG": "Z", "SPY": "A"}))
    assert any("Account Z for AGG" in e for e in ev.validation_errors)
    assert any("SPY" in e and "not bought" in e for e in ev.validation_errors)


# --- cost ---------------------------------------------------------------------------------------------------------------


def test_cost_per_line_and_in_total_comes_from_bps_by_instrument_kind():
    ev = evaluate(inputs())
    bps = {"fund": 2.0, "equity": 5.0, "cash": 0.0}
    for x in ev.priced.trade_lines:
        kind = MARKET.instrument(x["symbol"]).kind
        assert x["cost"] == pytest.approx(x["amount"] * bps[kind] / 10_000, abs=0.01)
    assert ev.priced.total_cost == pytest.approx(sum(x["cost"] for x in ev.priced.trade_lines))
    assert line(ev, "SGOV")["cost"] == 0.0 and line(ev, "SPY")["cost"] > 0  # SPY is a fund: 2 bps


def test_cost_bps_are_settings():
    ev = evaluate(inputs(cost_bps={"equity": 10.0, "fund": 3.0, "cash": 1.0}))
    assert line(ev, "SPY")["cost"] == pytest.approx(line(ev, "SPY")["amount"] * 3 / 10_000, abs=0.01)
    assert line(ev, "SGOV")["cost"] == pytest.approx(line(ev, "SGOV")["amount"] * 1 / 10_000, abs=0.01)
    stock = [
        holding("XOM", "T", lot(5000, 100.0)),
        holding("AGG", "A", lot(2000)),
        holding("SGOV", "A", lot(560, 100.0)),
    ]
    ev = evaluate(inputs(stock, cost_bps={"equity": 10.0, "fund": 3.0, "cash": 1.0}))
    assert line(ev, "XOM")["cost"] == pytest.approx(line(ev, "XOM")["amount"] * 10 / 10_000, abs=0.01)


# --- tilts and the Tilted Target ----------------------------------------------------------------------------------------


def test_an_asset_class_tilt_moves_the_tilted_target_and_the_others_absorb_it_pro_rata():
    ins = [insight(1, "equity", "positive", "medium")]  # full: 1.0 pp, inside the moderate bound of 1.5
    ev = evaluate(inputs(insights=ins), Choices(tilts=(Choice(insight_id=1, size="full", reason="r"),)))
    (entry,) = ev.tilt_entries
    assert (entry.sized_pp, entry.allowed_pp) == (1.0, 1.0)
    t = ev.tilted_target
    assert t is not None and t["equity"] == pytest.approx(0.56)
    assert t["bond"] == pytest.approx(0.35 - 0.01 * 0.35 / 0.45) and t["cash"] == pytest.approx(
        0.10 - 0.01 * 0.10 / 0.45
    )
    assert sum(t.values()) == pytest.approx(1.0)
    drift = {d["asset_class"]: d for d in ev.priced.post_trade_drift}
    assert drift["equity"]["tilted_target_pct"] == 56.0
    assert drift["equity"]["tilted_signed_pp"] == pytest.approx(drift["equity"]["signed_pp"] - 1.0, abs=0.02)


def test_a_tilt_is_clipped_to_the_bound_and_the_class_move_never_passes_it():
    ins = [insight(1, "equity", "negative", "high")]
    ev = evaluate(inputs(insights=ins), Choices(tilts=(Choice(insight_id=1, size="full", reason="r"),)))
    assert ev.tilt_entries[0].allowed_pp == -1.5 and ev.tilt_entries[0].clipped
    assert ev.tilted_target is not None and ev.tilted_target["equity"] == pytest.approx(0.535)


def test_a_choice_for_an_insight_that_was_not_offered_is_dropped_and_reported():
    ev = evaluate(inputs(), Choices(tilts=(Choice(insight_id=9, size="full", reason="r"),)))
    assert ev.tilt_entries == [] and ev.tilted_target is None
    assert any("Insight 9" in e for e in ev.validation_errors)


def test_a_tilt_that_cannot_buy_does_not_move_the_target():
    ins = [insight(1, "equity", "positive", "high")]
    restricted = replace(inputs(insights=ins), restrictions=[("instrument", "SPY")])
    ev = evaluate(restricted, Choices(tilts=(Choice(insight_id=1, size="full", reason="r"),)))
    assert ev.tilted_target is None and "equity" in ev.blocked


def test_the_tilt_legs_stay_on_the_lines_they_moved():
    ins = [insight(1, "bond", "positive", "high")]
    ev = evaluate(inputs(insights=ins), Choices(tilts=(Choice(insight_id=1, size="half", reason="r"),)))
    agg = by_symbol(ev, "buy")["AGG"]
    assert {r.kind for r in agg.reasons} >= {"rebalance", "tilt"} and net(agg) == agg.quantity


def test_the_rule_based_path_also_keeps_the_plan_inside_the_short_term_gain_budget():
    ev, choices = with_required_deferrals(inputs(short_term_gain_budget=5000.0), Choices())
    assert choices.defer == {("T", "SPY")} and ev.validation_errors == []
    assert 0 < ev.priced.realised_short_gain <= 5000.0


def test_a_chosen_lot_method_and_a_chosen_buy_account_are_tax_choice_legs_on_their_lines():
    choices = Choices(lot_method={("T", "SPY"): "fifo"}, buy_account={"AGG": "T"})
    ev = evaluate(inputs(), choices)
    (sell_leg,) = legs(by_symbol(ev, "sell")["SPY"], "tax_choice")
    assert (sell_leg.choice, sell_leg.side, sell_leg.subject) == ("lot_method:fifo", "sell", "equity")
    bought = [x for x in ev.lines if x.side == "buy" and x.symbol == "AGG"]
    assert [x.account_id for x in bought] == ["T"] and [r.choice for r in legs(bought[0], "tax_choice")] == [
        "account:T"
    ]
    assert not legs(evaluate(inputs()).lines[0], "tax_choice")  # the defaults add no tax-choice leg
