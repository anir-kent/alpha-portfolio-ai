"""Research Tilt: the LLM chooses, the engine sizes and disposes (ADR-0001).

For a Portfolio being rebalanced, the LLM is shown the engine's look-through exposure and the *approved* Insights on
subjects the Portfolio holds, and chooses per Insight skip, half or full with a short reason. It never writes a number: any
figure in its reply is ignored. The engine then, deterministically (`size_tilts`):
- drops choices for any Insight it did not offer (only approved Insights on held subjects can influence a tilt);
- sizes each choice from the Insight's confidence (the confidence table, at full; half of it at half), signed by the
  Insight's direction; a neutral Insight never tilts and is recorded as a neutral view;
- nets the choices per subject (a sector or Asset Class), clips each subject to the Risk Profile's bound, and scales all
  subjects down together when the sum of |tilt| passes the total cap (a multiple of the bound).
The choices and the allowed tilt are stored and audited. An Asset-Class tilt shifts that class's target weight
(`tilted_targets`, the Tilted Target); a sector tilt is a switch inside equity (`rebalance.sector_sleeve`). The LLM never
produces another number and never a compliance outcome; if it fails, the Recommendation is the plain rule-based one.
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, portfolio_view, reports
from app.config_service import Config
from app.db import AuditEventRow, ClientRow, InsightRow, RecommendationRow, RecommendationTiltRow
from app.llm import LlmClient, LlmError, LlmRequest, exchange_ref
from app.market_data import MarketData
from app.prompts import RESEARCH_TILT
from app.rebalance import SubjectKind, Tilt, TradeLine

ENGINE = audit.Actor.system("tilt-engine")
_DIRECTION_SIGN = {"positive": 1, "negative": -1, "neutral": 0}


Size = Literal["skip", "half", "full"]
_SIZE_FACTOR: dict[str, float] = {"skip": 0.0, "half": 0.5, "full": 1.0}


class Choice(BaseModel):
    """The model's choice for one Insight. Any other field it sends (a figure of its own) is ignored."""

    insight_id: int
    size: Size
    reason: str = Field(default="", max_length=500)


class TiltProposal(BaseModel):
    choices: list[Choice]


@dataclass
class TiltEntry:
    subject_kind: str
    subject: str
    exposure_pct: float
    sized_pp: float  # the engine's sizing of the model's choices, netted per subject, before any bound
    allowed_pp: float
    reason: str
    insight_ids: list[int]
    clipped: bool  # a bound or the total cap reduced it
    neutral: bool = False  # only neutral Insights: a recorded view, never a tilt
    choices: list[dict] = field(default_factory=list)  # per Insight: id, direction, confidence, size, reason, pp
    traded: bool = False  # set by the rebalancing engine: some Trade Line carries this tilt as a reason
    no_trade_cause: str | None = None  # why an untraded tilt moved no Trade Line


@dataclass
class Assessment:
    status: str  # ok | failed
    bound_pp: float
    insights: list[InsightRow]
    entries: list[TiltEntry] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)
    proposed: list[dict] = field(default_factory=list)  # what the LLM chose, per Insight, as received
    cap_pp: float = 0.0  # the total cap on the sum of |tilt| in force
    choices: list[Choice] = field(default_factory=list)  # the model's valid choices, for the plan engine to size
    model: str | None = None
    prompt_version: str = RESEARCH_TILT.label
    error: str | None = None
    exchange: dict = field(default_factory=dict)  # id and hash of the LLM Exchange, for the Audit Event

    def tilts(self, kind: SubjectKind) -> list[Tilt]:
        """The allowed tilts of one subject kind on subjects the Portfolio holds, with the Insights behind each."""
        return [
            Tilt(kind, e.subject, e.allowed_pp, tuple(e.insight_ids))
            for e in self.entries
            if e.subject_kind == kind and e.allowed_pp and e.exposure_pct
        ]

    def record_trades(self, lines: list[TradeLine], blocked: dict[str, str]) -> None:
        """Mark each entry traded when a Trade Line carries it as a reason; otherwise record why it made no trade."""
        traded = {(r.subject_kind, r.subject) for line in lines for r in line.reasons if r.kind == "tilt"}
        for e in self.entries:
            e.traded = (e.subject_kind, e.subject) in traded
            if e.traded:
                e.no_trade_cause = None
            elif not e.allowed_pp:
                e.no_trade_cause = "the engine allowed no tilt"
            elif not e.exposure_pct:
                e.no_trade_cause = f"the Portfolio does not hold {e.subject}"
            else:
                e.no_trade_cause = blocked.get(e.subject, "no whole unit left to trade after rounding and netting")


