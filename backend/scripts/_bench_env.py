"""
Isolate the benchmark runners from the developer's live database.

Import this module BEFORE any ``app.*`` import. It points ``DATABASE_URL`` at a
fresh temporary SQLite file (unless the caller already set ``DATABASE_URL``
explicitly), so the benchmark runners and ``regen_paper.sh`` never read, reset,
or wipe the live ``second_brain.db``. ``init_database()`` still seeds the demo
user and connectors into the throwaway database, so the harness has everything
it needs.

Override with an explicit database when you want a persistent one, e.g.::

    DATABASE_URL='sqlite:///./data/bench.db' python backend/scripts/run_bench.py
"""
import os
import tempfile

if not os.environ.get("DATABASE_URL"):
    _BENCH_TMP = tempfile.mkdtemp(prefix="pbbench_")
    os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_BENCH_TMP, 'bench.db')}"
