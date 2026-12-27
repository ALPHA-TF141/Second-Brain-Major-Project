"""OCR reads English only. Tamil codes from old settings or stored frames are dropped."""

from app.ocr.ocr_engine import english_only
from app.trace import probes


def test_tamil_is_removed_from_any_language_string():
    assert english_only("eng+tam") == "eng"
    assert english_only("tam") == "eng"
    assert english_only("tamil+eng") == "eng"
    assert english_only("eng+osd") == "eng+osd"


def test_empty_or_missing_language_defaults_to_english():
    assert english_only(None) == "eng"
    assert english_only("") == "eng"


def test_health_check_does_not_ask_for_tamil(monkeypatch):
    monkeypatch.setattr(probes, "_tesseract_info", lambda: {
        "available": True, "version": "5.4.0", "languages": ["eng", "osd"],
    })
    row = probes.probe_ocr()
    assert row["status"] == "ok"
    assert "tam" not in str(row).lower()
