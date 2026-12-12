"""Development run: TiRex contract-price shadow path on one recording (R90-210). DEVELOPMENT ONLY.

Loads the cached TiRex weights offline, runs the causal shadow price path at a few decision times near the end of a
recording, and writes the shadow log locally. No validation, no skill claim, no alert, no order.
Run with the forecast environment: ~/.kalshi-research/venv-forecast/Scripts/python.exe (HF_HUB_OFFLINE=1 is set here).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_tirex_timesfm_adapter as TA  # noqa: E402
import research_road90_price_shadow as PS  # noqa: E402
import research_road90_shadow as SH  # noqa: E402


def newest_complete_recording(folder: Path) -> Path:
    files = sorted(p for p in folder.glob("ws_*.jsonl.gz") if not p.name.endswith(".partial"))
    if not files:
        raise SystemExit("no complete recording found")
    return files[-1]


def main(out_log: Path, n_ticks: int = 3) -> dict:
    rec = newest_complete_recording(Path.home() / ".kalshi-research" / "recordings")
    last_t, ticker, snap_t = None, None, None
    for r in BK.iter_records(rec):
        last_t = float(r.get("received_at", 0.0))
        if r.get("type") == "orderbook_snapshot":
            # the most recent snapshot names the market that is live near the end of the file
            ticker, snap_t = r["msg"].get("market_ticker"), last_t
    if ticker is None or last_t is None:
        raise SystemExit("recording has no snapshot")
    # need >= 128 s of that market's history before each decision: decide only after snap_t + 130 s
    ticks = [{"t": snap_t + 130.0 + 10.0 * k} for k in range(n_ticks)]
    ticks = [t for t in ticks if t["t"] <= last_t]
    if not ticks:
        raise SystemExit(f"no decision time after {ticker} history of 130 s within the recording")

    from tirex import load_model
    model = load_model("NX-AI/TiRex", device="cpu")

    def forecast_fn(values, steps):
        return TA.forecast_tirex(model, values, int(steps))

    fn = PS.make_tick_fn([rec], ticker, forecast_fn, horizon_s=60.0, step_s=1.0, length=128, side="yes",
                         model_digest=None)
    res = SH.run_shadow(ticks, {"tirex_price_dev": fn}, out_log)
    res.update({"recording": rec.name, "ticker": ticker, "ticks": len(ticks)})
    return res


if __name__ == "__main__":
    out = Path.home() / ".kalshi-research" / "shadow" / "price_dev_tirex.jsonl"
    print(json.dumps(main(out), indent=1))
