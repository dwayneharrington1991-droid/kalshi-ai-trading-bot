"""Load vetted numeric model artifacts once for shadow-only MASTER forecasts."""
import hashlib
import json
from dataclasses import dataclass

import numpy as np

import research_contract_price as contract
import research_scalp as sc
import research_scalp_hazard as hz
from research_scalp_adaptive_targets import OBJECTIVES
from research_scalp_execution_audit import opening_time
from scalp_research_forecast import forecast_snapshot

SCHEMA = "sledgehammer.shadow.v1"
MAX_BYTES = 512 * 1024
FEATURE_NAMES = ("bid", "ask", "fraction_left", "is_up", "log_ask_size", "log_bid_size",
                 "bid_momentum_30s", "bid_momentum_missing")
FEATURE_SCHEMA = hashlib.sha256(json.dumps((FEATURE_NAMES, contract.INPUTS,
                                           "values_then_missing", "regime_full_v1", hz.GRID.tolist())).encode()).hexdigest()
ENGINE_IDS = frozenset("ABCDEFGHIJK")
COHORT_END_EPOCH = contract.epoch(contract.TEST_END)


def sha256_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def affine(parameters, width, outputs=None):
    weights = np.asarray(parameters["weights"], dtype=float)
    offset = np.asarray(parameters["offset"], dtype=float)
    shape = (width,) if outputs is None else (outputs, width)
    if weights.shape != shape or offset.shape != shape[:-1]:
        raise ValueError("incompatible affine model dimensions")
    if not np.isfinite(weights).all() or not np.isfinite(offset).all():
        raise ValueError("nonfinite artifact parameters")
    return weights, offset


def target_predictor(entry):
    width = len(FEATURE_NAMES)
    full = width + 2 * len(contract.INPUTS)
    feature = entry["features"]
    width = {"base": width, "full": full, "regime_full": 2 * full + 3}[feature]
    weights, offset = affine(entry["affine"], width + 1, 3)
    temperature = sc.num(entry["temperature"], .5, 2)
    if temperature is None:
        raise ValueError("invalid calibration temperature")
    bin_bias = offset + hz.GRID[:, None] / hz.DEADLINE * weights[:, -1]

    def predict(records):
        design = np.asarray([hz.design_row(row, feature) for row in records], dtype=float)
        if design.shape != (len(records), width) or not np.isfinite(design).all():
            raise ValueError("missing or incompatible shadow inputs")
        logits = (design @ weights[:, :-1].T)[:, None, :] + bin_bias
        likelihood = np.exp(logits - logits.max(axis=-1, keepdims=True))
        probability = likelihood / likelihood.sum(axis=-1, keepdims=True)
        return hz.cumulative(hz.softening(probability, temperature))

    return predict


def bid_predictor(entry):
    if entry.get("kind") == "anchored_change":
        fallback = sc.num(entry["fallback"], -1, 1)
        buckets = {k: sc.num(v, -1, 1) for k, v in entry["buckets"].items()}
        allowed = {f"{i}|{j}" for i in range(5) for j in (0, 1)}
        if fallback is None or buckets.keys() - allowed or None in buckets.values():
            raise ValueError("invalid anchored bid table")
        bid_index = contract.INPUTS.index("decision_bid")
        return lambda values: np.asarray([np.clip(row[bid_index] + buckets.get(contract.bid_bucket(row), fallback),
                                                 0., 1.) for row in values])
    weights, offset = affine(entry, 2 * len(contract.INPUTS))
    return lambda values: values @ weights + offset


