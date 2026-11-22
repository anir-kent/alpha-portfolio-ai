"""Band-based rebalancing: Trade Lines that return a Portfolio to its Target Allocation (ADR-0001).

Pure and deterministic. A Portfolio is rebalanced only when some Asset Class is outside its Tolerance Band
(drift status "breach"). Then every Asset Class moves to target (a "partial" destination stops once the class is within a
gap of it):
- overweight classes are sold pro rata to the market value of their holdings;
- underweight classes are bought pro rata across the class's existing non-restricted funds (never more of a single
  name), or the class's default fund when there is none, each fund in the account its tax status suits (`_place`).
Quantities are whole units rounded down, so a little drift can remain. Which lines are too small to keep is the plan
engine's call (`app.plan_engine`). Sells consume Tax Lots by a lot method (`apply`), which also reports the realised gain.

Every Trade Line carries its reasons: one leg per cause (a rebalance towards an Asset Class's target, a Research Tilt on
a subject with its Insight ids, or a tax choice that shortened a sell). Netting (`merge`) keeps the legs of every line it
nets, so a rebalance sell partly offset by a tilt buy shows both.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Literal

from app.drift import PortfolioDrift
from app.market_data import Instrument, MarketData
from app.tax_lots import LotMethod, Realised, average_cost, sell

Side = Literal["buy", "sell"]
ReasonKind = Literal["rebalance", "tilt", "tax_choice"]
SubjectKind = Literal["asset_class", "sector"]
DEFAULT_FUND = {"equity": "SPY", "bond": "AGG", "cash": "SGOV"}
_EPS = 1e-9


@dataclass(frozen=True)
class Reason:
    """One leg of a Trade Line: why `quantity` units are bought or sold. A netted line keeps every leg, so a leg can be
    on the other side of the line (a rebalance buy partly offset by a tilt sell)."""

    kind: ReasonKind
    subject_kind: SubjectKind
    subject: str
    side: Side
    quantity: int
    insight_ids: tuple[int, ...] = ()
    choice: str = ""  # a tax choice's option and value: "lot_method:fifo", "account:C003-TA", "defer"

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "subject_kind": self.subject_kind,
            "subject": self.subject,
            "side": self.side,
            "quantity": self.quantity,
            "insight_ids": list(self.insight_ids),
            **({"choice": self.choice} if self.choice else {}),
        }


@dataclass(frozen=True)
class Tilt:
    """An engine-allowed Research Tilt on one subject, with the approved Insights behind it."""

    subject_kind: SubjectKind
    subject: str
    pp: float
    insight_ids: tuple[int, ...]


@dataclass(frozen=True)
class TradeLine:
    account_id: str
    symbol: str
    side: Side
    quantity: int
    reasons: tuple[Reason, ...] = field(default=(), compare=False)


def outside_tolerance(drift: PortfolioDrift) -> bool:
    return any(c.status == "breach" for c in drift.classes)


def plan(
    rows: list[dict],
    targets: dict[str, float],
    restricted: set[str],
    market: MarketData,
    drift: PortfolioDrift,
    tilted_target: dict[str, float] | None = None,
    tilts: Sequence[Tilt] = (),
    *,
    tax: Mapping[str, str] | None = None,
    min_trade: float = 0.0,
    partial_gap: Mapping[str, float] | None = None,
) -> list[TradeLine]:
    """Trade Lines for a Portfolio outside tolerance, or inside its bands with an Asset-Class tilt (then only the tilt
    trades: each class moves by its shift from the Target Allocation, and its drift inside the bands is left alone);
    empty when it is within its Tolerance Bands with no tilt. Each class moves to
    `tilted_target` (`targets` when there is no tilt), or for a class in `partial_gap` stops that fraction of the Portfolio
    short of it (and does not move at all once it is already within the gap). Every line carries its legs: the rebalance
    from actual to `targets`, and one leg per Asset-Class tilt in `tilts` for the move from `targets` to `tilted_target`.
    `tax` is the tax status of every account, for placing buys; `min_trade` (currency) decides when a rebalance leg
    stands alone beside a tilt's."""
    in_band = not outside_tolerance(drift)
    if in_band and not tilts:
        return []
    aim = tilted_target if tilted_target is not None else targets
    accounts = dict(tax) if tax is not None else {r["account_id"]: r["tax_status"] for r in rows}
    total = sum(r["market_value"] for r in rows)
    sells: list[TradeLine] = []
    wanted: list[tuple[str, float, list[dict], list[tuple[_Leg, float]]]] = []  # (class, amount to buy, members, legs)
    for cls in sorted({r["asset_class"] for r in rows} | set(aim)):
        members = [r for r in rows if r["asset_class"] == cls]
        value = sum(r["market_value"] for r in members)
        full = (aim.get(cls, 0.0) - targets.get(cls, 0.0)) * total if in_band else aim.get(cls, 0.0) * total - value
        if abs(full) < total * _EPS:
            continue
        rebalance = 0.0 if in_band else targets.get(cls, 0.0) * total - value
        shares = _leg_shares(cls, full, rebalance, total, tilts, min_trade)
        delta = full
        if cls in (partial_gap or {}):
            gap = partial_gap[cls] * total  # type: ignore[index]
            delta = full - math.copysign(gap, full) if abs(full) > gap else 0.0
        if delta < 0:
            for r in members:
                amount = -delta * r["market_value"] / value
                qty = min(r["quantity"], int(amount / r["price"] + _EPS))
                if qty > 0:
                    sells.append(TradeLine(r["account_id"], r["symbol"], "sell", qty, _legs("sell", qty, shares)))
        elif delta > 0:
            wanted.append((cls, delta, members, shares))
    # a partial destination can leave the sells short of the buys: buy only what the sells fund
    proceeds = sum(x.quantity * market.instrument(x.symbol).price for x in sells)
    needed = sum(amount for _, amount, _, _ in wanted)
    funded = min(1.0, proceeds / needed) if partial_gap and needed else 1.0
    buys: list[TradeLine] = []
    for cls, amount, members, shares in wanted:
        buys += [
            replace(line, reasons=_legs("buy", line.quantity, shares))
            for line in _buys(cls, amount * funded, members, restricted, rows, market, accounts)
        ]
    key = lambda line: (line.symbol, line.account_id)  # noqa: E731
    return sorted(sells, key=key) + sorted(buys, key=key)


