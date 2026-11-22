"""Grounding validator: every LLM claim must be traceable (spec: responsible GenAI usage, ADR-0001).

A claim is grounded only if it carries at least one citation, every Report citation names a real Report and page and
quotes it verbatim, every engine citation names a figure in the figure set it is checked against (a Recommendation's, a
priority result's, or one tied to no Client such as the Queue's), and every number in the claim text equals a cited
engine figure at the precision the claim states. A claim that calls a view on an asset (sector, Asset Class or
Instrument) also needs a Report citation: engine figures alone cannot support a view.

Ungrounded claims are never dropped: they are flagged with the reasons, kept out of memos (`memo_claims`) and stay
visible to the Advisor.
"""

import json
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, research_tilt
from app.db import (
    GroundingResultRow,
    PriorityResultRow,
    RecommendationRow,
    RecommendationTiltRow,
    ReportPageRow,
    ReportRow,
)
from app.reports import passage_on_page

VALIDATOR = audit.Actor.system("grounding-validator")

IssueCode = Literal[
    "uncited",
    "report_not_found",
    "page_not_found",
    "quote_not_found",
    "unknown_engine_figure",
    "number_mismatch",
    "asset_call_needs_report",
]


class ReportCitation(BaseModel):
    kind: Literal["report"]
    report_id: str
    page: int
    quote: str


class EngineCitation(BaseModel):
    kind: Literal["engine"]
    figure: str


Citation = Annotated[ReportCitation | EngineCitation, Field(discriminator="kind")]


class Claim(BaseModel):
    text: str
    asset: str | None = None  # the sector, Asset Class or Instrument the claim takes a view on, if any
    citations: list[Citation] = []


class Issue(BaseModel):
    code: IssueCode
    message: str


class CheckSubject(BaseModel):
    """What a check is about when it is neither a Recommendation nor a priority result."""

    subject_kind: Literal["assistant_turn"]
    subject_id: str


class ClaimResult(BaseModel):
    index: int
    text: str
    asset: str | None
    citations: list[Citation]
    grounded: bool
    issues: list[Issue]


def memo_claims(results: Iterable[ClaimResult]) -> list[ClaimResult]:
    """The only claims a memo may use."""
    return [r for r in results if r.grounded]


def summarise(results: Iterable) -> dict[str, int]:
    grounded = [r.grounded for r in results]
    return {"total": len(grounded), "grounded": sum(grounded), "ungrounded": len(grounded) - sum(grounded)}


# --- engine figures ---------------------------------------------------------------------------------------------

DRIFT_KEYS = ("actual_pct", "target_pct", "signed_pp", "drift_pp")


def drift_figures(scope: str, rows: Iterable[dict]) -> dict[str, float]:
    """Asset-Class Drift rows as named figures, `<scope>.<Asset Class>.<key>`: the one naming every figure set shares."""
    return {f"{scope}.{row['asset_class']}.{key}": row[key] for row in rows for key in DRIFT_KEYS}


def plan_figures(
    *,
    total_value: float,
    turnover_pct: float,
    trade_lines: list[dict],
    post_trade_drift: list[dict],
    tilt_bound_pp: float | None = None,
    tilt_entries: Iterable[dict] = (),
) -> dict[str, float]:
    """The figures of a plan's priced Trade Lines, post-trade drift and Research Tilt, by name: what a stored
    Recommendation exposes and what the Rebalancing Agent's what-if shows it, so a Claim can cite either."""
    f: dict[str, float] = {
        "total_value": total_value,
        "turnover_pct": turnover_pct,
        "trade_line_count": float(len(trade_lines)),
    }
    for key, name in (
        ("cost", "total_cost"),
        ("realised_short_gain", "realised_short_gain"),
        ("realised_long_gain", "realised_long_gain"),
    ):
        f[name] = round(
            sum(line.get(key, 0.0) for line in trade_lines), 2
        )  # the plan's totals, as its screen shows them
    for line in trade_lines:
        base = f"trade_line.{line['symbol']}"
        for key in ("amount", "quantity", "pct_of_portfolio", "cost", "realised_short_gain", "realised_long_gain"):
            f[f"{base}.{key}"] = f.get(f"{base}.{key}", 0.0) + line.get(
                key, 0.0
            )  # one symbol may trade in several Accounts
        f.setdefault(f"{base}.price", line["price"])
    f.update(drift_figures("post_trade_drift", post_trade_drift))
    if tilt_bound_pp is not None:  # what the agent's choices sized to and the engine allowed are engine-owned figures
        f["tilt.bound_pp"] = tilt_bound_pp
        for e in tilt_entries:
            for key in ("exposure_pct", "sized_pp", "allowed_pp"):
                f[f"tilt.{e['subject']}.{key}"] = e[key]
    return f


