"""Result cards: what a Copilot Function shows the Advisor beside the Answer (advisor-copilot spec: Tools, API).

A card holds the engine's figures exactly as the screen it links to serves them, so the two always agree. Cards go to the
user only. The model reads the tool's own PII-free result, never a card.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from app.analysis_runs import RunOutcome, RunStepOut
from app.config_service import Band
from app.routers.analysis import ClassDriftOut, ComponentOut, Queue, QueueRow
from app.routers.portfolios import SuitabilityOut
from app.routers.recommendations import PostTradeSuitability, TiltOut, TradeLineOut


class AttentionCard(BaseModel):
    """Who needs attention now: the top rows of the current Analysis Run's Queue, as the Queue endpoint serves them."""

    kind: Literal["who_needs_attention"] = "who_needs_attention"
    run_id: int
    as_of: str | None
    total_clients: int  # on the whole Queue, of which `rows` are the top
    rows: list[QueueRow]  # in Queue order, by priority score
    link: str = "/queue"  # "Open full Queue"


class ClientCandidate(BaseModel):
    client_id: str
    name: str | None  # masked (None) for a role that may not read Client names
    risk_profile: str


class ClientChoiceCard(BaseModel):
    """The Clients a name matched, for the Advisor to pick one: `focus_client` changed nothing."""

    kind: Literal["client_choice"] = "client_choice"
    candidates: list[ClientCandidate]  # by Client id


class DriftCard(BaseModel):
    """Explain drift: the Focused Client's Asset-Class Drift and Portfolio Drift against the Tolerance Band, as the
    Portfolio endpoint serves them for the current Analysis Run."""

    kind: Literal["explain_drift"] = "explain_drift"
    client_id: str
    run_id: int
    as_of: str
    portfolio_drift_pp: float
    tolerance_band: Band
    asset_classes: list[ClassDriftOut]
    link: str  # the Portfolio screen


class RiskCard(BaseModel):
    """Check risk: the risk component of the Client's priority, with its score and label, as the Queue serves them."""

    kind: Literal["check_risk"] = "check_risk"
    client_id: str
    run_id: int
    as_of: str | None
    risk_profile: str
    score: float
    label: str
    risk: ComponentOut
    link: str


class SuitabilityCard(BaseModel):
    """Check suitability: each Suitability Rule's result for the Portfolio, and for its Recommendation post-trade."""

    kind: Literal["check_suitability"] = "check_suitability"
    client_id: str
    run_id: int
    portfolio: SuitabilityOut
    recommendation_id: int | None  # None: no Recommendation, so nothing post-trade
    post_trade: PostTradeSuitability | None
    link: str


class TiltInsight(BaseModel):
    """An approved Insight behind a Research Tilt, with its Report passage."""

    id: int
    report_id: str
    page: int
    subject_kind: str
    subject: str
    direction: str
    confidence: str
    passage: str


class TiltCard(BaseModel):
    """Suggest Research Tilt: the Recommendation's Research Tilt, with the approved Insights and Report passages behind it."""

    kind: Literal["suggest_research_tilt"] = "suggest_research_tilt"
    client_id: str
    recommendation_id: int
    version: int
    tilt: TiltOut
    source: Literal["rule_based", "agent", "rule_based_fallback"]  # fallback: the agent failed
    trajectory_id: str | None  # the agent's LLM Trajectory: an opaque id, its Exchanges are for llm:read
    insights: list[TiltInsight]  # empty for a role that may not read Insights
    link: str


class TradeLinesCard(BaseModel):
    """Propose Trade Lines: the Recommendation's Trade Lines and the post-trade weights."""

    kind: Literal["propose_trade_lines"] = "propose_trade_lines"
    client_id: str
    recommendation_id: int
    version: int
    status: str
    run_id: int
    total_value: float
    turnover_pct: float
    trade_lines: list[TradeLineOut]  # each with its reasons, cost and realised gain
    realised_short_gain: float
    realised_long_gain: float
    total_cost: float
    post_trade_drift: list[ClassDriftOut]  # against the Target Allocation and, when tilted, the Tilted Target
    tilted_target: dict[str, float] | None
    source: Literal["rule_based", "agent", "rule_based_fallback"]  # fallback: the agent failed
    trajectory_id: str | None  # the agent's LLM Trajectory: an opaque id, its Exchanges are for llm:read
    link: str


class MemoCard(BaseModel):
    """Write advisor memo: the memo just written for the Client's current Recommendation version. Earlier memos are
    kept, and this is the newest."""

    kind: Literal["write_memo"] = "write_memo"
    client_id: str
    recommendation_id: int
    version: int
    memo_id: int
    status: Literal["complete", "failed"]
    memo: str | None  # built by the engine from its figures plus the grounded claims; None when the step failed
    created_at: str
    claims_total: int
    claims_grounded: int
    link: str


class RunCard(BaseModel):
    """Run Analysis: the Analysis Run the turn started, with its outcome and each Run Step as it ended. The live progress
    card shows the same Run Steps from the run's progress stream while the run goes."""

    kind: Literal["run_analysis"] = "run_analysis"
    run_id: int
    outcome: RunOutcome
    started_at: str
    finished_at: str | None
    portfolios: int | None  # scored, from the Score Portfolios step
    steps: list[RunStepOut]
    link: str = "/queue"


ResultCard = Annotated[
    AttentionCard
    | ClientChoiceCard
    | DriftCard
    | RiskCard
    | SuitabilityCard
    | TiltCard
    | TradeLinesCard
    | MemoCard
    | RunCard,
    Field(discriminator="kind"),
]


CARDS = TypeAdapter(list[ResultCard])


def attention_card(queue: Queue, top: int) -> AttentionCard:
    """The card of `queue`'s first `top` rows. `queue` is from a completed Analysis Run (its `run_id` is set)."""
    if queue.run_id is None:
        raise ValueError("no Analysis Run has completed, so there is no Queue to show")
    return AttentionCard(run_id=queue.run_id, as_of=queue.as_of, total_clients=len(queue.items), rows=queue.items[:top])
