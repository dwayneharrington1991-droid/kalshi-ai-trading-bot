import json
import pytest
from research_road90_watch_notify import render, enqueue, observed_only, HEADER


def test_header_and_no_model_fields():
    text = render("KXBTC15M-X", "UP", 12, "10-15c", {"spread_c": 1, "bid_depth": 40})
    assert text.startswith(f"[{HEADER}]")
    assert "Model prediction: none" in text
    assert "target" not in text.lower() and "confidence" not in text.lower()


@pytest.mark.parametrize("key", ["probability", "confidence", "target_price", "forecast"])
def test_model_outputs_are_refused(key):
    with pytest.raises(ValueError):
        observed_only({key: 0.5})


def test_side_must_be_up_or_down():
    with pytest.raises(ValueError):
        render("K", "SIDEWAYS", 10, "5-10c", {})


def test_enqueue_never_marks_delivered(tmp_path):
    rec = enqueue("x", "K", outbox=tmp_path / "o.jsonl")
    assert rec["delivered"] is False and rec["status"] == "queued_not_sent"
    assert json.loads((tmp_path / "o.jsonl").read_text().strip())["kind"] == "EXPERIMENTAL_WATCH"
