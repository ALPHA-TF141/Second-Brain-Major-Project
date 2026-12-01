"""
Build a throwaway SQLite engine/session for benchmark runs.

Used by the ``/api/research/benchmark`` and ``/api/research/benchmark/multi-user``
endpoints so they evaluate the shipped benchmark against a fresh, in-memory-on-disk
database instead of the caller's live ``second_brain.db``. Mirrors the isolation
the Observatory worker and the CLI runners already provide.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.init_db import Base
from app.models.user import User


def isolated_benchmark_session():
    """Return ``(engine, session)`` bound to a fresh temporary SQLite database.

    The schema is created and a synthetic user is seeded so the benchmark
    harness (which expects at least one user) runs unchanged.
    """
    tmp = Path(tempfile.mkdtemp(prefix="pbbench_api_"))
    db_path = tmp / "bench.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    if not db.query(User).order_by(User.id.asc()).first():
        from app.auth.security import hash_password

        db.add(User(username="benchmark-synthetic", password_hash=hash_password("not-a-login")))
        db.commit()
    return engine, db
