"""Build the standalone, static quote snapshot that `export_sledgehammer_registered_quotes.py` consumes.

For ONE registered phase that has already ended, copies from the live 8768 journal (read-only, indexed lookups only)
the `btc_engine_contracts` catalog rows and, per market, the `predictions` rows inside [open, close), keeping only
the payload fields the quote exporter reads (market observed_at/strike/fee multiplier/quotes, reference price and
time, and the named candidate feature values). Settlement columns and every other payload field are NOT copied, so
the snapshot can carry no outcome. The output is a single SQLite file in rollback-journal mode with no sidecars,
written to a temporary name and renamed, plus `<file>.sha256`. Run on Oracle at low priority, then copy off-box:
    nice -n 19 ionice -c3 python scripts/snapshot_registered_quotes.py --journal <8768 journal> \
        --registry plan.json --registry-sha256 <sha> --phase fit --out /path/to/private/fit-snapshot.sqlite3
"""
import argparse
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

import research_scalp as sc
from research_sledgehammer_cohort import MARKET_SECONDS, registry
from export_sledgehammer_development import MARKET, iso, rows

MAX_MARKETS = 119
MAX_ROWS_PER_MARKET = 2700
QUOTE_KEYS = ("bid", "ask", "bid_size", "ask_size")


def slim(payload):
    """Only the JSON paths the exporter extracts, same values and types; absent paths stay absent."""
    try:
        p = json.loads(payload) if isinstance(payload, str) else {}
    except ValueError:
        return "{}"
    p = p if isinstance(p, dict) else {}
    out = {}
    m = p.get("market") if isinstance(p.get("market"), dict) else {}
    market = {k: m[k] for k in ("observed_at", "strike", "fee_multiplier") if k in m}
    q = m.get("quotes") if isinstance(m.get("quotes"), dict) else {}
    quotes = {}
    for side in ("up", "down"):
        s = q.get(side)
        if isinstance(s, dict):
            quotes[side] = {k: s[k] for k in QUOTE_KEYS if k in s}
    if quotes:
        market["quotes"] = quotes
    if market:
        out["market"] = market
    r = p.get("reference") if isinstance(p.get("reference"), dict) else {}
    ref = {k: r[k] for k in ("price", "observed_at") if k in r}
    if ref:
        out["reference"] = ref
    model = p.get("model")
    candidates = model.get("candidate_features") if isinstance(model, dict) else None
    vals = candidates.get("values") if isinstance(candidates, dict) else None
    if isinstance(vals, dict):
        keep = {f: vals[f] for f in sc.FEATURES if f in vals}
        if keep:
            out["model"] = {"candidate_features": {"values": keep}}
    return json.dumps(out, separators=(",", ":"), allow_nan=True)


def phase_window(plan, phase, now):
    lo, hi = plan.spans[phase]
    if now < hi:
        raise SystemExit("registered phase has not ended")
    if phase != "prospective" and now >= plan.spans["prospective"][0]:
        raise SystemExit("development snapshots must precede the prospective phase")
    return lo, hi


def build(journal, out, lo, hi, pause=0.02):
    src = sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    src.execute("PRAGMA query_only=ON")
    if "btc_engine_contracts_close" not in {r[1] for r in src.execute("PRAGMA index_list(btc_engine_contracts)")}:
        src.close()
        raise ValueError("required SQLite range index is unavailable")
    catalog = rows(src, "SELECT mode,ticker,closes_at FROM btc_engine_contracts INDEXED BY btc_engine_contracts_close "
                   "WHERE closes_at>? AND closes_at<=? AND mode=? ORDER BY closes_at LIMIT ?", (iso(lo), iso(hi), sc.MODE, MAX_MARKETS + 1),
                   range_column="closes_at")
    if len(catalog) > MAX_MARKETS:
        raise SystemExit("phase exceeds the per-snapshot market budget")
    out = Path(out)
    if out.exists() or any(Path(str(out) + s).exists() for s in ("-wal", "-shm", "-journal", ".tmp")):
        raise SystemExit("output path already exists")
    tmp = Path(str(out) + ".tmp")
    dst = sqlite3.connect(tmp)
    dst.execute("PRAGMA journal_mode=DELETE")
    dst.execute("CREATE TABLE btc_engine_contracts (mode TEXT,ticker TEXT,closes_at TEXT,PRIMARY KEY(mode,ticker))")
    dst.execute("CREATE INDEX btc_engine_contracts_close ON btc_engine_contracts(closes_at DESC,mode,ticker)")
    dst.execute("CREATE TABLE predictions (id INTEGER PRIMARY KEY, mode TEXT, ticker TEXT, timestamp TEXT, "
                "probability_up REAL, payload TEXT, UNIQUE(mode,ticker,timestamp))")
    counts = {}
    for mode, ticker, closes in catalog:
        if not MARKET.fullmatch(ticker or ""):
            continue
        end = sc.epoch(closes)
        opened = end - MARKET_SECONDS
        if not (lo <= opened < end <= hi):
            continue
        recs = rows(src, "SELECT id,mode,ticker,timestamp,probability_up,payload FROM predictions WHERE mode=? AND "
                    "ticker=? AND timestamp>=? AND timestamp<=? ORDER BY timestamp LIMIT ?",
                    (mode, ticker, iso(opened), iso(end - 0.000001), MAX_ROWS_PER_MARKET), range_column="timestamp")
        if len(recs) == MAX_ROWS_PER_MARKET:
            raise SystemExit(f"{ticker} exceeds the quote-row budget")
        dst.execute("INSERT INTO btc_engine_contracts VALUES (?,?,?)", (mode, ticker, closes))
        dst.executemany("INSERT INTO predictions VALUES (?,?,?,?,?,?)", [(*r[:5], slim(r[5])) for r in recs])
        counts[ticker] = len(recs)
        time.sleep(pause)
    dst.commit()
    dst.close()
    src.close()
    os.replace(tmp, out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    Path(str(out) + ".sha256").write_text(f"{digest}  {out.name}\n")
    return {"snapshot_sha256": digest, "markets": len(counts), "prediction_rows": sum(counts.values()),
            "since": iso(lo), "until_exclusive": iso(hi), "bytes": out.stat().st_size}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--journal", type=Path, required=True)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    ap.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    plan = registry(a.registry, a.registry_sha256)
    lo, hi = phase_window(plan, a.phase, time.time())
    print(json.dumps({**build(a.journal, a.out, lo, hi), "phase": a.phase, "registry_sha256": a.registry_sha256}))


if __name__ == "__main__":
    main()
