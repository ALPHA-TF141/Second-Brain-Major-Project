#!/usr/bin/env python3
"""
Evaluate Second Brain on LongMemEval (https://github.com/xiaowu0162/LongMemEval).

    # once: download the dataset (checksum-verified)
    python backend/scripts/download_longmemeval.py

    # retrieval metrics, no language model needed
    python backend/scripts/run_longmemeval.py retrieval --sample 30

    # answers for LongMemEval's QA judge (needs the configured language model)
    python backend/scripts/run_longmemeval.py qa --out hypotheses.jsonl

Every question runs in its own temporary database and vector index; the live
database is never touched. Full instructions: docs/LONGMEMEVAL.md.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import multiprocessing
import os
import platform
import random
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

# A throwaway DATABASE_URL before any app import; each question also gets its own.
import _bench_env  # noqa: E402,F401

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

DEFAULT_DATA = BACKEND_DIR / "data" / "longmemeval" / "longmemeval_s_cleaned.json"
DEFAULT_CONFIGS = "app,app-chat,app-keyword,vanilla:neural,hybrid:neural,adaptive:neural"


# =========================================================== setup
def configure(embedding_model_path: str | None) -> None:
    # chromadb 0.5 logs a harmless error for every telemetry event on newer posthog.
    logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)
    if embedding_model_path:
        from app.embeddings.embedding_model import embedding_model

        embedding_model.model_name = embedding_model_path


def select(instances: list, args) -> list:
    if args.question_ids:
        wanted = [line.strip() for line in Path(args.question_ids).read_text().splitlines() if line.strip()]
        by_id = {x["question_id"]: x for x in instances}
        unknown = [q for q in wanted if q not in by_id]
        if unknown:
            raise SystemExit(f"unknown question ids: {unknown[:5]}")
        instances = [by_id[q] for q in wanted]
    if args.sample and args.sample < len(instances):
        # Stratified by question type, reproducible for a given seed.
        groups = defaultdict(list)
        for item in instances:
            groups[item["question_type"]].append(item)
        rng = random.Random(args.seed)
        queues = [rng.sample(group, len(group)) for _, group in sorted(groups.items())]
        picked, turn = [], 0
        while len(picked) < args.sample:
            queue = queues[turn % len(queues)]
            if queue:
                picked.append(queue.pop())
            turn += 1
        keep = {x["question_id"] for x in picked}
        instances = [x for x in instances if x["question_id"] in keep]
    if args.limit:
        instances = instances[: args.limit]
    return instances


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def environment() -> dict:
    from importlib import metadata, util

    from app.embeddings.embedding_model import embedding_model

    def version(package):
        try:
            return metadata.version(package)
        except metadata.PackageNotFoundError:
            return None

    model = embedding_model.model_name
    info = {"name": "all-MiniLM-L6-v2" if Path(model).is_dir() else model}
    weights = Path(model) / "model.safetensors"
    if weights.is_file():
        info["weights_sha256"] = sha256(weights)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=BACKEND_DIR,
                            capture_output=True, text=True).stdout.strip()
    return {
        "python": platform.python_version(),
        "packages": {p: version(p) for p in
                     ("numpy", "sqlalchemy", "chromadb", "sentence-transformers", "torch", "spacy")},
        "embedding_model": info,
        "spacy_installed": util.find_spec("spacy") is not None,
        "cpus": os.cpu_count(),
        "git_commit": commit or None,
    }


def require_embeddings() -> None:
    from app.embeddings.embedding_model import embedding_model

    if embedding_model.load() is None:
        raise SystemExit(
            f"The embedding model could not be loaded: {embedding_model.last_error}\n"
            "Install it with: pip install -r backend/requirements-semantic.txt\n"
            "(or pass --embedding-model DIR, or only --configs app-keyword / MODE:tfidf / MODE:bm25)")


# =========================================================== retrieval
_WORKER: dict = {}


def _worker_init(root: str, embedding_model_path: str | None, threads: int, options: dict) -> None:
    configure(embedding_model_path)
    try:
        import torch

        torch.set_num_threads(threads)
    except ImportError:
        pass
    from app.research import longmemeval as lme

    store = lme.EvaluationStore(Path(root) / f"worker_{os.getpid()}")
    store.__enter__()  # the parent removes the whole root directory
    _WORKER.update(store=store, options=options, lme=lme)


def _worker_run(instance: dict) -> dict:
    return _WORKER["lme"].evaluate_instance(_WORKER["store"], instance, **_WORKER["options"])


def evaluate(instances: list, options: dict, args, on_record) -> None:
    from app.research import longmemeval as lme

    with tempfile.TemporaryDirectory(prefix="longmemeval_run_") as root:
        if args.workers <= 1:
            with lme.EvaluationStore(Path(root) / "main") as store:
                for instance in instances:
                    on_record(lme.evaluate_instance(store, instance, **options))
            return
        threads = max(1, (os.cpu_count() or 1) // args.workers)
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(args.workers, mp_context=context, initializer=_worker_init,
                                 initargs=(root, args.embedding_model, threads, options)) as pool:
            pending, queue = set(), iter(instances)
            while True:
                while len(pending) < args.workers * 2:
                    instance = next(queue, None)
                    if instance is None:
                        break
                    pending.add(pool.submit(_worker_run, instance))
                if not pending:
                    return
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    on_record(future.result())


def run_retrieval(args) -> None:
    configure(args.embedding_model)
    from app.research import longmemeval as lme

    configs = list(dict.fromkeys(c.strip() for c in args.configs.split(",") if c.strip()))
    if configs == ["all"]:
        configs = ["app", "app-chat", "app-keyword", "app-cosine"] + [
            f"{m}:{d}" for m in lme.MODES for d in lme.DENSE]
    for name in configs:
        lme.validate_config(name)
    if any(lme.needs_embeddings(c) for c in configs):
        require_embeddings()

    data = Path(args.data)
    instances = lme.load_instances(data)
    selected = select(instances, args)
    out_dir = Path(args.out_dir or BACKEND_DIR / "data" / "longmemeval" / "runs" /
                   f"{data.stem}_{args.granularity}_{args.roles}")
    out_dir.mkdir(parents=True, exist_ok=True)

    protocol = {
        "granularity": args.granularity,
        "roles": args.roles,
        "configs": configs,
        "retrieval_depth": lme.RETRIEVAL_DEPTH,
        "chat_context_limit": lme.config_depth("app-chat"),
        "spacy": args.spacy,
        "nli": args.nli,
        "time": "timestamps shifted so that question_date is the present",
        "averaging": "as upstream: abstention and no-evidence instances are excluded",
    }
    dataset = {"file": data.name, "sha256": sha256(data), "instances_in_file": len(instances)}
    run_config = {"dataset": dataset, "protocol": protocol,
                  "embedding_model": environment()["embedding_model"]}
    config_path, records_path = out_dir / "run_config.json", out_dir / "records.jsonl"
    if records_path.exists():
        previous = json.loads(config_path.read_text())
        if previous != run_config:
            raise SystemExit(f"{out_dir} holds results for different settings; "
                             "choose another --out-dir or delete it")
    config_path.write_text(json.dumps(run_config, indent=2))

    records = {}
    if records_path.exists():
        for line in records_path.read_text().splitlines():
            record = json.loads(line)
            records[record["question_id"]] = record
    todo = [x for x in selected if x["question_id"] not in records]
    print(f"{len(selected)} questions selected, {len(selected) - len(todo)} already done, "
          f"{len(configs)} configurations, results in {out_dir}", flush=True)

    started, done = time.time(), 0
    with open(records_path, "a", encoding="utf-8") as log:

        def on_record(record):
            nonlocal done
            done += 1
            records[record["question_id"]] = record
            log.write(json.dumps(record) + "\n")
            log.flush()
            if done % args.progress == 0 or done == len(todo):
                rate = (time.time() - started) / done
                print(f"  {done}/{len(todo)}  {rate:.1f}s/question  "
                      f"eta {rate * (len(todo) - done) / 60:.0f} min", flush=True)

        options = dict(configs=configs, granularity=args.granularity, roles=args.roles,
                       spacy=args.spacy, nli=args.nli)
        evaluate(todo, options, args, on_record)

    ordered = [records[x["question_id"]] for x in selected]
    summary = {
        "benchmark": "LongMemEval (Wu et al., ICLR 2025), retrieval",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset": {**dataset, "instances_run": len(ordered)},
        "protocol": protocol,
        "environment": environment(),
        "truncated_memories": sum(r.get("truncated", 0) for r in ordered),
        "skipped_empty_items": sum(r.get("skipped_empty", 0) for r in ordered),
        "results": lme.aggregate(ordered),
    }
    summary_path = Path(args.summary) if args.summary else out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    print_table(summary["results"], lme)
    print(f"\nSummary: {summary_path}")


def print_table(results: dict, lme) -> None:
    print(f"\n{results['counted']} of {results['instances']} questions count towards retrieval "
          "(session level)")
    print(f"{'configuration':24s} " + " ".join(f"{h:>7s}" for h in
                                               ("any@1", "any@5", "any@10", "all@5", "all@10", "ndcg@10")))
    for name, entry in results["configs"].items():
        session = entry["overall"].get("session", {})
        depth = lme.config_depth(name)
        k10 = min(10, depth)
        cells = [session.get(key) for key in
                 ("recall_any@1", "recall_any@5", f"recall_any@{k10}", "recall_all@5",
                  f"recall_all@{k10}", f"ndcg_any@{k10}")]
        label = name + (f" (top {depth})" if depth < 10 else "")
        print(f"{label:24s} " + " ".join("      -" if v is None else f"{v:7.3f}" for v in cells))
    diagnostics = results.get("semantic_diagnostics")
    if diagnostics:
        print("live semantic score: {mean_top8_hits_with_positive_semantic_score} of the top 8 hits "
              "are positive on average; evidence is positive for "
              "{evidence_with_positive_semantic_score:.1%}".format(**diagnostics))


# =========================================================== question answering
async def run_qa(args) -> None:
    configure(args.embedding_model)
    from app.config import settings
    from app.llm.llm_client import llm_client
    from app.research import longmemeval as lme

    require_embeddings()
    try:
        await lme.generate_answer([{"role": "user", "content": "Reply with OK."}],
                                  reader=args.reader, num_ctx=args.num_ctx)
    except Exception as exc:
        raise SystemExit(f"No answer from the language model at {settings.openai_base_url!r}: {exc}\n"
                         "Start Ollama, or set OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL.")
    model = llm_client.effective_model or settings.openai_model

    instances = lme.load_instances(args.data)
    selected = select(instances, args)
    out = Path(args.out)
    done = set()
    if out.exists():
        done = {json.loads(line)["question_id"] for line in out.read_text().splitlines() if line.strip()}
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"model {model}, reader {args.reader}: {len(selected)} questions, {len(done)} already answered",
          flush=True)

    failures = 0
    with lme.EvaluationStore() as store, open(out, "a", encoding="utf-8") as handle:
        for number, instance in enumerate(selected, start=1):
            if instance["question_id"] in done:
                continue
            messages = lme.hypothesis_messages(
                store, instance, reader=args.reader, roles=args.roles, granularity=args.granularity,
                top_sessions=args.top_sessions, max_chars=args.max_history_chars)
            try:
                answer = await lme.generate_answer(messages, reader=args.reader, num_ctx=args.num_ctx)
            except Exception as exc:  # leave it out; a rerun retries it
                failures += 1
                print(f"  {instance['question_id']}: {exc}", flush=True)
                continue
            handle.write(json.dumps({"question_id": instance["question_id"], "hypothesis": answer}) + "\n")
            handle.flush()
            print(f"  {number}/{len(selected)} {instance['question_id']}: {answer[:100]!r}", flush=True)

    print(f"\nHypotheses: {out}" + (f"  ({failures} failed; rerun to retry)" if failures else ""))
    print("Score them with LongMemEval's judge (needs OPENAI_API_KEY for the official gpt-4o judge):\n"
          f"  python backend/third_party/longmemeval/evaluate_qa.py gpt-4o {out} {args.data}\n"
          f"  python backend/third_party/longmemeval/print_qa_metrics.py {out}.eval-results-gpt-4o {args.data}")


# =========================================================== CLI
def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True)

    def common(sub, roles):
        sub.add_argument("--data", default=str(DEFAULT_DATA), help="LongMemEval JSON file (default: %(default)s)")
        sub.add_argument("--granularity", choices=("turn", "session"), default="turn",
                         help="one memory per turn or per session (default: %(default)s)")
        sub.add_argument("--roles", choices=("user", "all"), default=roles,
                         help="which turns to store (default: %(default)s)")
        sub.add_argument("--sample", type=int, help="random sample of N questions, stratified by type")
        sub.add_argument("--limit", type=int, help="first N questions (after --sample)")
        sub.add_argument("--question-ids", help="file with one question id per line")
        sub.add_argument("--seed", type=int, default=0)
        sub.add_argument("--embedding-model", help="local directory or name replacing all-MiniLM-L6-v2")

    retrieval = commands.add_parser("retrieval", help="retrieval recall and NDCG")
    common(retrieval, roles="user")
    retrieval.add_argument("--configs", default=DEFAULT_CONFIGS,
                           help="comma-separated, or 'all' (default: %(default)s)")
    retrieval.add_argument("--workers", type=int, default=1, help="parallel processes")
    retrieval.add_argument("--out-dir", help="per-question results; rerunning resumes")
    retrieval.add_argument("--summary", help="write the summary here instead of <out-dir>/summary.json")
    retrieval.add_argument("--progress", type=int, default=25, help="print every N questions")
    retrieval.add_argument("--spacy", action="store_true",
                           help="use spaCy for temporal facts and the graph (slow: loads it per memory)")
    retrieval.add_argument("--nli", action="store_true",
                           help="use the ONNX NLI contradiction model (needs a download from Hugging Face)")

    qa = commands.add_parser("qa", help="generate answers for the LongMemEval judge")
    common(qa, roles="all")
    qa.add_argument("--out", default=str(BACKEND_DIR / "data" / "longmemeval" / "hypotheses.jsonl"))
    qa.add_argument("--reader", choices=("app", "longmemeval"), default="app",
                    help="app: the chat's prompt and top memories; longmemeval: the official prompt "
                         "over the full retrieved sessions")
    qa.add_argument("--top-sessions", type=int, default=5, help="sessions given to the longmemeval reader")
    qa.add_argument("--max-history-chars", type=int, default=100_000)
    qa.add_argument("--num-ctx", type=int, default=32768, help="Ollama context window for the longmemeval reader")
    return top


def main(argv=None) -> None:
    args = parser().parse_args(argv)
    if args.command == "retrieval":
        run_retrieval(args)
    else:
        asyncio.run(run_qa(args))


if __name__ == "__main__":
    main()