_Leg = tuple[ReasonKind, SubjectKind, str, tuple[int, ...]]  # a Reason without its side and quantity


def _reason(leg: _Leg, signed_quantity: int, side: Side = "buy") -> Reason:
    """The leg as a Reason: on `side` for a positive quantity, on the other side for a negative one."""
    kind, subject_kind, subject, ids = leg
    return Reason(kind, subject_kind, subject, side if signed_quantity > 0 else _OTHER[side], abs(signed_quantity), ids)


def _leg_shares(
    cls: str, delta: float, rebalance: float, total: float, tilts: Sequence[Tilt], min_trade: float
) -> list[tuple[_Leg, float]]:
    """Each leg's share of the class's move `delta` (negative for a leg against it). The rebalance leg is the move to the
    real target, kept only when it would trade on its own; the rest is the tilts': a tilted class's own tilt, or for a
    class that absorbs other classes' tilts, those tilts in proportion to their size."""
    own = [t for t in tilts if t.subject_kind == "asset_class" and t.subject == cls]
    raw = {t: t.pp for t in own} or {t: -t.pp for t in tilts if t.subject_kind == "asset_class"}
    weight = sum(raw.values())
    tilt = delta - rebalance
    rebalance_leg: _Leg = ("rebalance", "asset_class", cls, ())
    if not raw or abs(weight) < _EPS or abs(tilt) < total * _EPS:
        return [(rebalance_leg, 1.0)]
    if abs(rebalance) < min_trade:  # the rebalance alone would not trade: the tilts carry it all
        rebalance, tilt = 0.0, delta
    legs: list[tuple[_Leg, float]] = [
        (("tilt", "asset_class", t.subject, t.insight_ids), tilt * pp / weight / delta) for t, pp in raw.items()
    ]
    return [(rebalance_leg, rebalance / delta), *legs] if rebalance else legs