def engine_figures(db: Session, rec: RecommendationRow) -> dict[str, float]:
    """Every number the engine produced for this Recommendation, by name."""
    tilt = db.get(RecommendationTiltRow, rec.id)
    ok = tilt is not None and tilt.status == "ok"
    f = plan_figures(
        total_value=rec.total_value,
        turnover_pct=rec.turnover_pct,
        trade_lines=json.loads(rec.trade_lines_json),
        post_trade_drift=json.loads(rec.post_trade_drift_json),
        tilt_bound_pp=tilt.bound_pp if tilt is not None and ok else None,
        tilt_entries=research_tilt.stored_entries(tilt) if tilt is not None and ok else (),
    )
    prio = db.get(PriorityResultRow, (rec.run_id, rec.client_id))
    if prio is not None:
        f["priority_score"], f["portfolio_drift_pp"] = prio.score, prio.portfolio_drift_pp
        f["days_past_due"] = float(prio.days_past_due)
        f.update(drift_figures("drift", json.loads(prio.drift_json)))
    return f


_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w.])\.\d+")


def numbers_in(text: str) -> list[tuple[str, float, int]]:
    """(as written, value, decimals stated) for each number in the text. Thousands separators are ignored."""
    out = []
    for m in _NUMBER.finditer(text):
        raw = m.group().rstrip(",")
        clean = raw.replace(",", "")
        out.append((raw, float(clean), len(clean.split(".")[1]) if "." in clean else 0))
    return out


def number_matches(value: float, decimals: int, figures: Iterable[float]) -> bool:
    """Equal to some engine figure when rounded to the stated precision (sign is not compared: wording carries it)."""
    return any(round(abs(f), decimals) == round(value, decimals) for f in figures)


# --- validation -------------------------------------------------------------------------------------------------


def _check_report_citation(db: Session, c: ReportCitation) -> Issue | None:
    if db.get(ReportRow, c.report_id) is None:
        return Issue(code="report_not_found", message=f"Report {c.report_id} does not exist")
    page = db.get(ReportPageRow, (c.report_id, c.page))
    if page is None:
        return Issue(code="page_not_found", message=f"Report {c.report_id} has no page {c.page}")
    if not passage_on_page(c.quote, page.text):
        return Issue(code="quote_not_found", message=f"Quote does not appear on {c.report_id} page {c.page}")
    return None


def validate_claim(db: Session, claim: Claim, index: int, figures: dict[str, float]) -> ClaimResult:
    issues: list[Issue] = []
    if not claim.citations:
        issues.append(Issue(code="uncited", message="Claim has no citation"))
    for c in claim.citations:
        if isinstance(c, ReportCitation):
            issue = _check_report_citation(db, c)
        elif c.figure not in figures:
            issue = Issue(code="unknown_engine_figure", message=f"The engine produced no figure named '{c.figure}'")
        else:
            issue = None
        if issue:
            issues.append(issue)
    if claim.asset and claim.citations and not any(isinstance(c, ReportCitation) for c in claim.citations):
        issues.append(Issue(code="asset_call_needs_report", message=f"A view on {claim.asset} needs a Report citation"))
    cited = [figures[c.figure] for c in claim.citations if isinstance(c, EngineCitation) and c.figure in figures]
    for raw, value, decimals in numbers_in(claim.text):  # a number must match a figure the claim itself cites
        if not number_matches(value, decimals, cited):
            issues.append(Issue(code="number_mismatch", message=f"{raw} does not match a cited engine figure"))
    return ClaimResult(
        index=index,
        text=claim.text,
        asset=claim.asset,
        citations=claim.citations,
        grounded=not issues,
        issues=issues,
    )


