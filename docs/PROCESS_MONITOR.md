# Process Monitor

A transparency module that shows **what the app is collecting and how the whole
pipeline is running**, stage by stage, from the real code path. It is an
observability view, not a second data store: the only durable things it touches
are the same tables the capture pipeline already writes.

Page: `/monitor` (also `/process`) in the sidebar as **Process Monitor · LIVE**.
Backend: `backend/app/trace/` + `backend/app/routes/process.py`.
Tests: `backend/tests/test_process_monitor.py`.

---

## 1. The problem it solves

The pipeline is a single screen frame turned into knowledge:

```text
desktop frame ──► OCR text ──► semantic chunks ──► memory rows ──► vector embedding
      mss        Tesseract/      SemanticChunker      memory_archive     sentence-transformers
                 RapidOCR                                             + ChromaDB
```

Before this module, a user could start capture, see "active", and have no way to
know **which** of those five steps actually ran, what text was extracted, which
rows appeared in the database, or why the embedding stage silently did nothing.
The Process Monitor answers those questions for every stage, including the
failed and blocked ones.

## 2. What you can see

| Panel | Shows | Source |
| --- | --- | --- |
| KPI strip | frames captured, OCR texts, chunks/memories, events recorded | live `COUNT(*)` on the real tables |
| Collection pipelines | 7 pipelines, each stage tile with status, timing and event count | trace ring |
| Stage detail | the exact data a stage produced (OCR text, chunk topics, memory ids, embedding dimensions) | trace event `value`/`data` |
| Run the screen pipeline | one button per stage + a full 5-stage sweep, carrying the frame between steps | `POST /api/process/step`, `/sweep` |
| Grouped live stream | one card per capture **cycle**: frame → OCR → chunks → memory → embedding, with per-stage timing | SSE stream, grouped by `screenshot_id` |
| What this machine can do | read-only probes for mss, Tesseract, embeddings, LLM, wake word, database, storage - each blocked row carries the repair step | `/api/process/probes` |
| Seed sample data | inserts labelled `source_type=demo_seed` rows; recorded as `system/demo_data`, never as a capture | `POST /api/process/demo-data` |

## 3. How the trace works

`app/trace/record/store` is a bounded, thread-safe ring buffer (4,000 events).
A trace call does the minimum work and never raises:

* it is called from the capture loop, the OCR **worker thread**, the mail agent
  and the RAG answer path, so it must be thread-safe;
* recording is wrapped in `recorder.trace()` which swallows and logs failures -
  an observability layer must never take down the pipeline it observes;
* payloads are coerced to JSON-safe, length-bounded values, and one event per
  distinct artefact is kept (a repeated "frame unchanged" is not spammed);
* failures and operator actions are never de-duplicated.

Each event carries `pipeline`, `stage`, `status`, a monotonic `at` offset from
backend start, `duration_ms`, and the data the stage produced.

**Statuses** - `ok`, `running`, `failed`, `blocked`, `skipped`, `idle`,
`waiting`. `blocked` means a dependency is missing (embeddings not installed);
it is not an error and the page renders the install hint.

**Why SSE and not the existing `/ws/live`?** The shell socket is advisory and
keeps only the newest 30 messages. The monitor needs the complete, ordered
stream. `GET /api/process/stream` is Server-Sent Events: a plain GET (proxies
pass it through), EventSource reconnects by itself, and the JWT is passed as a
query parameter because EventSource cannot set an `Authorization` header - the
same pattern the screenshot `<img>` URLs already use.

**Boot markers.** The clock records `Backend process up`, `Database initialised`,
`OCR worker listening`, `Embedding worker listening`, so a run can be placed on
a timeline instead of guessed at.

## 4. What is instrumented

| Pipeline | Instrumented in | Stages |
| --- | --- | --- |
| `screen` | `capture_service`, `ocr_service`, `embedding_worker`, trace step executor | `frame_captured`, `ocr_text`, `chunks`, `memory`, `embedding`, `run_started/stopped/paused/resumed` |
| `mail` | `mail_ingestion_agent.sync_all` | `sync_started`, `sync_finished` |
| `social` | `social_ingestion_agent.ingest_url` | `url_received`, `fetch`, `memory` |
| `voice` | `wake_service.on_wake_detected` | `wake_detected` |
| `rag` | `rag/pipeline.answer_stream` | `retrieval`, `llm`, `answer` |
| `research` | `@traced_research` on the seven `routes/research.py` component endpoints | `run`, `result` |
| `system` | monitor actions, `demo_data` | `trace_cleared`, `demo_data` |