def clip_tilt(pp: float, bound_pp: float) -> float:
    return max(-bound_pp, min(bound_pp, pp))


def exposures(rows: list[dict], market: MarketData) -> dict[str, dict[str, float]]:
    """Engine-computed share of Portfolio value (percent) by Asset Class and by look-through sector."""
    total = sum(r["market_value"] for r in rows)
    by_class: dict[str, float] = {}
    for r in rows:
        by_class[r["asset_class"]] = by_class.get(r["asset_class"], 0.0) + r["market_value"]
    return {
        "asset_class": {k: round(v / total * 100, 2) if total else 0.0 for k, v in sorted(by_class.items())},
        "sector": {e["sector"]: round(e["weight_pct"], 2) for e in portfolio_view.sector_exposure(rows, market)},
    }


def _request(client: ClientRow, exposure: dict, insights: list[InsightRow]) -> LlmRequest:
    payload = {
        "portfolio_id": client.id,
        "risk_profile": client.risk_profile,
        "exposure": exposure,
        "insights": [
            {
                "id": i.id,
                "subject_kind": i.subject_kind,
                "subject": i.subject,
                "direction": i.direction,
                "confidence": i.confidence,
                "report_id": i.report_id,
                "page": i.page,
                "passage": i.passage,
            }
            for i in insights
        ],
    }
    return LlmRequest(
        task=RESEARCH_TILT.name,
        prompt_version=RESEARCH_TILT.label,
        system=RESEARCH_TILT.system,
        user=json.dumps(payload, sort_keys=True),
        schema=TiltProposal.model_json_schema(),
    )


def offered(insights: Sequence[InsightRow], exposure: dict) -> list[InsightRow]:
    """The approved Insights the model is shown: those on a subject the Portfolio holds."""
    return [i for i in insights if exposure[i.subject_kind].get(i.subject, 0.0) > 0]


