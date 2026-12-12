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


def load_forecaster(name: str):
    """Load cached weights offline. Returns forecast_fn(values, steps) -> adapter dict."""
    if name == "tirex":
        from tirex import load_model
        model = load_model("NX-AI/TiRex", device="cpu")
        return lambda values, steps: TA.forecast_tirex(model, values, int(steps)), "tirex_price_dev"
    if name == "timesfm":
        import timesfm
        model = timesfm.TimesFM_2p5_200M_torch.from_pretrained("google/timesfm-2.5-200m-pytorch")
        # same configuration as scripts/tsfm_adapters.py (timesfm25); the model must be compiled before forecasting
        model.compile(timesfm.ForecastConfig(max_context=512, max_horizon=128, normalize_inputs=True,
                                             use_continuous_quantile_head=True, fix_quantile_crossing=True))
        return lambda values, steps: TA.forecast_timesfm(model, values, int(steps)), "timesfm_price_dev"
    if name == "chronos2":
        from chronos import BaseChronosPipeline
        pipe = BaseChronosPipeline.from_pretrained("amazon/chronos-2", device_map="cpu")
        return lambda values, steps: TA.forecast_chronos2(pipe, values, int(steps)), "chronos2_price_dev"
    if name == "chronos_bolt":
        from chronos import BaseChronosPipeline
        pipe = BaseChronosPipeline.from_pretrained("amazon/chronos-bolt-small", device_map="cpu")
        return lambda values, steps: TA.forecast_chronos_bolt(pipe, values, int(steps)), "chronos_bolt_price_dev"
    raise SystemExit(f"unknown model {name!r}")


def new_run_id(model_name: str) -> str:
    """Unique run ID per invocation: historical logs are never overwritten or deleted."""
    import datetime
    import uuid
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{model_name}_{stamp}_{uuid.uuid4().hex[:8]}"


def main(out_log: Path, model_name: str = "tirex", n_ticks: int = 3) -> dict:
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

    forecast_fn, engine_name = load_forecaster(model_name)
    fn = PS.make_tick_fn([rec], ticker, forecast_fn, horizon_s=60.0, step_s=1.0, length=128, side="yes",
                         model_digest=None)
    res = SH.run_shadow(ticks, {engine_name: fn}, out_log)
    res.update({"recording": rec.name, "ticker": ticker, "ticks": len(ticks), "model": model_name})
    return res


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "tirex"
    run_id = new_run_id(name)
    out = Path.home() / ".kalshi-research" / "shadow" / f"price_dev_{run_id}.jsonl"
    if out.exists():
        raise SystemExit(f"refusing to overwrite an existing run log: {out.name}")
    res = main(out, name)
    res["run_id"] = run_id
    print(json.dumps(res, indent=1))
