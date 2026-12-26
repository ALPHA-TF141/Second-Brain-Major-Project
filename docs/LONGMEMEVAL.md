# LongMemEval

Evaluates Second Brain's retrieval on
[LongMemEval](https://github.com/xiaowu0162/LongMemEval) with its official
metrics (vendored in `backend/third_party/longmemeval/`). The personal graph has
its own, much faster run over the same data: see `docs/PERSONAL_GRAPH.md`.

## Setup

```bash
pip install -r backend/requirements-semantic.txt -r backend/requirements-longmemeval.txt
python backend/scripts/download_longmemeval.py        # "s"; add "oracle" for the evidence-only set
```

Files are pinned by revision and SHA-256 and saved to `backend/data/longmemeval/`
(git-ignored).

## Retrieval

```bash
python backend/scripts/run_longmemeval.py retrieval \
    --data backend/data/longmemeval/longmemeval_s_cleaned.json \
    --configs all --granularity turn --workers 2
```

Each question gets a temporary database and vector index; your own data is
never touched. `app*` configs are the live hybrid search used by chat (before
the personal graph adds its sources); `MODE:DENSE` configs are the research
layer (`vanilla`, `hybrid`, `graph`, `adaptive`, `adaptive_graph` over
`neural`, `tfidf` or `bm25`). The run is resumable with the same `--out-dir`;
use a new one after changing retrieval code.

## Question answering

```bash
python backend/scripts/run_longmemeval.py qa --data ... --out hypotheses.jsonl --reader app
```

Needs a model server (Ollama by default, or any OpenAI-compatible endpoint).
Score the output with `backend/third_party/longmemeval/evaluate_qa.py`.

## Status

- The full research-layer retrieval run has **not** been completed: it was
  stopped after 93 of 500 questions, because worker memory grows with the
  neural embedder. No numbers from the partial run are reported.
- Question answering has **not** been run: no model was available.
