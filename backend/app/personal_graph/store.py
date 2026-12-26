"""
The personal graph on SQLite: claims with provenance, and the user's controls
over them (inspect, correct, confirm, reject, retention, delete the source).

Claims come only from text the user wrote: typed notes and chat or voice
messages. Screen captures, web pages and received mail are full of other
people's "I", so they are never read as facts about the user.

Only claims are stored. Facts, conflicts and summaries are derived on every
read, so forgetting or deleting a source takes effect immediately.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.capture import MemorySession
from app.models.memory import Memory
from app.models.personal_graph import PKGAssertion, PKGEntity, PKGEpisode
from app.models.research import ForgottenMemory
from app.personal_graph.claims import SELF, Claim, relation_label, value_key
from app.personal_graph.consolidate import Fact, consolidate, summarise
from app.personal_graph.extract import extract
from app.personal_graph.query import PAST_STATES, answer

USER_AUTHORED = ("manual", "chat", "voice")
_CLAIM_FIELDS = ("relation", "value", "polarity", "valid_from", "valid_to", "time_text",
                 "confidence", "hedged", "temporary", "condition", "change_cue", "correction", "past")


class ClaimNotFoundError(LookupError):
    pass


def _entity(db: Session, user_id: int, name: str) -> PKGEntity:
    key = SELF if name == SELF else name.lower()
    entity = db.query(PKGEntity).filter(PKGEntity.user_id == user_id, PKGEntity.name_key == key).first()
    if entity is None:
        entity = PKGEntity(user_id=user_id, name=name, name_key=key, is_self=name == SELF)
        db.add(entity)
        db.flush()
    return entity


def _user_memories(db: Session, user_id: int):
    return (db.query(Memory).join(MemorySession, MemorySession.id == Memory.session_id)
            .filter(MemorySession.user_id == user_id))


def _row(claim: Claim, subject_id: int, **extra) -> PKGAssertion:
    values = {name: getattr(claim, name) for name in _CLAIM_FIELDS}
    return PKGAssertion(subject_id=subject_id, source_memory_id=claim.source_id, time_precision=claim.precision,
                        evidence_text=claim.evidence, recorded_at=claim.recorded_at,
                        extractor=claim.extractor, **values, **extra)


def known_names(db: Session, user_id: int) -> List[str]:
    """People the user has named, so statements about them can be attributed."""
    rows = (db.query(PKGAssertion.value).join(PKGEntity, PKGEntity.id == PKGAssertion.subject_id)
            .filter(PKGEntity.user_id == user_id, PKGAssertion.relation.like("name:%"),
                    PKGAssertion.rejected.is_(False)).all())
    return sorted({r.value for r in rows})


def sync(db: Session, user_id: int) -> Dict[str, int]:
    """Read new or edited user-authored memories; drop claims of purged ones."""
    existing_ids = db.query(Memory.id)
    purged = (db.query(PKGAssertion)
              .filter(PKGAssertion.source_memory_id.isnot(None), ~PKGAssertion.source_memory_id.in_(existing_ids))
              .delete(synchronize_session=False))
    db.query(PKGEpisode).filter(~PKGEpisode.memory_id.in_(existing_ids)).delete(synchronize_session=False)

    seen = {e.memory_id: e for e in db.query(PKGEpisode).all()}
    memories = (_user_memories(db, user_id).filter(Memory.source_type.in_(USER_AUTHORED))
                .order_by(Memory.created_at.asc(), Memory.id.asc()).all())
    read = added = 0
    names = known_names(db, user_id)
    for memory in memories:
        episode = seen.get(memory.id)
        if episode is not None and episode.content_hash == memory.content_hash:
            continue
        # Re-reading an edited memory keeps the user's earlier decisions.
        old = db.query(PKGAssertion).filter(PKGAssertion.source_memory_id == memory.id,
                                            PKGAssertion.extractor == "rule").all()
        decisions = {(r.relation, value_key(r.value)): (r.rejected, r.pinned, r.expires_at) for r in old}
        for row in old:
            db.delete(row)
        claims = extract(memory.content, recorded_at=memory.created_at or datetime.utcnow(),
                         names=names, source_id=memory.id)
        for claim in claims:
            rejected, pinned, expires_at = decisions.get((claim.relation, value_key(claim.value)), (False, False, None))
            db.add(_row(claim, _entity(db, user_id, claim.subject).id,
                        rejected=rejected, pinned=pinned, expires_at=expires_at))
            if claim.relation.startswith("name:") and claim.value not in names:
                names.append(claim.value)
        if episode is None:
            db.add(PKGEpisode(memory_id=memory.id, content_hash=memory.content_hash))
        else:
            episode.content_hash, episode.processed_at = memory.content_hash, datetime.utcnow()
        read, added = read + 1, added + len(claims)
    db.commit()
    return {"memories_read": read, "claims_added": added, "claims_purged": purged}


def load_claims(db: Session, user_id: int, now: Optional[datetime] = None) -> List[Claim]:
    """Claims in use: not rejected, not past retention, source not forgotten."""
    now = now or datetime.utcnow()
    forgotten = db.query(ForgottenMemory.memory_id)
    rows = (db.query(PKGAssertion, PKGEntity).join(PKGEntity, PKGEntity.id == PKGAssertion.subject_id)
            .filter(PKGEntity.user_id == user_id, PKGAssertion.rejected.is_(False),
                    PKGAssertion.source_memory_id.is_(None) | ~PKGAssertion.source_memory_id.in_(forgotten))
            .order_by(PKGAssertion.recorded_at, PKGAssertion.id).all())
    claims = []
    for row, entity in rows:
        if row.expires_at and row.expires_at <= now:
            continue
        claims.append(Claim(
            subject=SELF if entity.is_self else entity.name, speaker=SELF, recorded_at=row.recorded_at,
            source_id=row.source_memory_id, pinned=bool(row.pinned), evidence=row.evidence_text or "",
            extractor=row.extractor, claim_id=row.id, precision=row.time_precision or "",
            **{name: getattr(row, name) for name in _CLAIM_FIELDS}))
    return claims


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def fact_dict(fact: Fact) -> Dict:
    return {
        "id": fact.fact_id,
        "subject": fact.subject, "relation": fact.relation, "label": relation_label(fact.relation),
        "value": fact.value, "condition": fact.condition, "status": fact.status,
        "valid_from": _iso(fact.valid_from), "valid_to": _iso(fact.valid_to),
        "first_recorded": _iso(fact.first_recorded), "last_confirmed": _iso(fact.last_confirmed),
        "confidence": fact.confidence, "support": fact.support, "needs_review": fact.needs_review,
        "pinned": any(c.pinned for c in fact.claims), "note": fact.note,
        "claim_ids": [c.claim_id for c in fact.claims],
        "sources": fact.sources,
        "evidence": [{"memory_id": c.source_id, "text": c.evidence, "recorded_at": _iso(c.recorded_at)}
                     for c in fact.claims],
        "conflicts_with": [f.fact_id for f in fact.conflicts if f.status == "disputed"],
        "superseded_by": fact.superseded_by.fact_id if fact.superseded_by else None,
    }


def graph(db: Session, user_id: int) -> Dict:
    """Everything the graph believes, for inspection."""
    sync(db, user_id)
    claims = load_claims(db, user_id)
    facts = consolidate(claims)
    order = {"disputed": 0, "current": 1, "temporary": 2, "tentative": 3}
    facts.sort(key=lambda f: (f.relation == "event", f.subject != SELF, order.get(f.status, 4),
                              f.relation, -f.start.timestamp()))
    return {
        "facts": [fact_dict(f) for f in facts],
        "summaries": summarise(facts),
        "stats": {"claims": len(claims), "facts": len(facts),
                  "disputed": sum(f.status == "disputed" for f in facts),
                  "needs_review": sum(f.needs_review for f in facts)},
    }


def ask(db: Session, user_id: int, question: str, as_of: Optional[datetime] = None) -> Dict:
    """The evidence subgraph for a question and what it supports saying."""
    sync(db, user_id)
    claims = load_claims(db, user_id, as_of)
    result = answer(question, claims, as_of=as_of, names=known_names(db, user_id))
    ids = result.evidence_ids()
    memories = {m.id: m for m in db.query(Memory).filter(Memory.id.in_(ids or [0])).all()}
    return {
        "question": question,
        "outcome": result.outcome, "values": result.values, "text": result.text,
        "subject": result.question.subject, "relations": result.question.relations,
        "scope": result.question.scope,
        "facts": [fact_dict(f) for f in result.facts],
        "history": [fact_dict(f) for f in result.history if f.status != "retracted"],
        "sources": [{"memory_id": i, "title": memories[i].title, "content": memories[i].content[:1100],
                     "source_type": memories[i].source_type, "recorded_at": _iso(memories[i].created_at)}
                    for i in ids if i in memories],
    }


def _new_memory(db: Session, user_id: int, content: str, source_type: str, unique: str) -> Memory:
    from app.memory.archive import memory_archive
    from app.services.memory_crud import _write_index

    session = (db.query(MemorySession)
               .filter(MemorySession.user_id == user_id, MemorySession.session_type == source_type).first())
    if session is None:
        session = MemorySession(user_id=user_id, session_type=source_type, is_active=False,
                                started_at=datetime.utcnow(), dominant_activity="personal statements")
        db.add(session)
        db.flush()
    memory = Memory(session_id=session.id, title=content[:80], content=content,
                    # Repeating a statement is corroboration, not a duplicate.
                    content_hash=memory_archive._hash(f"{unique}:{content}"),
                    source_type=source_type, app_source="Second Brain", topic_label="About me",
                    category="note", created_at=datetime.utcnow())
    db.add(memory)
    db.flush()
    _write_index(db, memory, [])
    return memory


def learn(db: Session, user_id: int, text: str) -> Optional[Dict]:
    """Keep a chat message as a memory if it states something about the user."""
    text = (text or "").strip()
    if not text or not extract(text, recorded_at=datetime.utcnow(), names=known_names(db, user_id)):
        return None
    memory = _new_memory(db, user_id, text, "chat", datetime.utcnow().isoformat())
    db.commit()
    sync(db, user_id)
    rows = db.query(PKGAssertion).filter(PKGAssertion.source_memory_id == memory.id).all()
    return {"memory_id": memory.id,
            "claims": [{"id": r.id, "relation": r.relation, "label": relation_label(r.relation), "value": r.value}
                       for r in rows]}


# ---------------------------------------------------------------- user controls
def _fact_with(db: Session, user_id: int, claim_id: int) -> Fact:
    for fact in consolidate(load_claims(db, user_id)):
        if claim_id in [c.claim_id for c in fact.claims]:
            return fact
    raise ClaimNotFoundError(f"No fact contains claim {claim_id}")


def _rows_of(db: Session, fact: Fact) -> List[PKGAssertion]:
    """The claims that assert the fact's value (not the ones that later ended it)."""
    ids = [c.claim_id for c in fact.claims if value_key(c.value) == value_key(fact.value) and c.polarity > 0]
    return db.query(PKGAssertion).filter(PKGAssertion.id.in_(ids)).all()


