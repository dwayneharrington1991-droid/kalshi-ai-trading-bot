"""IND1 prospective scorer (research only): frozen BTC-only model vs AI #1, and separately vs the Kalshi price.
Computed from each market's immutable frozen opening record; nothing is fitted here. Writes ind1_status.json."""
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fx1_status import metrics, paired_ci  # noqa: E402

ART = HERE.parent / "research_artifacts" / "ind1"
SPEC = json.loads((ART / "spec.json").read_text())
MODEL = json.loads((ART / "model.json").read_text())
HOME = Path.home() / "dual-ai-alerts"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
MODE = "PUBLIC MARKET DATA"
START = datetime.fromisoformat(SPEC["prospective_start"].replace("Z", "+00:00")).isoformat()
QUOTE_SQL = ("SELECT up_bid, up_ask FROM opening_quote_snapshots WHERE mode=? AND ticker=? AND observed_at<=? "
             "ORDER BY observed_at DESC LIMIT 1")


def predict(values, model=MODEL):
    z = model["intercept"]
    for name, w, mu, sd in zip(model["features"], model["weights"], model["mean"], model["scale"]):
        v = values.get(name)
        if type(v) not in (int, float) or not math.isfinite(v):
            return None
        z += w * max(-model["clip"], min(model["clip"], (v - mu) / sd))
    return 1 / (1 + math.exp(-z))


def score(alerts, journal):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    j.execute("PRAGMA query_only = 1")
    out = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    ind, ai1, ys, mids, ind_m, ys_m, missing = [], [], [], [], [], [], 0
    for t, gen, live_up in a.execute("SELECT ticker, generated_at, live_up FROM openings WHERE kind='READY' "
                                     "AND opens_at>=? ORDER BY opens_at", (START,)):
        if t not in out or not isinstance(live_up, (int, float)):
            continue
        r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        p = predict(((json.loads(r[0]).get("frozen_features") or {}).get("values") or {})) if r else None
        if p is None:
            missing += 1
            continue
        y = 1 if out[t] == "UP" else 0
        ind.append(p); ai1.append(live_up); ys.append(y)
        q = j.execute(QUOTE_SQL, (MODE, t, gen)).fetchone()
        if q and None not in q and 0 < q[0] < q[1] < 1:
            mids.append((q[0] + q[1]) / 2); ind_m.append(p); ys_m.append(y)
    ci = paired_ci(ai1, ind, ys)
    n = len(ys)
    return {"settled_scored": n, "unavailable": missing, "ind1": metrics(ind, ys), "ai1_recorded": metrics(ai1, ys),
            "brier_ind1_minus_ai1_ci95": ci,
            "kalshi_benchmark": {"n": len(ys_m), "ind1_brier": metrics(ind_m, ys_m)["brier"] if ys_m else None,
                                 "kalshi_mid_brier": metrics(mids, ys_m)["brier"] if ys_m else None,
                                 "brier_ind1_minus_kalshi_ci95": paired_ci(mids, ind_m, ys_m)},
            "shows_independent_value": bool(n >= SPEC["min_markets"] and ci and ci[1] < 0)}


def main():
    now = datetime.now(timezone.utc)
    res = score(HOME / "sent.sqlite3", JOURNAL)
    status = {"generated_at": now.isoformat(), "test": SPEC["name"], "model_id": MODEL["model_id"],
              "prospective_start": START, **res,
              "status": "COLLECTING DATA" if res["settled_scored"] < SPEC["min_markets"] else "DECISION AVAILABLE"}
    tmp = HOME / "ind1_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, HOME / "ind1_status.json")
    print(json.dumps({k: status[k] for k in ("settled_scored", "unavailable", "status")}))


if __name__ == "__main__":
    main()
