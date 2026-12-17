"""Research-only cross-venue assembly and an official-index fair-value scenario."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re

import numpy as np

from research_master_coordination import guard_cohort
from research_road90_btc_context import Interval, MAX_TAPE_BYTES, MAX_TRADES, SpotFlow, Trade
from research_road90_phase2_master_runner import _num, _pinned
from research_road90_reversal_events import NEW_RECORDING_START
from research_road90_settlement_scenario import estimate
from research_sledgehammer_cohort import utc_now

INSTRUMENTS = {
    "coinbase": "BTC-USD", "kraken": "BTC/USD", "okx": "BTC-USDT",
    "bitstamp": "btcusd", "binance_us": "BTCUSD", "binance_global": "BTCUSDT",
}
HORIZONS = (5, 10, 15, 20)
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Forecast:
    estimated_move_bps: float
    horizon: int
    decision_at: float
    inputs_through: float
    locked_at: float
    artifact_sha256: str


def load_feed(root, digest, plan, phase, *, now=utc_now):
    """Admit one source against its explicit recorder clock and verified aggressor metadata."""
    root = Path(root)
    guard_cohort(plan)
    lo, hi = plan.spans[phase]
    if lo < NEW_RECORDING_START or now() < hi or plan.frozen >= plan.spans["fit"][0]:
        raise ValueError("requires a matured and separately preregistered receipt phase")
    manifest = json.loads(_pinned(root / "manifest.json", digest, 128 * 1024))
    source = manifest.get("source")
    if (source not in INSTRUMENTS or manifest.get("symbol") != INSTRUMENTS[source]
            or manifest.get("schema") != "road94-collective-spot-receipts/1"
            or manifest.get("registry_sha256") != plan.digest or manifest.get("phase") != phase
            or manifest.get("span") != [lo, hi] or manifest.get("clock") != "actual_local_receipt"
            or manifest.get("aggressor") != "verified_executed_side"):
        raise ValueError("spot identity, scope, clock or aggressor is not bound")
    intervals = tuple(Interval(*p) for p in manifest["continuous_intervals"])
    if any(not lo <= p.start < p.end <= hi for p in intervals):
        raise ValueError("coverage outside admitted phase")
    raw = _pinned(root / "trades.jsonl", manifest["trades_sha256"], MAX_TAPE_BYTES)
    lines = raw.splitlines()
    if not 0 < len(lines) == manifest["rows"] <= MAX_TRADES:
        raise ValueError("unexpected spot trade count")
    trades = [Trade(**json.loads(line)) for line in lines]
    if any(not lo <= t.event_at <= t.received_at < hi for t in trades):
        raise ValueError("trade crosses the phase boundary")
    return source, SpotFlow(trades, intervals)


def collective_features(feeds, expected, decision, side):
    """Abstain if any named feed is missing. Keep venue identity in the ablation matrix."""
    if len(expected) < 2 or len(set(expected)) != len(expected) or any(source not in INSTRUMENTS for source in expected):
        raise ValueError("requires distinct preregistered source identities")
    observations = {}
    for source in expected:
        values = feeds[source].features(decision, side) if source in feeds else None
        if values is None:
            return None
        observations[source] = values
    x = np.array(list(observations.values()))
    # Returns and executed imbalance are dimensionless. Do not use a USD-USDT price difference.
    aggregates = (*np.median(x, axis=0), *np.ptp(x[:, [0, 1, 4, 5]], axis=0),
                  float(np.mean(x[:, 4] > 0)), float(np.mean(x[:, 0] > 0)))
    return {"venue_features": observations, "collective": tuple(float(v) for v in aggregates)}


def value_scenario(rule, *, decision, reference, average_ticks, sigma, forecast, artifact_sha):
    """Compare zero drift with a frozen finite-horizon move on the official index.

    The price move ramps over the forecast horizon and then stays level.
    It is a scenario assumption to test, with zero-drift variance unchanged.
    """
    if (not isinstance(artifact_sha, str) or not DIGEST.fullmatch(artifact_sha)
            or forecast.artifact_sha256 != artifact_sha or forecast.horizon not in HORIZONS
            or not all(_num(v) for v in (forecast.decision_at, forecast.inputs_through,
                                         forecast.locked_at, forecast.estimated_move_bps))
            or forecast.decision_at != decision
            or not decision - 5 <= forecast.inputs_through <= forecast.locked_at <= decision
            or reference.index != rule.official_index):
        raise ValueError("late inputs, wrong artifact, or unofficial reference")
    base = estimate(rule, decision=decision, reference=reference, average_ticks=average_ticks,
                    sigma_per_sqrt_sec=sigma)
    if base["p_up"] is None:
        return base
    last = rule.close - rule.last_sample_offset_s
    grid = range(last - (rule.sample_count - 1) * rule.sample_step_s, last + 1, rule.sample_step_s)
    weights = sum(min((t - decision) / forecast.horizon, 1.) for t in grid if t > decision)
    shift = reference.price * forecast.estimated_move_bps / 10_000 * weights / rule.sample_count
    mean = base["projected_mean"] + shift
    spread = base["projected_standard_deviation"]
    if spread:
        probability = .5 * math.erfc((rule.strike - mean) / (math.sqrt(2.) * spread))
    else:
        probability = float(mean >= rule.strike if rule.operator == "greater_or_equal" else mean > rule.strike)
    return {**base, "zero_drift_p_up": base["p_up"], "p_up": probability,
            "projected_mean": mean, "forecast_average_shift": shift,
            "status": "OFFICIAL_INDEX_CONDITIONAL_RESEARCH_SCENARIO"}