def _legs(side: Side, quantity: int, shares: list[tuple[_Leg, float]]) -> tuple[Reason, ...]:
    """Whole-unit legs that net to `quantity`: the largest leg takes the rounding."""
    ordered = sorted(shares, key=lambda s: -abs(s[1]))
    counts = [(leg, round(quantity * share)) for leg, share in ordered[1:]]
    counts.insert(0, (ordered[0][0], quantity - sum(n for _, n in counts)))
    return tuple(_reason(leg, n, side) for leg, n in counts if n)


_OTHER: dict[Side, Side] = {"buy": "sell", "sell": "buy"}


def buy_blocked(cls: str, rows: list[dict], restricted: set[str]) -> str | None:
    """Why an Asset Class cannot be bought at all (every fund it would buy is restricted), or None when it can."""
    held = sorted({r["symbol"] for r in rows if r["asset_class"] == cls and r["kind"] != "equity"})
    candidates = held or [DEFAULT_FUND[cls]]
    if all(symbol in restricted for symbol in candidates):
        return f"a Restriction on every {cls} fund it could buy ({', '.join(candidates)})"
    return None


PREFERRED_STATUS = {"bond": "tax_advantaged", "cash": "tax_advantaged", "equity": "taxable"}  # asset location


def preferred_account(cls: str, symbol: str, rows: list[dict], accounts: Mapping[str, str]) -> str:
    """The account a buy of `symbol` (an `cls` Instrument) goes to: one of the tax status asset location prefers (bonds
    and cash in tax-advantaged accounts, equity in taxable), else any account. Within that, the account already holding
    the most of it, then the lowest id."""
    held = {r["account_id"]: r["market_value"] for r in rows if r["symbol"] == symbol}
    pool = [a for a in sorted(accounts) if accounts[a] == PREFERRED_STATUS.get(cls)] or sorted(accounts)
    return max(pool, key=lambda a: (held.get(a, 0.0), -pool.index(a)))


def _buys(
    cls: str,
    amount: float,
    members: list[dict],
    restricted: set[str],
    rows: list[dict],
    market: MarketData,
    accounts: Mapping[str, str],
) -> list[TradeLine]:
    funds = [r for r in members if r["kind"] != "equity" and r["symbol"] not in restricted]
    if funds:
        by_symbol: dict[str, list[float]] = {}
        for r in funds:
            by_symbol.setdefault(r["symbol"], [r["price"], 0.0])[1] += r["market_value"]
        value = sum(v for _, v in by_symbol.values())
        recipients = [(symbol, price, v / value) for symbol, (price, v) in sorted(by_symbol.items())]
    else:
        symbol = DEFAULT_FUND[cls]
        if symbol in restricted or not accounts:
            return []
        recipients = [(symbol, market.instrument(symbol).price, 1.0)]
    out = []
    for symbol, price, share in recipients:
        qty = int(amount * share / price + _EPS)
        if qty > 0:
            out.append(TradeLine(preferred_account(cls, symbol, rows, accounts), symbol, "buy", qty))
    return out


BROAD_EQUITY_FUND = "SPY"


def merge(*sets: list[TradeLine]) -> list[TradeLine]:
    """One Trade Line per (account, symbol): opposite sides net against each other, and the line keeps the legs of
    every line it nets (legs of the same kind and subject combine; a leg that nets to nothing is dropped)."""
    net: dict[tuple[str, str], int] = {}
    legs: dict[tuple[str, str], dict[_Leg, int]] = {}
    for lines in sets:
        for line in lines:
            at = (line.account_id, line.symbol)
            net[at] = net.get(at, 0) + _signed(line.side, line.quantity)
            of_line = legs.setdefault(at, {})
            for r in line.reasons:
                leg = (r.kind, r.subject_kind, r.subject, r.insight_ids)
                of_line[leg] = of_line.get(leg, 0) + _signed(r.side, r.quantity)

    def reasons(at: tuple[str, str]) -> tuple[Reason, ...]:
        return tuple(_reason(leg, n) for leg, n in legs.get(at, {}).items() if n)

    sells = [TradeLine(a, s, "sell", -q, reasons((a, s))) for (a, s), q in net.items() if q < 0]
    buys = [TradeLine(a, s, "buy", q, reasons((a, s))) for (a, s), q in net.items() if q > 0]
    key = lambda line: (line.symbol, line.account_id)  # noqa: E731
    return sorted(sells, key=key) + sorted(buys, key=key)


