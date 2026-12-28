"""Accountant chat HTTP. Local Ollama only. Confirm is the write."""

import json
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection

from app.auth.deps import bearer_scheme, exact_owner_session, get_current_user
from app.auth.personal_deployment import personal_deployment
from app.database import get_db, get_engine
from app.domain.accountant_chat import (
    INVENTED_NUMBER_MESSAGE,
    LOCAL_MODEL_MESSAGE,
    InventedNumber,
    LocalModelUnavailable,
    answer_chat,
    canonical_tone,
    iter_chat_events,
)
from app.domain.qwen_proposals import cancel_proposal, confirm_proposal

router = APIRouter()


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatIn(BaseModel):
    messages: list[ChatTurn] = Field(min_length=1, max_length=20)
    tone: Literal["soft", "straight", "brutal", "tough"] = "soft"


@router.post("/api/accountant/chat")
def post_accountant_chat(
    payload: ChatIn,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """One local-model reply. propose tools store a proposal and do not change the books."""
    exact = personal_deployment() and exact_owner_session(current_user, credentials)
    try:
        reply, model, proposals = answer_chat(
            db,
            int(current_user["id"]),
            [turn.model_dump() for turn in payload.messages],
            tone=canonical_tone(payload.tone),
            exact=exact,
        )
    except LocalModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc) or LOCAL_MODEL_MESSAGE) from exc
    except InventedNumber as exc:
        raise HTTPException(
            status_code=502,
            detail=INVENTED_NUMBER_MESSAGE,
        ) from exc
    return {"reply": reply, "model": model, "proposals": proposals}


def _sse_bytes(events: Iterator[dict[str, Any]]) -> Iterator[str]:
    for event in events:
        yield f"data: {json.dumps(event, default=str)}\n\n"


@router.post("/api/accountant/chat/stream")
def post_accountant_chat_stream(
    payload: ChatIn,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Same turn as JSON chat, with thinking and tool-phase SSE events."""
    exact = personal_deployment() and exact_owner_session(current_user, credentials)
    user_id = int(current_user["id"])
    messages = [turn.model_dump() for turn in payload.messages]
    tone = canonical_tone(payload.tone)

    def generate() -> Iterator[str]:
        # Request-scoped get_db closes before Starlette iterates this stream.
        with get_engine().connect() as connection:
            try:
                yield from _sse_bytes(
                    iter_chat_events(
                        connection,
                        user_id,
                        messages,
                        tone=tone,
                        exact=exact,
                    )
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/api/accountant/proposals/{proposal_id}/confirm")
def post_accountant_confirm(
    proposal_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Apply one proposal. Owner write policy. Personal accounts only."""
    return confirm_proposal(db, int(current_user["id"]), proposal_id)


@router.post("/api/accountant/proposals/{proposal_id}/cancel")
def post_accountant_cancel(
    proposal_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Drop one proposal without changing the books."""
    return cancel_proposal(db, int(current_user["id"]), proposal_id)
