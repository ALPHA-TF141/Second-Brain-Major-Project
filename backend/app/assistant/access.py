"""Read-only access for the assistant to the app's modules and database.

The assistant never writes or runs SQL that it generated. Everything it can
see goes through this file, and this file enforces three rules:

* Tables that hold credentials or sessions are never read (``DENIED_TABLES``).
* Any column whose name looks like a secret is dropped, and secret-named
  settings have their value redacted (``SECRET_COLUMN``).
* Tables that carry a ``user_id`` column only return the signed-in user's rows.

Values are truncated, so one row cannot flood the prompt.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database.session import Base

# Tables the assistant must never read, whatever the question.
DENIED_TABLES = {"users", "sessions", "connector_credentials"}

# Column names that hold credentials. Matching is case-insensitive.
SECRET_COLUMN = re.compile(r"(password|secret|token|api_key|credential|jti)", re.IGNORECASE)

# Setting keys whose value must never be shown.
SECRET_SETTING = re.compile(r"(key|token|secret|password|credential)", re.IGNORECASE)

REDACTED = "[redacted]"
MAX_FIELD_CHARS = 160
MAX_ROWS = 5

BACKEND_ROOT = Path(__file__).resolve().parents[2]          # backend/
FRONTEND_ROOT = BACKEND_ROOT.parent / "src"                  # repo/src
SKIP_DIRS = {"__pycache__", "third_party", "memory_cases", "data", "tests"}


def _allowed_columns(table) -> list[str]:
    return [column.name for column in table.columns if not SECRET_COLUMN.search(column.name)]


def table_catalog() -> list[dict]:
    """Every table the assistant may describe, with its readable columns."""
    catalog = []
    for name, table in sorted(Base.metadata.tables.items()):
        denied = name in DENIED_TABLES
        catalog.append({
            "name": name,
            "denied": denied,
            "user_scoped": "user_id" in table.columns,
            "columns": [] if denied else _allowed_columns(table),
        })
    return catalog


def _table(name: str):
    table = Base.metadata.tables.get(name)
    if table is None or name in DENIED_TABLES:
        return None
    return table


def table_counts(db: Session, user_id: int) -> dict[str, int]:
    """Row counts for every readable table; user-scoped tables count only this user."""
    counts: dict[str, int] = {}
    for entry in table_catalog():
        if entry["denied"]:
            continue
        table = _table(entry["name"])
        query = db.query(func.count()).select_from(table)
        if entry["user_scoped"]:
            query = query.filter(table.c.user_id == user_id)
        try:
            counts[entry["name"]] = int(query.scalar() or 0)
        except Exception:  # a broken table must not break the answer
            db.rollback()
            counts[entry["name"]] = -1
    return counts


def _clip(value) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= MAX_FIELD_CHARS else text[: MAX_FIELD_CHARS - 1] + "…"


def sample_rows(db: Session, user_id: int, name: str, limit: int = MAX_ROWS) -> list[dict]:
    """The newest rows of one readable table, secret columns removed and values clipped."""
    table = _table(name)
    if table is None:
        return []
    columns = [table.c[column] for column in _allowed_columns(table)]
    if not columns:
        return []
    query = db.query(*columns)
    if "user_id" in table.columns:
        query = query.filter(table.c.user_id == user_id)
    order = table.c["id"].desc() if "id" in table.columns else None
    if order is not None:
        query = query.order_by(order)
    rows = []
    for row in query.limit(min(limit, MAX_ROWS)).all():
        record = {column.name: _clip(value) for column, value in zip(columns, row)}
        if name == "settings" and SECRET_SETTING.search(record.get("key", "")):
            record["value"] = REDACTED
        rows.append(record)
    return rows


# ---------------------------------------------------------------- modules

def _docstring_summary(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    doc = ast.get_docstring(tree) or ""
    for line in doc.splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def _frontend_summary(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[:25]
    except Exception:
        return ""
    for line in lines:
        text = line.strip().lstrip("/*").strip()
        if text and not text.startswith(("import", "export", "@")) and len(text) > 12:
            return text[:200]
    return ""


def module_catalogue() -> list[dict]:
    """Backend and frontend modules, each with the first line of its own docstring."""
    modules = []
    for path in sorted(BACKEND_ROOT.joinpath("app").rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts) or path.name.startswith("test_"):
            continue
        rel = path.relative_to(BACKEND_ROOT.parent).as_posix()   # e.g. backend/app/rag/pipeline.py
        modules.append({"module": rel, "summary": _docstring_summary(path)})
    if FRONTEND_ROOT.exists():
        for path in sorted(FRONTEND_ROOT.rglob("*.jsx")):
            rel = path.relative_to(FRONTEND_ROOT.parent).as_posix()
            modules.append({"module": rel, "summary": _frontend_summary(path)})
    return modules
