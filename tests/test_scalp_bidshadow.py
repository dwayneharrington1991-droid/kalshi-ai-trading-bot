"""BIDSHADOW-1: the live anchored-bid recorder matches Codex's research loader exactly, fails closed, and labels outcomes
with the research rule (entry received in [d+5, d+10] at <= decision ask; bid received in [entry+125, entry+130])."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import research_contract_price as contract  # noqa: E402
import scalp_bidshadow as bs  # noqa: E402
import scalp_shadow_artifact as sa  # noqa: E402

BUCKETS = {"0|0": -.08, "1|0": -.21, "2|0": -.3, "3|0": -.4, "4|0": -.14}


def artifact(tmp_path):
    q = lambda fb, scale: {"kind": "anchored_change", "fallback": fb,                       # noqa: E731
                           "buckets": {k: v * scale for k, v in BUCKETS.items()}, "later_rows": 1, "later_pinball": .1}
    art = {"schema": sa.SCHEMA, "feature_schema": sa.FEATURE_SCHEMA, "mode": "shadow_only",
           "cohort_end": contract.TEST_END, "bundle_sha256": "a" * 64, "delay": 5,
           "required_features": ["decision_bid", "decision_ask"], "targets": {},
           "bids": {"120": {"0.1": q(-.25, 1.0), "0.5": q(-.01, .1), "0.9": q(.18, -.5)}}}
    p = tmp_path / "a.json"
    p.write_text(json.dumps(art))
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def test_live_predictions_equal_codex_loader_on_a_price_grid(tmp_path):
    p, sha = artifact(tmp_path)
    ref, mine = sa.load_artifact(p, sha), bs.load(p, sha)
    assert mine is not None
    for bid in np.arange(.01, .99, .013):
        for spread in (.01, .03, .031, .08):
            ask = min(.99, bid + spread)
            row = np.zeros(len(contract.INPUTS))
            row[contract.INPUTS.index("decision_bid")], row[contract.INPUTS.index("decision_ask")] = bid, ask
            live = bs.predict(mine, float(bid), float(ask))
            for q in bs.QUANTILES:
                assert abs(ref.bid_models[120][float(q)](np.asarray([row]))[0] - live[q]) < 1e-12


def test_loader_fails_closed(tmp_path):
    p, sha = artifact(tmp_path)
    assert bs.load(p, "0" * 64) is None                              # wrong pinned digest
    assert bs.load(tmp_path / "missing.json", sha) is None
    bad = tmp_path / "b.json"
    bad.write_text(json.loads(json.dumps(p.read_text())).replace('"shadow_only"', '"live"'))
    assert bs.load(bad, hashlib.sha256(bad.read_bytes()).hexdigest()) is None
    r = bs.BidShadow(artifact=tmp_path / "missing.json", out=tmp_path / "o.jsonl")
    r.step(1000.0, {"ticker": "T", "opens": 900.0}, {"quote_t": 99.0}, True)
    assert r.summary()["status"] == "MODEL UNAVAILABLE" and not (tmp_path / "o.jsonl").exists()


def row(qt, ub, ua, size=5):
    return {"quote_t": qt, "ub": ub, "ua": ua, "ubs": size, "uas": size, "db": 1 - ua, "da": 1 - ub, "dbs": size, "das": size}


def test_outcome_label_follows_research_receipt_windows(tmp_path):
    p, sha = artifact(tmp_path)
    out = tmp_path / "o.jsonl"
    r = bs.BidShadow(artifact=p, out=out, sha=sha)
    m, O = {"ticker": "T", "opens": 10_000.0}, 10_000.0
    r.step(O + 60.2, m, row(60.0, .40, .42), True)                   # decision at d=60 for UP and DOWN
    assert r.counts["predictions"] == 2
    r.step(O + 64.0, m, row(64.0, .40, .42), True)                   # received before d+5: not an entry
    r.step(O + 66.0, m, row(66.0, .41, .42), True)                   # UP entry 42 <= 42 at 66; DOWN ask 59 > 60? no: 59 <= 60
    assert all(x["entry"] is not None for x in r.pending)
    r.step(O + 190.0, m, row(190.0, .50, .52), True)                 # before entry+125 = 191: ignored
    r.step(O + 192.0, m, row(192.0, .55, .57, size=0), True)         # no bid size: ignored
    r.step(O + 193.0, m, row(193.0, .56, .58), True)                 # first qualifying bid -> observed
    recs = [json.loads(x) for x in out.read_text().splitlines()]
    outs = {x["side"]: x for x in recs if x["kind"] == "outcome"}
    assert outs["UP"]["status"] == "observed" and outs["UP"]["future_bid"] == .56 and outs["UP"]["entry_t"] == 66.0
    assert outs["DOWN"]["future_bid"] == round(1 - .58, 10) or abs(outs["DOWN"]["future_bid"] - .42) < 1e-9
    pred = next(x for x in recs if x["kind"] == "prediction" and x["side"] == "UP")
    assert pred["q50"] == round(bs.predict(bs.load(p, sha), .40, .42)["0.5"], 4) and pred["artifact_sha256"] == bs.ARTIFACT_SHA


def test_missed_entry_and_no_decisions_too_close_to_expiry(tmp_path):
    p, sha = artifact(tmp_path)
    r = bs.BidShadow(artifact=p, out=tmp_path / "o.jsonl", sha=sha)
    m, O = {"ticker": "T", "opens": 0.0}, 0.0
    r.step(O + 30.5, m, row(30.0, .40, .42), True)
    r.step(O + 36.0, m, row(36.0, .45, .47), True)                   # ask rose above the decision ask on both? UP 47 > 42
    r.step(O + 41.0, m, row(41.0, .45, .47), True)                   # window over
    assert r.counts["missed_entry"] >= 1
    r2 = bs.BidShadow(artifact=p, out=tmp_path / "o2.jsonl", sha=sha)
    r2.step(O + 770.5, m, row(770.0, .40, .42), True)                # 770 + 140 >= 899 -> no decision
    assert r2.counts["predictions"] == 0
    r2.step(O + 30.5, m, row(30.0, .40, .42), False)                 # stale quote -> no decision
    assert r2.counts["predictions"] == 0
