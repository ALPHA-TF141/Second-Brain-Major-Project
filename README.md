# Second Brain

## Research-first workspace

The default page is now the **Research Observatory**: IEEE core benchmark comparisons,
per-query calculation ledgers, live memory-score arithmetic, an auto-updating retrieval probe,
and an explorer for all recorded research artifacts. Application tools remain available.
Screen capture no longer starts automatically on application boot.

**See the whole process:** the **Process Monitor** page (`/monitor`) records every
pipeline stage - screen frame, OCR, chunks, memory rows, embedding, mail, social,
voice, retrieval, research components - and shows the data each one produced, a
grouped per-cycle view, one-step and full-sweep runners, and read-only health
probes with repair hints. See [docs/PROCESS_MONITOR.md](docs/PROCESS_MONITOR.md).

**Start here:** [Research Observatory setup, calculation definitions, safety and limitations](docs/RESEARCH_OBSERVATORY.md).
Use the lightweight `backend/requirements-research.txt` + `app.research_main:app` profile
if your focus is experiments, not screen capture/mail/voice.


A desktop personal-knowledge assistant built around the research layer of the
companion IEEE paper: *An Adaptive Temporal Personal Knowledge Graph with
Memory Consolidation and Contradiction-Aware Retrieval-Augmented Generation*.

The app keeps exactly the components the paper describes or evaluates:

- **Capture / ingest** - screen OCR, mail (IMAP / Gmail OAuth), web and social
  ingestion into one SQLite memory store.
- **Memory + retrieval** - semantic chunking, embeddings, hybrid dense +
  keyword retrieval, the RAG answer pipeline.
- **The seven research components** - Adaptive Memory Scoring, Temporal
  Personal Knowledge Graph, Contradiction-Aware Hybrid Retrieval, Memory
  Consolidation, Knowledge-Gap Detection, retrieval-enforced Forgetting, and
  PersonalBrain-Bench. Each is additive and individually switchable.
- **Voice** - wake word, streaming microphone, spoken replies.
- **Desktop shell** - Electron + React + Tailwind.

Features that never appeared in the paper (calendar, tasks, reminders,
automations, notifications centre, activity tracking, vault cards / wiki /
deliverables, recommendation and translation layers, pitch UI) have been
removed so that every remaining component supports a claim in the paper.

## Stack

Electron, React, JavaScript, TailwindCSS, React Router, Context API,
Python, FastAPI, SQLite, SQLAlchemy, WebSockets, JWT auth, OpenCV, mss,
pyautogui, psutil, watchdog, ChromaDB, Sentence Transformers, LangChain.

## Run

```bash
npm install
npm run dev
```

Backend setup:

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux / macOS
pip install -r requirements.txt
copy .env.example .env        # or: cp .env.example .env
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

OCR setup:

```text
Install the Tesseract desktop app and add it to PATH.
OCR reads English. The English data ships with Tesseract.
Optional PaddleOCR fallback: pip install -r requirements-ocr-optional.txt
```

Semantic memory setup:

```bash
cd backend
pip install -r requirements-semantic.txt
```

## Tests and checks

```bash
npm run lint && npm run build && npm run check:api   # frontend
cd backend && python -m pytest -q                    # backend (uses a temp database)
```

The neural NLI tests are skipped, with a reason printed, when the optional
model is not installed. See `docs/BASELINE.md` for the audit, the defects
fixed, and the open items.

## Research layer and benchmark

The Memory Lab page (`/memory-lab`) demonstrates every mechanism and runs the
benchmark from the UI. The same benchmark runs head-less:

```bash
cd backend
python scripts/run_bench.py            # single user, four pipelines
python scripts/run_multi_user_bench.py # five personas, paired statistics
```

`run_bench.py` resets derived research state, ingests the synthetic
PersonalBrain-Bench corpus, evaluates vanilla / hybrid / graph / adaptive at
k = 5 and writes `backend/benchmark_results.json`. Two consecutive executions
produce identical metrics (latency excepted).

All five benchmark runners (`run_bench.py`, `run_multi_user_bench.py`,
`run_ablation.py`, `run_scaling.py`, `run_stats.py`) now run against an
**isolated temporary SQLite database by default**, so they never read or reset
your live `second_brain.db`. Point them at a specific database with
`DATABASE_URL='sqlite:///./data/bench.db'` if you want a persistent one.

## Results

Numbers below are read from the committed JSON artefacts by `backend/scripts/results_table.py`. In a clean sandbox re-run (rule-based graph extractor, because the spaCy model could not be installed), the ablation, multi-user and statistics artefacts reproduce exactly, and the core benchmark reproduces on every per-question retrieval metric; its graph-size diagnostics differ (`docs/BASELINE.md`). Synthetic corpora of 11 and 30 queries: read them as a check of the design, not as evidence about real users.

