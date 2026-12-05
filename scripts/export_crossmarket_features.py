"""Point-in-time cross-market features at each READY opening (research only). Reads crossmarket.sqlite3 rows RECEIVED
at/before the cutoff (open + offset), never later. Writes JSONL to stdout-path given; labels joined from outcomes7
only for settled markets. Usage: export_crossmarket_features.py OUT.jsonl [--offset-s 0]"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.signals_display import crossmarket as xm  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"


def series_at(db, cutoff, lookback=max(xm.WINDOWS) + xm.GOLD_MAX_AGE_S + 5):
    out = {}
    for p in xm.PRODUCTS:
        out[p] = db.execute("SELECT ts, price, received_ts FROM cross_seconds WHERE product=? AND ts>=? AND ts<=? "
                            "AND received_ts<=? ORDER BY received_ts", (p, int(cutoff - lookback), int(cutoff), cutoff)).fetchall()
    return out


def run(alerts, crossdb, out_path, offset_s=0.0):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    x = sqlite3.connect(f"file:{crossdb}?mode=ro", uri=True, timeout=5)
    first = x.execute("SELECT min(at) FROM cross_coverage WHERE event='START'").fetchone()[0]
    labels = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    n = 0
    with open(out_path, "w") as fh:
        for t, opens in a.execute("SELECT ticker, opens_at FROM openings WHERE kind='READY' ORDER BY opens_at"):
            cutoff = datetime.fromisoformat(opens).timestamp() + offset_s
            if first is None or cutoff - max(xm.WINDOWS) < first:
                continue
            f = xm.features(series_at(x, cutoff), cutoff)
            btc = [xm.price_at(series_at(x, cutoff)["BTC-USD"], cutoff - w) for w in xm.WINDOWS]
            fh.write(json.dumps({"ticker": t, "opens_at": opens, "cutoff_offset_s": offset_s, "label": labels.get(t),
                                 "btc_complete": all(b is not None for b in btc), "features": f}) + "\n")
            n += 1
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--offset-s", type=float, default=0.0)
    args = ap.parse_args()
    print(json.dumps({"rows": run(HOME / "sent.sqlite3", HOME / "crossmarket.sqlite3", args.out, args.offset_s)}))
