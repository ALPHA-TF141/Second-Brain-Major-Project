"""Turns a question about the app itself into read-only context for the model.

``build`` returns ``None`` for ordinary personal questions, so memory answers
are unchanged. For questions about modules, pages, tables or data, it returns
the matching module summaries and table counts, plus sample rows when the
question names a table. ``fallback`` answers the same questions directly from
the same data when no language model is running.
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.assistant import access

APP_QUESTION = re.compile(
    r"\b(app|application|module|modules|page|pages|route|routes|endpoint|endpoints|"
    r"database|db|sqlite|tables?|schema|columns?|rows?|records?|codebase|source code|"
    r"pipeline|features?|feature list|what can (?:you|this) (?:do|see|access)|"
    r"how does (?:the )?(?:app|system) work|how many|counts?|stored in|"
    r"what data|which data|in the database)\b",
    re.IGNORECASE,
)

# Phrases that count as "how many X" questions answered from table counts.
COUNT_TOPICS = {
    "memories": "memories", "memory": "memories", "messages": "messages",
    "conversations": "conversations", "chats": "conversations", "screenshots": "screenshots",
    "frames": "screenshots", "chunks": "semantic_chunks", "facts": "pkg_assertions",
    "claims": "pkg_assertions", "entities": "pkg_entities", "conflicts": "memory_conflicts",
}


def _words(question: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", question.lower()))


def is_app_question(question: str, catalog: list[dict] | None = None) -> bool:
    if APP_QUESTION.search(question):
        return True
    names = {entry["name"] for entry in (catalog or access.table_catalog())}
    return bool(_words(question) & names)


def _mentioned_tables(question: str) -> list[str]:
    readable = {entry["name"] for entry in access.table_catalog() if not entry["denied"]}
    words = _words(question)
    return sorted(words & readable)


def _mentioned_modules(question: str, modules: list[dict]) -> list[dict]:
    words = _words(question)
    if not words:
        return []
    hits = []
    for entry in modules:
        stem = entry["module"].rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
        if stem and stem in words and len(stem) > 2:
            hits.append(entry)
    return hits


def build(db: Session, user_id: int, question: str) -> dict | None:
    catalog = access.table_catalog()
    if not is_app_question(question, catalog):
        return None

    modules = access.module_catalogue()
    counts = access.table_counts(db, user_id)
    named_modules = _mentioned_modules(question, modules)
    named_tables = _mentioned_tables(question)

    lines = [
        "You are answering a question about this app. Use only the facts below.",
        "Never state a table, column, module or row that is not shown here.",
        "Secret columns and credential tables are never shown. Do not ask for them.",
        "",
        "Database tables (row counts; user tables count only the signed-in user):",
    ]
    for name, count in sorted(counts.items()):
        lines.append(f"- {name}: {count}")
    denied = [entry["name"] for entry in catalog if entry["denied"]]
    lines.append(f"Not readable by the assistant (credentials/sessions): {', '.join(denied)}")

    if named_modules:
        lines.append("")
        lines.append("Modules matching the question:")
        for entry in named_modules[:12]:
            lines.append(f"- {entry['module']}: {entry['summary'] or 'no description'}")
    else:
        backend = [m for m in modules if m["module"].startswith("backend/app/")]
        frontend = [m for m in modules if not m["module"].startswith("backend/")]
        lines.append("")
        lines.append(f"Modules: {len(backend)} backend, {len(frontend)} frontend pages.")
        for entry in (backend + frontend)[:40]:
            lines.append(f"- {entry['module']}: {entry['summary'] or 'no description'}")

    sampled: dict[str, list[dict]] = {}
    for name in named_tables[:2]:
        rows = access.sample_rows(db, user_id, name)
        sampled[name] = rows
        lines.append("")
        lines.append(f"Newest rows of {name} (up to {access.MAX_ROWS}, secret columns removed):")
        for row in rows:
            lines.append("- " + "; ".join(f"{k}={v}" for k, v in row.items()))
        if not rows:
            lines.append("- (no rows)")

    text = "\n".join(lines)
    return {
        "text": text,
        "counts": counts,
        "tables": named_tables,
        "modules": [m["module"] for m in (named_modules or [])],
        "fallback": fallback(question, counts, named_modules, sampled),
    }


def fallback(question: str, counts: dict[str, int], named_modules: list[dict],
             sampled: dict[str, list[dict]]) -> str:
    """A direct answer from the same facts, used when no language model is running."""
    lower = question.lower()
    for phrase, table in COUNT_TOPICS.items():
        if re.search(rf"\b{re.escape(phrase)}\b", lower) and table in counts:
            return f"You have {counts[table]} {phrase} stored in the app (table {table})."

    if named_modules:
        first = named_modules[0]
        return f"{first['module']}: {first['summary'] or 'no description recorded'}."

    if sampled:
        name, rows = next(iter(sampled.items()))
        if rows:
            return f"The newest row in {name}: " + "; ".join(f"{k}={v}" for k, v in rows[0].items()) + "."

    populated = {name: count for name, count in counts.items() if count > 0}
    if not populated:
        return "The app database is empty for your account."
    summary = ", ".join(f"{name} {count}" for name, count in sorted(populated.items())[:12])
    return f"Tables with data for your account: {summary}."
