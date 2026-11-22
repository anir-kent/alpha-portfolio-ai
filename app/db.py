from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, Engine, ForeignKey, String, Text, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True)
    role: Mapped[str] = mapped_column(String)
    password_hash: Mapped[str] = mapped_column(String)


class SessionRow(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConfigRow(Base):
    __tablename__ = "config"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)


class AuditEventRow(Base):
    """Append-only, hash-chained audit event (ADR-0002). Never updated or deleted."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String, index=True)
    actor_kind: Mapped[str] = mapped_column(String)
    actor_name: Mapped[str] = mapped_column(String, index=True)
    actor_role: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String, nullable=True)
    timestamp: Mapped[str] = mapped_column(String, index=True)  # fixed-format UTC ISO, hashed as stored
    payload_json: Mapped[str] = mapped_column(Text)
    parent_ids_json: Mapped[str] = mapped_column(Text)
    portfolio_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    client_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    recommendation_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    report_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    previous_hash: Mapped[str] = mapped_column(String, unique=True)  # one successor per link
    hash: Mapped[str] = mapped_column(String)


class LlmExchangeRow(Base):
    """One request and reply through the LLM interface (ADR-0004). Append-only: written once, never updated or deleted.
    `hash` is a SHA-256 over the content fields (everything but `id`); the calling step's Audit Event references it.
    `trajectory_id` and `trajectory_position` place the request in its LLM Trajectory (ADR-0010); both are None on rows written
    before Trajectories existed, each of which is a Trajectory of one."""

    __tablename__ = "llm_exchanges"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[str] = mapped_column(String, index=True)
    task: Mapped[str] = mapped_column(String, index=True)
    prompt_version: Mapped[str] = mapped_column(String, index=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    mode: Mapped[str] = mapped_column(
        String, index=True
    )  # "live" for every Exchange now; rows from before recorded mode was removed say "recorded" and keep their hash
    endpoint_host: Mapped[str | None] = mapped_column(String, nullable=True)
    system_text: Mapped[str] = mapped_column(Text)
    user_prompt: Mapped[str] = mapped_column(Text)
    reply_schema_json: Mapped[str] = mapped_column(Text)
    messages_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # exactly what was sent (live only)
    raw_reply: Mapped[str | None] = mapped_column(Text, nullable=True)  # before parsing (live only)
    parsed_content_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(nullable=True)
    outcome: Mapped[str] = mapped_column(String, index=True)  # ok | error (transport only)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    trajectory_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    trajectory_position: Mapped[int | None] = mapped_column(nullable=True)  # 0-based within the Trajectory
    # The Graph Node of the LLM Graph that made the call (ADR-0011); None on rows written before LLM Graphs.
    graph_node: Mapped[str | None] = mapped_column(String, nullable=True)
    hash: Mapped[str] = mapped_column(String)


class ClientRow(Base):
    """Synthetic Client (ADR-0003). name and email are the sensitive fields masked by role."""

    __tablename__ = "clients"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    email: Mapped[str] = mapped_column(String)
    risk_profile: Mapped[str] = mapped_column(String, index=True)
    objective: Mapped[str] = mapped_column(String)
    horizon_years: Mapped[int] = mapped_column()
    liquidity_needs_pct: Mapped[float] = mapped_column()
    review_due: Mapped[str] = mapped_column(String)  # ISO date


class AccountRow(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    tax_status: Mapped[str] = mapped_column(String)  # taxable | tax_advantaged


class HoldingRow(Base):
    __tablename__ = "holdings"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    symbol: Mapped[str] = mapped_column(String)


class TaxLotRow(Base):
    """One acquisition within a Holding. The Holding's quantity is the sum of its lots, its cost basis their average."""

    __tablename__ = "tax_lots"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    holding_id: Mapped[int] = mapped_column(ForeignKey("holdings.id"), index=True)
    acquired: Mapped[str] = mapped_column(String)  # ISO date
    quantity: Mapped[int] = mapped_column()
    cost_per_unit: Mapped[float] = mapped_column()