def _user_claim(db: Session, user_id: int, fact: Fact, value: str, note: str) -> None:
    now = datetime.utcnow()
    memory = _new_memory(db, user_id, note, "correction", now.isoformat())
    past = fact.status in PAST_STATES
    claim = Claim(subject=fact.subject, relation=fact.relation, value=value, recorded_at=now,
                  source_id=memory.id, condition=fact.condition, correction=True, confidence=1.0,
                  valid_from=fact.valid_from, valid_to=fact.valid_to if past else None, past=past,
                  evidence=note, extractor="user")
    db.add(_row(claim, _entity(db, user_id, fact.subject).id))


def correct(db: Session, user_id: int, claim_id: int, value: str) -> None:
    """The stored value was wrong: retire it and record the right one."""
    value = (value or "").strip()
    if not value or len(value) > 300:
        raise ValueError("value must be 1 to 300 characters")
    fact = _fact_with(db, user_id, claim_id)
    for row in _rows_of(db, fact):
        row.rejected = True
    _user_claim(db, user_id, fact, value, f"Correction: {relation_label(fact.relation)} is {value}.")
    db.commit()


def confirm(db: Session, user_id: int, claim_id: int) -> None:
    """Settle a conflict or a tentative claim in favour of this value."""
    fact = _fact_with(db, user_id, claim_id)
    _user_claim(db, user_id, fact, fact.value, f"Confirmed: {relation_label(fact.relation)} is {fact.value}.")
    db.commit()


def reject(db: Session, user_id: int, claim_id: int) -> None:
    """Not true. The source memory is kept; the claim is no longer used."""
    for row in _rows_of(db, _fact_with(db, user_id, claim_id)):
        row.rejected = True
    db.commit()


def set_retention(db: Session, user_id: int, claim_id: int, pinned: Optional[bool] = None,
                  expires_at: Optional[datetime] = None, clear_expiry: bool = False) -> None:
    for row in _rows_of(db, _fact_with(db, user_id, claim_id)):
        if pinned is not None:
            row.pinned = pinned
        if expires_at is not None or clear_expiry:
            row.expires_at = expires_at
    db.commit()
