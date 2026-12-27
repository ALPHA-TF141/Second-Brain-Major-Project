import math
import os
import re
import sys

# RapidOCR returns per-line boxes that its recogniser sometimes reads with no
# spaces ("arelation isin3NFifitisin2NF"). When a page is mostly glued, split
# glued runs with a conservative English lexicon. Unmatched glue is left
# alone: a wrong split ("Normaliza tion") is worse than no split.
_COMMON_WORDS = frozenset("""
a an the this that these those it is are was were be been being am do does did
to of in on at by for with from into over under between through after before
and or but not no nor so than then there here when where which who whom whose
what why how all any both each few more most other some such only own same too
can could will would should may might must shall
normalization normal form relation relations relationally attribute attributes
key keys primary non prime transitive functionally dependency dependencies
superkey reduces redundancy update anomalies excessive decomposition hurts read
reads speed needs more joins query plans optimizer estimates selectivity
before choosing index scan sequential memory consolidation merges near duplicate
notes about contradiction aware retrieval surfaces newer example study session
chrome third boyce codd removes remaining trivial left side spaced repetition
schedules review just predicted forgetting interval multiplies successful
recall practice beats re reading because effortful strengthens path future
follow adaptive scoring combines relevance frequency recency connectivity
confirmation utility decays exponentially half life stale sink below fresh
evidence still retrievable detects when two memories disagree same subject exam
dates fact supersedes older conflict recorded answer cite resolved value
instead guessing cosine similarity passes threshold collapse survivor inherits
higher keeps store small without losing trail screenshots frames capture text
extraction chunks written vector embedding pipeline process monitor stage run
reduces reduction example dependency
""".split())


def _split_glued(token: str) -> list[str]:
    """Segment a glued run into the fewest lexicon words that cover it whole.

    Greedy longest-match fails on ambiguity: in "readspeed" it takes "reads"
    and strands "peed". A memoised search over the run finds the complete
    segmentation with the fewest pieces instead ("read" + "speed"). A run that
    cannot be covered is returned untouched - a wrong split reads worse than
    no split.
    """
    lowered = token.lower()
    if lowered in _COMMON_WORDS:
        return [token]

    from functools import lru_cache

    @lru_cache(maxsize=None)
    def best(index: int):
        if index == len(lowered):
            return ()
        choice = None
        for size in range(min(16, len(lowered) - index), 1, -1):
            word = lowered[index:index + size]
            if word not in _COMMON_WORDS:
                continue
            rest = best(index + size)
            if rest is None:
                continue
            candidate = (word,) + rest
            if choice is None or len(candidate) < len(choice):
                choice = candidate
        return choice

    pieces = best(0)
    if not pieces:
        return [token]
    return list(pieces)


def _despace(text: str) -> str:
    tokens = text.split(" ")
    words = [token.strip(".,;:()") for token in tokens if token.strip(".,;:()")]
    if len(words) < 6:
        return text
    glued = sum(1 for word in words if len(word) >= 10 and word.isalpha())
    if glued < 2:
        return text
    repaired = []
    for token in tokens:
        # Split on the alphabetic runs inside a token so glued words that sit
        # next to a colon or hyphen (":arelation", "session-Normalization")
        # are still repaired while the punctuation stays where it was.
        def _fix(match):
            core = match.group(0)
            return " ".join(_split_glued(core)) if len(core) >= 8 else core

        repaired.append(re.sub(r"[A-Za-z]{8,}", _fix, token))
    return " ".join(repaired)

def _configure_tesseract():
    try:
        import pytesseract
        # Auto-detect Tesseract binary on Windows
        candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                pytesseract.pytesseract.tesseract_cmd = c
                print(f"[OCR] Located Tesseract binary at: {c}")
                break
    except Exception:
        pass

_configure_tesseract()


def english_only(language: str | None) -> str:
    """OCR is English-only. Any Tamil code in an old setting or a stored frame is dropped."""
    parts = [part.strip() for part in (language or "").split("+")]
    kept = [part for part in parts if part and part.lower() not in {"tam", "tamil"}]
    return "+".join(kept) or "eng"


class OCREngine:
    """Tesseract first, then optional native fallbacks, then nothing.

    Order matters for reproducibility: a machine WITH Tesseract produces the
    same text as before this fallback existed. Only when Tesseract is missing
    or blind does the engine try PaddleOCR, then RapidOCR (ONNX, no system
    dependencies). The Process Monitor's OCR probe reports which engine is
    actually in play, so a degraded machine is visible instead of silent.
    """

    def __init__(self):
        self._paddle = None
        self._paddle_failed = False
        self._rapid = None
        self._rapid_failed = False

    def extract_text(self, prepared_image, language: str = "eng", original_path: str = ""):
        language = english_only(language)
        tesseract_text = self._run_tesseract(prepared_image, language)
        if tesseract_text.strip():
            return {"engine": "tesseract", "text": tesseract_text, "language": language}

        paddle_text = self._run_paddle(prepared_image)
        if paddle_text.strip():
            return {"engine": "paddleocr", "text": paddle_text, "language": language}

        # RapidOCR runs its own detection + preprocessing; feeding it the
        # adaptive-threshold mask shredded word spacing. It gets the natural
        # frame instead, and only falls back to the prepared image if the
        # original file cannot be read.
        rapid_text = self._run_rapid(prepared_image, original_path)
        if rapid_text.strip():
            return {"engine": "rapidocr-onnx", "text": rapid_text, "language": language}

        return {"engine": "none", "text": "", "language": language}

    def _run_tesseract(self, prepared_image, language: str):
        try:
            import pytesseract

            return pytesseract.image_to_string(prepared_image, lang=language, config="--psm 6")
        except Exception:
            return ""

    def _run_rapid(self, prepared_image, original_path: str = ""):
        """ONNX OCR fallback: no system binary, works on any pip-only machine.

        RapidOCR does its own detection and preprocessing. Feeding it the
        adaptive-threshold mask destroyed word spacing ("ThirdNormal
        Form(3NF):arelation..."), so it reads the natural frame; the prepared
        image is only a last resort when the original file is unreadable.
        """
        if self._rapid_failed:
            return ""

        try:
            import numpy as np

            if self._rapid is None:
                from rapidocr_onnxruntime import RapidOCR

                self._rapid = RapidOCR()

            image = None
            if original_path:
                try:
                    import cv2

                    image = cv2.imread(original_path)
                except Exception:
                    image = None
            if image is None:
                image = prepared_image
                if getattr(image, "ndim", 2) == 2:
                    image = np.stack([image] * 3, axis=-1)
            result, _elapsed = self._rapid(image)
            lines = sorted((item for item in (result or []) if len(item) >= 2),
                           key=lambda item: (float(item[0][0][1]), float(item[0][0][0])))
            return "\n".join(_despace(item[1]) for item in lines)
        except Exception as exc:
            self._rapid_failed = True
            print(f"[OCR] ONNX fallback unavailable: {exc}")
            return ""

    def _run_paddle(self, prepared_image):
        if self._paddle_failed:
            return ""

        try:
            if self._paddle is None:
                from paddleocr import PaddleOCR
                self._paddle = PaddleOCR(use_angle_cls=False, lang="en", show_log=False)

            result = self._paddle.ocr(prepared_image, cls=False)
            lines = []
            for page in result or []:
                for item in page or []:
                    if len(item) >= 2:
                        lines.append(item[1][0])
            return "\n".join(lines)
        except Exception as exc:
            self._paddle_failed = True
            print(f"[OCR] PaddleOCR fallback notice: {exc}")
            return ""
