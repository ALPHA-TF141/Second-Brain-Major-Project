"""
Contribution 3 (Neural Extension) - Lightweight ONNX Natural Language Inference
===========================================================================
Replaces or augments heuristic string/regex contradiction detection with a
quantized Cross-Encoder NLI model running on pure CPU via ONNX Runtime.

Model: DistilBERT-base-uncased-MNLI INT8 (~64 MB, ~15ms inference on CPU).
Classes:
  0: ENTAILMENT
  1: NEUTRAL
  2: CONTRADICTION

Provides continuous calibrated contradiction probabilities:
  severity s = P(Contradiction)
which directly powers the rank damping multiplier:
  multiplier = 1.0 - (0.7 * s)
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_REPO = "onnx-community/distilbert-base-uncased-mnli-ONNX"
DEFAULT_MODEL_FILE = "onnx/model_int8.onnx"
# Pin the exact model revision so benchmark/paper reproducibility does not depend
# on whatever the default branch happens to serve at run time. The Observatory
# worker already warns when this is left unpinned.
DEFAULT_REVISION = "19a5e67f41f9"


class NeuralNLIClassifier:
    """
    Lightweight, thread-safe NLI classifier backed by ONNX Runtime.
    Lazy-loads weights on first call. Gracefully degrades to None if unavailable.
    """

    def __init__(self, repo_id: str = DEFAULT_REPO, model_file: str = DEFAULT_MODEL_FILE,
                 revision: str = DEFAULT_REVISION):
        self.repo_id = repo_id
        self.model_file = model_file
        self.revision = revision
        self._session = None
        self._tokenizer = None
        self._initialized = False
        self._available = False
        self._init_error: Optional[str] = None

    def _initialize(self) -> bool:
        if self._initialized:
            return self._available

        self._initialized = True
        try:
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer
            import onnxruntime as ort

            model_path = hf_hub_download(self.repo_id, self.model_file, revision=self.revision)
            tok_path = hf_hub_download(self.repo_id, "tokenizer.json", revision=self.revision)

            self._tokenizer = Tokenizer.from_file(tok_path)
            # The model has 512 positions. Longer premise+hypothesis pairs must be cut,
            # otherwise ONNX fails with a broadcast error on every long memory.
            self._tokenizer.enable_truncation(max_length=512, strategy="longest_first")

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 1))
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            self._session = ort.InferenceSession(
                model_path,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._available = True
            logger.info("NeuralNLIClassifier successfully initialized (ONNX CPU).")
        except Exception as e:
            self._available = False
            self._init_error = str(e)
            logger.warning("NeuralNLIClassifier failed to initialize: %s. Falling back to rule-based.", e)

        return self._available

    def is_available(self) -> bool:
        return self._initialize()

    def predict_pair(self, premise: str, hypothesis: str) -> Optional[Dict[str, float]]:
        """
        Compute NLI softmax probabilities for (premise, hypothesis).

        Returns:
          {
            "entailment": float,
            "neutral": float,
            "contradiction": float
          } or None if model unavailable.
        """
        if not self._initialize():
            return None

        premise = (premise or "").strip()
        hypothesis = (hypothesis or "").strip()
        if not premise or not hypothesis:
            return None

        try:
            encoding = self._tokenizer.encode(premise, hypothesis)
            input_ids = np.array([encoding.ids], dtype=np.int64)
            attention_mask = np.array([encoding.attention_mask], dtype=np.int64)

            outputs = self._session.run(
                None,
                {"input_ids": input_ids, "attention_mask": attention_mask},
            )
            logits = outputs[0][0]
            # Softmax
            exp = np.exp(logits - np.max(logits))
            probs = exp / np.sum(exp)

            # Class mapping: 0 -> Entailment, 1 -> Neutral, 2 -> Contradiction
            return {
                "entailment": float(probs[0]),
                "neutral": float(probs[1]),
                "contradiction": float(probs[2]),
            }
        except Exception as e:
            logger.warning("NLI inference error: %s", e)
            return None

    def classify_conflict(
        self,
        text_a: str,
        text_b: str,
        threshold: float = 0.50,
        both_orders: bool = True,
    ) -> Tuple[bool, float, str]:
        """
        Check bidirectional contradiction between text_a and text_b.

        ``both_orders`` requires the contradiction to hold in *both* premise
        orders before a conflict is reported. A max over the two orders fires
        on topical pairs where one direction happens to look contradictory
        (the "abstract is due 25 September" versus "two-column format" case),
        so the decision uses the minimum while ``severity`` still reports the
        strongest of the two.

        Returns:
          (is_conflict, severity, dominant_label)
        """
        probs_ab = self.predict_pair(text_a, text_b)
        probs_ba = self.predict_pair(text_b, text_a)

        if not probs_ab and not probs_ba:
            # Degradation path: no ONNX model in this environment. The scorer
            # below is deliberately conservative - one-sided explicit negation
            # over a near-identical claim - so that a missing model lowers
            # recall instead of inventing contradictions.
            return self._rule_conflict(text_a, text_b)

        p_contra_ab = probs_ab["contradiction"] if probs_ab else 0.0
        p_contra_ba = probs_ba["contradiction"] if probs_ba else 0.0
        max_contra = max(p_contra_ab, p_contra_ba)
        min_contra = min(p_contra_ab, p_contra_ba)

        decisive = min_contra if both_orders else max_contra
        is_conflict = decisive >= threshold
        dominant = "contradiction" if is_conflict else "consistent"
        return is_conflict, round(float(max_contra), 4), dominant


    # ------------------------------------------------------- lexical fallback
    @staticmethod
    def _rule_conflict(text_a: str, text_b: str) -> Tuple[bool, float, str]:
        """
        Rule-only contradiction estimate used when the ONNX model is absent.

        A single explicit negation on one side of two near-identical claims is
        the only pattern scored as a contradiction; everything else returns
        "consistent" so that the metric degrades predictably.
        """
        neg = re.compile(
            r"\b(?:not|never|no longer|stopped|quit|cancelled|canceled|abandoned)\b",
            re.IGNORECASE,
        )
        toks = lambda t: set(re.findall(r"[a-z][a-z0-9_+.#-]{2,}", (t or "").lower()))
        ta, tb = toks(text_a), toks(text_b)
        if not ta or not tb:
            return False, 0.0, "unknown"

        neg_a, neg_b = bool(neg.search(text_a or "")), bool(neg.search(text_b or ""))
        if neg_a == neg_b:
            return False, 0.0, "consistent"

        jaccard = len(ta & tb) / len(ta | tb)
        if jaccard < 0.40:
            return False, round(jaccard, 4), "consistent"

        severity = round(min(0.95, 0.55 + 0.45 * jaccard), 4)
        return True, severity, "contradiction"


neural_nli = NeuralNLIClassifier()
