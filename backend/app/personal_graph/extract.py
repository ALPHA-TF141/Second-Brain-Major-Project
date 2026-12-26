"""
Rule-based claim extraction.

Reads one message and returns the personal statements in it as claims. It is
deliberately conservative and transparent: every claim comes from a named
pattern, and anything the patterns miss is still retrievable as a source
episode. It understands English only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable, List, Optional, Union

from app.personal_graph.claims import SELF, Claim, value_key
from app.personal_graph.timeparse import WEEKDAY, duration_end, find_times

NP = r"(?P<v>[^.!?;\n]+)"
ADV = (r"(?:(?:currently|now|also|really|just|recently|actually|usually|mostly|mainly|primarily|"
       r"still|finally|absolutely|totally)\s+)*")
ROLE = (r"(?:(?!bit\b|lot\b)[a-z]+\s+){0,2}?(?:engineer|developer|tester|teacher|analyst|student|"
        r"designer|manager|lead|intern|doctor|nurse|lawyer|writer|consultant|scientist|researcher|"
        r"professor|lecturer|architect|accountant|artist|photographer|dancer|banker|chef|officer|"
        r"freelancer|entrepreneur|pilot|farmer|trainer|editor)")
ATTRIBUTE = (r"birthday|roll number|register number|registration number|exam|dentist appointment|"
             r"doctor appointment|appointment|car service|phone number|email address|email|address|"
             r"wifi password|password|cgpa|blood group|project deadline|deadline|meeting|interview|"
             r"flight|viva|submission")
PETS = r"dog|cat|puppy|kitten|parrot|rabbit|fish|turtle|hamster"
RELATIVES = (r"sister|brother|mother|mom|father|dad|wife|husband|girlfriend|boyfriend|son|"
             r"daughter|roommate|manager|best friend")
ROUTINE_VERB = (r"(?:go|call|visit|play|run|walk|swim|read|cook|practise|practice|meditate|study|"
                r"attend|water|clean|write|exercise|jog|cycle)")
PERIOD = rf"(?:(?:{WEEKDAY})(?:\s+(?:morning|evening|night))?|morning|evening|night|day|weekend)"

LEXICON = {
    "drink": ("green tea", "tea", "coffee", "juice", "milk", "buttermilk", "hot chocolate",
              "soda", "water", "lassi", "smoothie", "beer", "wine"),
    "food": ("mushroom", "mushrooms", "paneer", "chicken", "fish", "pizza", "biryani", "dosa",
             "idli", "pasta", "sushi", "noodles", "rice", "burger", "salad", "ice cream"),
    "coding_language": ("python", "java", "javascript", "typescript", "rust", "go", "golang",
                        "c\\+\\+", "c#", "kotlin", "swift", "ruby", "php", "dart", "scala"),
    "phone": ("iphone", "pixel", "galaxy", "oneplus", "redmi", "nokia", "moto", "realme"),
    "os": ("linux", "windows", "macos", "ubuntu", "fedora", "android", "ios"),
    "editor": ("vim", "neovim", "emacs", "vs code", "vscode", "sublime", "intellij", "pycharm"),
}


def category(value: str, allowed: Iterable[str]) -> Optional[str]:
    low = (value or "").lower()
    for name in allowed:
        if any(re.search(rf"(?<![a-z]){word}(?![a-z])", low) for word in LEXICON[name]):
            return name
    return None


def _by_category(allowed, default):
    def relation(match, value):
        return category(value, allowed) or default
    return relation


def _preference(match, value):
    return f"preference:{category(value, ('drink', 'food')) or 'general'}"


@dataclass(frozen=True)
class Rule:
    relation: Union[str, Callable]
    regex: "re.Pattern"
    proper: bool = False          # value must be capitalised (a name or place)
    polarity: int = 1
    change: bool = False
    past: bool = False
    hedged: bool = False
    temporary: bool = False
    prefix: str = ""
    only_category: str = ""
    phrase: bool = False          # the value is a whole activity ("go for a run")


def _rule(relation, pattern, **options) -> Rule:
    return Rule(relation, re.compile(pattern, re.IGNORECASE), **options)


RULES: List[Rule] = [
    # where someone lives
    _rule("residence", rf"\b(?:i|we)(?:'m| am| are|'re| was| were)?\s+{ADV}(?:live|living|reside|residing|based)\s+in\s+{NP}"),
    _rule("residence", rf"\b(?:i|we)(?:'ve| have)?\s+{ADV}(?:moved|relocated|shifted)\s+(?:back\s+)?(?:from\s+[\w'. \-]{{2,30}}?\s+)?(?:to|into)\s+{NP}", change=True),
    _rule("residence", rf"\b(?:i|we)(?:'m| am| are|'re)\s+{ADV}staying\s+(?:in|at)\s+{NP}", temporary=True),
    _rule("residence", rf"\b(?:i|we)\s+(?:no longer|don't|do not)\s+live\s+in\s+{NP}", polarity=-1),
    _rule("origin", rf"\b(?:i|we)(?:'m| am| are|'re| come| came)\s+(?:originally\s+)?from\s+{NP}", proper=True),
    _rule("birth_year", r"\bi\s+was\s+born\s+in\s+(?P<v>(?:19|20)\d{2})"),
    _rule("birth_place", r"\bi\s+was\s+born\s+in\s+(?P<v>[a-z][^.!?;,\n]*)", proper=True),
    # work
    _rule("employer", rf"\b(?:i|we)(?:'m| am| was)?\s+{ADV}(?:work|working|worked|interning)\s+(?:at|for|with)\s+{NP}", proper=True),
    _rule("employer", rf"\b(?:started|joined)\s+(?:a\s+|my\s+)?(?:new\s+)?job\s+(?:at|with)\s+{NP}", change=True, proper=True),
    _rule("employer", rf"(?:\b(?:i|we)(?:'ve| have)?\s+{ADV}|\band\s+(?:then\s+)?)joined\s+(?P<v>[a-z][\w&.\-]*(?:[ ]+[\w&.\-]+)?)", change=True, proper=True),
    _rule("employer", r"\b(?:might|may|will|going to)\s+join\s+(?P<v>[a-z][\w&.\-]*)", hedged=True, proper=True),
    _rule("employer", rf"\bbefore\s+(?:this|that)(?:\s+job)?,?\s+i\s+(?:was|worked)\s+(?:at|for)\s+{NP}", past=True, proper=True),
    _rule("employer", r"\bi\s+(?:was|worked)\s+(?:at|for)\s+(?P<v>[a-z][\w&.\-]*)(?=\s+(?:until|till)\s+(?:19|20)\d{2})", past=True, proper=True),
    _rule("employer", r"\bi\s+(?:quit|left|resigned from)\s+(?:my\s+job\s+at\s+)?(?P<v>[a-z][\w&.\-]*)", polarity=-1, proper=True),
    _rule("role", rf"\bi(?:'m| am| was)\s+{ADV}(?:a|an)\s+(?P<v>{ROLE})\b"),
    _rule("role", rf"\b(?:work|working|worked)\s+(?:at|for)\s+[\w&.\-]+(?:[ ]+[\w&.\-]+)?\s+as\s+(?:a\s+|an\s+)?(?P<v>{ROLE})\b"),
    _rule("role", rf"\bi(?:'m| am| was)?\s+{ADV}(?:work|working|worked)\s+as\s+(?:a\s+|an\s+)?{NP}"),
    _rule("role", rf"\b(?:became|promoted to)\s+(?:a\s+|an\s+)?(?P<v>{ROLE})\b", change=True),
    _rule("role", rf"\bmy\s+(?:job|role|designation)\s+is\s+(?:a\s+|an\s+)?{NP}"),
    _rule("title:{k}", rf"\bi(?:'m| am| was)\s+(?:also\s+)?(?:the\s+)?(?P<k>captain|president|secretary|head|leader|coordinator|treasurer)\s+of\s+(?:the\s+|my\s+|our\s+)?{NP}"),
    # study and projects
    _rule("current_focus", rf"\bi(?:'m| am| was)?\s+{ADV}(?:learning|studying)\s+{NP}"),
    _rule("current_focus", rf"\bi(?:'m| am)\s+{ADV}focus(?:ed|ing)?\s+(?:mainly\s+|mostly\s+)?on\s+{NP}"),
    _rule("current_focus", rf"\bi(?:'m| am)\s+not\s+(?:learning|studying)\s+{NP}", polarity=-1),
    _rule("current_project", rf"\bi(?:'m| am)\s+{ADV}(?:working on|building|developing)\s+{NP}"),
    _rule("current_project", rf"\bmy\s+project\s+is\s+{NP}"),
    # tools and things
    _rule("coding_language", rf"\bi\s+{ADV}(?:code|program|write code)\s+in\s+{NP}"),
    _rule(_by_category(("coding_language", "phone", "os", "editor"), "uses"),
          rf"\b(?:i(?:'ve| have)?\s+){ADV}(?:switched|moved over)\s+(?:over\s+)?(?:from\s+[\w'+#. \-]{{2,30}}?\s+)?to\s+{NP}", change=True),
    _rule(_by_category(("phone", "os", "editor"), None), rf"\bupgraded\s+to\s+(?:a\s+|an\s+)?{NP}", change=True),
    _rule("phone", rf"\bmy\s+phone\s+is\s+(?:a\s+|an\s+)?{NP}"),
    _rule("car", rf"\bi\s+{ADV}drive\s+(?:a\s+|an\s+)?{NP}", proper=True),
    _rule(_by_category(("os", "editor", "phone", "coding_language"), "uses"), rf"\bi\s+{ADV}use\s+{NP}"),
    # tastes
    _rule(_preference, rf"\bi\s+{ADV}prefer\s+{NP}"),
    _rule("favorite:{k}", rf"\bmy\s+favou?rite\s+(?P<k>[a-z]+(?:[ ][a-z]+)?)\s+is\s+{NP}"),
    _rule("likes", rf"\bi\s+{ADV}(?:like|love|enjoy|adore)\s+{NP}"),
    _rule("likes", rf"\bi\s+(?:don't|do not|no longer|stopped)\s+(?:really\s+)?(?:like|liking|love|enjoy|enjoying)\s+{NP}", polarity=-1),
    _rule("hobby", rf"\bi(?:'ve| have)\s+been\s+into\s+{NP}"),
    _rule("hobby", rf"\bi(?:'m| am)\s+{ADV}into\s+{NP}"),
    _rule("hobby", rf"\btook\s+up\s+{NP}"),
    _rule("plays", rf"\bi\s+{ADV}(?:used to\s+)?{ADV}play\s+(?P<v>(?:table\s+)?[a-z]+)"),
    # habits and health
    _rule("drinks", rf"\bi(?:'m| am)?\s+{ADV}(?:drink|drinking)\s+{NP}", only_category="drink"),
    _rule("work_location", rf"\bi(?:'m| am)?\s+{ADV}(?:work|working)\s+from\s+(?:the\s+)?(?P<v>home|office|library|cafe)\b"),
    _rule("diet", r"\b(?:i(?:'m| am| was)\s+(?:a\s+)?|as a\s+)(?P<v>vegetarian|vegan|pescatarian|non-vegetarian)\b"),
    _rule("diet", r"\bi\s+(?:have\s+)?(?:started|began)\s+eating\s+(?P<v>chicken|meat|fish|eggs)\b", change=True, prefix="non-vegetarian, eats "),
    _rule("allergy", r"(?:\bi(?:'m| am)\s+(?:also\s+)?|\balso\s+|^)allergic\s+to\s+(?P<v>[a-z][a-z\- ]{2,30})"),
    _rule("avoiding", rf"\bi(?:'m| am)\s+{ADV}avoiding\s+{NP}"),
    # relationships, pets, people
    _rule("relationship_status", r"\bi(?:'m| am)\s+(?:now\s+)?(?P<v>single|married|engaged|divorced|separated)\b"),
    _rule("relationship_status", r"\b(?:i|and i|we)\s+got\s+(?P<v>married|engaged|divorced)\b", change=True),
    _rule("relationship_status", r"\bi(?:'m| am)\s+(?:dating|seeing)\s+(?P<v>[a-z]\w+)", proper=True, prefix="dating "),
    _rule("pet:{k}", rf"\b(?:i|we)(?:'ve| have)?\s+{ADV}(?:have|got|own|adopted)\s+(?:a\s+|an\s+)?(?:new\s+)?(?P<k>{PETS})\s+(?:named|called)\s+(?P<v>\w+)", proper=True),
    _rule("pet:{k}", rf"\bmy\s+(?:new\s+)?(?P<k>{PETS})(?:'s name is| is named| is called)\s+(?P<v>\w+)", proper=True),
    _rule("name:{k}", rf"\bmy\s+(?P<k>{RELATIVES})(?:'s name is| is named| is called)\s+(?P<v>\w+)", proper=True),
    # named attributes ("my exam is on 12 May", "the wifi password is ...")
    _rule("attr:{k}", rf"\b(?:my|our|the)\s+(?P<k>{ATTRIBUTE})\s+(?:is due|is|falls|will be)\s+(?:(?:now|currently)\s+)?(?:(?:on|at|in)\s+)?{NP}"),
    _rule("attr:{k}", rf"\b(?:my|our|the)\s+(?P<k>{ATTRIBUTE})\s+(?:has been|was|got|is)\s+(?:moved|postponed|rescheduled|extended|changed|pushed)\s+(?:back\s+)?to\s+{NP}", change=True),
    _rule("home:{k}", rf"\b(?:we|i)\s+(?:have\s+)?(?:just\s+)?(?:bought|own)\s+(?:a\s+|an\s+)?(?P<k>flat|house|apartment|plot)\s+in\s+{NP}", proper=True),
    _rule("home:flat", rf"\b(?:we|i)\s+(?:used to\s+)?rented?\s+(?:a\s+(?:flat|house|place)\s+)?in\s+{NP}", proper=True, past=True),
    # routines
    _rule("routine", rf"\bevery\s+(?P<c>{PERIOD})\s*,?\s+(?:i|we)\s+{NP}", phrase=True),
    _rule("routine", rf"\b(?:i|we)\s+(?!used\b){ADV}(?P<v>{ROUTINE_VERB}\b[^.!?;\n]*?)\s+every\s+(?P<c>{PERIOD})\b", phrase=True),
    _rule("routine", rf"\b(?:i|we)\s+(?:usually|always|normally)\s+(?P<v>{ROUTINE_VERB}\b[^.!?;\n]*?)\s+on\s+(?P<c>(?:{WEEKDAY})s?|weekends)\b", phrase=True),
]

THIRD_PERSON = [
    ("residence", r"\s+(?:lives|is living|is based|stays)\s+in\s+", False),
    ("origin", r"\s+(?:is|comes)\s+from\s+", True),
    ("employer", r"\s+(?:works|is working)\s+(?:at|for)\s+", True),
]

HEDGE = re.compile(r"\b(?:might|maybe|perhaps|possibly|probably|not sure|not certain|unsure|"
                   r"fairly sure|i think|i guess|i believe|i suppose|considering|thinking of|"
                   r"thinking about|planning to|hoping to)\b", re.IGNORECASE)
TEMPORARY = re.compile(r"\b(?:temporarily|for now|for a while|for the time being|this week|"
                       r"this month|this semester|for (?:the )?(?:next )?(?:\w+ )?(?:day|week|month)s?)\b",
                       re.IGNORECASE)
CHANGE_VERB = re.compile(r"\b(?:moved|relocated|shifted|switched|became|joined|started|promoted|"
                         r"upgraded|changed)\b", re.IGNORECASE)
CHANGE_CUE = re.compile(r"\b(?:now|just|recently|moved|relocated|shifted|switched|changed|new|"
                        r"started|became|promoted|upgraded|these days|from now on|instead|took up|"
                        r"no longer|any ?more)\b", re.IGNORECASE)
CORRECTION = re.compile(r"(?:\b(?:sorry,? i meant|i meant|correction|oops|no wait|wait,? no|"
                        r"typed it wrong|i was wrong|i misspoke)\b|\bactually,? (?:it's|its|my|the)\b|"
                        r",\s*not (?:the )?\d\w*)", re.IGNORECASE)
PAST = re.compile(r"\b(?:used to|was living|were living|previously|formerly|before (?:this|that)|"
                  r"back in (?:school|college)|in school|in college|(?:until|till) (?:19|20)\d{2}|"
                  r"last year,? (?:i|we)|(?:i|we) rented)\b", re.IGNORECASE)
CONDITIONS = [
    (r"\bat home\b", "home"),
    (r"\bat (?:the |my )?(?:office|work)\b", "office"),
    (r"\b(?:on|at|during|every) (?:the )?weekends?\b", "weekends"),
    (r"\b(?:on|during) weekdays\b", "weekdays"),
    (r"\b(?:when|while) (?:i'm |i am |we're |we are )?(?:working|studying|coding)\b", "working"),
    (r"\bin (?:the )?summer\b", "summer"),
    (r"\bin (?:the )?winter\b", "winter"),
    (r"\b(?:every|in the) mornings?\b", "morning"),
    (r"\b(?:every|in the) evenings?\b", "evening"),
]
LEAD_IN = re.compile(r"^(?:(?:oh|hey|yeah|yes|so|well|also|and|but|btw|by the way|forgot to mention|"
                     r"oops|sorry,? i meant|sorry|no wait|wait,? no|actually|correction|update)"
                     r"\b[\s,:!\-]*)+", re.IGNORECASE)

CLAUSE_CUT = re.compile(r"(?:[,;:(!\u2013\u2014]|\s-\s|\s+and(?=\s+(?:work|live|study|am|love|like|enjoy|have|"
                        r"prefer|use|play|moved|joined|started|now|also)\b)|\s+(?:because|since|so|but|and then|and i|"
                        r"and we|which|where|when|while|although|though|for|as|instead|before|after|"
                        r"until|till|with|to|if|then)\b)", re.IGNORECASE)
TRAILING = re.compile(r"\s*\b(?:now|today|tonight|these days|currently|anymore|any more|too|as well|"
                      r"lately|recently|instead|temporarily|this (?:week|month|year|semester)|"
                      r"yesterday|last (?:week|month|year|night|monday|tuesday|wednesday|thursday|"
                      r"friday|saturday|sunday)|(?:on|at|during) (?:the )?weekends?|at home|"
                      r"at the office|at work|every (?:day|morning|evening|night|weekend))\s*$",
                      re.IGNORECASE)
NOT_VALUES = {"it", "that", "this", "them", "him", "her", "you", "there", "here", "something", "to", "how", "what",
              "anything", "nothing", "one", "the same", "so", "lot", "a lot", "doing", "stuff",
              "things", "me", "us", "not", "also", "just"}
BAD_STARTS = ("how ", "what ", "the way ", "that ", "when ", "seeing how", "to ", "for ", "with ",
              "of ", "on ", "in ", "at ", "and ", "but ", "so ", "if ", "something ", "anything ")

EVENT_VERB = (r"(?:went|visited|attended|joined|adopted|bought|started|finished|completed|got|won|"
              r"received|met|ran|performed|painted|moved|watched|read|signed|took|made|played|hiked|"
              r"camped|volunteered|donated|graduated|lost|launched|opened|presented|celebrated|"
              r"travell?ed|flew|drove|cooked|baked|wrote|saw|tried|skipped|booked|registered|"
              r"submitted|organi[sz]ed|participated|hosted|gave|found|did)")
EVENT_FIRST = re.compile(rf"\b(?:i|we)(?:'ve| have)?\s+(?:just\s+|finally\s+|also\s+|recently\s+)?{EVENT_VERB}\b", re.IGNORECASE)
EVENT_START = re.compile(rf"^(?:just\s+|finally\s+)?{EVENT_VERB}\b", re.IGNORECASE)
# Questions typed without a "?" must not be learned as statements.
QUESTION_START = re.compile(r"^(?:what|where|who|whom|why|how|which|did|do you|does|can|could|would|"
                            r"should|tell me|remind me|when (?:did|do|does|is|was|am)|"
                            r"(?:am|is|are|was|were|have|has) (?:i|my|we|our))\b", re.IGNORECASE)
FIRST_PERSON = re.compile(r"\b(?:i|we|i'm|i've|we've|we're|my|our)\b", re.IGNORECASE)


def split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", (text or "").replace("\u2019", "'"))
    return [p.strip() for p in parts if p and p.strip()]


def clean_value(raw: str, phrase: bool = False) -> str:
    cut = re.compile(r"[,;:(!]|\s+(?:because|but|so that|although|though)\b") if phrase else CLAUSE_CUT
    value = cut.split(raw.strip(), maxsplit=1)[0]
    previous = None
    while previous != value:
        previous = value
        value = TRAILING.sub("", value).strip(" .,!?;:\"'()-")
    return re.sub(r"^(?:a|an|the|my|our)\s+", "", value, flags=re.IGNORECASE).strip()


def _valid_value(value: str, rule: Rule) -> bool:
    low = value.lower()
    if not value or low in NOT_VALUES or low.startswith(BAD_STARTS) or len(value.split()) > 8:
        return False
    if rule.proper and not (value[0].isupper() or (len(value) > 1 and value[1].isupper())):
        return False
    return not (rule.only_category and not category(value, (rule.only_category,)))


def _condition(sentence: str) -> str:
    for pattern, name in CONDITIONS:
        if re.search(pattern, sentence, re.IGNORECASE):
            return name
    return ""


def _make_claim(sentence: str, rule: Rule, match, recorded_at: datetime, flags: dict) -> Optional[Claim]:
    raw = match.group("v")
    value = clean_value(raw, rule.phrase)
    if not _valid_value(value, rule):
        return None
    groups = match.groupdict()
    key = (groups.get("k") or "").lower()
    key = {"puppy": "dog", "kitten": "cat", "mom": "mother", "dad": "father"}.get(key, key)
    if callable(rule.relation):
        relation = rule.relation(match, value)
        if not relation:
            return None
    else:
        relation = rule.relation.replace("{k}", key)
    condition = (groups.get("c") or "").lower().rstrip("s") if groups.get("c") else flags["condition"]
    if condition == "weekend":
        condition = "weekends"

    hedged = rule.hedged or flags["hedged"]
    change = rule.change or flags["change"]
    past = rule.past or flags["past"]
    temporary_end = None
    if rule.polarity > 0 and (rule.temporary or (TEMPORARY.search(sentence) and not CHANGE_VERB.search(sentence))):
        temporary_end = duration_end(sentence, recorded_at) or duration_end("for a month", recorded_at)

    claim = Claim(
        subject=SELF, relation=relation, value=rule.prefix + value, recorded_at=recorded_at,
        polarity=rule.polarity, hedged=hedged, change_cue=change, correction=flags["correction"],
        past=past, condition=condition, evidence=sentence[:300],
        confidence=0.45 if hedged else 0.85,
    )
    # Valid time comes from expressions outside the value: "my exam is on
    # 12 May" says when the exam is, not when the statement became true.
    start = sentence.find(value)
    outside = sentence if start < 0 else sentence[:start] + " " * len(value) + sentence[start + len(value):]
    times = find_times(outside, recorded_at)
    day = datetime(recorded_at.year, recorded_at.month, recorded_at.day)
    if temporary_end is not None:
        claim.temporary, claim.valid_from, claim.valid_to, claim.precision = True, day, temporary_end, "day"
    elif times:
        ref = times[0]
        claim.precision, claim.time_text = ref.precision, ref.text
        if ref.kind == "until":
            claim.valid_to, claim.past = ref.end, True
        else:
            claim.valid_from = ref.start
            if claim.past and ref.kind != "since":
                claim.valid_to = ref.end
    if claim.past and claim.valid_to is None:
        claim.valid_to = day
    return claim


def _event_claim(sentence: str, recorded_at: datetime, flags: dict) -> Optional[Claim]:
    if flags["hedged"]:
        return None
    times = [t for t in find_times(sentence, recorded_at) if t.kind == "point"]
    first_person = bool(FIRST_PERSON.search(sentence))
    acted = bool(EVENT_FIRST.search(sentence) or EVENT_START.match(sentence))
    if not (acted or (times and first_person)):
        return None
    value = sentence
    if times:
        begin, end = times[0].span
        value = sentence[:begin] + sentence[end:]
    value = re.sub(r"\s+", " ", value).strip(" ,.!;:-")
    value = re.sub(r"^(?:and|so|but|also|back)\b[\s,]*", "", value, flags=re.IGNORECASE)
    if len(value.split()) < 2:
        return None
    claim = Claim(subject=SELF, relation="event", value=value[:280], recorded_at=recorded_at,
                  evidence=sentence[:300], confidence=0.75)
    if times:
        claim.valid_from, claim.precision, claim.time_text = times[0].start, times[0].precision, times[0].text
    return claim


def extract(text: str, *, recorded_at: datetime, speaker: str = SELF, names: Iterable[str] = (),
            source_id: Optional[int] = None) -> List[Claim]:
    """Claims made by `speaker` in `text`, about themselves or about a known name."""
    claims: List[Claim] = []
    seen = set()
    known = [n for n in names if n and n != speaker and n != SELF]

    def keep(claim: Optional[Claim], subject: str):
        if claim is None:
            return
        claim.subject, claim.speaker, claim.source_id = subject, speaker, source_id
        key = (claim.subject, claim.relation, value_key(claim.value), claim.polarity, claim.condition)
        if key not in seen:
            seen.add(key)
            claims.append(claim)

    for sentence in split_sentences(text):
        if sentence.rstrip("\"' ").endswith("?") or QUESTION_START.match(sentence):
            continue
        flags = {
            "hedged": bool(HEDGE.search(sentence)),
            "change": bool(CHANGE_CUE.search(sentence)),
            "correction": bool(CORRECTION.search(sentence)),
            "past": bool(PAST.search(sentence)),
            "condition": _condition(sentence),
        }
        body = LEAD_IN.sub("", sentence) or sentence
        described = False
        for rule in RULES:
            for match in rule.regex.finditer(body):
                claim = _make_claim(body, rule, match, recorded_at, flags)
                if claim:
                    described = described or claim.relation.startswith(("attr:", "birth_"))
                keep(claim, speaker)
        # "My exam is on 12 May" is an attribute, not something that happened.
        if not described:
            keep(_event_claim(body, recorded_at, flags), speaker)
        for name in known:
            for relation, verb, proper in THIRD_PERSON:
                pattern = re.compile(rf"\b{re.escape(name)}{verb}{NP}", re.IGNORECASE)
                for match in pattern.finditer(body):
                    rule = Rule(relation, pattern, proper=proper)
                    claim = _make_claim(body, rule, match, recorded_at, flags)
                    if claim:
                        claim.confidence = min(claim.confidence, 0.6)
                    keep(claim, name)
    return claims