def _signed(side: Side, quantity: int) -> int:
    return quantity if side == "buy" else -quantity


def sector_sleeve(
    rows: list[dict],
    tilts: Sequence[Tilt],
    restricted: set[str],
    restricted_sectors: set[str],
    market: MarketData,
    total: float,
) -> tuple[list[TradeLine], dict[str, str]]:
    """Switches inside equity for sector tilts, sized on `total` (the Portfolio value) and priced from `rows` (the Holdings
    after the Asset-Class trades). A positive tilt sells the broad equity fund and buys the sector ETF in the same Account;
    a negative one sells held sector ETF and buys the broad fund. Limited to what is held; an Asset-Class weight is unchanged.
    Also returns, per sector that could not switch at all, why not (a Restriction, no fund, nothing held to sell).
    """
    broad = market.instrument(BROAD_EQUITY_FUND)
    spy_held = {r["account_id"]: r["quantity"] for r in rows if r["symbol"] == broad.symbol}
    out: list[TradeLine] = []
    blocked: dict[str, str] = {}
    for tilt in sorted(tilts, key=lambda t: t.subject):
        sector, pp = tilt.subject, tilt.pp

        def leg(side: Side, quantity: int, tilt: Tilt = tilt) -> tuple[Reason, ...]:
            return (Reason("tilt", "sector", tilt.subject, side, quantity, tilt.insight_ids),)

        etf = next((i for i in market.instruments() if i.kind == "fund" and i.sector == sector), None)
        cause = _switch_blocked(sector, etf, broad, restricted, restricted_sectors)
        if cause is not None:
            blocked[sector] = cause
            continue
        assert etf is not None  # _switch_blocked names a missing fund
        amount = abs(pp) / 100 * total
        if pp > 0:
            pool = {a: q for a, q in sorted(spy_held.items()) if q > 0}
            if not pool:
                blocked[sector] = f"no {broad.symbol} held to switch from"
            value = sum(q * broad.price for q in pool.values())
            take = min(amount, value)
            for account, held in pool.items():
                sell = min(held, int(take * (held * broad.price / value) / broad.price + 1e-9)) if value else 0
                buy = int(sell * broad.price / etf.price + 1e-9)
                if sell > 0 and buy > 0:
                    out += [
                        TradeLine(account, broad.symbol, "sell", sell, leg("sell", sell)),
                        TradeLine(account, etf.symbol, "buy", buy, leg("buy", buy)),
                    ]
                    spy_held[account] -= sell
        else:
            held = {r["account_id"]: r["quantity"] for r in rows if r["symbol"] == etf.symbol}
            if not held:
                blocked[sector] = f"no {etf.symbol} held to sell"
            value = sum(q * etf.price for q in held.values())
            take = min(amount, value)
            for account, qty in sorted(held.items()):
                sell = min(qty, int(take * (qty * etf.price / value) / etf.price + 1e-9)) if value else 0
                buy = int(sell * etf.price / broad.price + 1e-9)
                if sell > 0 and buy > 0:
                    out += [
                        TradeLine(account, etf.symbol, "sell", sell, leg("sell", sell)),
                        TradeLine(account, broad.symbol, "buy", buy, leg("buy", buy)),
                    ]
                    spy_held[account] = spy_held.get(account, 0) + buy
    return out, blocked


def _switch_blocked(
    sector: str, etf: Instrument | None, broad: Instrument, restricted: set[str], restricted_sectors: set[str]
) -> str | None:
    """Why a sector switch cannot trade at all, or None when it can."""
    if etf is None:
        return f"no {sector} sector fund to trade"
    if sector in restricted_sectors:
        return f"a Restriction on the {sector} sector"
    for symbol in (etf.symbol, broad.symbol):
        if symbol in restricted:
            return f"a Restriction on {symbol}"
    return None


