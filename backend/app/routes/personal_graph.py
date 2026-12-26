"""
The personal knowledge graph API: ask, inspect, and control what is remembered.

  GET  /api/pkg/graph                     facts with status, time and provenance
  POST /api/pkg/ask                       evidence subgraph and answer decision
  POST /api/pkg/statements                remember a statement about yourself
  POST /api/pkg/claims/{id}/correct       the value was wrong
  POST /api/pkg/claims/{id}/confirm       settle a conflict or tentative value
  POST /api/pkg/claims/{id}/reject        not true (source memory is kept)
  POST /api/pkg/claims/{id}/retention     pin, or stop using after a date

Deleting a source memory goes through DELETE /api/memory/memories/{id}.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.personal_graph import store

router = APIRouter(prefix="/api/pkg", tags=["personal graph"])


class AskPayload(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    as_of: Optional[datetime] = None


class StatementPayload(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class CorrectPayload(BaseModel):
    value: str = Field(min_length=1, max_length=300)


class RetentionPayload(BaseModel):
    pinned: Optional[bool] = None
    expires_at: Optional[datetime] = None
    clear_expiry: bool = False


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _control(action, *args, **kwargs):
    try:
        action(*args, **kwargs)
    except store.ClaimNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True}


@router.get("/graph")
def get_graph(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return store.graph(db, user.id)


@router.post("/ask")
def ask(payload: AskPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return store.ask(db, user.id, payload.question, _naive_utc(payload.as_of))


@router.post("/statements")
def add_statement(payload: StatementPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    learned = store.learn(db, user.id, payload.text)
    if learned is None:
        return {"stored": False, "reason": "No statement about you was recognised in that text."}
    return {"stored": True, **learned}


@router.post("/claims/{claim_id}/correct")
def correct(claim_id: int, payload: CorrectPayload, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    return _control(store.correct, db, user.id, claim_id, payload.value)


@router.post("/claims/{claim_id}/confirm")
def confirm(claim_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _control(store.confirm, db, user.id, claim_id)


@router.post("/claims/{claim_id}/reject")
def reject(claim_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _control(store.reject, db, user.id, claim_id)


@router.post("/claims/{claim_id}/retention")
def retention(claim_id: int, payload: RetentionPayload, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    return _control(store.set_retention, db, user.id, claim_id, pinned=payload.pinned,
                    expires_at=_naive_utc(payload.expires_at), clear_expiry=payload.clear_expiry)
