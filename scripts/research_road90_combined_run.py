"""Combined shadow run over the real recording (R90-183). DEVELOPMENT ONLY. Research only: no orders, no alerts.

Runs every component that is connected in ONE process under ONE run ID: TiRex and TimesFM price forecasters, the seven
neural engine C checkpoints, Engine J and MASTER. Chronos-2 lives in the main venv (not in the forecast venv) and is
run separately; see the manifest's not_connected list. Run in ~/.kalshi-research/venv-forecast.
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
import research_road90_shadow_pipeline as SP  # noqa: E402
import research_road90_price_dev_run as DR  # noqa: E402


def main() -> dict:
    rec = DR.newest_complete_recording(Path.home() / ".kalshi-research" / "recordings")
    last_t, ticker, snap_t = None, None, None
    for r in BK.iter_records(rec):
        last_t = float(r.get("received_at", 0.0))
        if r.get("type") == "orderbook_snapshot":
            ticker, snap_t = r["msg"].get("market_ticker"), last_t
    if ticker is None:
        raise SystemExit("recording has no snapshot")
    ticks = [{"t": snap_t + 130.0 + 10.0 * k} for k in range(3)]
    ticks = [t for t in ticks if t["t"] <= last_t]
    if not ticks:
        raise SystemExit("no decision time with 130 s of history")
    forecasters = {}
    for name in ("tirex", "timesfm", "chronos2", "chronos_bolt"):
        fn, _ = DR.load_forecaster(name)
        forecasters[name] = fn
    run_id = DR.new_run_id("combined")
    out_dir = Path.home() / ".kalshi-research" / "shadow"
    manifest = SP.run_pipeline([rec], ticker, ticks, forecasters, run_id=run_id, out_dir=out_dir, length=128)
    manifest["recording"] = rec.name
    return manifest


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
