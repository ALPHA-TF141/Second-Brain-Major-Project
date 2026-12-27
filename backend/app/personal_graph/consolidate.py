"""
Claims -> facts: the consolidation policy and the conflict model.

A fact is what the graph currently believes about one (subject, relation,
condition), with every claim that supports it. Nothing is deleted: replaced,
corrected and disputed values stay, with their sources.

A different value arriving in a single-valued slot is, in this order:

  correction          the old value was never true            -> "retracted"
  older valid time    a late report about the past            -> new one "past"
  announced change    cue word ("moved", "now", ...) or a
                      newer explicit date                     -> old "superseded"
  implicit change     same person reporting about themselves,
                      after the relation's horizon (adaptive) -> old "superseded"
  otherwise           unresolved                              -> both "disputed"

Volatility decides the horizon (adaptive policy):

  activity   current focus / project       newest wins (parallel work is not a
                                           contradiction)
  immutable  origin, birth data, names     never changes: conflict
  schedule   exams, deadlines, ...         never implicit: conflict
  slow       home, employer, role, ...     14 days
  fast       preferences, focus, habits     7 days

Hedged claims stay "tentative" and never displace a firm fact; temporary ones
sit on top of the standing value until they expire; a different condition
("at home", "on weekends") is a different slot.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from app.personal_graph.claims import Claim, relation_label, value_key
from app.personal_graph.timeparse import MONTH_NAMES


@dataclass(frozen=True)
class Policy:
    valid_time: bool = True     # use when things were true, not only when said
    consolidate: bool = True    # merge repeats, keep one current value per slot
    adaptive: bool = True       # volatility horizons, hedging, ageing
    conflicts: bool = True      # explicit conflict and correction links


POLICIES: Dict[str, Policy] = {
    "temporal_graph": Policy(consolidate=False, adaptive=False, conflicts=False),
    "consolidation_only": Policy(conflicts=False),
    "conflict_only": Policy(consolidate=False, adaptive=False),
    "full": Policy(),
    # Deterministic newest-wins supersession per (subject, relation, condition):
    # no volatility horizons, no hedging, no conflict states. A stand-in for
    # rule-based supersession systems; not a reimplementation of any one of them.
    "latest_wins": Policy(adaptive=False, conflicts=False),
}

MULTI_VALUED = ("likes", "hobby", "plays", "allergy", "avoiding", "uses", "event", "routine", "pet:")
IMMUTABLE = ("origin", "birth_year", "birth_place", "name:", "attr:birthday", "attr:blood group")
SLOW = ("residence", "employer", "role", "title:", "relationship_status", "diet", "phone", "car",
        "home:", "work_location", "coding_language", "attr:address", "attr:email", "attr:phone number")
ACTIVITY = ("current_focus", "current_project")
IMPLICIT_CHANGE_DAYS = {"immutable": None, "schedule": None, "slow": 14, "fast": 7, "activity": 0}
HALF_LIFE_DAYS = {"immutable": None, "schedule": 180, "slow": 1095, "fast": 365, "activity": 180}
LIVE = ("current", "disputed")


def _matches(relation: str, prefixes) -> bool:
    return any(relation == p or (p.endswith(":") and relation.startswith(p)) for p in prefixes)


def volatility(relation: str) -> str:
    if relation in ACTIVITY:
        return "activity"
    if _matches(relation, IMMUTABLE):
        return "immutable"
    if _matches(relation, SLOW):
        return "slow"
    return "schedule" if relation.startswith("attr:") else "fast"


def is_multi(relation: str) -> bool:
    return _matches(relation, MULTI_VALUED)


@dataclass(eq=False)
class Fact:
    subject: str
    relation: str
    value: str
    condition: str
    status: str
    claims: List[Claim]
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    superseded_by: Optional["Fact"] = None
    conflicts: List["Fact"] = field(default_factory=list)
    confidence: float = 0.0
    needs_review: bool = False
    note: str = ""

    @property
    def first_recorded(self) -> datetime:
        return self.claims[0].recorded_at

    @property
    def last_confirmed(self) -> datetime:
        return max(c.recorded_at for c in self.claims if c.polarity > 0)

    @property
    def reporter(self) -> str:
        return self.claims[0].speaker

    @property
    def sources(self) -> List[int]:
        return list(dict.fromkeys(c.source_id for c in self.claims if c.source_id is not None))

    @property
    def support(self) -> int:
        """Independent sources asserting the value."""
        return len({c.source_id for c in self.claims if c.polarity > 0})

    @property
    def fact_id(self) -> Optional[int]:
        return self.claims[0].claim_id

    @property
    def start(self) -> datetime:
        return self.valid_from or self.first_recorded


def _effective(claim: Claim, policy: Policy) -> datetime:
    return claim.valid_from if policy.valid_time and claim.valid_from else claim.recorded_at


def _new_fact(claim: Claim, policy: Policy, status: str = "current") -> Fact:
    return Fact(claim.subject, claim.relation, claim.value, claim.condition, status, [claim],
                valid_from=claim.valid_from if policy.valid_time else None,
                valid_to=claim.valid_to if policy.valid_time else None)


def _replace(old: Fact, new: Fact, status: str, at: datetime) -> None:
    old.status = status
    old.superseded_by = new
    if status == "superseded":
        old.valid_to = at


def _relate(new: Fact, live: List[Fact], claim: Claim, policy: Policy) -> None:
    """Decide what a different value means for the current one(s)."""
    newest = live[-1]
    kind = volatility(claim.relation)
    if policy.conflicts and claim.correction:
        for old in live:
            _replace(old, new, "retracted", claim.recorded_at)
        return
    if policy.valid_time and claim.valid_from and newest.valid_from and claim.valid_from < newest.valid_from:
        new.status, new.valid_to = "past", newest.valid_from
        return
    dated_later = policy.valid_time and claim.valid_from is not None and claim.valid_from > newest.first_recorded
    announced = kind != "immutable" and (claim.change_cue or dated_later)
    horizon = IMPLICIT_CHANGE_DAYS[kind] if policy.adaptive else None
    implicit = (horizon is not None and claim.speaker == claim.subject == newest.reporter
                and (claim.recorded_at - newest.last_confirmed).days >= horizon)
    if announced or implicit:
        for old in live:
            _replace(old, new, "superseded", _effective(claim, policy))
    elif policy.conflicts:
        new.status = "disputed"
        for old in live:
            old.status = "disputed"
            old.conflicts.append(new)
            new.conflicts.append(old)
    else:                                        # no conflict model: newest wins
        for old in live:
            _replace(old, new, "superseded", _effective(claim, policy))


def _merge(fact: Fact, claim: Claim, facts: List[Fact], policy: Policy) -> bool:
    """Fold a repeated value into `fact`. False means it must become a new fact."""
    if claim.past and policy.valid_time:
        if fact.status in LIVE:
            fact.status, fact.valid_to = "past", claim.valid_to or claim.recorded_at
        fact.claims.append(claim)
        return True
    if fact.status in ("superseded", "past", "ended", "expired"):
        return False                             # the person went back to an old value
    fact.claims.append(claim)
    firm = not claim.hedged and not claim.temporary
    if fact.status == "disputed" and claim.correction and policy.conflicts:
        fact.status = "current"                  # the person settled it explicitly
        for other in fact.conflicts:
            if other.status == "disputed":
                _replace(other, fact, "retracted", claim.recorded_at)
        return True
    if fact.status in ("tentative", "temporary") and firm:
        live = [f for f in facts if f is not fact and f.status in LIVE and f.condition == fact.condition]
        fact.status, fact.valid_to = "current", None
        if live and not is_multi(fact.relation):
            _relate(fact, live, claim, policy)
    elif fact.status == "temporary" and claim.temporary and claim.valid_to:
        fact.valid_to = max(fact.valid_to or claim.valid_to, claim.valid_to)
    elif (fact.status == "disputed" and claim.speaker == claim.subject
          and (claim.recorded_at - fact.first_recorded).days >= 1):
        fact.status = "current"                  # said again later: that settles it
        fact.note = "confirmed by a later statement"
        for other in fact.conflicts:
            if other.status == "disputed":
                _replace(other, fact, "superseded", claim.recorded_at)
    return True


def _consolidate_slot(claims: List[Claim], policy: Policy) -> List[Fact]:
    facts: List[Fact] = []
    for claim in claims:
        live = [f for f in facts if f.status in LIVE]
        key = value_key(claim.value)
        if claim.polarity < 0:
            for fact in facts:
                if fact.status in ("current", "disputed", "tentative", "temporary") and (
                        value_key(fact.value) == key or not is_multi(claim.relation)):
                    fact.status, fact.valid_to = "ended", _effective(claim, policy)
                    fact.claims.append(claim)
            continue
        same = [f for f in facts if value_key(f.value) == key and f.status != "retracted"]
        if same and policy.consolidate and _merge(same[-1], claim, facts, policy):
            continue
        new = _new_fact(claim, policy)
        different = [f for f in live if value_key(f.value) != key]
        if policy.valid_time and claim.past:
            new.status = "past"
            if claim.valid_to is None or (different and claim.valid_from is None):
                new.valid_to = different[-1].start if different else claim.recorded_at
        elif policy.adaptive and claim.hedged:
            new.status = "tentative"
        elif policy.valid_time and claim.temporary:
            new.status = "temporary"
        elif different and not is_multi(claim.relation) and (policy.consolidate or policy.conflicts):
            _relate(new, different, claim, policy)
        facts.append(new)
    return facts


def _confidence(fact: Fact, policy: Policy) -> float:
    """Noisy-OR over independent sources."""
    best: Dict = {}
    for index, claim in enumerate(c for c in fact.claims if c.polarity > 0):
        source = claim.source_id if claim.source_id is not None else -index
        best[source] = max(best.get(source, 0.0), claim.confidence)
    if not policy.consolidate:
        return max(best.values(), default=0.0)
    doubt = 1.0
    for value in best.values():
        doubt *= 1.0 - value
    return round(1.0 - doubt, 4)


def consolidate(claims: Iterable[Claim], policy: Policy = POLICIES["full"],
                as_of: Optional[datetime] = None) -> List[Fact]:
    """Facts as believed at `as_of` (default now), from claims known by then."""
    as_of = as_of or datetime.utcnow()
    slots: Dict[tuple, List[Claim]] = {}
    ordered = sorted((c for c in claims if c.recorded_at <= as_of),
                     key=lambda c: (c.recorded_at, c.claim_id or 0, c.source_id or 0))
    for claim in ordered:
        slot = (claim.subject, claim.relation, claim.condition)
        if claim.relation == "event":            # each event stands alone
            slot += (value_key(claim.value), _effective(claim, policy).date())
        slots.setdefault(slot, []).append(claim)

    facts: List[Fact] = []
    for slot_claims in slots.values():
        facts.extend(_consolidate_slot(slot_claims, policy))

    for fact in facts:
        if fact.status == "temporary" and fact.valid_to and fact.valid_to <= as_of:
            fact.status = "expired"
        fact.confidence = _confidence(fact, policy)
        half_life = HALF_LIFE_DAYS[volatility(fact.relation)]
        if (policy.adaptive and fact.status == "current" and half_life
                and fact.relation != "event" and not any(c.pinned for c in fact.claims)):
            age = max(0, (as_of - fact.last_confirmed).days)
            fact.confidence = round(fact.confidence * 0.5 ** (age / half_life), 4)
            fact.needs_review = fact.confidence < 0.5
    return facts


def summarise(facts: Iterable[Fact]) -> List[Dict]:
    """
    Higher-level summaries, each with the sources behind it: one line per
    attribute (current, earlier and disputed values) and one per month of events.
    """
    groups: Dict[tuple, List[Fact]] = {}
    for fact in facts:
        if fact.relation == "event":
            when = fact.start
            groups.setdefault((fact.subject, "events", when.year, when.month), []).append(fact)
        else:
            groups.setdefault((fact.subject, fact.relation, fact.condition), []).append(fact)

    out = []
    for key, members in groups.items():
        sources = list(dict.fromkeys(s for f in members for s in f.sources))
        if key[1] == "events":
            text = f"{MONTH_NAMES[key[3] - 1]} {key[2]}: " + "; ".join(f.value for f in members)
        else:
            values = lambda *states: list(dict.fromkeys(f.value for f in members if f.status in states))
            parts = []
            if values("current"):
                parts.append(", ".join(values("current")))
            if values("disputed"):
                parts.append("unresolved: " + " or ".join(values("disputed")))
            if values("temporary"):
                parts.append("for now: " + ", ".join(values("temporary")))
            if values("tentative"):
                parts.append("unconfirmed: " + ", ".join(values("tentative")))
            if values("superseded", "past", "ended", "expired"):
                parts.append("previously: " + ", ".join(values("superseded", "past", "ended", "expired")))
            if not parts:
                continue
            label = relation_label(key[1]) + (f" ({key[2]})" if key[2] else "")
            text = f"{label}: " + "; ".join(parts)
        out.append({"subject": key[0], "relation": key[1], "summary": text[:600], "sources": sources})
    return out
