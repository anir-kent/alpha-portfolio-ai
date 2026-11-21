import os
import sqlite3

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from sqlalchemy import select

from app.analysis_runs import AnalysisRuns, mark_stranded_runs_interrupted
from app.copilot_runs import CopilotRuns
from app.db import User, make_session_factory
from app.exchanges import build_llm
from app.rbac import ROLES
from app.report_index import ReportIndex
from app.routers import (
    analysis,
    approvals,
    assistant,
    audit,
    auth,
    config,
    governance,
    grounding,
    health,
    llm_exchanges,
    portfolios,
    recommendations,
    reports,
)
from app.security import hash_password
from app.settings import Settings


def seed_users(session_factory, password: str) -> None:
    if not password:
        raise RuntimeError("APP_SEED_USER_PASSWORD must be set (see .env.example)")
    with session_factory() as db:
        existing = set(db.scalars(select(User.username)))
        for role in ROLES:
            if role not in existing:
                db.add(User(username=role, role=role, password_hash=hash_password(password)))
        db.commit()


def _checkpointer(path: str) -> SqliteSaver:
    """The Copilot graph's checkpoint store, where a turn paused for approval waits to be resumed."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


def create_app(
    settings: Settings | None = None,
    *,
    chat_model: BaseChatModel | None = None,
) -> FastAPI:
    """The app. `chat_model` replaces the one `get_chat_model(settings)` builds for every LLM Graph (tests only)."""
    settings = settings or Settings()
    if settings.llm_api_key and not settings.cohere_api_key:  # live backend: extraction reranks through Cohere
        raise RuntimeError("APP_COHERE_API_KEY must be set when APP_LLM_API_KEY is (reranking calls Cohere directly)")
    app = FastAPI(title="Alpha Portfolio AI", version="0.1.0")
    app.state.settings = settings
    app.state.session_factory = make_session_factory(settings.database_url)
    app.state.checkpointer = _checkpointer(settings.copilot_checkpoint_path)
    app.state.report_index = ReportIndex(settings)
    app.state.llm = build_llm(settings, app.state.session_factory, chat_model=chat_model)
    # Before any run can start, a row with no outcome is from a process that died mid-run. One API process only (ADR-0005)
    mark_stranded_runs_interrupted(app.state.session_factory)
    app.state.analysis_runs = AnalysisRuns(app.state.session_factory)
    app.state.copilot_runs = CopilotRuns(app.state.analysis_runs)
    seed_users(app.state.session_factory, settings.seed_user_password)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for r in (
        auth.router,
        analysis.router,
        approvals.router,
        assistant.router,
        audit.router,
        config.router,
        governance.router,
        grounding.router,
        health.router,
        llm_exchanges.router,
        portfolios.router,
        recommendations.router,
        reports.router,
    ):
        app.include_router(r)
    return app