def size_tilts(
    proposal: TiltProposal,
    insights: Sequence[InsightRow],
    exposure: dict,
    *,
    bound_pp: float,
    confidence_pp: dict[str, float],
    cap_multiple: float,
) -> tuple[list[TiltEntry], list[dict]]:
    """The deterministic half: the size of each choice from its Insight's confidence and direction, netted per subject,
    clipped to the bound and held to the total cap. Returns the entries and the choices dropped."""
    by_id = {i.id: i for i in insights}
    groups: dict[tuple[str, str], list[dict]] = {}
    dropped: list[dict] = []
    seen: set[int] = set()
    for c in proposal.choices:
        insight = by_id.get(c.insight_id)
        if insight is None:
            dropped.append({"insight_id": c.insight_id, "reason": "not an approved Insight offered to the model"})
            continue
        if c.insight_id in seen:
            dropped.append({"insight_id": c.insight_id, "reason": "duplicate choice for the Insight"})
            continue
        seen.add(c.insight_id)
        pp = round(_DIRECTION_SIGN[insight.direction] * confidence_pp[insight.confidence] * _SIZE_FACTOR[c.size], 2)
        groups.setdefault((insight.subject_kind, insight.subject), []).append(
            {
                "insight_id": insight.id,
                "direction": insight.direction,
                "confidence": insight.confidence,
                "size": c.size,
                "reason": c.reason,
                "pp": pp,
            }
        )
    entries = []
    for (kind, subject), choices in sorted(groups.items()):
        sized = round(sum(c["pp"] for c in choices), 2)
        allowed = round(clip_tilt(sized, bound_pp), 2)
        notes = []
        neutral = all(c["direction"] == "neutral" for c in choices)
        if neutral:
            notes.append("neutral view recorded, no tilt")
        elif any(c["direction"] == "neutral" for c in choices):
            notes.append("a neutral Insight was recorded as a view, not a tilt")
        signs = {c["pp"] > 0 for c in choices if c["pp"]}
        if len(signs) > 1:
            notes.append("conflicting Insights netted")
        if allowed != sized:
            notes.append(f"clipped to the {bound_pp:g} pp bound")
        entries.append(
            TiltEntry(
                subject_kind=kind,
                subject=subject,
                exposure_pct=exposure[kind].get(subject, 0.0),
                sized_pp=sized,
                allowed_pp=allowed,
                reason="; ".join(notes) or "within the bound",
                insight_ids=[c["insight_id"] for c in choices],
                clipped=allowed != sized,
                neutral=neutral,
                choices=choices,
            )
        )
    cap = round(cap_multiple * bound_pp, 2)
    total = sum(abs(e.allowed_pp) for e in entries)
    if total > cap + 1e-9:
        scale = cap / total
        for e in entries:
            e.allowed_pp = math.copysign(math.floor(abs(e.allowed_pp) * scale * 100 + 1e-9) / 100, e.allowed_pp)
            if e.allowed_pp != e.sized_pp:
                e.clipped = True
            if e.allowed_pp:
                note = f"scaled down to hold the total of all tilts to the {cap:g} pp cap"
                e.reason = note if e.reason == "within the bound" else f"{e.reason}; {note}"
    return entries, dropped


def assess(
    db: Session, llm: LlmClient, *, client: ClientRow, rows: list[dict], market: MarketData, cfg: Config
) -> Assessment | None:
    """Ask the LLM to choose and size the tilts from the engine. None when there is nothing approved on a held subject to
    tilt on (no LLM call is made)."""
    exposure = exposures(rows, market)
    insights = offered(reports.approved_insights(db), exposure)
    if not insights:
        return None
    bound = cfg.tilt_bound_pp[client.risk_profile]
    result = Assessment(
        status="failed", bound_pp=bound, insights=insights, cap_pp=round(cfg.tilt_total_cap_multiple * bound, 2)
    )
    response = None
    try:
        response = llm.complete(_request(client, exposure, insights))
        proposal = TiltProposal.model_validate(response.content)
    except (LlmError, ValidationError) as e:
        result.error = str(e)[:300]
        result.exchange = exchange_ref(e if isinstance(e, LlmError) else response)
        return result
    result.exchange = exchange_ref(response)
    result.status, result.model, result.prompt_version = "ok", response.model, response.prompt_version
    result.choices = list(proposal.choices)
    result.proposed = [{"insight_id": c.insight_id, "size": c.size, "reason": c.reason} for c in proposal.choices]
    result.entries, result.dropped = size_tilts(
        proposal,
        insights,
        exposure,
        bound_pp=bound,
        confidence_pp=cfg.tilt_confidence_pp,
        cap_multiple=cfg.tilt_total_cap_multiple,
    )
    return result