def validate(db: Session, rec: RecommendationRow, claims: list[Claim]) -> tuple[str, list[ClaimResult]]:
    """Validate, store and audit one batch of claims about a Recommendation. Returns (check id, one result per claim in order)."""
    return validate_figures(
        db,
        claims,
        engine_figures(db, rec),
        client_id=rec.client_id,
        recommendation_id=rec.id,
    )


def validate_figures(
    db: Session,
    claims: list[Claim],
    figures: dict[str, float],
    *,
    client_id: str | None,
    recommendation_id: int | None = None,
    run_id: int | None = None,
    subject: CheckSubject | None = None,
    parents: Iterable[int] = (),
) -> tuple[str, list[ClaimResult]]:
    """Validate, store and audit claims against any engine figure set: a Recommendation's, a priority result's, or one
    tied to no Client (the Queue). The stored check and its Audit Events carry whichever links are given."""
    results = [validate_claim(db, c, i, figures) for i, c in enumerate(claims)]
    subject_ref = {} if subject is None else subject.model_dump()
    check_id = "GRD-" + uuid.uuid4().hex[:8]
    now = audit.format_ts(datetime.now(UTC))
    db.add_all(
        GroundingResultRow(
            check_id=check_id,
            recommendation_id=recommendation_id,
            run_id=run_id,
            client_id=client_id,
            **subject_ref,
            claim_index=r.index,
            text=r.text,
            asset=r.asset,
            citations_json=json.dumps([c.model_dump() for c in r.citations]),
            grounded=r.grounded,
            issues_json=json.dumps([i.model_dump() for i in r.issues]),
            created_at=now,
        )
        for r in results
    )
    db.commit()
    scope = dict(
        portfolio_id=client_id,
        client_id=client_id,
        recommendation_id=None if recommendation_id is None else str(recommendation_id),
    )
    checked = audit.record(
        db,
        "grounding_checked",
        VALIDATOR,
        {
            "check_id": check_id,
            "summary": summarise(results),
            "figure_count": len(figures),
            **({"run_id": run_id} if run_id is not None else {}),
            **subject_ref,
        },
        parents=parents,
        **scope,
    )
    for r in results:
        if not r.grounded:
            audit.record(
                db,
                "claim_ungrounded",
                VALIDATOR,
                {
                    "check_id": check_id,
                    "claim_index": r.index,
                    "text": r.text,
                    "asset": r.asset,
                    "issues": [i.model_dump() for i in r.issues],
                    **subject_ref,
                },
                parents=[checked],
                **scope,
            )
    return check_id, results


def latest_results(db: Session, recommendation_id: int) -> list[ClaimResult]:
    """All results (grounded or not) of the most recent check, in claim order."""
    check_id = db.scalar(
        select(GroundingResultRow.check_id)
        .where(GroundingResultRow.recommendation_id == recommendation_id)
        .order_by(GroundingResultRow.id.desc())
        .limit(1)
    )
    return [] if check_id is None else results_for(db, check_id)


def results_for(db: Session, check_id: str) -> list[ClaimResult]:
    rows = db.scalars(
        select(GroundingResultRow)
        .where(GroundingResultRow.check_id == check_id)
        .order_by(GroundingResultRow.claim_index)
    )
    return [
        ClaimResult(
            index=r.claim_index,
            text=r.text,
            asset=r.asset,
            citations=json.loads(r.citations_json),
            grounded=r.grounded,
            issues=json.loads(r.issues_json),
        )
        for r in rows
    ]
