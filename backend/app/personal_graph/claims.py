"""A claim is one statement about one person, taken from one source."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

SELF = "user"    # the account owner


@dataclass
class Claim:
    subject: str
    relation: str
    value: str
    recorded_at: datetime                   # record time: when we were told
    source_id: Optional[int] = None         # supporting memory / turn
    speaker: str = SELF
    polarity: int = 1                       # -1 ends or denies the value
    valid_from: Optional[datetime] = None   # valid time: when it applies
    valid_to: Optional[datetime] = None
    precision: str = ""                     # day | week | weekend | month | year
    time_text: str = ""
    confidence: float = 0.85
    hedged: bool = False
    temporary: bool = False
    condition: str = ""
    change_cue: bool = False
    correction: bool = False
    past: bool = False                      # stated as a past state
    pinned: bool = False                    # retention: never age or review
    evidence: str = ""
    extractor: str = "rule"                 # rule | user
    claim_id: Optional[int] = None


def value_key(value: str) -> str:
    """Normalised form used to decide whether two claims say the same thing."""
    key = re.sub(r"[^a-z0-9+#]+", " ", (value or "").lower()).strip()
    return re.sub(r"^(?:a|an|the|my|our)\s+", "", key)


def relation_label(relation: str) -> str:
    """Human wording for a relation name."""
    head, _, tail = relation.partition(":")
    if head == "favorite":
        return f"favourite {tail}"
    if head == "attr":
        return tail
    if head == "name":
        return f"{tail}'s name"
    if head == "pet":
        return tail
    if head == "title":
        return f"{tail} of"
    if head == "preference":
        return "preference" if tail == "general" else f"preferred {tail}"
    if head == "home":
        return tail
    return {
        "residence": "home", "employer": "employer", "role": "role", "origin": "hometown",
        "current_focus": "current focus", "current_project": "current project",
        "coding_language": "coding language", "relationship_status": "relationship status",
        "work_location": "working from", "likes": "likes", "plays": "sport or game",
        "allergy": "allergy", "avoiding": "avoiding", "routine": "routine", "event": "event",
        "birth_year": "birth year", "birth_place": "birth place", "drinks": "drink",
    }.get(relation, relation.replace("_", " "))
