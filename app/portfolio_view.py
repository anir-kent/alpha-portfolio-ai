"""Portfolio drill-down read model: Holdings, look-through sector exposure, Client context.

Numbers come from the deterministic engines (ADR-0001); this module only assembles them.
"""

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import AccountRow, HoldingRow, TaxLotRow
from app.market_data import MarketData
from app.tax_lots import Lot, average_cost


def holdings(db: Session, market: MarketData, client_id: str) -> list[dict]:
    """The Client's Holdings across all Accounts, valued at snapshot prices, largest first."""
    found = db.execute(
        select(HoldingRow, AccountRow)
        .join(AccountRow, HoldingRow.account_id == AccountRow.id)
        .where(AccountRow.client_id == client_id)
    )
    rows = list(found)
    lots: dict[int, list[Lot]] = defaultdict(list)
    for x in db.scalars(
        select(TaxLotRow)
        .where(TaxLotRow.holding_id.in_([h.id for h, _ in rows]))
        .order_by(TaxLotRow.acquired, TaxLotRow.id)
    ):
        lots[x.holding_id].append({"acquired": x.acquired, "quantity": x.quantity, "cost_per_unit": x.cost_per_unit})
    out: list[dict[str, Any]] = []
    for h, a in rows:
        inst = market.instrument(h.symbol)
        quantity = sum(x["quantity"] for x in lots[h.id])
        if quantity <= 0:
            continue
        out.append(
            {
                "symbol": h.symbol,
                "name": inst.name,
                "asset_class": inst.asset_class,
                "kind": inst.kind,
                "account_id": a.id,
                "tax_status": a.tax_status,
                "quantity": quantity,
                "price": inst.price,
                "market_value": quantity * inst.price,
                "cost_basis_per_unit": average_cost(lots[h.id]),
                "lots": lots[h.id],
            }
        )
    out.sort(key=lambda r: (-r["market_value"], r["symbol"], r["account_id"]))
    return out


def sector_pct(rows: list[dict], market: MarketData) -> dict[str, float]:
    """Look-through weight per sector, percent of Portfolio value."""
    return {e["sector"]: e["weight_pct"] for e in sector_exposure(rows, market)}


def sector_exposure(rows: list[dict], market: MarketData) -> list[dict]:
    """Look-through exposure per sector as a share of Portfolio value, split into direct and via funds."""
    total = sum(r["market_value"] for r in rows)
    direct: dict[str, float] = defaultdict(float)
    via_funds: dict[str, float] = defaultdict(float)
    for r in rows:
        bucket = direct if r["kind"] == "equity" else via_funds
        for sector, w in market.sector_weights(r["symbol"]).items():
            bucket[sector] += r["market_value"] * w
    if not total:
        return []
    return sorted(
        (
            {
                "sector": s,
                "weight_pct": (direct[s] + via_funds[s]) / total * 100,
                "direct_pct": direct[s] / total * 100,
                "via_funds_pct": via_funds[s] / total * 100,
            }
            for s in set(direct) | set(via_funds)
        ),
        key=lambda e: (-e["weight_pct"], e["sector"]),
    )
