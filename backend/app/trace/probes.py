"""Read-only health checks behind the Process Monitor's "live checks" card.

Every probe answers one question about the machine the app is running on, with
a status the UI can render without interpretation:

    ok        working
    degraded  works but with a limitation (e.g. OCR only has English data)
    blocked   dependency missing, with the exact install/repair hint
    unknown   could not be determined

Nothing here captures the screen, writes rows, or downloads models; the
capture probe is a display availability test only. Any probe failure becomes a
"blocked" row instead of a 500 - the monitor must always render.
"""
from __future__ import annotations

import os
import platform
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import settings

OK, DEGRADED, BLOCKED, UNKNOWN = "ok", "degraded", "blocked", "unknown"


def _row(key: str, label: str, status: str, detail: str, *, hint: str = "", data: Any = None) -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail,
            "hint": hint, "data": data or {}, "checked_at": datetime.utcnow().isoformat()}


# ---------------------------------------------------------------- hardware
def probe_hardware() -> dict:
    try:
        import psutil

        virtual_memory = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.05)
        disk = shutil.disk_usage(".")
        return {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_percent": round(cpu, 1),
            "memory_used_percent": round(virtual_memory.percent, 1),
            "memory_total_gb": round(virtual_memory.total / 1e9, 1),
            "disk_free_gb": round(disk.free / 1e9, 1),
        }
    except Exception:
        return {"os": f"{platform.system()} {platform.release()}",
                "machine": platform.machine(), "python": platform.python_version(),
                "note": "psutil unavailable; live CPU/memory numbers are hidden"}


# ----------------------------------------------------------------- capture
def probe_capture() -> dict:
    """Is screen capture possible here? Does not capture anything."""
    try:
        import mss
    except Exception as exc:
        return _row("capture", "Screen capture (mss)", BLOCKED,
                    f"mss failed to import: {exc}",
                    hint="pip install -r requirements.txt (mss)")

    try:
        # mss.mss() is deprecated in favour of mss.MSS in newer releases; try
        # the new name first and keep the old one for pinned versions.
        factory = getattr(mss, "MSS", None) or mss.mss
        with factory() as sct:
            monitors = sct.monitors
        if len(monitors) < 2:
            return _row("capture", "Screen capture (mss)", DEGRADED,
                        "No physical monitor detected; synthetic frames are used",
                        hint="Run on the desktop machine for real captures",
                        data={"monitors": len(monitors)})
        primary = monitors[1]
        return _row("capture", "Screen capture (mss)", OK,
                    f"{len(monitors) - 1} monitor(s); primary {primary['width']}x{primary['height']}",
                    data={"monitors": len(monitors) - 1,
                          "primary": {"width": primary["width"], "height": primary["height"]}})
    except Exception as exc:
        return _row("capture", "Screen capture (mss)", BLOCKED,
                    f"Display access failed: {type(exc).__name__}: {exc}",
                    hint="Needs a desktop session with display access")


# --------------------------------------------------------------------- OCR
def _tesseract_info() -> dict:
    try:
        import pytesseract
    except Exception as exc:
        return {"available": False, "detail": f"pytesseract not installed: {exc}"}

    binary = shutil.which("tesseract")
    if not binary:
        for candidate in (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ):
            if os.path.isfile(candidate):
                binary = candidate
                break
    if not binary:
        return {"available": False,
                "detail": "Tesseract binary not found on PATH",
                "hint": "Install Tesseract and add it to PATH (see README OCR setup)"}
    try:
        version = str(pytesseract.get_tesseract_version())
    except Exception as exc:
        return {"available": False, "detail": f"Tesseract present but not runnable: {exc}",
                "binary": binary}
    try:
        languages = pytesseract.get_languages(config="")
    except Exception:
        languages = []
    return {"available": True, "version": version, "binary": binary,
            "languages": languages[:12]}


