"""The vocabulary shared by the tracer and the Process Monitor UI.

A trace event belongs to exactly one *pipeline* and happens at one *stage*.
The backend decides what is true (status, duration, data written); the UI is a
pure renderer of these records, so no status is ever invented front-end-side.

Trace history is stored as {pipeline, runs[{run_id, stages{stage: {...}}}]}.
Stage records keep *the latest attempt*; the event ring below additionally
keeps every occurrence with timing, which is where REDO/VERIFY live.
"""
from __future__ import annotations

# Ordered pipeline list. Order is the capture -> answer story the dashboard
# narrates, and the screen pipeline's stage order IS the stage list - the
# single-step executor walks exactly this sequence.
PIPELINES: list[dict] = [
    {
        "key": "screen",
        "label": "Screen capture",
        "description": "Periodic screenshots (hash-deduped) written as JPEG frames.",
        "stages": ["frame_captured", "ocr_text", "chunks", "memory", "embedding"],
    },
    {
        "key": "mail",
        "label": "Mail ingestion",
        "description": "IMAP / Gmail OAuth messages converted into memories.",
        "stages": ["sync_started", "sync_finished"],
    },
    {
        "key": "social",
        "label": "Web & social",
        "description": "A URL (YouTube, article, X, Instagram) scraped into a memory.",
        "stages": ["url_received", "fetch", "memory"],
    },
    {
        "key": "voice",
        "label": "Voice & wake word",
        "description": "Wake-word detections and speech activity.",
        "stages": ["wake_detected"],
    },
    {
        "key": "rag",
        "label": "Retrieval & answer",
        "description": "Hybrid retrieval over stored memories feeding the RAG answer.",
        "stages": ["retrieval", "llm", "answer"],
    },
    {
        "key": "research",
        "label": "Research layer",
        "description": "The seven paper components (scoring, temporal graph, conflicts, ...).",
        "stages": ["run", "result"],
    },
    {
        "key": "system",
        "label": "System & demo data",
        "description": "Monitor lifecycle and explicitly-labelled raw sample data.",
        "stages": ["trace_cleared", "demo_data"],
    },
]

STATUSES = ("ok", "running", "failed", "skipped", "blocked", "idle", "waiting")

# How the UI labels a stage. Unknown stage keys fall back to a humanised key.
STAGE_LABELS: dict[str, str] = {
    # screen
    "frame_captured": "Screen frame captured",
    "ocr_text": "OCR text extraction",
    "chunks": "Semantic chunking",
    "memory": "Memory written",
    "embedding": "Vector embedding",
    # mail
    "sync_started": "Mailbox sync started",
    "sync_finished": "Mailbox sync finished",
    # social
    "url_received": "URL received",
    "fetch": "Fetch & parse",
    # voice
    "wake_detected": "Wake word detected",
    # rag
    "retrieval": "Hybrid retrieval",
    "llm": "LLM generation",
    "answer": "Answer delivered",
    # research
    "run": "Component run",
    "result": "Result recorded",
    # system
    "trace_cleared": "Trace cleared",
    "demo_data": "Raw sample data seeded",
}

PIPELINE_BY_KEY = {pipeline["key"]: pipeline for pipeline in PIPELINES}


def stage_label(stage: str) -> str:
    return STAGE_LABELS.get(stage, stage.replace("_", " ").capitalize())
