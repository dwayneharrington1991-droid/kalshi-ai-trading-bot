"""CAND2 prospective scorer (research only): CAL1 and GBX1 vs AI #1, plus the Kalshi benchmark. Writes cand2_status.json."""
import json
import math
import os
import pickle
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "research_artifacts" / "cand2"))
from fx1_status import metrics, paired_ci  # noqa: E402
from fit_cand2 import BTC, FLOW, flow_at  # noqa: E402

ART = HERE.parent / "research_artifacts" / "cand2"
SPEC = json.loads((ART / "spec.json").read_text())
HOME = Path.home() / "dual-ai-alerts"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
FLOWDB = HOME / "orderbook_research.sqlite3"
MODE = "PUBLIC MARKET DATA"
START = datetime.fromisoformat(SPEC["prospective_start"].replace("Z", "+00:00")).isoformat()
QUOTE_SQL = ("SELECT up_bid, up_ask FROM opening_quote_snapshots WHERE mode=? AND ticker=? AND observed_at<=? "
             "ORDER BY observed_at DESC LIMIT 1")


FIT_SKLEARN = "1.9.1"      # version that fitted and pickled the frozen models (Oracle research venv)


def load_models(path=ART / "cand2_models.pkl"):
    import hashlib
    import sklearn
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != SPEC["models_sha256"]:
        raise SystemExit("refused: frozen model file does not match the registered hash")
    if sklearn.__version__ != FIT_SKLEARN:
        raise SystemExit(f"refused: scikit-learn {sklearn.__version__} != {FIT_SKLEARN} that fitted the frozen models")
    return pickle.loads(blob)


def cal1(models, p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return float(models["cal1"].predict_proba(np.array([[math.log(p / (1 - p))]]))[0, 1])


def score(alerts, journal, flowdb):
    models = load_models()
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    f = sqlite3.connect(f"file:{flowdb}?mode=ro", uri=True, timeout=5)
    out = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    rows = {"ai1": [], "cal1": [], "gbx1": [], "y": [], "mid": []}
    excluded = 0
    for t, opens, gen, live in a.execute("SELECT ticker, opens_at, generated_at, live_up FROM openings "
                                         "WHERE kind='READY' AND opens_at>=? ORDER BY opens_at", (START,)):
        if t not in out or not isinstance(live, (int, float)):
            continue
        r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        v = ((json.loads(r[0]).get("frozen_features") or {}).get("values") or {}) if r else {}
        fl = flow_at(f, datetime.fromisoformat(opens).timestamp())
        if fl is None or any(not isinstance(v.get(k), (int, float)) for k in BTC):
            excluded += 1                                   # incomplete point-in-time inputs: excluded, never zero-filled
            continue
        x = np.array([[v[k] for k in BTC] + [fl[k] for k in FLOW]])
        q = j.execute(QUOTE_SQL, (MODE, t, gen)).fetchone()
        rows["ai1"].append(live); rows["cal1"].append(cal1(models, live))
        rows["gbx1"].append(float(models["gbx1"].predict_proba(x)[0, 1])); rows["y"].append(1 if out[t] == "UP" else 0)
        rows["mid"].append((q[0] + q[1]) / 2 if q and None not in q and 0 < q[0] < q[1] < 1 else None)
    y = rows["y"]
    res = {"settled_scored": len(y), "excluded_incomplete_inputs": excluded,
           "ai1_recorded": metrics(rows["ai1"], y) if y else None}
    for name in ("cal1", "gbx1"):
        ci = paired_ci(rows["ai1"], rows[name], y)
        km = [(p, m, yy) for p, m, yy in zip(rows[name], rows["mid"], y) if m is not None]
        res[name] = {"metrics": metrics(rows[name], y) if y else None, "brier_minus_ai1_ci95": ci,
                     "kalshi_benchmark": {"n": len(km), "brier_minus_kalshi_ci95":
                                          paired_ci([m for _, m, _ in km], [p for p, _, _ in km], [yy for _, _, yy in km])},
                     "shows_value": bool(len(y) >= SPEC["min_markets"] and ci and ci[1] < 0)}
    return res


def main():
    now = datetime.now(timezone.utc)
    res = score(HOME / "sent.sqlite3", JOURNAL, FLOWDB)
    status = {"generated_at": now.isoformat(), "test": SPEC["name"], "prospective_start": START, **res,
              "status": "COLLECTING DATA" if res["settled_scored"] < SPEC["min_markets"] else "DECISION AVAILABLE"}
    tmp = HOME / "cand2_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, HOME / "cand2_status.json")
    print(json.dumps({k: status[k] for k in ("settled_scored", "excluded_incomplete_inputs", "status")}))


if __name__ == "__main__":
    main()