def engine_observations(rows, ticker, side, now, closes, engine_pins):
    """Accept timestamped A–K observations into disjoint forecast lists, with no voting."""
    layers = {"bid_rise": [], "settle_up": [], "target_hit": []}
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind, engine = row.get("kind"), row.get("engine")
        observed = sc.num(row.get("receipt_epoch"), now - 5, now)
        asof = sc.num(row.get("asof_epoch"), now - 5, observed) if observed is not None else None
        prob = sc.num(row.get("probability"), 0, 1)
        if (not isinstance(engine, str) or engine not in ENGINE_IDS or not isinstance(kind, str)
                or kind not in layers or row.get("ticker") != ticker or now >= closes
                or asof is None or prob is None or row.get("calibrated") is not True
                or not sha256_digest(row.get("model_sha256")) or engine_pins.get((engine, kind)) != row["model_sha256"]):
            continue
        horizon = row.get("horizon_seconds")
        objective = row.get("objective_net_cents")
        if kind == "settle_up":
            if row.get("side") is not None or horizon is not None or objective is not None:
                continue
        else:
            valid_objective = type(objective) is int and objective in OBJECTIVES if kind == "target_hit" else objective is None
            if row.get("side") != side or horizon not in hz.HORIZONS or asof + horizon >= closes or not valid_objective:
                continue
        layers[kind].append({"engine": engine, "asof_epoch": asof, "receipt_epoch": observed, "probability": prob,
                             "horizon_seconds": horizon, "objective_net_cents": objective,
                             "model_sha256": row["model_sha256"]})
    return layers


@dataclass(frozen=True)
class ShadowArtifact:
    digest: str
    bundle_sha256: str
    delay: int
    required_features: tuple
    target_models: dict
    bid_models: dict

    def score(self, market, times, side, now, books, cross, observations=(), *, engine_pins=None):
        if sc.num(now, COHORT_END_EPOCH) is None:
            raise ValueError("shadow inference must follow the artifact evaluation cutoff")
        opened = opening_time(market)
        forecast = forecast_snapshot(market, times, now - opened, side, self.delay, books, cross,
                                     self.target_models, self.bid_models, required_features=self.required_features)
        return {**forecast, "artifact_sha256": self.digest, "mode": "shadow_only",
                "engine_observations": engine_observations(observations, market["ticker"], side, now,
                                                           opened + 900, engine_pins or {})}


def load_artifact(path, expected_sha256):
    if path.is_symlink() or not path.is_file():
        raise ValueError("artifact must be a regular file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    actual = hashlib.sha256(raw).hexdigest()
    if len(raw) > MAX_BYTES or not sha256_digest(expected_sha256) or actual != expected_sha256:
        raise ValueError("artifact bounds or pinned digest failed")
    try:
        artifact = json.loads(raw)
        if (artifact["schema"] != SCHEMA or artifact["feature_schema"] != FEATURE_SCHEMA
                or artifact["cohort_end"] != contract.TEST_END or artifact["mode"] != "shadow_only"
                or artifact["delay"] not in hz.DELAYS or not sha256_digest(artifact["bundle_sha256"])):
            raise ValueError("incompatible artifact provenance or schema")
        required = tuple(artifact["required_features"])
        if any(name not in contract.INPUTS for name in required) or len(set(required)) != len(required):
            raise ValueError("unsupported required feature")
        targets = {}
        for key, entry in artifact["targets"].items():
            objective = int(key)
            if key != str(objective) or objective not in OBJECTIVES:
                raise ValueError("invalid target objective")
            if entry["features"] != "base" and not required:
                raise ValueError("multi-engine target requires feature availability guards")
            targets[objective] = target_predictor(entry)
        bids = {}
        for key, models in artifact["bids"].items():
            horizon = int(key)
            if key != str(horizon) or horizon not in hz.HORIZONS or not required:
                raise ValueError("invalid bid horizon or missing feature guards")
            if models.keys() != {str(q) for q in contract.QUANTILES}:
                raise ValueError("incomplete quantile set")
            bids[horizon] = {float(q): bid_predictor(model) for q, model in models.items()}
        if not (targets or bids):
            raise ValueError("empty shadow artifact")
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("malformed artifact") from exc
    return ShadowArtifact(actual, artifact["bundle_sha256"], artifact["delay"], required, targets, bids)
