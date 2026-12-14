"""Process trace: a bounded, read-only record of what the pipeline actually did.

Everything the app collects is done by a chain of pipelines:

    screen frame -> OCR text -> semantic chunks -> memories -> embeddings
                 -> retrieval -> answer

This package records one small event per real stage, on the code path that
does the work (not a simulation of it), so the Process Monitor page can show
the whole run without reading log files or guessing.

Layout:
    clock.py     monotonic run clock + startup markers
    event.py     pipeline/stage vocabulary shared with the UI
    store.py     bounded in-memory ring buffer + SSE broadcaster
    recorder.py  the API the pipelines call

The buffer is intentionally finite (a few thousand events) and never written
to disk: this is an observability view, not the memory store.
"""
