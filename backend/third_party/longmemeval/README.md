# Vendored LongMemEval code

Source: <https://github.com/xiaowu0162/LongMemEval> at commit
`9e0b455f4ef0e2ab8f2e582289761153549043fc` (MIT License, see `LICENSE`).

LongMemEval: Wu et al., *Benchmarking Chat Assistants on Long-Term Interactive
Memory*, ICLR 2025, <https://arxiv.org/abs/2410.10813>.

| File | Upstream path | Changes |
|---|---|---|
| `eval_utils.py` | `src/retrieval/eval_utils.py` | `np.asfarray` (removed in NumPy 2.0) replaced by `np.asarray(..., dtype=float)` |
| `evaluate_qa.py` | `src/evaluation/evaluate_qa.py` | none |
| `print_qa_metrics.py` | `src/evaluation/print_qa_metrics.py` | none |

`backend/app/research/longmemeval.py` uses `eval_utils.py` for the retrieval
metrics. The two evaluation scripts score the QA hypothesis file written by
`backend/scripts/run_longmemeval.py qa`; see `docs/LONGMEMEVAL.md`.
