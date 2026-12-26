"""
Question -> (subject, relation, time scope) -> evidence subgraph -> decision.

The decision is one of
  answer     a value (with when it applied and what came before)
  conflict   two claims about the same period that cannot both be true
  tentative  only hedged evidence
  abstain    nothing in memory answers it
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, List, Optional, Sequence, Tuple

from app.personal_graph.claims import SELF, Claim, relation_label, value_key
from app.personal_graph.consolidate import POLICIES, Fact, Policy, consolidate, is_multi
from app.personal_graph.extract import CONDITIONS, category
from app.personal_graph.timeparse import (MONTH_NAMES, WEEKDAY, format_date, format_time)

PAST_STATES = ("superseded", "past", "ended", "expired")
_RELATIVES = r"sister|brother|mother|mom|father|dad|wife|husband|girlfriend|boyfriend|son|daughter|roommate"
_PETS = r"dog|cat|puppy|kitten|parrot|rabbit|fish|turtle|hamster"

# First match wins, so the specific cues come first.
RELATION_CUES: List[Tuple[str, object]] = [
    (r"\broll number\b", ["attr:roll number"]),
    (r"\bregist(?:er|ration) number\b", ["attr:register number", "attr:registration number"]),
    (r"\bpassword\b", ["attr:wifi password", "attr:password"]),
    (r"\bappointment\b", ["attr:dentist appointment", "attr:doctor appointment", "attr:appointment"]),
    (r"\bdeadline\b", ["attr:project deadline", "attr:deadline"]),
    (r"\bexam\b", ["attr:exam"]),
    (r"\bservice\b", ["attr:car service"]),
    (r"\bblood (?:group|type)\b", ["attr:blood group"]),
    (r"\bbirthday\b", ["attr:birthday"]),
    (r"\bborn\b", ["birth_year", "birth_place", "attr:birthday"]),
    (r"\bfavou?rite (\w+)", lambda m: [f"favorite:{m.group(1)}"]),
    (r"\b(captain|president|secretary|leader|coordinator|treasurer)\b", lambda m: [f"title:{m.group(1)}"]),
    (rf"\b({_PETS})(?:'s)? name\b|\bname of .*?\b({_PETS})\b", lambda m: [f"pet:{m.group(1) or m.group(2)}"]),
    (r"\bpets?\b", ["pet:"]),
    (rf"\b({_RELATIVES})(?:'s)? name\b|\bname of (?:my )?({_RELATIVES})\b", lambda m: [f"name:{m.group(1) or m.group(2)}"]),
    (r"\ballerg", ["allergy"]),
    (r"\bavoid", ["avoiding"]),
    (r"\boperating system\b|\bos\b", ["os"]),
    (r"\beditor\b", ["editor", "favorite:editor"]),
    (r"\b(?:flat|house|apartment|plot)\b", ["home:"]),
    (r"\bwork(?:ing)? from\b", ["work_location"]),
    (r"\bwhere (?:is|am|are|was|were) [\w ]+? from\b", ["origin"]),
    (r"\b(?:live|living|reside|residing|based|stay|staying|city)\b|\bwhere is my home\b", ["residence"]),
    (r"\b(?:job|role|profession|occupation|designation|career)\b", ["role", "employer"]),
    (r"\b(?:employer|company)\b|\bwork(?:ing|s|ed)? (?:at|for)\b|\bwhere (?:do|does|did) [\w ]+? work\b", ["employer"]),
    (r"\b(?:drive|driving|car)\b", ["car"]),
    (r"\bphone\b", ["phone"]),
    (r"\b(?:learning|studying|focus(?:ing|ed)? on)\b", ["current_focus"]),
    (r"\b(?:code|coding|programming)\b", ["coding_language"]),
    (r"\b(?:project|working on|building)\b", ["current_project"]),
    (r"\b(?:diet|vegetarian|vegan)\b", ["diet"]),
    (r"\b(?:drink|drinking|beverage)\b", ["preference:drink", "drinks", "favorite:drink"]),
    (r"\b(?:food|eat|eating)\b", ["likes", "preference:food", "favorite:food"]),
    (r"\bprefer", ["preference:"]),
    (r"\b(?:sport|game|play|playing)\b", ["plays"]),
    (r"\b(?:relationship status|married|engaged|single|dating|divorced)\b", ["relationship_status"]),
    (r"\b(?:hobby|hobbies|interests?|like doing|enjoy)\b", ["hobby", "likes"]),
    (r"\b(?:like|love)\b", ["likes", "hobby"]),
    (rf"\b(?:every|usually|routine|mornings?|evenings?|{WEEKDAY}s?)\b", ["routine"]),
]

_STOP = set("a an and are as at be been by can could did do does for from had has have how i in is it its "
            "me my of on or our the their them then there they this to was we were what when where which "
            "who why will with you your about any tell told say said mention mentioned know get got go went "
            "date day year time".split())


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def terms(text: str) -> List[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower().replace("'s", " "))
            if w not in _STOP and len(w) > 1]


class BM25:
    """Plain lexical ranking over source episodes (the flat-retrieval baseline)."""

    def __init__(self, texts: Sequence[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(terms(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.average = (sum(self.lengths) / len(self.lengths)) if self.docs else 1.0
        df = Counter(term for doc in self.docs for term in doc)
        self.idf = {t: math.log(1 + (len(self.docs) - n + 0.5) / (n + 0.5)) for t, n in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: str) -> List[float]:
        wanted = set(terms(query))
        out = []
        for doc, length in zip(self.docs, self.lengths):
            norm = self.k1 * (1 - self.b + self.b * length / (self.average or 1.0))
            out.append(sum(self.idf.get(t, 0.0) * doc[t] * (self.k1 + 1) / (doc[t] + norm)
                           for t in wanted if t in doc))
        return out

    def search(self, query: str, k: int) -> List[int]:
        scored = self.scores(query)
        order = sorted(range(len(scored)), key=lambda i: (-scored[i], i))
        return [i for i in order if scored[i] > 0][:k]


@dataclass
class Question:
    text: str
    subject: str = SELF
    relations: List[str] = field(default_factory=list)
    scope: str = "current"          # current | standing | past | before | period | record
    period: Optional[Tuple[datetime, datetime]] = None
    before: str = ""
    conditions: List[str] = field(default_factory=list)
    keywords: set = field(default_factory=set)
    wants_time: bool = False


def analyze(text: str, as_of: datetime, names: Iterable[str] = ()) -> Question:
    q = Question(text=text)
    low = text.lower().replace("\u2019", "'").strip()
    mentions = [(m.start(), name) for name in names if name != SELF
                for m in [re.search(rf"\b{re.escape(name.lower())}\b", low)] if m]
    if mentions:
        q.subject = min(mentions)[1]
    for pattern, relations in RELATION_CUES:
        match = re.search(pattern, low)
        if match:
            q.relations = relations(match) if callable(relations) else list(relations)
            break
    # "What do you like?" asks the assistant, not the user's memory.
    if not mentions and re.search(r"\b(?:you|your)\b", low) and not re.search(r"\b(?:i|my|me|we|our)\b", low):
        q.relations = []
    q.wants_time = bool(re.match(r"(?:when|what (?:date|year|day|month|time))\b", low))
    q.keywords = set(terms(low))
    q.conditions = [name for pattern, name in CONDITIONS if re.search(pattern, low)]
    q.conditions += re.findall(rf"\b(?:on )?({WEEKDAY})s?(?: (?:morning|evening|night))?\b", low)

    before = re.search(r"\bbefore (?!this|that|the\b)([A-Z][\w\-]*)", text)
    year = re.search(r"\b(?:in|back in|during) ((?:19|20)\d{2})\b", low)
    if re.search(r"\bwhen did [\w ]*?(?:tell|mention|say)\b|\bwhen (?:was|were) [\w ]+ told\b", low):
        q.scope = "record"
    elif before:
        q.scope, q.before = "before", before.group(1)
    elif year:
        value = int(year.group(1))
        q.scope, q.period = "period", (datetime(value, 1, 1), datetime(value + 1, 1, 1))
    elif re.search(r"\blast year\b", low):
        q.scope, q.period = "period", (datetime(as_of.year - 1, 1, 1), datetime(as_of.year, 1, 1))
    elif re.search(r"\b(?:used to|use to|previously|formerly|previous|back then)\b|\bbefore\s*\??$", low):
        q.scope = "past"
    elif re.search(r"\b(?:usually|normally|generally|typically)\b", low):
        q.scope = "standing"
    return q


@dataclass
class Answer:
    outcome: str
    values: List[str] = field(default_factory=list)
    facts: List[Fact] = field(default_factory=list)       # what the answer rests on
    history: List[Fact] = field(default_factory=list)     # other values of the same thing
    text: str = "I don't have that in my memory."
    question: Optional[Question] = None

    def evidence_ids(self) -> List[int]:
        return list(dict.fromkeys(s for f in self.facts + self.history for s in f.sources))


def _relation_matches(relation: str, wanted: Sequence[str]) -> bool:
    return any(relation == w or (w.endswith(":") and relation.startswith(w)) for w in wanted)


def _by_condition(facts: List[Fact], conditions: List[str]) -> List[Fact]:
    if conditions:
        matched = [f for f in facts if f.condition and any(c in f.condition or f.condition in c for c in conditions)]
        if matched:
            return matched
    return [f for f in facts if not f.condition] or facts


def _who(subject: str) -> str:
    return "Your" if subject == SELF else f"{subject}'s"


def _told(fact: Fact) -> str:
    return format_date(fact.first_recorded)


def _describe_history(history: List[Fact]) -> str:
    parts = []
    for fact in sorted(history, key=lambda f: f.start, reverse=True)[:3]:
        if fact.status == "retracted":
            continue
        if fact.status in PAST_STATES and fact.valid_to:
            parts.append(f"{fact.value} (until {format_date(fact.valid_to)})")
        elif fact.status in ("tentative", "temporary"):
            parts.append(f"{fact.value} ({fact.status})")
    return f" Also on record: {', '.join(parts)}." if parts else ""


def _event_answer(q: Question, pool: List[Fact], claims_about: List[Claim]) -> Answer:
    """When something happened (valid time) or when we were told (record time)."""
    wanted = q.keywords
    scored = []
    for claim in claims_about:
        overlap = len(wanted & set(terms(f"{claim.value} {claim.evidence}")))
        if overlap:
            scored.append((overlap, claim.relation == "event", bool(claim.valid_from), claim.recorded_at, claim))
    if not scored:
        return Answer("abstain", question=q)
    overlap, *_, claim = max(scored, key=lambda item: item[:4])
    if len(wanted) > 2 and overlap < 2:
        return Answer("abstain", question=q)
    fact = next((f for f in pool if claim in f.claims), None)
    if q.scope == "record":
        value = format_date(claim.recorded_at)
        text = f"You told me on {value}." if claim.speaker == SELF else f"{claim.speaker} said so on {value}."
    else:
        when = claim.valid_from or claim.recorded_at
        value = format_time(when, claim.precision or "day", claim.recorded_at)
        text = f"{value} ({claim.value})."
    return Answer("answer", [value], [fact] if fact else [], [], text, q)


def decide(q: Question, facts: List[Fact], claims: List[Claim], policy: Policy, as_of: datetime) -> Answer:
    pool = [f for f in facts if f.subject == q.subject]
    attribute = any(r.startswith(("attr:", "birth_")) for r in q.relations)
    if q.scope == "record" or (q.wants_time and not attribute and q.relations != ["routine"]):
        about = [c for c in claims if c.subject == q.subject and c.recorded_at <= as_of]
        return _event_answer(q, pool, about)
    if not q.relations:
        return Answer("abstain", question=q)

    candidates = [f for f in pool if _relation_matches(f.relation, q.relations)]
    if "food" in q.keywords:
        candidates = [f for f in candidates if f.relation != "likes" or category(f.value, ("food",))]
    # Without a condition in the question, a conditional fact ("tea when
    # working") must not stand in for the general one. Lists and history keep all.
    if q.conditions or not (q.scope in ("past", "before", "period") or any(is_multi(f.relation) for f in candidates)):
        candidates = _by_condition(candidates, q.conditions)
    if not candidates:
        return Answer("abstain", question=q)
    ordered = sorted(candidates, key=lambda f: (f.start, f.last_confirmed))
    live = [f for f in ordered if f.status in ("current", "disputed")]

    if q.scope == "before":
        index = next((i for i, f in enumerate(ordered) if q.before.lower() in f.value.lower()), None)
        earlier = [f for f in ordered[:index] if f.status != "retracted"] if index is not None else []
        chosen = earlier[-1:]
    elif q.scope == "past":
        chosen = [f for f in ordered if f.status in PAST_STATES] or live[:-1]
        chosen = sorted(chosen, key=lambda f: f.valid_to or f.start)[-1:]
    elif q.scope == "period":
        start, end = q.period
        overlap = [(min(f.valid_to or as_of, end) - max(f.start, start), f) for f in ordered
                   if f.status not in ("retracted", "tentative") and f.start < end and (f.valid_to or as_of) > start]
        chosen = [max(overlap, key=lambda item: (item[0], item[1].start))[1]] if overlap else []
    else:
        temporary = [f for f in ordered if f.status == "temporary"]
        if temporary and q.scope != "standing":
            chosen = temporary[-1:]
        elif not live:
            tentative = [f for f in ordered if f.status == "tentative"]
            if tentative:
                fact = tentative[-1]
                text = (f"I'm not certain: on {_told(fact)} {_who(q.subject).lower()} "
                        f"{relation_label(fact.relation)} was mentioned only tentatively as {fact.value}.")
                return Answer("tentative", [fact.value], [fact], [], text, q)
            chosen = []
        elif live[-1].status == "disputed" or any(f.status == "disputed" for f in live):
            chosen = [f for f in live if f.status == "disputed"]
            values = list(dict.fromkeys(f.value for f in chosen))
            claims_text = " vs ".join(f"\"{f.value}\" (said {_told(f)})" for f in chosen)
            text = (f"I have conflicting information about {_who(q.subject).lower()} "
                    f"{relation_label(chosen[-1].relation)}: {claims_text}. Which one is right?")
            history = [f for f in ordered if f not in chosen]
            return Answer("conflict", values, chosen, history, text, q)
        elif any(is_multi(f.relation) for f in live):
            chosen = live
        else:
            chosen = live[-1:]

    history = [f for f in ordered if f not in chosen]
    if not chosen:
        return Answer("abstain", history=history, question=q)
    if q.wants_time and q.relations == ["routine"]:
        values = [f.condition.title() for f in chosen if f.condition]
    else:
        values = list(dict.fromkeys(f.value for f in chosen))
    if not values:
        return Answer("abstain", history=history, question=q)
    latest = chosen[-1]
    label = relation_label(latest.relation)
    if q.scope in ("past", "before", "period"):
        span = f" from {format_date(latest.start)}" + (f" to {format_date(latest.valid_to)}" if latest.valid_to else "")
        text = f"{_who(q.subject)} {label} was {', '.join(values)}{span}."
    else:
        since = f" (since {format_date(latest.valid_from)})" if latest.valid_from and len(chosen) == 1 else ""
        note = " for now" if latest.status == "temporary" else ""
        review = " I haven't heard this confirmed in a long while." if latest.needs_review else ""
        text = f"{_who(q.subject)} {label}: {', '.join(values)}{note}{since}.{_describe_history(history)}{review}"
    return Answer("answer", values, chosen, history, text, q)


def answer(question: str, claims: List[Claim], *, policy: Policy = POLICIES["full"],
           as_of: Optional[datetime] = None, names: Optional[Iterable[str]] = None,
           facts: Optional[List[Fact]] = None) -> Answer:
    as_of = as_of or datetime.utcnow()
    names = sorted(names if names is not None else {c.subject for c in claims} - {SELF})
    facts = consolidate(claims, policy, as_of) if facts is None else facts
    return decide(analyze(question, as_of, names), facts, claims, policy, as_of)


GRAPH_SLOTS = 3      # how many graph sources may precede the similarity ranking


def fuse(graph_ids: Sequence, ranked_ids: Sequence, k: int, slots: int = GRAPH_SLOTS) -> list:
    """Evidence set: the sources behind the graph's facts, then similarity hits."""
    return list(dict.fromkeys(list(graph_ids)[:slots] + list(ranked_ids)))[:k]


