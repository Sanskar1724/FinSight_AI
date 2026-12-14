from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import get_db, utcnow
from app.models import AiMessage, AiSession, User
from app.schemas import (
    AgentInfo,
    AIStatus,
    ChatMessageOut,
    ChatRequest,
    ChatResponse,
    ChatSource,
    EvidenceItem,
    MessageResponse,
    SessionDetail,
    SessionOut,
    ToolCallOut,
)
from app.services.agents.memory import Memory, load_memory
from app.services.agents.orchestrator import run_agent
from app.services.ai_service import ai_status

router = APIRouter(prefix="/ai", tags=["ai assistant"])

_rate_lock = threading.Lock()
_request_times: dict[int, list[datetime]] = {}

SUGGESTIONS = [
    "How much did I spend on Food & Dining this month?",
    "Which of my budgets are at risk of going over?",
    "Am I on track for my New Laptop goal?",
    "How much tax will I pay on a 15 lakh salary, new or old regime?",
    "A caller says my parcel has drugs and I'm under digital arrest. Is this real?",
    "If I invest 5,000 a month in a SIP for 10 years at 12%, what could it grow to?",
    "If I cut food spending by 10%, how much could I save over six months?",
    "What recurring payments have you detected?",
]


def _check_rate_limit(user_id: int) -> None:
    now = utcnow()
    cutoff = now - timedelta(hours=1)
    with _rate_lock:
        existing = [timestamp for timestamp in _request_times.get(user_id, []) if timestamp > cutoff]
        if len(existing) >= settings.ai_rate_limit_per_hour:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="AI request limit reached. Please try again later.",
            )
        existing.append(now)
        _request_times[user_id] = existing


def _session_out(session: AiSession) -> SessionOut:
    preview = None
    if session.messages:
        assistant = next(
            (message for message in reversed(session.messages) if message.role == "assistant"), None
        )
        preview_source = assistant.content if assistant else session.messages[-1].content
        preview = preview_source[:140]
    return SessionOut(
        id=session.id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        preview=preview,
    )


@router.get("/status", response_model=AIStatus)
def get_ai_status(user: User = Depends(get_current_user)) -> AIStatus:
    status_payload = ai_status()
    return AIStatus(**status_payload)


@router.get("/suggestions", response_model=list[str])
def suggestions(user: User = Depends(get_current_user)) -> list[str]:
    return SUGGESTIONS


@router.post("/chat", response_model=ChatResponse)
def chat(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    _check_rate_limit(user.id)
    session: AiSession | None = None
    if payload.session_id is not None:
        session = db.scalar(
            select(AiSession)
            .options(selectinload(AiSession.messages))
            .where(AiSession.id == payload.session_id, AiSession.user_id == user.id)
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
    memory = (
        load_memory(session.messages, settings.ai_memory_turns) if session is not None else Memory()
    )
    if session is None:
        title = payload.message.strip()[:80]
        session = AiSession(user_id=user.id, title=title or "New conversation")
        db.add(session)
        db.flush()

    user_message = AiMessage(
        session_id=session.id,
        role="user",
        content=payload.message.strip(),
    )
    db.add(user_message)
    db.flush()

    answer = run_agent(
        db, user, payload.message.strip(), memory=memory, privacy_mode=payload.privacy_mode
    )
    agent = AgentInfo(
        specialist=answer.specialist,
        specialist_label=answer.specialist_label,
        route_method=answer.route_method,
        privacy_mode=answer.privacy_mode,
        tool_calls=[ToolCallOut(**call) for call in answer.tool_calls],
        tokens=answer.tokens,
        model_calls=answer.model_calls,
        resolved_question=answer.resolved_question,
        memory_turns=answer.memory_turns,
        verification=answer.verification,
    )
    assistant_message = AiMessage(
        session_id=session.id,
        role="assistant",
        content=answer.text,
        evidence_json=json.dumps(answer.evidence, ensure_ascii=False),
        sources_json=json.dumps(answer.sources, ensure_ascii=False),
        model=answer.model,
        mode="grounded",
        provider_fallback=answer.fallback,
        meta_json=agent.model_dump_json(),
    )
    db.add(assistant_message)
    session.updated_at = utcnow()
    db.commit()
    db.refresh(assistant_message)

    return ChatResponse(
        session_id=session.id,
        message_id=assistant_message.id,
        answer=answer.text,
        evidence=[EvidenceItem(**item) for item in answer.evidence],
        sources=[ChatSource(**item) for item in answer.sources],
        provider=answer.provider,
        model=answer.model,
        mode="grounded",
        provider_fallback=answer.fallback,
        limitations=answer.limitations,
        agent=agent,
    )


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[SessionOut]:
    sessions = db.scalars(
        select(AiSession)
        .options(selectinload(AiSession.messages))
        .where(AiSession.user_id == user.id)
        .order_by(AiSession.updated_at.desc())
        .limit(50)
    ).all()
    return [_session_out(session) for session in sessions]


@router.get("/sessions/{session_id}", response_model=SessionDetail)
def get_session(
    session_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SessionDetail:
    session = db.scalar(
        select(AiSession)
        .options(selectinload(AiSession.messages))
        .where(AiSession.id == session_id, AiSession.user_id == user.id)
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return SessionDetail(
        id=session.id,
        title=session.title,
        messages=[ChatMessageOut.model_validate(message) for message in session.messages],
    )


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
def delete_session(
    session_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    session = db.scalar(
        select(AiSession).where(AiSession.id == session_id, AiSession.user_id == user.id)
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    db.delete(session)
    db.commit()
    return MessageResponse(message="Conversation deleted")
