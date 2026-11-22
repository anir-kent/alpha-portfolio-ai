"""The plan engine: one pure evaluation of a Rebalancing Plan (ADR-0001).

`evaluate(inputs, choices)` turns a Portfolio's inputs (Holdings with Tax Lots, Target Allocation, Tolerance Bands,
Restrictions, accounts, the run's settings, the approved Insights on held subjects) and a set of choices into everything a
Recommendation shows: the allowed tilts and the Tilted Target, the Trade Lines with their reasons, drift against both
targets, Suitability results, realised short- and long-term gain, cost per Trade Line and in total, turnover, the approval
route and any validation errors. It writes nothing, so it backs both a what-if and the final validation.

The choices are the only things a chooser (today the rule-based default, later the Rebalancing Agent) decides: a size per
Insight, a destination per Asset Class, a lot method per sell, an account per buy, defer, and skip. Every figure comes from
here.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from app import approvals, rebalance, research_tilt, suitability
from app.config_service import Config
from app.db import InsightRow
from app.drift import PortfolioDrift, compute_drift
from app.market_data import MarketData
from app.rebalance import Reason, TradeLine
from app.research_tilt import Choice, TiltEntry
from app.tax_lots import LotMethod, Realised, sell, units_within_short_gain

Destination = Literal["full", "partial"]
LineKey = tuple[str, str]  # (account id, symbol)


@dataclass(frozen=True)
class Choices:
    """What a chooser decides. The defaults are the rule-based Recommendation's: no tilt, every class to its target, the
    default lot method, buys placed by tax status, every line below the minimum trade amount skipped, nothing deferred."""

    tilts: tuple[Choice, ...] = ()  # a size per offered Insight
    destination: Mapping[str, Destination] = field(default_factory=dict)  # per Asset Class; absent: full
    lot_method: Mapping[LineKey, LotMethod] = field(default_factory=dict)  # per sell; absent: the default method
    buy_account: Mapping[str, str] = field(default_factory=dict)  # per symbol bought: the account to buy it in
    defer: frozenset[LineKey] = (
        frozenset()
    )  # sells to shorten or drop so they realise no short-term gain over the policy
    skip: frozenset[LineKey] | None = None  # lines below the minimum trade amount to skip; None: all of them


@dataclass(frozen=True)
class PlanInputs:
    client_id: str
    risk_profile: str
    horizon_years: int
    liquidity_needs_pct: float
    rows: list[dict]  # Holdings with Tax Lots (portfolio_view.holdings)
    targets: dict[str, float]  # Target Allocation, fractions
    restrictions: list[tuple[str, str]]
    tax: dict[str, str]  # tax status of every account of the Client
    cfg: Config
    market: MarketData
    as_of: date
    insights: Sequence[InsightRow] = ()  # approved Insights on subjects the Portfolio holds


@dataclass
class Priced:
    """Trade Lines priced and judged on the post-trade Portfolio."""

    trade_lines: list[dict]
    turnover_pct: float
    total_value: float
    suitability: list[suitability.RuleResult]
    post_trade_drift: list[dict]
    total_cost: float = 0.0
    realised_short_gain: float = 0.0
    realised_long_gain: float = 0.0


@dataclass
class PlanEvaluation:
    tilt_entries: list[TiltEntry]
    dropped: list[dict]  # tilt choices for an Insight that was not offered
    tilted_target: dict[str, float] | None  # fractions, when an Asset-Class tilt moved the target
    blocked: dict[str, str]  # a tilted subject that cannot trade -> why
    lines: list[TradeLine]
    priced: Priced
    drift_vs_target: PortfolioDrift  # before the trades
    skipped: list[dict] = field(default_factory=list)  # lines below the minimum trade amount that were not traded
    deferred: list[dict] = field(default_factory=list)  # sells shortened or dropped to avoid short-term gain
    placement: list[dict] = field(default_factory=list)  # per buy: the account, and whether it is the tax-preferred one
    approval: approvals.Plan | None = None
    short_term_excess: list[LineKey] = field(default_factory=list)  # sells that break the short-term-gain policy
    validation_errors: list[str] = field(default_factory=list)


def price_lines(
    lines: list[TradeLine],
    rows: list[dict],
    ctx: suitability.ClientContext,
    targets: dict[str, float],
    tax: dict[str, str],
    cfg: Config,
    market: MarketData,
    as_of: date,
    tilted_target: dict[str, float] | None = None,
    lot_method: Mapping[LineKey, LotMethod] | None = None,
) -> Priced:
    """Price the Trade Lines, estimate their cost, and run the Suitability Rules and drift on the post-trade Portfolio.
    Sells consume Tax Lots by `lot_method` per sell (the configured default otherwise), the holding period measured from
    `as_of`; each sell reports its realised gain. With a `tilted_target`, the drift is also measured against it."""
    methods = {(x.account_id, x.symbol): cfg.default_lot_method for x in lines if x.side == "sell"} | dict(
        lot_method or {}
    )
    post, gains = rebalance.apply_with_gains(lines, rows, tax, market, as_of, methods)
    total = sum(r["market_value"] for r in rows)
    out: list[dict[str, Any]] = []
    for line in lines:
        inst = market.instrument(line.symbol)
        amount = line.quantity * inst.price
        realised = gains.get((line.account_id, line.symbol), Realised())
        out.append(
            {
                "account_id": line.account_id,
                "symbol": line.symbol,
                "name": inst.name,
                "side": line.side,
                "quantity": line.quantity,
                "price": inst.price,
                "currency": inst.currency,
                "amount": round(amount, 2),
                "pct_of_portfolio": round(amount / total * 100, 2) if total else 0.0,
                "reasons": [reason.as_dict() for reason in line.reasons],
                "realised_short_gain": round(realised.short, 2),
                "realised_long_gain": round(realised.long, 2),
                "cost": round(amount * cfg.cost_bps.get(inst.kind, 0.0) / 10_000, 2),
            }
        )
    gross = sum(x["amount"] for x in out)
    post_total = sum(r["market_value"] for r in post)
    by_class: dict[str, float] = {}
    for r in post:
        by_class[r["asset_class"]] = by_class.get(r["asset_class"], 0.0) + r["market_value"]
    actual = {k: v / post_total for k, v in by_class.items()} if post_total else {}
    band = cfg.tolerance_bands[ctx.risk_profile]
    drift = compute_drift(actual, targets, band)
    tilted = {d.asset_class: d for d in compute_drift(actual, tilted_target, band).classes} if tilted_target else {}
    suit = suitability.evaluate(post, ctx, cfg.suitability, market, realised_gain=sum(g.gain for g in gains.values()))
    return Priced(
        out,
        round(gross / 2 / total * 100, 2) if total else 0.0,
        total,
        suit,
        [
            {
                "asset_class": d.asset_class,
                "actual_pct": round(d.actual_pct, 2),
                "target_pct": round(d.target_pct, 2),
                "signed_pp": round(d.signed_pp, 2),
                "drift_pp": round(d.drift_pp, 2),
                "status": d.status,
                **(
                    {
                        "tilted_target_pct": round(tilted[d.asset_class].target_pct, 2),
                        "tilted_signed_pp": round(tilted[d.asset_class].signed_pp, 2),
                    }
                    if tilted
                    else {}
                ),
            }
            for d in drift.classes
        ],
        total_cost=round(sum(x["cost"] for x in out), 2),
        realised_short_gain=round(sum(x["realised_short_gain"] for x in out), 2),
        realised_long_gain=round(sum(x["realised_long_gain"] for x in out), 2),
    )


def evaluate(inp: PlanInputs, choices: Choices = Choices()) -> PlanEvaluation:  # noqa: B008  (Choices is frozen)
    cfg, market, rows = inp.cfg, inp.market, inp.rows
    errors: list[str] = []
    restricted = {v for k, v in inp.restrictions if k == "instrument"}
    restricted_sectors = {v for k, v in inp.restrictions if k == "sector"}
    total = sum(r["market_value"] for r in rows)
    band = cfg.tolerance_bands[inp.risk_profile]
    by_class: dict[str, float] = {}
    for r in rows:
        by_class[r["asset_class"]] = by_class.get(r["asset_class"], 0.0) + r["market_value"]
    drift = compute_drift({c: v / total for c, v in by_class.items()} if total else {}, inp.targets, band)

    # tilts: sized from the choices, then the Tilted Target
    entries: list[TiltEntry] = []
    dropped: list[dict] = []
    bound = cfg.tilt_bound_pp[inp.risk_profile]
    if choices.tilts:
        entries, dropped = research_tilt.size_tilts(
            research_tilt.TiltProposal(choices=list(choices.tilts)),
            inp.insights,
            research_tilt.exposures(rows, market),
            bound_pp=bound,
            confidence_pp=cfg.tilt_confidence_pp,
            cap_multiple=cfg.tilt_total_cap_multiple,
        )
    errors += [f"Insight {d['insight_id']}: {d['reason']}" for d in dropped]
    blocked: dict[str, str] = {}
    class_tilts = []
    for t in research_tilt.allowed_tilts(entries, "asset_class"):
        cause = rebalance.buy_blocked(t.subject, rows, restricted) if t.pp > 0 else None
        if cause is None:
            class_tilts.append(t)
        else:  # a tilt that cannot buy must not shift the other classes' targets either
            blocked[t.subject] = cause
    sector_tilts = research_tilt.allowed_tilts(entries, "sector")
    tilted_all = research_tilt.tilted_targets(inp.targets, {t.subject: t.pp for t in class_tilts}, bound)
    tilted_target = tilted_all if class_tilts else None

    # destination per Asset Class
    classes = set(inp.targets) | set(by_class)
    for cls in choices.destination:
        if cls not in classes:
            errors.append(f"Destination for {cls}: not an Asset Class of this Portfolio")
    gap = {
        cls: band.warn / 100 * cfg.partial_destination_fraction
        for cls, how in choices.destination.items()
        if how == "partial" and cls in classes
    }

    # class trades, buy-account choices, sector switches, netting
    lines = rebalance.plan(
        rows,
        inp.targets,
        restricted,
        market,
        drift,
        tilted_all,
        class_tilts,
        tax=inp.tax,
        min_trade=cfg.min_trade_amount,
        partial_gap=gap,
    )
    lines = _redirect_buys(lines, choices.buy_account, inp.tax, errors)
    default = cfg.default_lot_method
    if sector_tilts and lines:
        post = rebalance.apply(lines, rows, inp.tax, market, inp.as_of, default)
        sleeve, sector_blocked = rebalance.sector_sleeve(
            post, sector_tilts, restricted, restricted_sectors, market, total
        )
        lines = rebalance.merge(lines, sleeve)
        blocked |= sector_blocked

    # skip: lines below the minimum trade amount
    skipped: list[dict] = []
    kept: list[TradeLine] = []
    small = {x for x in lines if x.quantity * market.instrument(x.symbol).price < cfg.min_trade_amount}
    for line in lines:
        key = (line.account_id, line.symbol)
        if line in small and (choices.skip is None or key in choices.skip):
            skipped.append(_describe(line, market, "below the minimum trade amount"))
        else:
            kept.append(line)
    for key in sorted(choices.skip or ()):
        if not any((x.account_id, x.symbol) == key and x in small for x in lines):
            errors.append(f"Skip {key[1]} in {key[0]}: not a Trade Line below the minimum trade amount")
    lines = kept

    # lot method per sell, then defer
    sells = {(x.account_id, x.symbol) for x in lines if x.side == "sell"}
    methods = {k: choices.lot_method.get(k, default) for k in sells}
    for key in choices.lot_method:
        if key not in sells:
            errors.append(f"Lot method for {key[1]} in {key[0]}: not a sell in this plan")
    for key in sorted(choices.defer):
        if key not in sells:
            errors.append(f"Defer {key[1]} in {key[0]}: not a sell in this plan")
    lines, deferred = _defer(lines, rows, inp, methods, choices.defer & sells)
    lines = _tax_choice_legs(lines, choices, market)

    # price, judge, and check the short-term-gain policy
    ctx = suitability.ClientContext(inp.risk_profile, inp.horizon_years, inp.liquidity_needs_pct, inp.restrictions)
    priced = price_lines(lines, rows, ctx, inp.targets, inp.tax, cfg, market, inp.as_of, tilted_target, methods)
    excess = _short_term_excess(priced, cfg)
    for key, why in excess.items():
        errors.append(f"Sell {key[1]} in {key[0]} realises short-term gain {why}: defer it")
    errors += _check_executable(lines, rows, inp, market)
    placement = [_placement(x, market, inp.tax) for x in lines if x.side == "buy"]
    if tilted_target is not None:
        for d in priced.post_trade_drift:
            d.setdefault("tilted_target_pct", round(tilted_target.get(d["asset_class"], 0.0) * 100, 2))
    approval = approvals.route(priced.turnover_pct, priced.trade_lines, suitability.overall(priced.suitability), cfg)
    return PlanEvaluation(
        entries,
        dropped,
        tilted_target,
        blocked,
        lines,
        priced,
        drift,
        skipped,
        deferred,
        placement,
        approval,
        sorted(excess),
        errors,
    )


def with_required_deferrals(inp: PlanInputs, choices: Choices) -> tuple[PlanEvaluation, Choices]:
    """The evaluation of `choices`, deferring every sell the short-term-gain policy would otherwise break (the rule-based
    Recommendation's way of obeying the switch and the budget). The choices it ended on come back with it."""
    ev = evaluate(inp, choices)
    if not ev.short_term_excess:
        return ev, choices
    tight = replace(choices, defer=choices.defer | frozenset(ev.short_term_excess))
    return evaluate(inp, tight), tight


def _tax_choice_legs(lines: list[TradeLine], choices: Choices, market: MarketData) -> list[TradeLine]:
    """Each sell with a lot method the chooser set, and each buy it placed, carries a tax-choice leg saying so."""
    out = []
    for line in lines:
        choice = ""
        if line.side == "sell" and (line.account_id, line.symbol) in choices.lot_method:
            choice = f"lot_method:{choices.lot_method[(line.account_id, line.symbol)]}"
        elif line.side == "buy" and choices.buy_account.get(line.symbol) == line.account_id:
            choice = f"account:{line.account_id}"
        if choice:
            leg = Reason(
                "tax_choice",
                "asset_class",
                market.instrument(line.symbol).asset_class,
                line.side,
                line.quantity,
                choice=choice,
            )
            line = replace(line, reasons=(*line.reasons, leg))
        out.append(line)
    return out


def _describe(line: TradeLine, market: MarketData, cause: str) -> dict:
    price = market.instrument(line.symbol).price
    return {
        "account_id": line.account_id,
        "symbol": line.symbol,
        "side": line.side,
        "quantity": line.quantity,
        "amount": round(line.quantity * price, 2),
        "cause": cause,
    }


def _redirect_buys(
    lines: list[TradeLine], chosen: Mapping[str, str], tax: Mapping[str, str], errors: list[str]
) -> list[TradeLine]:
    """Move the buys of each symbol the chooser placed to its account (netting where it meets a sell there)."""
    bought = {x.symbol for x in lines if x.side == "buy"}
    for symbol, account in sorted(chosen.items()):
        if symbol not in bought:
            errors.append(f"Account for {symbol}: not bought in this plan")
        elif account not in tax:
            errors.append(f"Account {account} for {symbol}: unknown account for this Portfolio")
    moved = [
        replace(x, account_id=chosen[x.symbol]) if x.side == "buy" and chosen.get(x.symbol) in tax else x for x in lines
    ]
    return rebalance.merge(moved) if moved != lines else lines


def _defer(
    lines: list[TradeLine],
    rows: list[dict],
    inp: PlanInputs,
    methods: Mapping[LineKey, LotMethod],
    wanted: frozenset[LineKey],
) -> tuple[list[TradeLine], list[dict]]:
    """Shorten or drop each sell in `wanted` so the net short-term gain it realises stays inside the policy: none when
    short-term gains are not allowed, else what is left of the budget after the sells not deferred. Taxable accounts only;
    a deferred sell that already fits is left as it is. The shortened line keeps a tax-choice leg for the units left out."""
    cfg = inp.cfg
    if not wanted or (cfg.allow_short_term_gains and cfg.short_term_gain_budget is None):
        return lines, []
    held = {(r["account_id"], r["symbol"]): r for r in rows}

    def short_gain(line: TradeLine) -> float:
        row = held[(line.account_id, line.symbol)]
        if row["tax_status"] != "taxable":
            return 0.0
        _, got = sell(row["lots"], line.quantity, methods[(line.account_id, line.symbol)], row["price"], inp.as_of)
        return got.short

    key = lambda x: (x.account_id, x.symbol)  # noqa: E731
    used = sum(short_gain(x) for x in lines if x.side == "sell" and key(x) not in wanted)
    out: list[TradeLine] = []
    deferred: list[dict] = []
    for line in lines:
        if line.side != "sell" or key(line) not in wanted:
            out.append(line)
            continue
        row = held[key(line)]
        if row["tax_status"] != "taxable":
            out.append(line)
            continue
        room = 0.0 if not cfg.allow_short_term_gains else max(0.0, (cfg.short_term_gain_budget or 0.0) - used)
        keep = units_within_short_gain(row["lots"], line.quantity, methods[key(line)], row["price"], inp.as_of, room)
        left = line.quantity - keep
        if left:
            cls = row["asset_class"]
            leg = Reason("tax_choice", "asset_class", cls, "buy", left, choice="defer")
            if keep:
                out.append(replace(line, quantity=keep, reasons=(*line.reasons, leg)))
            deferred.append({**_describe(line, inp.market, "short-term gain"), "kept": keep, "deferred": left})
        else:
            out.append(line)
        used += short_gain(replace(line, quantity=keep)) if keep else 0.0
    return out, deferred


def _short_term_excess(priced: Priced, cfg: Config) -> dict[LineKey, str]:
    """The sells the short-term-gain policy would have deferred: any that realises short-term gain when the switch is
    off, and, when the plan's net short-term gain is over the budget, every sell that realises some."""
    gains = [x for x in priced.trade_lines if x["realised_short_gain"] > 0.005]
    budget = cfg.short_term_gain_budget
    if cfg.allow_short_term_gains and (budget is None or priced.realised_short_gain <= budget + 0.005):
        return {}
    why = "and short-term gains are not allowed" if not cfg.allow_short_term_gains else "and the plan is over budget"
    return {(x["account_id"], x["symbol"]): f"of ${x['realised_short_gain']:,.2f}, {why}" for x in gains}


def _check_executable(lines: list[TradeLine], rows: list[dict], inp: PlanInputs, market: MarketData) -> list[str]:
    """The checks any set of Trade Lines must pass to be executable (known Instrument and account, positive whole
    quantity, no duplicates, no overselling), as messages. An empty plan has none to fail."""
    if not lines:
        return []
    try:
        rebalance.validate(lines, rows, set(inp.tax), market)
    except ValueError as e:
        return [str(e)]
    return []


def _placement(line: TradeLine, market: MarketData, tax: Mapping[str, str]) -> dict:
    """Where a buy went and what asset location says about it: bonds and cash belong in a tax-advantaged account, equity
    in a taxable one (a Portfolio with no account of that status has no better place, so any account is as preferred)."""
    wanted = rebalance.PREFERRED_STATUS.get(market.instrument(line.symbol).asset_class, "")
    status = tax[line.account_id]
    return {
        "symbol": line.symbol,
        "account_id": line.account_id,
        "tax_status": status,
        "preferred_status": wanted,
        "as_preferred": status == wanted or wanted not in tax.values(),
    }