class TargetRow(Base):
    """Target Allocation: intended weight (0-1) of one Asset Class for one Client."""

    __tablename__ = "target_allocations"
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    asset_class: Mapped[str] = mapped_column(String, primary_key=True)
    weight: Mapped[float] = mapped_column()


class RestrictionRow(Base):
    __tablename__ = "restrictions"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    kind: Mapped[str] = mapped_column(String)  # instrument | sector
    value: Mapped[str] = mapped_column(String)


class AnalysisRunRow(Base):
    """One on-demand analysis run. The highest id is the current run; earlier runs are superseded."""

    __tablename__ = "analysis_runs"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    started_at: Mapped[str] = mapped_column(String)
    actor_name: Mapped[str] = mapped_column(String)
    as_of: Mapped[str] = mapped_column(String)  # review-due and urgency are measured at this date
    config_json: Mapped[str] = mapped_column(Text)  # config in force for this run
    completed: Mapped[bool] = mapped_column(default=False)  # results recorded: only completed runs can be current
    # completed | completed_with_warnings | failed | interrupted; null while the run is in flight (ADR-0005)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String, nullable=True)
    steps_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # the Run Step results, saved when the run ends


class PriorityResultRow(Base):
    __tablename__ = "priority_results"
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id"), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    score: Mapped[float] = mapped_column(index=True)
    label: Mapped[str] = mapped_column(String, index=True)
    risk_profile: Mapped[str] = mapped_column(String, index=True)
    review_due: Mapped[str] = mapped_column(String, index=True)
    days_past_due: Mapped[int] = mapped_column()
    sla_breached: Mapped[bool] = mapped_column()
    portfolio_drift_pp: Mapped[float] = mapped_column()
    total_value: Mapped[float] = mapped_column()
    components_json: Mapped[str] = mapped_column(Text)
    drift_json: Mapped[str] = mapped_column(Text)


class SuitabilityResultRow(Base):
    """Suitability Rule results for one Portfolio in one analysis run."""

    __tablename__ = "suitability_results"
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id"), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String, index=True)  # worst rule status
    results_json: Mapped[str] = mapped_column(Text)


class RecommendationRow(Base):
    """One version of a Recommendation. A modification adds a new row linked by parent_id; versions are never edited
    except for their status."""

    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    root_id: Mapped[int] = mapped_column(index=True)  # id of version 1
    parent_id: Mapped[int | None] = mapped_column(nullable=True)
    version: Mapped[int] = mapped_column()
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id"))
    status: Mapped[str] = mapped_column(
        String, index=True
    )  # pending_advisor | pending_compliance | pending_committee | approved | rejected | superseded
    created_at: Mapped[str] = mapped_column(String)
    created_by: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(Text)
    total_value: Mapped[float] = mapped_column()
    turnover_pct: Mapped[float] = mapped_column()
    trade_lines_json: Mapped[str] = mapped_column(Text)
    suitability_status: Mapped[str] = mapped_column(String)  # worst post-trade rule status
    suitability_json: Mapped[str] = mapped_column(Text)
    post_trade_drift_json: Mapped[str] = mapped_column(Text)
    tilted_target_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # {asset class: percent}, when tilted
    # Where the Trade Lines came from: rule_based (no agent ran), agent (a validated Rebalancing Plan), or
    # rule_based_fallback (the Rebalancing Agent ran and failed). Only this and `status` change after drafting.
    source: Mapped[str] = mapped_column(String, default="rule_based", server_default="rule_based")
    trajectory_id: Mapped[str | None] = mapped_column(String, nullable=True)  # the agent run's LLM Trajectory