def tilted_targets(targets: dict[str, float], class_tilts_pp: dict[str, float], bound_pp: float) -> dict[str, float]:
    """Target Allocation after Asset-Class tilts: tilted classes move by their pp, the others absorb the offset pro rata.
    If stacked tilts would push any class's target more than `bound_pp` from its original, all tilts are scaled back so none does."""
    tilts = {c: pp for c, pp in class_tilts_pp.items() if c in targets and pp}
    if not tilts:
        return dict(targets)

    def shifted(scale: float) -> dict[str, float]:
        shift = sum(tilts.values()) * scale / 100
        others = sum(w for c, w in targets.items() if c not in tilts) or 1.0
        out = {c: w + tilts[c] * scale / 100 if c in tilts else w - shift * w / others for c, w in targets.items()}
        out = {c: max(0.0, w) for c, w in out.items()}
        total = sum(out.values())
        return {c: w / total for c, w in out.items()}

    out = shifted(1.0)
    moved = max(abs(out[c] - targets[c]) for c in targets) * 100
    return shifted(bound_pp / moved) if moved > bound_pp + 1e-9 else out


def stored_entries(row: RecommendationTiltRow) -> list[dict]:
    """The row's entries; those stored before sizing existed carried the AI's number as `proposed_pp`."""
    return [{**e, "sized_pp": e.get("sized_pp", e.get("proposed_pp", 0.0))} for e in json.loads(row.entries_json)]


def entry_dicts(a: Assessment) -> list[dict]:
    return [
        {
            "subject_kind": e.subject_kind,
            "subject": e.subject,
            "exposure_pct": e.exposure_pct,
            "sized_pp": e.sized_pp,
            "allowed_pp": e.allowed_pp,
            "neutral": e.neutral,
            "choices": e.choices,
            "clipped": e.clipped,
            "reason": e.reason,
            "insight_ids": e.insight_ids,
            "traded": e.traded,
            "no_trade_cause": e.no_trade_cause,
        }
        for e in a.entries
    ]


def store(db: Session, rec: RecommendationRow, a: Assessment) -> None:
    db.add(
        RecommendationTiltRow(
            recommendation_id=rec.id,
            status=a.status,
            error=a.error,
            bound_pp=a.bound_pp,
            model=a.model,
            prompt_version=a.prompt_version,
            entries_json=json.dumps(entry_dicts(a)),
            dropped_json=json.dumps(a.dropped),
        )
    )
    db.flush()


def _insight_event_ids(db: Session, insights: list[InsightRow]) -> list[int]:
    """The audit events that made each Insight usable: its approval (else its extraction), so lineage reaches the Report."""
    wanted = {i.id: i for i in insights}
    found: dict[int, int] = {}
    for ev in db.scalars(
        select(AuditEventRow).where(AuditEventRow.type == "insight_approved").order_by(AuditEventRow.id)
    ):
        found[json.loads(ev.payload_json).get("insight_id")] = ev.id
    return sorted({found.get(i, wanted[i].extract_event_id) for i in wanted})


def audit_assessment(db: Session, rec: RecommendationRow, a: Assessment) -> int:
    """Record the LLM's proposal and, for a usable one, the engine's bounded outcome. Returns the last event id."""
    scope = dict(portfolio_id=rec.client_id, client_id=rec.client_id, recommendation_id=str(rec.id))
    llm_actor = audit.Actor.system("tilt-proposer", model=a.model, prompt_version=a.prompt_version)
    parents = _insight_event_ids(db, a.insights)
    if a.status != "ok":
        return audit.record(
            db,
            "research_tilt_proposed",
            llm_actor,
            {"status": "failed", "error": a.error, "insight_ids": [i.id for i in a.insights], **a.exchange},
            parents=parents,
            **scope,
        )
    names = {i.id: i.subject for i in a.insights}
    proposed = audit.record(
        db,
        "research_tilt_proposed",
        llm_actor,
        {"status": "ok", "tilts": [{**p, "subject": names.get(p["insight_id"])} for p in a.proposed], **a.exchange},
        parents=parents,
        **scope,
    )
    return audit.record(
        db,
        "research_tilt_applied",
        ENGINE,
        {"bound_pp": a.bound_pp, "dropped": a.dropped, "tilts": entry_dicts(a)},
        parents=[proposed],
        **scope,
    )