def probe_ocr() -> dict:
    tesseract = _tesseract_info()
    paddle_installed = False
    try:
        import importlib.util

        paddle_installed = importlib.util.find_spec("paddleocr") is not None
    except Exception:
        paddle_installed = False

    if tesseract["available"]:
        languages = tesseract.get("languages") or []
        tamil = "tam" in languages or not languages
        detail = f"Tesseract {tesseract['version']} ({' + '.join(languages[:4]) or 'eng'})"
        if not tamil:
            return _row("ocr", "OCR engine", DEGRADED,
                        detail + " - Tamil data missing, English only",
                        hint="Install tesseract-ocr-tam for eng+tam extraction",
                        data={"engine": "tesseract", **tesseract,
                              "fallback": "paddleocr" if paddle_installed else "rapidocr/onnx"})
        return _row("ocr", "OCR engine", OK, detail,
                    data={"engine": "tesseract", **tesseract,
                          "fallback": "paddleocr" if paddle_installed else "rapidocr/onnx"})

    # Newer builds route OCR through an ONNX fallback when no Tesseract binary
    # exists; report it as degraded (functional, different engine) not blocked.
    try:
        import importlib.util

        if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
            return _row("ocr", "OCR engine", DEGRADED,
                        "Tesseract binary missing; ONNX (RapidOCR) fallback available",
                        hint="Install Tesseract for eng+tam language accuracy",
                        data={"engine": "rapidocr-onnx", "tesseract": tesseract})
    except Exception:
        pass

    return _row("ocr", "OCR engine", BLOCKED,
                tesseract.get("detail", "No OCR engine available"),
                hint=tesseract.get("hint") or "Install Tesseract or pip install rapidocr-onnxruntime",
                data={"engine": None, "tesseract": tesseract})


# ------------------------------------------------------------ embeddings
def probe_embeddings() -> dict:
    from app.embeddings.embedding_model import embedding_model
    from app.vectorstore.chroma_store import chroma_store

    try:
        import importlib.util

        st_installed = importlib.util.find_spec("sentence_transformers") is not None
        chroma_installed = importlib.util.find_spec("chromadb") is not None
    except Exception:
        st_installed = chroma_installed = False

    ready = embedding_model.is_ready()
    if ready:
        return _row("embeddings", "Embeddings & vector store", OK,
                    f"{embedding_model.model_name} loaded; "
                    f"Chroma {'ready' if chroma_store.is_ready() else 'lazy'}",
                    data={"model": embedding_model.model_name, "loaded": True,
                          "vector_store": chroma_store.collection_name,
                          "vector_store_ready": chroma_store.is_ready()})
    if st_installed:
        return _row("embeddings", "Embeddings & vector store", DEGRADED,
                    "sentence-transformers installed but the model is not loaded yet",
                    hint="It warms up in the background after startup (~90 MB download on first run)",
                    data={"model": embedding_model.model_name, "loaded": False,
                          "error": embedding_model.last_error})
    return _row("embeddings", "Embeddings & vector store", BLOCKED,
                "sentence-transformers not installed; retrieval falls back to keyword search",
                hint="pip install -r requirements-semantic.txt",
                data={"model": embedding_model.model_name, "loaded": False,
                      "chroma_installed": chroma_installed,
                      "error": embedding_model.last_error})