class DecisionRow(Base):
    """A human's accept, modify or reject of one Recommendation version, with rationale."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    recommendation_id: Mapped[int] = mapped_column(ForeignKey("recommendations.id"), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    action: Mapped[str] = mapped_column(String)  # accept | reject | modify
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_name: Mapped[str] = mapped_column(String)
    actor_role: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String)
    resulting_status: Mapped[str] = mapped_column(String)
    resulting_recommendation_id: Mapped[int | None] = mapped_column(nullable=True)  # the new version, on modify


class ReportRow(Base):
    """A source document. Pages are stored so Insight citations can be checked and shown."""

    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    filename: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # pdf | text
    uploaded_by: Mapped[str] = mapped_column(String)
    uploaded_at: Mapped[str] = mapped_column(String)
    page_count: Mapped[int] = mapped_column()
    human_verified: Mapped[bool] = mapped_column(default=False)  # seeded, not machine-extracted
    extraction_status: Mapped[str] = mapped_column(String)  # complete | failed | seeded
    extraction_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReportPageRow(Base):
    __tablename__ = "report_pages"
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), primary_key=True)
    page: Mapped[int] = mapped_column(primary_key=True)  # 1-based
    text: Mapped[str] = mapped_column(Text)


class ReportChunkRow(Base):
    """One Chunk of a Report (the record of truth of the Report Index; the vector store can be rebuilt from it)."""

    __tablename__ = "report_chunk"
    id: Mapped[str] = mapped_column(String, primary_key=True)  # uuid5 of the Report id and the Chunk index
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    chunk_index: Mapped[int] = mapped_column()
    page: Mapped[int] = mapped_column()  # 1-based; 1 for a format with no pages (Markdown, DOCX)
    headings: Mapped[str] = mapped_column(Text, default="")  # section headings, joined by " > "
    text: Mapped[str] = mapped_column(Text)


class InsightRow(Base):
    """A cited claim from a Report. Pending until a Research Analyst approves; only approved ones are usable."""

    __tablename__ = "insights"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    subject_kind: Mapped[str] = mapped_column(String)  # sector | asset_class
    subject: Mapped[str] = mapped_column(String, index=True)
    direction: Mapped[str] = mapped_column(String)  # positive | neutral | negative
    confidence: Mapped[str] = mapped_column(String)  # low | medium | high
    page: Mapped[int] = mapped_column()
    passage: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, index=True)  # pending | approved | rejected
    human_verified: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[str] = mapped_column(String)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    extract_event_id: Mapped[int] = mapped_column()  # the audit event that produced it
    chunk_id: Mapped[str | None] = mapped_column(String, nullable=True)  # the cited Chunk; None before the Report Index


class GroundingResultRow(Base):
    """One claim's grounding verdict. Kept per claim so the AI quality panel can aggregate pass rates and flag reasons."""

    __tablename__ = "grounding_results"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    check_id: Mapped[str] = mapped_column(String, index=True)  # one validation call
    recommendation_id: Mapped[int | None] = mapped_column(ForeignKey("recommendations.id"), index=True, nullable=True)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("analysis_runs.id"), index=True, nullable=True
    )  # a priority narrative's claims
    client_id: Mapped[str | None] = mapped_column(
        ForeignKey("clients.id"), index=True, nullable=True
    )  # None when the figure set spans Clients (the Queue)
    subject_kind: Mapped[str | None] = mapped_column(String, nullable=True)  # any other subject, e.g. assistant_turn
    subject_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    claim_index: Mapped[int] = mapped_column()
    text: Mapped[str] = mapped_column(Text)
    asset: Mapped[str | None] = mapped_column(String, nullable=True)
    citations_json: Mapped[str] = mapped_column(Text)
    grounded: Mapped[bool] = mapped_column(index=True)
    issues_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, index=True)


class FixtureRunRow(Base):
    """One run of the adversarial grounding fixtures: what each fixture was expected to trigger and what the validator did."""

    __tablename__ = "fixture_runs"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ran_at: Mapped[str] = mapped_column(String, index=True)
    ran_by: Mapped[str] = mapped_column(String)
    results_json: Mapped[str] = mapped_column(Text)