## 5. Single-step execution

`POST /api/process/step {stage, frame?, live?}` runs **one** stage through the
same services the background loop uses (`ScreenshotService`, `OCREngine`,
`SemanticChunker`, `memory_archive`, `embedding_worker._index_memory`). The UI
round-trips the returned `frame` object to the next step, so the backend keeps
no hidden per-user session state.

If the screen cannot be read (headless host, no permission, no `mss`), step 1
falls back to a **rendered synthetic study screen** that travels the same
storage and OCR path. The trace event records `mode: "synthetic"` and the reason
for the fallback, so it can never be mistaken for a real capture.

`POST /api/process/sweep` runs all five stages in order and returns every stage's
result, which is the "watch the whole process" button.

Embedding is reported **honestly**: if `sentence-transformers` is not installed
the stage appears as `blocked` with the install hint and the pipeline continues.
Keyword retrieval still works, which is why this is degradation, not failure.

## 6. The OCR fallback

Tesseract remains the first engine, so a machine with it installed produces the
same text as before. When it is missing or blind, `OCREngine` tries PaddleOCR,
then **RapidOCR (ONNX)** which needs no system binary. RapidOCR reads the
natural frame rather than the adaptive-threshold mask (the mask destroys word
spacing), and a conservative lexicon repair fixes character-level glue
(`arelation` -> left alone, `decompositionhurtsreadspeed` -> split). The
preprocessing side table that feeds it is bounded at 64 entries.

## 7. Endpoints

```text
GET  /api/process/trace          pipelines, stage history, counters, boot markers
GET  /api/process/events         ring buffer (after_id, pipeline, limit)
GET  /api/process/stream         SSE, resumes from ?after_id=
GET  /api/process/pulse          live COUNT(*) from the real tables + service state
GET  /api/process/probes         read-only health checks with repair hints
GET  /api/process/config         environment facts used to label data
POST /api/process/trace/reset    clear the ring (database rows are kept)
POST /api/process/step           run one screen-pipeline stage
POST /api/process/sweep          run the whole screen pipeline once
POST /api/process/demo-data      insert labelled raw sample rows
```

All require a valid JWT.

## 8. Run it

```bash
npm run dev                 # backend + frontend + electron
# or, separately:
cd backend && python -m uvicorn app.main:app --port 8000
npm run dev:react
```

Open `http://localhost:5173/monitor`.

Without `sentence-transformers` / Tesseract / `mss` it still works: the probes
say what is missing, the synthetic frame drives the pipeline, and ONNX OCR
reads the rendered screen.

## 9. Verified behaviour

```text
full sweep (no Tesseract, no embeddings installed)
  Screen frame captured   ok       13.0 ms   synthetic frame 1280x720 stored
  OCR text extraction     ok     2760.7 ms   rapidocr-onnx returned 547 clean chars
  Semantic chunking       ok        0.1 ms   5 chunk(s) across 3 topic(s)
  Memory written          ok       42.7 ms   5 memory row(s) written
  Vector embedding        blocked     8.5 ms  Embedding model unavailable: No module named 'sentence_transformers'
```

`backend/tests/test_process_monitor.py` pins the stage ordering, de-dupe rules,
bounded payloads, run eviction, probe contracts, auth rejection, the SSE auth
path, the demo seed labelling, and the synthetic-frame step working headless.

## 10. Limits

* The trace ring is **in-memory**. A backend restart clears it; the database
  rows it describes are the permanent record. This is deliberate - it is a live
  view, not an audit log.
* Events are capped at 4,000 and payloads at ~700 chars, so a long session
  shows the newest activity rather than growing without bound.
* "Step" and "sweep" write real rows (a session typed `inspection`, plus
  memories) - that is the point, and they appear in Knowledge.
* The synthetic frame is labelled as such in event data; it is never counted as
  a real capture in any probe.
