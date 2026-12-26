"""
Personal knowledge graph tables (``pkg_`` = personal knowledge graph).
===========================================================================
Only claims are stored. Facts, their lifecycle status, conflicts and summaries
are derived from them by ``app.personal_graph.consolidation`` whenever they are
read, so deleting, forgetting or correcting a source can never leave a stale
derived row behind.

Times:
  recorded_at   record time: when the system learned the claim
  valid_from/to valid time: when the claim applies to the person (NULL = unknown/open)
"""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint

from app.database.session import Base


class PKGEntity(Base):
    """A person (or other subject) the graph holds facts about."""
    __tablename__ = "pkg_entities"
    __table_args__ = (UniqueConstraint("user_id", "name_key", name="uq_pkg_entity"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    name_key = Column(String(160), nullable=False, index=True)
    kind = Column(String(40), default="person")
    is_self = Column(Boolean, default=False)     # the account owner
    aliases = Column(Text, default="")           # comma-separated
    created_at = Column(DateTime, default=datetime.utcnow)


class PKGEpisode(Base):
    """Ledger of memories already read, so each is re-read only when edited."""
    __tablename__ = "pkg_episodes"

    memory_id = Column(Integer, ForeignKey("memories.id"), primary_key=True)
    content_hash = Column(String(80), nullable=False, default="")
    processed_at = Column(DateTime, default=datetime.utcnow)


class PKGAssertion(Base):
    """One claim made by one source, kept exactly as extracted."""
    __tablename__ = "pkg_assertions"
    __table_args__ = (Index("ix_pkg_subject_relation", "subject_id", "relation"),)

    id = Column(Integer, primary_key=True, index=True)
    subject_id = Column(Integer, ForeignKey("pkg_entities.id"), nullable=False, index=True)
    relation = Column(String(120), nullable=False)
    value = Column(String(300), default="")
    polarity = Column(Integer, default=1)        # -1: the claim ends or denies the value

    source_memory_id = Column(Integer, ForeignKey("memories.id"), nullable=True, index=True)
    evidence_text = Column(Text, default="")

    recorded_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    valid_from = Column(DateTime, nullable=True)
    valid_to = Column(DateTime, nullable=True)
    time_precision = Column(String(10), default="")   # day | week | month | year
    time_text = Column(String(80), default="")        # the expression it came from

    confidence = Column(Float, default=0.8)
    hedged = Column(Boolean, default=False)
    temporary = Column(Boolean, default=False)
    condition = Column(String(120), default="")
    change_cue = Column(Boolean, default=False)
    correction = Column(Boolean, default=False)
    past = Column(Boolean, default=False)             # stated as a past state

    extractor = Column(String(20), default="rule")    # rule | llm | user
    rejected = Column(Boolean, default=False)         # removed by the user
    pinned = Column(Boolean, default=False)           # retention: never age or review
    expires_at = Column(DateTime, nullable=True)      # retention: stop using after
    created_at = Column(DateTime, default=datetime.utcnow)