class RecommendationTiltRow(Base):
    """The Research Tilt attempt for one Recommendation: what the LLM proposed and what the engine allowed, per subject
    (sector or Asset Class), or that the attempt failed and the plain rule-based Recommendation stands."""

    __tablename__ = "recommendation_tilts"
    recommendation_id: Mapped[int] = mapped_column(ForeignKey("recommendations.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String)  # ok | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    bound_pp: Mapped[float] = mapped_column()  # the bound in force when clipped
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[str] = mapped_column(String)
    entries_json: Mapped[str] = mapped_column(
        Text
    )  # [{subject_kind, subject, exposure_pct, sized_pp, allowed_pp, clipped, reason, insight_ids, neutral, choices}]
    dropped_json: Mapped[str] = mapped_column(Text)


class RecommendationNarrativeRow(Base):
    """One generated advisor memo for a Recommendation; its claims and flags are GroundingResultRows of `check_id`.
    Append-only: the run writes the first, a Copilot memo adds another, and the newest is the one shown."""

    __tablename__ = "recommendation_narratives"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    recommendation_id: Mapped[int] = mapped_column(ForeignKey("recommendations.id"), index=True)
    status: Mapped[str] = mapped_column(String)  # complete | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    check_id: Mapped[str | None] = mapped_column(String, nullable=True)
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String)


class PriorityNarrativeRow(Base):
    """The "why this client, why now" narrative for one queue row; its claims and flags are GroundingResultRows of `check_id`."""

    __tablename__ = "priority_narratives"
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id"), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String)  # complete | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    check_id: Mapped[str | None] = mapped_column(String, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # built by the engine from grounded claims only
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String)


class ConversationRow(Base):
    """One user's Assistant Conversation within one login session (ADR-0006). It ends at logout or session expiry and
    is never resumed; `session_token_hash` names the server-side session row it belongs to."""

    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    session_token_hash: Mapped[str] = mapped_column(String, index=True)
    started_at: Mapped[str] = mapped_column(String)
    ended_at: Mapped[str | None] = mapped_column(String, nullable=True)


class AssistantTurnRow(Base):
    """One Question and its outcome (ADR-0006). Append-only: written once, never updated or deleted."""

    __tablename__ = "assistant_turns"
    __table_args__ = (UniqueConstraint("conversation_id", "seq"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    seq: Mapped[int] = mapped_column()  # 1-based within the Conversation
    created_at: Mapped[str] = mapped_column(String)
    question: Mapped[str] = mapped_column(Text)
    screen_json: Mapped[str] = mapped_column(Text)  # the screen identity the browser sent
    screen_context_hash: Mapped[str | None] = mapped_column(String, nullable=True)  # None when nothing was readable
    outcome: Mapped[str] = mapped_column(String, index=True)  # answered | refused | failed
    answer_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    grounding_check_id: Mapped[str | None] = mapped_column(String, nullable=True)
    exchange_id: Mapped[int | None] = mapped_column(nullable=True)
    exchange_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    trajectory_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String, nullable=True)  # a failed turn's reason, else None
    cards_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # the turn's result cards, in order
    workflow_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # the workflow state as the turn ended


class CopilotInterruptRow(Base):
    """A Copilot turn paused for the Advisor's approval of a write (spec: Human-in-the-loop via interrupts). It holds
    what the confirm card shows and what a resume needs to rebuild the turn; the LangGraph checkpoint (thread
    `thread_id`) is used only to pause and resume. The Conversation's turns and the Audit Events stay the record: the
    turn is stored when it completes, and each decision is an Audit Event. `status` is the only field that changes."""

    __tablename__ = "copilot_interrupts"
    id: Mapped[str] = mapped_column(String, primary_key=True)  # LangGraph's interrupt id
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String)
    resolved_at: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, index=True)  # pending | approved | rejected | cancelled
    question: Mapped[str] = mapped_column(Text)
    screen_json: Mapped[str] = mapped_column(Text)
    screen_context_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    request_user: Mapped[str] = mapped_column(Text)  # the turn's first prompt, as the model was sent it
    trajectory_id: Mapped[str] = mapped_column(String)  # the turn's LLM Trajectory, which the resume continues
    function: Mapped[str] = mapped_column(String)
    payload_json: Mapped[str] = mapped_column(Text)  # what the confirm card is about
    state_json: Mapped[str] = mapped_column(Text)  # the turn's figures, steps, cards and workflow state when it paused


