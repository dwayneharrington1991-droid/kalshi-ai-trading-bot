"""ONE continuous shadow execution pipeline (R90-183). DEVELOPMENT ONLY. Research only: no orders, no alerts.

For each decision time, every connected component runs on the same causal snapshot under ONE run ID:
  - contract-price forecasters (injected: TiRex, TimesFM, Chronos-2 when loaded), via research_road90_price_shadow
  - neural engine C checkpoints (seven top-of-book development architectures), via research_road90_inference_runner
  - Engine J (EngineJ.emit): abstains model_not_fitted until fitted; no external series are supplied here
  - MASTER (research_road90_master_interface.forecast): abstains no_fitted_weights; no weights exist
Components not yet connected are listed as NOT_CONNECTED in the run manifest, never as silent absence:
  SELL forecasting, FLIP warnings, the three-line Telegram output, and automatic training.
Each run writes its own log, named by run ID. Existing logs are never overwritten.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_shadow as SH  # noqa: E402
import research_road90_price_shadow as PS  # noqa: E402
import research_road90_inference_runner as INR  # noqa: E402
import research_road90_engine_j_pipeline as EJ  # noqa: E402
import research_road90_master_interface as MI  # noqa: E402
import research_road90_engine_interface as I  # noqa: E402
import research_road90_sell_watch as SW  # noqa: E402
import research_road90_advance as ADV  # noqa: E402
import research_road90_tensor as TN  # noqa: E402

# Honest gaps, written into every manifest: SELL is a band-and-depth MONITOR, not a SELL forecast; FLIP has no fitted
# forecast and reports awaiting_data; Telegram and automatic training are not connected.
NOT_CONNECTED = ["SELL forecasting (only the band monitor is connected)",
                 "FLIP forecasting (awaiting eligible held-out data)",
                 "three-line Telegram output",
                 "automatic training"]


def _top_of_book(paths, ticker: str, t: float, snapshot_fn=INR.snapshot):
    states, _ = snapshot_fn(paths, ticker, t)
    if not states:
        return None
    _, levels = states[-1]
    if TN.mid_of(levels) is None:
        return None
    # levels layout: [bid_px, bid_sz, ask_px, ask_sz]
    return {"bid": float(levels[0, 0]), "bid_depth": float(levels[0, 1]), "ask": float(levels[0, 2])}


def _sell_tick(paths, ticker: str, snapshot_fn):
    def fn(tick: dict) -> dict:
        tob = _top_of_book(paths, ticker, float(tick["t"]), snapshot_fn)
        if tob is None:
            return {"component": "sell_watch", "status": "no_valid_book", "research_only": True, "manual_only": True}
        state = SW.sell_watch_state(tob["bid"], tob["ask"], tob["bid_depth"], entry_price=None, reversal_flag=False)
        return {"component": "sell_watch", "status": "monitor", "research_only": True, "manual_only": True,
                "state": state}

    return fn


def _flip_tick():
    def fn(tick: dict) -> dict:
        out = ADV.evaluate_advance(False, None, None)
        return {"component": "flip_advance", "research_only": True, **out}

    return fn


def _engine_j_tick(ticker: str):
    engine = EJ.EngineJ(model=None)

    def fn(tick: dict) -> dict:
        t = float(tick["t"])
        return json.loads(engine.emit(ticker, t, [], [], [], []).canonical_json())

    return fn


def _master_tick(ticker: str):
    def fn(tick: dict) -> dict:
        t = float(tick["t"])
        out = MI.forecast([], decision_t=t, emitted_at=t, outcome="reversal_contract_price", horizon_s=15,
                          registration=None, scored_start_t=0.0)
        return json.loads(out.canonical_json())

    return fn


def _neural_tick(paths, ticker: str, runner=INR.run, preloaded=None, snapshot_fn=None):
    def fn(tick: dict) -> list:
        t = float(tick["t"])
        if runner is INR.run and preloaded is not None:
            rec = runner(paths, ticker, t, preloaded=preloaded, snapshot_fn=snapshot_fn)
        else:
            rec = runner(paths, ticker, t)
        return rec["outputs"]

    return fn


def run_pipeline(paths, ticker: str, ticks: list, price_forecasters: dict, *, run_id: str, out_dir: Path,
                 neural_runner=INR.run, length: int = 128, snapshot_fn=None) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / f"shadow_{run_id}.jsonl"
    if log.exists():
        raise FileExistsError(f"refusing to overwrite existing run log {log.name}")
    engines = {}
    reader = snapshot_fn or INR.snapshot
    for name, forecast_fn in price_forecasters.items():
        engines[f"price:{name}"] = PS.make_tick_fn(paths, ticker, forecast_fn, horizon_s=60.0, step_s=1.0,
                                                  length=length, side="yes", model_digest=None, snapshot_fn=reader)
    preloaded = INR.load_predictors() if neural_runner is INR.run else None
    engines["neural_engine_c"] = _neural_tick(paths, ticker, neural_runner, preloaded, reader)
    engines["engine_j"] = _engine_j_tick(ticker)
    engines["master"] = _master_tick(ticker)
    engines["sell_watch"] = _sell_tick(paths, ticker, reader)
    engines["flip_advance"] = _flip_tick()
    res = SH.run_shadow(ticks, engines, log)
    manifest = {"run_id": run_id, "ticker": ticker, "ticks": len(ticks), "log": log.name,
                "components": sorted(engines), "not_connected": NOT_CONNECTED,
                "orders": res["orders"], "alerts": res["alerts"]}
    (out_dir / f"manifest_{run_id}.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest
