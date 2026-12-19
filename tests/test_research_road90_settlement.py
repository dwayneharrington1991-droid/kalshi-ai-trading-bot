"""Settlement join (R90-206): official result only when finalized; a label, never a feature. Synthetic only."""
import json

import research_road90_market_meta as M
import research_road90_dataset as ds


def test_settlement_for_returns_result_only_when_finalized(tmp_path):
    cache = tmp_path / "m.json"
    cache.write_text(json.dumps({
        "A": {"status": "finalized", "result": "yes", "open_t": 0, "close_t": 900},
        "B": {"status": "active", "result": None, "open_t": 0, "close_t": 900},
        "C": {"status": "finalized", "result": "void", "open_t": 0, "close_t": 900}}), encoding="utf-8")
    assert M.settlement_for("A", cache) == {"status": "finalized", "result": "yes"}
    assert M.settlement_for("B", cache) == {"status": "active", "result": None}
    assert M.settlement_for("C", cache) == {"status": "finalized", "result": None}   # unknown result is not guessed
    assert M.settlement_for("Z", cache) is None


def test_fetch_one_keeps_official_result_fields(monkeypatch):
    body = {"market": {"open_time": "2026-12-12T02:30:00Z", "close_time": "2026-12-12T02:45:00Z",
                       "status": "finalized", "result": "no", "settlement_ts": "2026-12-12T02:45:05Z"}}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(body).encode()

    monkeypatch.setattr(M.urllib.request, "urlopen", lambda req, timeout=None: R())
    out = M.fetch_one("KXBTC15M-26DEC112145-45")
    assert out["result"] == "no" and out["status"] == "finalized"


def test_join_labels_side_outcome_not_a_feature():
    rows = [{"ticker": "A", "side": "yes"}, {"ticker": "A", "side": "no"}, {"ticker": "B", "side": "yes"}]
    settled = {"A": {"status": "finalized", "result": "yes"}, "B": {"status": "active", "result": None}}
    ds.apply_settlement_labels(rows, settled)
    assert [r["settled_side_win"] for r in rows] == [1, 0, None]


def test_build_accepts_settlements_argument(tmp_path):
    assert ds.build([], settlements={}) == []