def make_session_factory(url: str) -> sessionmaker:
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
        else:
            path = url.removeprefix("sqlite:///")
            import os

            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    _move_holdings_to_tax_lots(engine)
    _add_run_outcome_columns(engine)
    _generalise_grounding_results(engine)
    _add_turn_columns(engine)
    _add_exchange_trajectory(engine)
    _add_exchange_graph_node(engine)
    _add_insight_chunk_id(engine)
    _make_narratives_append_only(engine)
    _add_tilted_target(engine)
    _add_recommendation_source(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _move_holdings_to_tax_lots(engine: Engine) -> None:
    """An existing database kept a quantity and cost basis on each Holding: afterwards each Holding has one Tax Lot with
    those figures (acquired two years ago, as the old rows had no date) and the two columns are gone."""
    with engine.begin() as conn:
        if "quantity" not in {c["name"] for c in inspect(conn).get_columns("holdings")}:
            return
        acquired = (date.today() - timedelta(days=730)).isoformat()
        conn.execute(
            text(
                "INSERT INTO tax_lots (holding_id, acquired, quantity, cost_per_unit) "
                "SELECT id, :acquired, quantity, cost_basis_per_unit FROM holdings "
                "WHERE id NOT IN (SELECT holding_id FROM tax_lots)"
            ),
            {"acquired": acquired},
        )
        conn.execute(text("ALTER TABLE holdings DROP COLUMN quantity"))
        conn.execute(text("ALTER TABLE holdings DROP COLUMN cost_basis_per_unit"))


def _add_tilted_target(engine: Engine) -> None:
    """An existing database predates the Tilted Target: afterwards every Recommendation has the column, empty for older ones."""
    with engine.begin() as conn:
        if "tilted_target_json" not in {c["name"] for c in inspect(conn).get_columns("recommendations")}:
            conn.execute(text("ALTER TABLE recommendations ADD COLUMN tilted_target_json TEXT"))


def _add_recommendation_source(engine: Engine) -> None:
    """An existing database predates the Rebalancing Agent: its Recommendations are all rule-based."""
    with engine.begin() as conn:
        have = {c["name"] for c in inspect(conn).get_columns("recommendations")}
        if "source" not in have:
            conn.execute(text("ALTER TABLE recommendations ADD COLUMN source VARCHAR NOT NULL DEFAULT 'rule_based'"))
        if "trajectory_id" not in have:
            conn.execute(text("ALTER TABLE recommendations ADD COLUMN trajectory_id VARCHAR"))


def _make_narratives_append_only(engine: Engine) -> None:
    """An existing database keyed its memos by Recommendation, so a Recommendation had one: rebuild the table with its
    own id, the memos kept as they are."""
    if engine.dialect.name != "sqlite" or inspect(engine).get_pk_constraint("recommendation_narratives")[
        "constrained_columns"
    ] != ["recommendation_id"]:
        return
    columns = "recommendation_id, status, error, check_id, memo, model, prompt_version, created_at"
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE recommendation_narratives RENAME TO recommendation_narratives_old"))
        Base.metadata.tables[RecommendationNarrativeRow.__tablename__].create(conn)
        conn.execute(
            text(
                f"INSERT INTO recommendation_narratives ({columns}) "
                f"SELECT {columns} FROM recommendation_narratives_old ORDER BY rowid"
            )
        )
        conn.execute(text("DROP TABLE recommendation_narratives_old"))


def _add_run_outcome_columns(engine) -> None:
    """An existing database predates the Analysis Run outcome columns: add them, and mark its completed runs completed."""
    existing = {c["name"] for c in inspect(engine).get_columns("analysis_runs")}
    if "outcome" in existing:
        return
    with engine.begin() as conn:
        for name, kind in (("outcome", "VARCHAR"), ("finished_at", "VARCHAR"), ("steps_json", "TEXT")):
            if name not in existing:
                conn.execute(text(f"ALTER TABLE analysis_runs ADD COLUMN {name} {kind}"))
        conn.execute(text("UPDATE analysis_runs SET outcome = 'completed' WHERE completed"))


def _add_turn_columns(engine: Engine) -> None:
    """Add failure reasons, Trajectory summaries and result cards and workflow state idempotently; older turns keep their safe defaults."""
    with engine.begin() as conn:
        existing = {c["name"] for c in inspect(conn).get_columns("assistant_turns")}
        for name, kind in (
            ("failure_reason", "VARCHAR"),
            ("trajectory_json", "TEXT"),
            ("cards_json", "TEXT"),
            ("workflow_json", "TEXT"),
        ):
            if name not in existing:
                conn.execute(text(f"ALTER TABLE assistant_turns ADD COLUMN {name} {kind}"))


def _add_exchange_trajectory(engine: Engine) -> None:
    """An existing database predates LLM Trajectories: afterwards every Exchange has a `trajectory_id` and `trajectory_position`
    column, empty for older rows, whose stored hashes stay valid because the digest leaves empty ones out."""
    with engine.begin() as conn:
        existing = {c["name"] for c in inspect(conn).get_columns("llm_exchanges")}
        for name, kind in (("trajectory_id", "VARCHAR"), ("trajectory_position", "INTEGER")):
            if name not in existing:
                conn.execute(text(f"ALTER TABLE llm_exchanges ADD COLUMN {name} {kind}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_llm_exchanges_trajectory_id ON llm_exchanges (trajectory_id)"))


def _add_exchange_graph_node(engine: Engine) -> None:
    """An existing database predates LLM Graphs (ADR-0011): afterwards every Exchange has a `graph_node` column, empty
    for older rows, whose stored hashes stay valid because the digest leaves an empty one out."""
    with engine.begin() as conn:
        if "graph_node" not in {c["name"] for c in inspect(conn).get_columns("llm_exchanges")}:
            conn.execute(text("ALTER TABLE llm_exchanges ADD COLUMN graph_node VARCHAR"))


def _add_insight_chunk_id(engine: Engine) -> None:
    """An existing database predates the Report Index (ADR-0012): afterwards every Insight has a `chunk_id` column, empty
    for the Insights extracted before it. The `report_chunk` table itself is created with the others."""
    with engine.begin() as conn:
        if "chunk_id" not in {c["name"] for c in inspect(conn).get_columns("insights")}:
            conn.execute(text("ALTER TABLE insights ADD COLUMN chunk_id VARCHAR"))


def _generalise_grounding_results(engine: Engine) -> None:
    """An existing database predates checks tied to no Client: afterwards `client_id` is optional and the subject
    columns exist, with every stored grounding result kept."""
    existing = [c["name"] for c in inspect(engine).get_columns("grounding_results")]
    if "subject_kind" in existing:
        return
    table = Base.metadata.tables["grounding_results"]
    with engine.begin() as conn:  # SQLite cannot drop NOT NULL in place: rebuild the table and copy the rows across
        conn.execute(text("ALTER TABLE grounding_results RENAME TO grounding_results_old"))
        for index in inspect(conn).get_indexes("grounding_results_old"):  # names would clash with the new table's
            conn.execute(text(f'DROP INDEX "{index["name"]}"'))
        table.create(conn)
        columns = ", ".join(existing)
        conn.execute(text(f"INSERT INTO grounding_results ({columns}) SELECT {columns} FROM grounding_results_old"))
        conn.execute(text("DROP TABLE grounding_results_old"))
