"""Tax Lots: one acquisition of an Instrument inside a Holding (date, quantity, cost per unit).

Pure. A Holding's quantity is the sum of its lots and its cost basis their quantity-weighted average. Selling consumes
lots by a lot method and reports the realised gain split by holding period: long-term when the lot was held for more
than one year at the run's as-of date, short-term otherwise.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, TypedDict

LotMethod = Literal["hifo", "fifo", "long_term_first"]
LOT_METHODS: tuple[LotMethod, ...] = ("hifo", "fifo", "long_term_first")


class Lot(TypedDict):
    acquired: str  # ISO date
    quantity: int
    cost_per_unit: float


@dataclass(frozen=True)
class Realised:
    """Gain realised by a sale, net of losses on the lots sold and split by holding period; `gain` counts only the
    lots sold at a gain (losses do not offset), the figure the taxable-gain Suitability Rule uses."""

    short: float = 0.0
    long: float = 0.0
    gain: float = 0.0


def is_long_term(acquired: str, as_of: date) -> bool:
    """Held for more than one year at `as_of`; exactly one year is still short-term."""
    d = date.fromisoformat(acquired)
    try:
        anniversary = d.replace(year=d.year + 1)
    except ValueError:  # acquired on 29 February: the anniversary is 1 March
        anniversary = date(d.year + 1, 3, 1)
    return as_of > anniversary


def average_cost(lots: Sequence[Lot]) -> float:
    quantity = sum(x["quantity"] for x in lots)
    return sum(x["quantity"] * x["cost_per_unit"] for x in lots) / quantity if quantity else 0.0


def _order(lots: Sequence[Lot], method: LotMethod, as_of: date) -> list[Lot]:
    """The lots in the order the method sells them."""
    if method == "fifo":
        return sorted(lots, key=lambda x: x["acquired"])
    by_cost = lambda x: (-x["cost_per_unit"], x["acquired"])  # noqa: E731  (highest cost first, oldest on a tie)
    if method == "hifo":
        return sorted(lots, key=by_cost)
    return sorted(lots, key=lambda x: (not is_long_term(x["acquired"], as_of), *by_cost(x)))


def sell(
    lots: Sequence[Lot], quantity: int, method: LotMethod, price: float, as_of: date
) -> tuple[list[Lot], Realised]:
    """The lots left after selling `quantity` units at `price` by `method` (oldest first), and the realised gain."""
    if quantity > sum(x["quantity"] for x in lots):
        raise ValueError(f"Cannot sell {quantity}: more than held ({sum(x['quantity'] for x in lots)})")
    remaining, short, long, gain = quantity, 0.0, 0.0, 0.0
    taken: dict[int, int] = {}
    for x in _order(lots, method, as_of):
        n = min(remaining, x["quantity"])
        if n <= 0:
            continue
        taken[id(x)] = n
        g = n * (price - x["cost_per_unit"])
        gain += max(0.0, g)
        if is_long_term(x["acquired"], as_of):
            long += g
        else:
            short += g
        remaining -= n
    left: list[Lot] = [
        {
            "acquired": x["acquired"],
            "quantity": x["quantity"] - taken.get(id(x), 0),
            "cost_per_unit": x["cost_per_unit"],
        }
        for x in sorted(lots, key=lambda x: x["acquired"])
    ]
    return [x for x in left if x["quantity"] > 0], Realised(short, long, gain)


def units_within_short_gain(
    lots: Sequence[Lot], quantity: int, method: LotMethod, price: float, as_of: date, cap: float
) -> int:
    """How many of the `quantity` units a sell can take, in the method's lot order, before the net short-term gain it
    realises passes `cap`. The sell stops at the first unit that would pass it: it is shortened, not reordered."""
    taken, remaining_cap = 0, cap
    for x in _order(lots, method, as_of):
        n = min(quantity - taken, x["quantity"])
        if n <= 0:
            break
        gain = price - x["cost_per_unit"]
        if is_long_term(x["acquired"], as_of) or gain <= 0:  # no short-term gain: the lot fits whole
            taken += n
            remaining_cap -= 0 if is_long_term(x["acquired"], as_of) else n * gain
            continue
        fits = min(n, int(remaining_cap / gain + 1e-9))
        taken += fits
        if fits < n:
            break
        remaining_cap -= n * gain
    return taken