<!-- RESULTS:START -->
### Core benchmark (PersonalBrain-Bench v1, 11 queries, 9 answerable, k = 5)

Command: `python backend/scripts/run_bench.py`  ·  artefact: `backend/benchmark_results.json`

| Pipeline | Hit@5 | MRR | Stale@1 | Leak | Duplicate |
|---|---|---|---|---|---|
| Vanilla dense | 1.000 | 0.8333 | 0.364 | 0.022 | 0.022 |
| Hybrid | 1.000 | 0.9444 | 0.182 | 0.022 | 0.022 |
| Graph-augmented | 1.000 | 0.9444 | 0.182 | 0.022 | 0.022 |
| Adaptive (proposed) | 1.000 | 1.0000 | 0.000 | 0.000 | 0.000 |

### Multi-user benchmark (PersonalBrain-Bench v2, 5 personas, 30 queries)

Command: `python backend/scripts/run_multi_user_bench.py` and `python backend/scripts/run_stats.py`  ·  artefacts: `backend/benchmark_multi_user_results.json`, `backend/stats_results.json`

| Pipeline | Hit@5 | MRR | Stale@1 | Leak | Wilcoxon p (stale, vs adaptive) |
|---|---|---|---|---|---|
| Vanilla dense | 1.000 | 0.880 | 0.333 | 0.062 | 0.0047 |
| Hybrid | 1.000 | 0.940 | 0.233 | 0.045 | 0.0253 |
| Graph-augmented | 1.000 | 0.940 | 0.233 | 0.045 | 0.0253 |
| Adaptive (proposed) | 1.000 | 0.960 | 0.067 | 0.000 | baseline |

Persona-level 95% cluster bootstrap for the adaptive pipeline minus the baseline (30 queries from 5 personas; the queries are not independent):

| Comparison | Δ MRR [95% CI] | Δ Stale@1 [95% CI] |
|---|---|---|
| vs vanilla | 0.080 [0.02, 0.1333] | -0.240 [-0.32, -0.15] |
| vs hybrid | 0.020 [0.0, 0.06] | -0.200 [-0.28, -0.1333] |

### Cumulative ablation (hybrid with one mechanism added per row)

Command: `python backend/scripts/run_ablation.py`  ·  artefact: `backend/ablation_results.json`

| Configuration (cumulative) | MRR | Stale@1 | Staleness | Duplicate | Leak |
|---|---|---|---|---|---|
| hybrid (layer off) | 0.9444 | 0.182 | 0.087 | 0.022 | 0.022 |
| +temporal | 1.0000 | 0.091 | 0.087 | 0.022 | 0.022 |
| +contradiction | 1.0000 | 0.091 | 0.087 | 0.022 | 0.043 |
| +consolidation | 1.0000 | 0.091 | 0.093 | 0.000 | 0.046 |
| +forgetting | 1.0000 | 0.000 | 0.070 | 0.000 | 0.000 |
| +importance (full) | 1.0000 | 0.000 | 0.070 | 0.000 | 0.000 |

Latency is machine-dependent and omitted. Personal-memory cases, LoCoMo and LongMemEval are in [docs/PERSONAL_GRAPH.md](docs/PERSONAL_GRAPH.md). Answer accuracy was not measured: no language model was run.
<!-- RESULTS:END -->

## Personal knowledge graph

The **Memory Graph** page (`/#/memory-graph`) shows what the assistant believes
about you, built only from your own notes and chat messages: what is current,
what it replaced, what conflicts, and the source of each. You can confirm,
correct, reject, pin, expire or delete. Chat uses it to answer with the latest
value, ask about conflicts, and admit when it does not know.

See [docs/PERSONAL_GRAPH.md](docs/PERSONAL_GRAPH.md) for the design, the
five-way ablation and the LoCoMo and LongMemEval results, and
[docs/LONGMEMEVAL.md](docs/LONGMEMEVAL.md) for the retrieval harness.

## Workspace map

```text
backend/app/research/     the seven components + PersonalBrain-Bench
backend/app/retrieval/    hybrid dense + keyword retrieval
backend/app/memory/       memory store, archive, error handling
backend/app/capture/      screenshot service feeding the OCR worker
backend/app/trace/        process trace ring, step executor, probes, SSE
backend/app/ocr/          Tesseract / PaddleOCR pipelines
backend/app/integrations/ IMAP mail, Google OAuth, wake word, token store
backend/app/voice/        speech I/O orchestration
src/pages/                dashboard, chat, mail, knowledge, memory lab,
                          process monitor, integrations, voice, settings
electron/                 desktop shell (main + preload)
docs/                     IEEE paper (Typst / PDF / DOCX) and diagrams
```

## Accounts

The backend seeds a demo user on first start (see `backend/.env.example` for
the credentials). Mail connections are read-only: nothing here sends,
deletes or modifies remote data.
