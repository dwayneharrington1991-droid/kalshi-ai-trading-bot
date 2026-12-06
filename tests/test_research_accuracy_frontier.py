"""FRONTIER1: independent distance/volatility model, exact call boundaries, frozen prospective cells."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_accuracy_frontier as fr  # noqa: E402


def test_dv_is_half_at_the_strike_and_monotone_in_distance():
    assert fr.dv_probability(100.0, 0.0, 100.0, 1.0, 600) == pytest.approx(0.5)
    lo, hi = (fr.dv_probability(100.0 + d, 0.0, 100.0, 1.0, 600) for d in (-20, 20))
    assert lo < 0.5 < hi and lo == pytest.approx(1 - hi)
    assert fr.dv_probability(120.0, 0.0, 100.0, 1.0, 120) > hi            # less time left -> more certain
    assert fr.dv_probability(120.0, 0.0, 100.0, 1.0, 30) is None          # inside the averaging window: not modelled
    assert fr.dv_probability(120.0, 0.0, 100.0, None, 600) is None


def test_calls_use_symmetric_inclusive_threshold():
    rows = [{"m": 0.72, "outcome": 1}, {"m": 0.28, "outcome": 0}, {"m": 0.71, "outcome": 1}, {"m": 0.28, "outcome": 1}]
    assert fr.calls(rows, "m", 0.72) == (2, 3)


def test_prospective_ignores_markets_before_start_and_requires_minimum(tmp_path):
    spec = {"start": "2026-11-30T00:00:00+00:00", "minimum_markets": 2, "target_accuracy": 0.9,
            "required_lower_bound": 0.0, "minimum_coverage": 0.25,
            "frozen_cells": [{"model": "engine", "elapsed_min": 8, "threshold": 0.72}]}
    rows = [{"ticker": "OLD", "opens_at": "2026-11-29T23:45:00+00:00", "elapsed_min": 8, "engine": 0.99, "outcome": 0}]
    rows += [{"ticker": f"N{i}", "opens_at": f"2026-11-30T0{i}:00:00+00:00", "elapsed_min": 8, "engine": 0.9, "outcome": 1}
             for i in range(3)]
    (tmp_path / "s.json").write_text(json.dumps(spec))
    (tmp_path / "r.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    a = type("A", (), {"spec": str(tmp_path / "s.json"), "rows": str(tmp_path / "r.jsonl"), "out": str(tmp_path / "o.json")})
    fr.prospective(a)
    cell = json.loads((tmp_path / "o.json").read_text())["cells"][0]
    assert cell["right"] == 3 and cell["wrong"] == 0 and cell["status"] == "PASS"


def test_complete_rows_drops_partial_markets(tmp_path):
    full = [{"ticker": "A", "elapsed_min": e} for e in fr.ELAPSED_MIN]
    part = [{"ticker": "B", "elapsed_min": e} for e in fr.ELAPSED_MIN[:-1]]       # timed-out run: last minute missing
    (tmp_path / "r.jsonl").write_text("".join(json.dumps(r) + "\n" for r in full + part) + '{"tick')
    done = fr.complete_rows(str(tmp_path / "r.jsonl"))
    assert set(done) == {"A"} and len(done["A"]) == len(fr.ELAPSED_MIN)
    assert fr.complete_rows(str(tmp_path / "missing.jsonl")) == {}


def test_prospective_reports_all_market_coverage_and_kalshi_on_same_rows(tmp_path):
    spec = {"start": "2026-11-30T00:00:00+00:00", "minimum_markets": 1, "target_accuracy": 0.9,
            "required_lower_bound": 0.0, "minimum_coverage": 0.25,
            "frozen_cells": [{"model": "engine", "elapsed_min": 8, "threshold": 0.72}]}
    rows = [{"ticker": "A", "opens_at": "2026-11-30T00:00:00+00:00", "elapsed_min": 8, "engine": 0.9, "kalshi": 0.6,
             "outcome": 1},
            {"ticker": "B", "opens_at": "2026-11-30T00:15:00+00:00", "elapsed_min": 8, "engine": None, "outcome": 0}]
    (tmp_path / "s.json").write_text(json.dumps(spec))
    (tmp_path / "r.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    a = type("A", (), {"spec": str(tmp_path / "s.json"), "rows": str(tmp_path / "r.jsonl"), "out": str(tmp_path / "o.json")})
    fr.prospective(a)
    cell = json.loads((tmp_path / "o.json").read_text())["cells"][0]
    assert cell["markets_without_value"] == 1 and cell["coverage_all_markets"] == 0.5
    k = cell["kalshi_same_markets"]
    assert k["matched"] == 1 and k["model_accuracy"] == 1.0 and k["kalshi_coverage"] == 0.0
