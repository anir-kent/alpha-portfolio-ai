"""Seam 2: Tax Lot consumption as a pure function (lot methods, gain split, the holding-period boundary)."""

from datetime import date

import pytest

from app.tax_lots import Lot, Realised, average_cost, is_long_term, sell

AS_OF = date(2026, 6, 30)
PRICE = 100.0


def lot(acquired: str, quantity: int, cost: float) -> Lot:
    return {"acquired": acquired, "quantity": quantity, "cost_per_unit": cost}


# short-term: acquired within the year; long-term: more than a year before as-of
MIXED = [
    lot("2023-01-10", 10, 40.0),  # long-term, low cost
    lot("2024-03-01", 10, 90.0),  # long-term, high cost
    lot("2025-12-01", 10, 95.0),  # short-term, highest cost
    lot("2026-02-01", 10, 60.0),  # short-term, low cost
]


def test_holding_period_boundary_more_than_one_year_is_long_term():
    assert not is_long_term("2025-06-30", AS_OF)  # exactly one year: still short-term
    assert is_long_term("2025-06-29", AS_OF)  # one year and a day
    assert not is_long_term("2025-07-01", AS_OF)
    assert not is_long_term("2024-02-29", date(2025, 3, 1))  # leap-day acquisition: the anniversary is 1 March
    assert is_long_term("2024-02-29", date(2025, 3, 2))


def test_hifo_sells_the_highest_cost_lots_first_to_minimise_gain():
    left, realised = sell(MIXED, 15, "hifo", PRICE, AS_OF)
    # 10 @95 (short-term) then 5 @90 (long-term)
    assert realised.short == pytest.approx(10 * (PRICE - 95))
    assert realised.long == pytest.approx(5 * (PRICE - 90))
    assert [(x["acquired"], x["quantity"]) for x in left] == [
        ("2023-01-10", 10),
        ("2024-03-01", 5),
        ("2026-02-01", 10),
    ]


def test_fifo_sells_the_oldest_lots_first():
    left, realised = sell(MIXED, 15, "fifo", PRICE, AS_OF)
    assert realised.long == pytest.approx(10 * 60 + 5 * 10)  # 10 @40 and 5 @90, both long-term
    assert realised.short == 0
    assert sum(x["quantity"] for x in left) == 25
    assert left[0]["acquired"] == "2024-03-01" and left[0]["quantity"] == 5


def test_long_term_first_sells_long_term_lots_before_any_short_term_lot():
    _, realised = sell(MIXED, 15, "long_term_first", PRICE, AS_OF)
    assert realised.short == 0
    assert realised.long == pytest.approx(10 * 10 + 5 * 60)  # highest cost long-term first: 10 @90, then 5 @40


def test_long_term_first_moves_to_short_term_lots_when_the_long_term_lots_run_out():
    _, realised = sell(MIXED, 25, "long_term_first", PRICE, AS_OF)
    assert realised.long == pytest.approx(10 * 10 + 10 * 60)
    assert realised.short == pytest.approx(5 * (PRICE - 95))


def test_realised_gain_counts_only_gains_in_gain():
    lots = [lot("2023-01-01", 10, 150.0), lot("2023-01-01", 10, 50.0)]
    _, realised = sell(lots, 20, "fifo", PRICE, AS_OF)
    assert realised.long == pytest.approx(10 * -50 + 10 * 50)  # net
    assert realised.gain == pytest.approx(10 * 50)  # losses do not offset


def test_a_partial_lot_keeps_the_rest_and_selling_it_all_leaves_none():
    left, _ = sell([lot("2023-01-01", 10, 50.0)], 4, "hifo", PRICE, AS_OF)
    assert left == [lot("2023-01-01", 6, 50.0)]
    assert sell([lot("2023-01-01", 10, 50.0)], 10, "hifo", PRICE, AS_OF)[0] == []


def test_selling_more_than_held_is_an_error():
    with pytest.raises(ValueError, match="more than held"):
        sell([lot("2023-01-01", 10, 50.0)], 11, "hifo", PRICE, AS_OF)


def test_average_cost_is_quantity_weighted():
    assert average_cost([lot("2023-01-01", 10, 40.0), lot("2024-01-01", 30, 80.0)]) == pytest.approx(70.0)


def test_apply_consumes_lots_on_sells_creates_a_dated_lot_on_buys_and_keeps_quantity_and_basis_in_step():
    from app.market_data import MarketData
    from app.rebalance import TradeLine, apply, apply_with_gains
    from tests.test_market_data import LOOKTHROUGH, SNAPSHOT

    market = MarketData.load(SNAPSHOT, LOOKTHROUGH)
    price = market.instrument("SPY").price
    rows: list[dict] = [
        {
            "symbol": "SPY",
            "name": "SPY",
            "asset_class": "equity",
            "kind": "fund",
            "account_id": "A-TX",
            "tax_status": "taxable",
            "quantity": 20,
            "price": price,
            "market_value": 20 * price,
            "cost_basis_per_unit": 50.0,
            "lots": [lot("2023-01-10", 10, 40.0), lot("2026-02-01", 10, 60.0)],
        }
    ]
    lines = [TradeLine("A-TX", "SPY", "sell", 12), TradeLine("A-TX", "AGG", "buy", 5)]
    post, gains = apply_with_gains(lines, rows, {"A-TX": "taxable"}, market, AS_OF, "hifo")
    spy = next(r for r in post if r["symbol"] == "SPY")
    assert spy["quantity"] == 8 and spy["lots"] == [
        lot("2023-01-10", 8, 40.0)
    ]  # HIFO sold the 60-cost lot, then 2 of 40
    assert spy["cost_basis_per_unit"] == pytest.approx(40.0) and spy["market_value"] == pytest.approx(8 * price)
    agg = next(r for r in post if r["symbol"] == "AGG")
    assert agg["lots"] == [lot("2026-06-30", 5, market.instrument("AGG").price)] and agg["quantity"] == 5
    assert gains[("A-TX", "SPY")].short == pytest.approx(10 * (price - 60.0))
    assert gains[("A-TX", "SPY")].long == pytest.approx(2 * (price - 40.0))
    rows_lots: list = rows[0]["lots"]
    assert rows[0]["quantity"] == 20 and len(rows_lots) == 2  # the input is untouched
    assert apply(lines, rows, {"A-TX": "taxable"}, market, AS_OF, "fifo")  # FIFO runs on the same rows
    _, gains_ta = apply_with_gains(lines[:1], [{**rows[0], "tax_status": "tax_advantaged"}], {}, market, AS_OF, "hifo")
    assert gains_ta[("A-TX", "SPY")] == Realised()  # a sale in a tax-advantaged account realises no taxable gain
