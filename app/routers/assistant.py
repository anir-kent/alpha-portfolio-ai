"""Copilot API (sme-assistant spec, API contract; advisor-copilot spec: API). Every endpoint requires `assistant:use`."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import assistant, screen_context
from app.assistant import Conversation, Turn
from app.copilot_runs import CopilotRuns
from app.db import SessionRow, User
from app.deps import find_session, get_copilot_runs, get_db, get_llm, get_market, require
from app.exchanges import ModelLlm
from app.market_data import MarketData
from app.screen_context import ScreenIdentity, ScreenKind

router = APIRouter(prefix="/api/copilot", tags=["copilot"])


def _session(db: Session, request: Request) -> SessionRow:
    session = find_session(db, request)
    if session is None:  # expired between authentication and here
        raise HTTPException(401, "Not authenticated")
    return session


class LimitDetail(BaseModel):
    detail: str  # the plain message the drawer shows as is


class QuestionIn(BaseModel):
    question: str = Field(min_length=1)
    screen: ScreenIdentity


@router.post(
    "/questions",
    response_model=Turn,
    responses={
        400: {"model": LimitDetail, "description": "The Question is longer than the configured limit"},
        429: {
            "model": LimitDetail,
            "description": "A per-Conversation or per-user-per-hour limit is hit. Retry-After is set for the hourly one",
        },
    },
    operation_id="askCopilot",
)
def ask(
    body: QuestionIn,
    request: Request,
    user: User = Depends(require("assistant:use")),
    db: Session = Depends(get_db),
    llm: ModelLlm = Depends(get_llm),
    market: MarketData = Depends(get_market),
    runs: CopilotRuns = Depends(get_copilot_runs),
):
    session = _session(db, request)
    try:
        return assistant.ask(
            db,
            llm,
            market,
            user,
            session,
            body.question.strip(),
            body.screen,
            request.app.state.settings,
            request.app.state.checkpointer,
            runs,
        )
    except assistant.LimitExceeded as e:
        headers = {"Retry-After": str(e.retry_after)} if e.retry_after is not None else None
        raise HTTPException(e.status, e.message, headers=headers) from e


class ResumeIn(BaseModel):
    decision: Literal["approve", "reject"]


@router.post(
    "/interrupts/{interrupt_id}/resume",
    response_model=Turn,
    responses={
        404: {"description": "No paused turn of this Conversation has that id"},
        409: {"description": "The paused turn was already decided or cancelled"},
    },
    operation_id="resumeCopilotInterrupt",
)
def resume(
    interrupt_id: str,
    body: ResumeIn,
    request: Request,
    user: User = Depends(require("copilot:act")),
    db: Session = Depends(get_db),
    llm: ModelLlm = Depends(get_llm),
    market: MarketData = Depends(get_market),
    runs: CopilotRuns = Depends(get_copilot_runs),
):
    """Approve or Reject the write a paused turn asked for. Approve runs it, Reject tells the Copilot the Advisor
    declined. The turn carries on and comes back as the Question's turn does."""
    session = _session(db, request)
    try:
        return assistant.resume(
            db,
            llm,
            market,
            user,
            session,
            interrupt_id,
            body.decision == "approve",
            request.app.state.settings,
            request.app.state.checkpointer,
            runs,
        )
    except assistant.InterruptNotFound as e:
        raise HTTPException(404, "No such paused request") from e
    except assistant.InterruptResolved as e:
        raise HTTPException(409, "That request was already decided or cancelled") from e


class RunningRun(BaseModel):
    run_id: int


@router.get(
    "/run",
    response_model=RunningRun,
    responses={204: {"description": "The Conversation's turn is not waiting on an Analysis Run"}},
    operation_id="getCopilotRunningRun",
)
def running_run(
    request: Request,
    user: User = Depends(require("copilot:act")),
    db: Session = Depends(get_db),
    runs: CopilotRuns = Depends(get_copilot_runs),
):
    """The Analysis Run the Conversation's running turn is waiting on, once it has started. The progress card attaches
    the existing run progress stream (`streamAnalysisRun`) to it, also after a reload."""
    run_id = assistant.running_run_id(_session(db, request), runs)
    return RunningRun(run_id=run_id) if run_id is not None else Response(status_code=204)


@router.get(
    "/conversation",
    response_model=Conversation,
    responses={204: {"description": "No Question asked yet in this login session"}},
    operation_id="getCopilotConversation",
)
def conversation(request: Request, user: User = Depends(require("assistant:use")), db: Session = Depends(get_db)):
    """The current login session's Conversation, turns in order, for rendering after a reload."""
    conv = assistant.current_conversation(db, _session(db, request), user)
    return conv if conv is not None else Response(status_code=204)


class SuggestedQuestions(BaseModel):
    kind: ScreenKind
    questions: list[str]  # three, in the order the drawer shows them


@router.get("/suggested-questions", response_model=SuggestedQuestions, operation_id="getSuggestedQuestions")
def suggested_questions(kind: ScreenKind, _: User = Depends(require("assistant:use"))):
    """The screen kind's three Suggested Questions: shortcuts, each asked as an ordinary Question."""
    return SuggestedQuestions(kind=kind, questions=list(screen_context.SUGGESTED_QUESTIONS[kind]))