# ------------------------------------------------------------------- LLM
def probe_llm() -> dict:
    """Configured is not the same as reachable - actually knock on the door.

    has_openai() is true whenever a base URL is set, including the default
    localhost Ollama. Reporting that as "ok" was wrong: the model server can be
    down and answers then silently fall back to deterministic retrieval. A
    short-timeout request turns that into a visible ``degraded`` row instead.
    """
    from app.llm.llm_client import llm_client

    base = (settings.openai_base_url or "").rstrip("/")
    model = getattr(llm_client, "effective_model", None) or settings.openai_model
    if not llm_client.has_openai():
        return _row("llm", "Answer model (LLM)", DEGRADED,
                    "No model configured; deterministic retrieval fallback answers questions",
                    hint="Run Ollama locally or set OPENAI_BASE_URL / OPENAI_API_KEY",
                    data={"model": model, "base_url": base})

    reachable, detail, installed = False, "", []
    try:
        import httpx

        if llm_client.is_ollama():
            probe_url = base[:-3].rstrip("/") + "/api/tags" if base.endswith("/v1") else base + "/api/tags"
            with httpx.Client(timeout=0.8) as client:
                response = client.get(probe_url)
            if response.status_code == 200:
                reachable = True
                installed = [item.get("name", "") for item in response.json().get("models", [])][:10]
                detail = f"Ollama up at {probe_url.split('/api/')[0]}"
        else:
            with httpx.Client(timeout=0.8) as client:
                response = client.get(base + "/models",
                                      headers={"Authorization": f"Bearer {settings.openai_api_key}"}
                                      if settings.openai_api_key else {})
            reachable = response.status_code in (200, 401)   # 401 still proves reachability
            detail = f"endpoint answered HTTP {response.status_code}"
            model = model if response.status_code != 200 else model
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"

    if reachable:
        note = ""
        if installed and model not in installed:
            note = f" - configured model '{model}' not installed (have: {', '.join(installed[:3])})"
        return _row("llm", "Answer model (LLM)", DEGRADED if note else OK,
                    f"{model} via {detail}{note}",
                    hint=("Run: ollama pull " + model) if note else "",
                    data={"model": model, "base_url": base, "reachable": True,
                          "installed": installed, "ollama": llm_client.is_ollama()})
    return _row("llm", "Answer model (LLM)", DEGRADED,
                f"{model} not reachable at {base} ({detail})",
                hint="Start Ollama / the model server; until then answers come from the deterministic fallback",
                data={"model": model, "base_url": base, "reachable": False,
                      "ollama": llm_client.is_ollama()})


# ----------------------------------------------------------------- voice
def probe_voice() -> dict:
    from app.integrations.wake_word import wake_word_listener

    status = wake_word_listener.status()
    if status.get("running"):
        return _row("voice", "Wake word", OK,
                    f"'{status.get('model')}' listening (threshold {status.get('threshold')})",
                    data=status)
    if status.get("available"):
        return _row("voice", "Wake word", DEGRADED,
                    f"Detector available but not running: {status.get('detail')}",
                    hint="Enable it in Settings or press Alt+J to summon Jarvis",
                    data=status)
    return _row("voice", "Wake word", BLOCKED,
                "openWakeWord / sounddevice not installed; Alt+J still works",
                hint=status.get("install_hint") or "pip install openwakeword sounddevice",
                data=status)


# ------------------------------------------------------------ filesystem
def probe_storage() -> dict:
    try:
        root = Path("data/screenshots")
        frames = sum(1 for _ in root.rglob("*.jpg")) if root.exists() else 0
        size_mb = round(sum(p.stat().st_size for p in root.rglob("*.jpg")) / 1e6, 2) if root.exists() else 0.0
        db_path = settings.database_url.replace("sqlite:///", "")
        db_size = round(Path(db_path).stat().st_size / 1e6, 2) if Path(db_path).exists() else 0.0
        return _row("storage", "Local storage", OK,
                    f"{frames} frame(s) / {size_mb} MB, database {db_size} MB",
                    data={"frames": frames, "screenshots_mb": size_mb,
                          "database_mb": db_size, "database": db_path})
    except Exception as exc:
        return _row("storage", "Local storage", UNKNOWN, f"Could not read: {exc}")


# --------------------------------------------------------------- database
def probe_database() -> dict:
    try:
        from sqlalchemy import text

        from app.database.session import engine

        started = time.perf_counter()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        latency = round((time.perf_counter() - started) * 1000, 2)
        return _row("database", "SQLite memory store", OK,
                    f"Connected in {latency} ms",
                    data={"url": settings.database_url, "latency_ms": latency})
    except Exception as exc:
        return _row("database", "SQLite memory store", BLOCKED,
                    f"Connection failed: {exc}", data={"url": settings.database_url})


PROBES = {
    "capture": probe_capture,
    "ocr": probe_ocr,
    "embeddings": probe_embeddings,
    "llm": probe_llm,
    "voice": probe_voice,
    "database": probe_database,
    "storage": probe_storage,
}


def run_probes(keys: list[str] | None = None) -> list[dict]:
    rows = []
    for key, probe in PROBES.items():
        if keys and key not in keys:
            continue
        try:
            rows.append(probe())
        except Exception as exc:  # a probe must never break the page
            rows.append(_row(key, key.title(), UNKNOWN, f"Probe crashed: {type(exc).__name__}: {exc}"))
    return rows