def flat_answer(question: str, ranked: Sequence[int], claims: List[Claim], episodes: dict,
                *, as_of: datetime, names: Iterable[str] = ()) -> Answer:
    """
    Similarity ranking alone: read the value off the best-ranked episodes that
    mention the relation. It knows the speaker and the date of each episode but
    builds no graph. It is a stand-in for an LLM reader, not a replacement.
    """
    q = analyze(question, as_of, names)
    by_source: dict = {}
    for claim in claims:
        if claim.subject == q.subject:
            by_source.setdefault(claim.source_id, []).append(claim)

    if q.wants_time and not any(r.startswith(("attr:", "birth_")) for r in q.relations):
        for source in ranked:
            if q.keywords & set(terms(episodes[source][2])):
                value = format_date(episodes[source][0])
                return Answer("answer", [value], [], [], value, q)
        return Answer("abstain", question=q)

    found: List[Tuple[int, Claim]] = []
    for source in ranked:
        matching = [c for c in by_source.get(source, []) if c.polarity > 0 and _relation_matches(c.relation, q.relations)]
        found.extend((source, c) for c in matching)
        if matching and not any(is_multi(c.relation) for c in matching):
            break
    if not found:
        return Answer("abstain", question=q)
    multi = any(is_multi(c.relation) for _, c in found)
    chosen = found if multi else found[:1]
    values = list(dict.fromkeys(c.value for _, c in chosen))
    facts = [Fact(c.subject, c.relation, c.value, c.condition, "current", [c]) for _, c in chosen]
    return Answer("answer", values, facts, [], ", ".join(values), q)