def validate(lines: list[TradeLine], rows: list[dict], accounts: set[str], market: MarketData) -> None:
    """Raise ValueError (message safe to show the Advisor) when a set of Trade Lines is not executable on this Portfolio."""
    if not lines:
        raise ValueError("A modification needs at least one Trade Line")
    held = {(r["account_id"], r["symbol"]): r["quantity"] for r in rows}
    seen: set[tuple[str, str]] = set()
    for line in lines:
        key = (line.account_id, line.symbol)
        try:
            market.instrument(line.symbol)
        except KeyError:
            raise ValueError(f"Unknown Instrument {line.symbol}") from None
        if line.account_id not in accounts:
            raise ValueError(f"Unknown account {line.account_id} for this Portfolio")
        if line.quantity <= 0:
            raise ValueError(f"Quantity for {line.symbol} must be a positive whole number")
        if key in seen:
            raise ValueError(f"Duplicate Trade Line for {line.symbol} in {line.account_id}")
        seen.add(key)
        if line.side == "sell" and line.quantity > held.get(key, 0):
            raise ValueError(
                f"Cannot sell {line.quantity} {line.symbol} in {line.account_id}: more than held ({held.get(key, 0)})"
            )


def apply(
    lines: list[TradeLine],
    rows: list[dict],
    tax_status: dict[str, str],
    market: MarketData,
    as_of: date,
    method: LotMethod | Mapping[tuple[str, str], LotMethod],
) -> list[dict]:
    """The Holdings after the Trade Lines, in the shape suitability.evaluate takes: sells consume Tax Lots by `method`
    (one for all, or per sell by (account, symbol) with the others on HIFO),
    a buy adds a lot at price dated `as_of`, and each Holding's quantity and cost basis follow its lots."""
    return apply_with_gains(lines, rows, tax_status, market, as_of, method)[0]


def apply_with_gains(
    lines: list[TradeLine],
    rows: list[dict],
    tax_status: dict[str, str],
    market: MarketData,
    as_of: date,
    method: LotMethod | Mapping[tuple[str, str], LotMethod],
) -> tuple[list[dict], dict[tuple[str, str], Realised]]:
    """`apply`, and the gain each sell (keyed by account and symbol) realises. A sell in a tax-advantaged account
    realises no taxable gain, so its entry is empty."""
    out = [{**r, "lots": [dict(x) for x in r.get("lots", [])]} for r in rows]
    index = {(r["account_id"], r["symbol"]): r for r in out}
    gains: dict[tuple[str, str], Realised] = {}
    for line in lines:
        inst = market.instrument(line.symbol)
        r = index.get((line.account_id, line.symbol))
        if r is None:
            r = {
                "symbol": inst.symbol,
                "name": inst.name,
                "asset_class": inst.asset_class,
                "kind": inst.kind,
                "account_id": line.account_id,
                "tax_status": tax_status[line.account_id],
                "quantity": 0,
                "price": inst.price,
                "market_value": 0.0,
                "cost_basis_per_unit": inst.price,
                "lots": [],
            }
            out.append(r)
            index[(line.account_id, line.symbol)] = r
        if line.side == "buy":
            r["lots"].append({"acquired": as_of.isoformat(), "quantity": line.quantity, "cost_per_unit": inst.price})
        else:
            chosen = method if isinstance(method, str) else method.get((line.account_id, line.symbol), "hifo")
            r["lots"], realised = sell(r["lots"], line.quantity, chosen, inst.price, as_of)
            gains[(line.account_id, line.symbol)] = realised if r["tax_status"] == "taxable" else Realised()
        r["quantity"] = sum(x["quantity"] for x in r["lots"])
        r["cost_basis_per_unit"] = average_cost(r["lots"])
        r["market_value"] = r["quantity"] * r["price"]
    return [r for r in out if r["quantity"] > 0], gains
