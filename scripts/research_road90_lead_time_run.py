"""Lead-time events from the dev bundle (DEVELOPMENT ONLY). Assumption: close time = each market's last sample.

One event per (market, side, window): the first decision-time sample where the reversal detector fires.
Lead time is measured on that side's executable ask series after the warning. Results are per event and are
summarised by window and status; no accuracy, false-alarm or profitability claim is made.
"""
from __future__ import annotations

import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_detectors_remaining as R  # noqa: E402
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_lead_time as L  # noqa: E402
import research_road90_reversal_detector as D  # noqa: E402


def run(bundle=R.BUNDLE) -> dict:
    markets = dev.load(bundle)
    events = []
    for mk in markets:
        for side in ("UP", "DOWN"):
            t, b, a, bs, as_ = R.side_series(mk, side)
            if len(t) < 30:
                continue
            tl, al, dl = t.tolist(), a.tolist(), as_.tolist()
            close_t = tl[-1]
            for window in D.ALLOWED_WINDOWS:
                hit = None
                for j in range(len(tl)):
                    if not (0.0 < close_t - tl[j] <= window):
                        continue
                    res = D.detect({"times": tl, "ask": al, "depth": dl}, tl[j], close_t, window, side)
                    if res["fired"]:
                        hit = j
                        break
                if hit is None:
                    continue
                ev = L.measure(tl[hit], al[hit], tl[hit + 1:], al[hit + 1:])
                events.append({"market": mk["ticker"], "side": side, "window_s": window, **ev})
    summary = {}
    for window in D.ALLOWED_WINDOWS:
        ev = [e for e in events if e["window_s"] == window]
        moved = [e["lead_s"] for e in ev if e["status"] == "MOVED"]
        summary[str(window)] = {
            "events": len(ev),
            "moved": len(moved),
            "censored": sum(1 for e in ev if e["status"] == "CENSORED"),
            "no_data_after_warning": sum(1 for e in ev if e["status"] == "NO_DATA_AFTER_WARNING"),
            "lead_s_median": round(st.median(moved), 3) if moved else None,
            "lead_s_quartiles": ([round(q, 3) for q in st.quantiles(moved, n=4)] if len(moved) >= 2 else None),
        }
    return {"status": "development_only", "assumption": "close time = last sample of each market",
            "significant_move": L.MOVE_SIGNIFICANT, "horizon_s": L.HORIZON_S, "summary": summary, "events": events}


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=1))
