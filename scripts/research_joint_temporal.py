"""Separate off-box study of multi-horizon executable quotes with causal temporal models.

Both sides are evaluated independently. Overlapping decisions are never counted as
independent markets or as a portfolio of simultaneously executable trades.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from research_bid_intervals import ALPHA, DELAYS, HORIZONS, band
from research_contract_price import epoch
from research_engine_c_streamed import preflight
from research_lower_price_scalps import asof_quote
from research_scalp import SIDES, num
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci

SCHEMA = "joint-temporal-bid.v1"
STEPS = 7
CHANNELS = 6
MAX_ARTIFACT_BYTES = 2 * 1024 ** 2
MIN_MARKETS = 30
MAX_MARKETS_PER_PHASE = 119
MODELS = ("tcn", "gru")


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_bid_intervals.py", "research_engine_c_streamed.py",
                           "research_lower_price_scalps.py", "research_scalp.py", "research_scalp_execution_audit.py",
                           "research_sledgehammer_cohort.py", "research_xex.py")


def sequence(rows, times, side, decision):
    current = asof_quote(rows, times, side, decision)
    if current is None:
        return None
    features = []
    for t in range(decision - (STEPS - 1) * 10, decision + 1, 10):
        quote = asof_quote(rows, times, side, t)
        if quote is None:
            features.append((0., 0., 0., 0., 0., 0.))
            continue
        bid, ask, imbalance, row = quote
        features.append((bid, ask - bid, imbalance, (t - row["t"] + row["quote_age"]) / 5,
                         t / 900., 1.))
    return features, current


def opportunities(tape, delay):
    x, reference, outcomes, market_keys, identities = [], [], [], [], []
    counts = Counter()
    for market in tape:
        rows = market["rows"]
        opened = epoch(market["opens_at"]) if "opens_at" in market else None
        times = [num(row.get("t"), 0, 899.999999) for row in rows]
        if None in times or any(a >= b for a, b in zip(times, times[1:])):
            raise ValueError("unordered or invalid quote receipt timestamps")
        # Keep earlier horizons eligible near expiry. End-of-market horizons remain masked.
        for decision in range(60, 900, 30):
            if decision + min(HORIZONS) + 2 * (delay + ARRIVAL_WINDOW) >= 900:
                break
            for side in SIDES:
                counts["scheduled"] += 1
                item = sequence(rows, times, side, decision)
                if item is None:
                    counts["no_decision_quote"] += 1
                    continue
                values, (bid, ask, _, _) = item
                if not .20 <= ask <= .65:
                    counts["outside_price_band"] += 1
                    continue
                entry = first_order_quote(rows, times, side, decision + delay,
                                          decision + delay + ARRIVAL_WINDOW, entry=True)
                actual = []
                for horizon in HORIZONS:
                    quote = None
                    if entry is not None and entry[1] <= ask + 1e-9:
                        arrival = entry[0] + horizon + delay
                        if arrival + ARRIVAL_WINDOW < 900:
                            quote = first_order_quote(rows, times, side, arrival, arrival + ARRIVAL_WINDOW)
                        else:
                            counts[f"expiry_{horizon}"] += 1
                    actual.append(np.nan if quote is None else quote[1])
                counts["entry_unobserved" if entry is None else
                       "entry_limit_missed" if entry[1] > ask + 1e-9 else "entry_observed"] += 1
                x.append(values)
                reference.append((bid, ask))
                outcomes.append(actual)
                market_keys.append(market["ticker"])
                identities.append((market["ticker"], side, opened + decision if opened is not None else decision))
    return {"x": np.asarray(x, dtype=np.float32).reshape(-1, STEPS, CHANNELS),
            "quotes": np.asarray(reference, dtype=np.float32).reshape(-1, 2),
            "y": np.asarray(outcomes, dtype=np.float32).reshape(-1, len(HORIZONS)),
            "markets": market_keys, "identities": identities, "counts": dict(counts)}


def build(name):
    import torch
    from torch import nn

    class Predictor(nn.Module):
        def __init__(self):
            super().__init__()
            self.project = nn.Linear(CHANNELS, 12)
            self.temporal = (nn.GRU(12, 16, batch_first=True) if name == "gru"
                             else nn.Sequential(nn.ConstantPad1d((2, 0), 0), nn.Conv1d(12, 16, 3), nn.GELU(),
                                                nn.ConstantPad1d((4, 0), 0), nn.Conv1d(16, 16, 3, dilation=2)))
            self.output = nn.Linear(16, 3 * len(HORIZONS))

        def encode(self, x):
            projected = self.project(x)
            return (self.temporal(projected)[0] if name == "gru" else
                    self.temporal(projected.transpose(1, 2)).transpose(1, 2))

        def forward(self, x):
            raw = self.output(self.encode(x)[:, -1]).reshape(-1, len(HORIZONS), 3)
            anchor = torch.logit(x[:, -1, 0].clamp(.0001, .9999)).unsqueeze(1)
            point = torch.sigmoid(anchor + raw[..., 0])
            return torch.stack((point * torch.sigmoid(raw[..., 1]), point,
                                point + (1 - point) * torch.sigmoid(raw[..., 2])), dim=-1)

    if name not in MODELS:
        raise ValueError("unsupported temporal architecture")
    return Predictor()


def quantile_loss(prediction, truth):
    import torch

    valid = truth.isfinite()
    error = torch.where(valid, truth, 0).unsqueeze(-1) - prediction
    q = prediction.new_tensor((.1, .5, .9))
    terms = torch.maximum(q * error, (q - 1) * error)
    horizon_loss = (terms * valid.unsqueeze(-1)).sum((0, 2)) / (3 * valid.sum(0).clamp_min(1))
    return horizon_loss.sum() / (valid.sum(0) > 0).sum().clamp_min(1)


def predict(model, dataset):
    import torch

    model.eval()
    x = dataset["x"]
    output = np.empty((len(x), len(HORIZONS), 3), dtype=np.float32)
    with torch.no_grad():
        for i in range(0, len(x), 128):
            output[i:i + 128] = model(torch.from_numpy(x[i:i + 128])).numpy()
    return output


def check_support(data):
    for k, horizon in enumerate(HORIZONS):
        if len({key for key, outcome in zip(data["markets"], data["y"][:, k]) if np.isfinite(outcome)}) < MIN_MARKETS:
            raise ValueError(f"insufficient observed markets at {horizon} seconds")


def train(fit, name):
    import torch

    check_support(fit)
    torch.manual_seed(0)
    torch.set_num_threads(1)
    model = build(name)
    opt = torch.optim.AdamW(model.parameters(), lr=.002, weight_decay=.001)
    x, y = fit["x"], fit["y"]
    # Identical minibatch order and training length for both candidates.
    for _ in range(8):
        model.train()
        order = torch.randperm(len(x)).numpy()
        for offset in range(0, len(order), 128):
            batch = order[offset:offset+128]
            truth = torch.from_numpy(y[batch])
            if not truth.isfinite().any():
                continue
            opt.zero_grad()
            quantile_loss(model(torch.from_numpy(x[batch])), truth).backward()
            opt.step()
    return model


def empirical_fit(fit):
    """Same-horizon bid changes stratified by known price and spread."""
    check_support(fit)
    scopes = defaultdict(list)
    for i, (bid, ask) in enumerate(fit["quotes"]):
        scopes[band({"bid": float(bid), "ask": float(ask)})].append(i)
    output = []
    for k in range(len(HORIZONS)):
        eligible = np.isfinite(fit["y"][:, k])
        changes = fit["y"][:, k] - fit["quotes"][:, 0]
        buckets = {}
        for label, identifiers in scopes.items():
            subset = [i for i in identifiers if eligible[i]]
            if len({fit["markets"][i] for i in subset}) >= MIN_MARKETS:
                buckets[label] = np.quantile(changes[subset], (.1, .5, .9)).tolist()
        output.append({"pooled": np.quantile(changes[eligible], (.1, .5, .9)).tolist(), "buckets": buckets})
    return output


def empirical_predict(models, data):
    out = np.empty((len(data["quotes"]), len(HORIZONS), 3), dtype=np.float32)
    for i, (bid, ask) in enumerate(data["quotes"]):
        key = band({"bid": float(bid), "ask": float(ask)})
        out[i] = np.clip(float(bid) + np.asarray([m["buckets"].get(key, m["pooled"]) for m in models]), 0., 1.)
    return out


def calibrate(calibration, forecasts):
    check_support(calibration)
    maxima = {}
    for market, observed, q in zip(calibration["markets"], calibration["y"], forecasts):
        good = np.isfinite(observed)
        if good.any():
            miss = np.maximum(q[:, 0] - observed, observed - q[:, 2])[good].max()
            maxima[market] = max(0., float(miss), maxima.get(market, 0.))
    ordered = sorted(maxima.values())
    return ordered[math.ceil((len(ordered) + 1) * (1 - ALPHA)) - 1]


def score(dataset, forecasts, baseline_forecasts, padding, baseline_padding):
    results = {}
    market_coverage = defaultdict(lambda: True)
    missing = set()
    market_ids = np.asarray(dataset["markets"])
    for k, horizon in enumerate(HORIZONS):
        label = dataset["y"][:, k]
        valid = np.isfinite(label)
        q = forecasts[valid, k]
        baseline_q = baseline_forecasts[valid, k]
        y = label[valid]
        quotes = dataset["quotes"][valid]
        outcomes = len(y)
        result = {"observed": outcomes, "unobserved_or_expired": int((~valid).sum())}
        missing.update(market_ids[~valid])
        if outcomes:
            err = np.abs(q[:, 1] - y)
            base = np.abs(quotes[:, 0] - y)
            paired = defaultdict(lambda: [0., 0])
            empirical = np.abs(baseline_q[:, 1] - y)
            paired_empirical = defaultdict(lambda: [0., 0])
            lo = np.maximum(0, q[:, 0] - padding)
            hi = np.minimum(1, q[:, 2] + padding)
            contains = (lo <= y) & (y <= hi)
            for ticker, change, other, hit in zip(market_ids[valid], err - base, err - empirical, contains):
                paired[ticker][0] += float(change)
                paired[ticker][1] += 1
                paired_empirical[ticker][0] += float(other)
                paired_empirical[ticker][1] += 1
                market_coverage[ticker] &= bool(hit)
            empirical_lo = np.maximum(0, baseline_q[:, 0] - baseline_padding)
            empirical_hi = np.minimum(1, baseline_q[:, 2] + baseline_padding)
            result.update(empirical_mae=float(empirical.mean()), delta_empirical_market_ci95=cluster_ci(paired_empirical),
                          empirical_interval_width=float(np.mean(empirical_hi - empirical_lo)),
                          empirical_observed_coverage=float(np.mean((empirical_lo <= y) & (y <= empirical_hi))),
                          median_mae=float(err.mean()), persistence_mae=float(base.mean()),
                          midpoint_mae=float(np.abs(quotes.mean(1) - y).mean()), delta_market_ci95=cluster_ci(paired),
                          interval_width=float(np.mean(hi - lo)), observed_coverage=float(contains.mean()))
        results[horizon] = result
    return {"horizons": results, "counts": dataset["counts"],
            "observed_markets": len(market_coverage),
            "markets_covered_on_all_observed_rows": sum(market_coverage.values()),
            "markets_with_any_missing_or_expired_outcome": len(missing)}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(out, model, meta):
    # Store numeric tensors, not serialized Python or torch objects.
    if out.exists():
        raise ValueError("existing artifact will not be overwritten")
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp = Path(folder) / "artifact.npz"
        with temp.open("xb") as f:
            np.savez_compressed(f, metadata=json.dumps(meta, allow_nan=False),
                                **{f"weight.{k}": v.numpy() for k, v in model.state_dict().items()})
        os.link(temp, out)


def load(path, checksum, expected):
    import torch

    if path.is_symlink() or path.stat().st_size > MAX_ARTIFACT_BYTES or digest(path) != checksum:
        raise ValueError("artifact checksum or size mismatch")
    with np.load(path, allow_pickle=False) as a:
        meta = json.loads(a["metadata"].item())
        if any(meta.get(k) != val for k, val in expected.items()):
            raise ValueError("artifact provenance mismatch")
        model = build(meta["architecture"])
        state = model.state_dict()
        if set(a.files) != {"metadata", *(f"weight.{k}" for k in state)}:
            raise ValueError("invalid artifact weight layout")
        weights = {}
        for k, v in state.items():
            value = a[f"weight.{k}"]
            if tuple(v.shape) != value.shape or value.dtype != np.float32 or not np.isfinite(value).all():
                raise ValueError("invalid numeric model weights")
            weights[k] = torch.from_numpy(value)
        model.load_state_dict(weights, strict=True)
    return model, meta


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    modes = ap.add_subparsers(dest="mode", required=True)
    for mode in ("freeze", "evaluate"):
        p = modes.add_parser(mode)
        p.add_argument("--registry", type=Path, required=True)
        p.add_argument("--registry-sha256", required=True)
        p.add_argument("--architecture", choices=MODELS, required=True)
        p.add_argument("--delay", type=int, choices=DELAYS, required=True)
        p.add_argument("--artifact", type=Path, required=True)
        for name in ("fit", "calibration") if mode == "freeze" else ("prospective", "artifact"):
            if name != "artifact":
                p.add_argument(f"--{name}", type=Path, required=True)
            p.add_argument(f"--{name}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        protocol = protocol_sha256()
        declared = pinned_json(args.registry, plan.digest).get("joint_temporal_bid")
        if declared != {"protocol_sha256": protocol, "architecture": args.architecture, "delay": args.delay}:
            raise ValueError("a separate exact protocol, architecture and delay must be registered")
        if any(hi - lo > MAX_MARKETS_PER_PHASE * 900 for lo, hi in plan.spans.values()):
            raise ValueError("registered phase exceeds the off-box study market budget")
        start, end = plan.spans["prospective"]
        earliest = max(plan.frozen, plan.spans["calibration"][1])
        expected = {"schema": SCHEMA, "registry_sha256": plan.digest, **declared}
        preflight()
        if args.mode == "freeze":
            if not earliest <= utc_now() < start:
                raise ValueError("outside the registered freeze window")
            data = [opportunities(market_stream(getattr(args, phase), getattr(args, phase + "_sha256"),
                                                plan.spans[phase]), args.delay) for phase in ("fit", "calibration")]
            fit_ids = set(data[0]["markets"])
            cal_ids = set(data[1]["markets"])
            if fit_ids & cal_ids:
                raise ValueError("a market is duplicated across development phases")
            seen = sorted(hashlib.sha256(key.encode()).hexdigest() for key in fit_ids | cal_ids)
            model = train(data[0], args.architecture)
            empirical = empirical_fit(data[0])
            padding = calibrate(data[1], predict(model, data[1]))
            baseline_padding = calibrate(data[1], empirical_predict(empirical, data[1]))
            frozen = utc_now()
            if not earliest <= frozen < start:
                raise ValueError("training overran freeze deadline")
            save(args.artifact, model, {**expected, "frozen_at": frozen, "padding": padding,
                                       "empirical": empirical, "empirical_padding": baseline_padding, "development_markets_sha256": seen,
                                       "fit_sha256": args.fit_sha256, "calibration_sha256": args.calibration_sha256})
            result = {"status": "SHADOW_FROZEN", "sha256": digest(args.artifact)}
        else:
            if utc_now() < end:
                raise ValueError("prospective data are still sealed")
            model, meta = load(args.artifact, args.artifact_sha256, expected)
            if not earliest <= meta["frozen_at"] < start or any(num(meta[k], 0, 1) is None for k in ("padding", "empirical_padding")):
                raise ValueError("frozen training deadline or interval parameter invalid")
            data = opportunities(market_stream(args.prospective, args.prospective_sha256, (start, end)), args.delay)
            evaluated = {hashlib.sha256(key.encode()).hexdigest() for key in data["markets"]}
            if evaluated.intersection(meta["development_markets_sha256"]):
                raise ValueError("a prospective market already appeared in development")
            result = {"status": "PROSPECTIVE_EVALUATED", **score(data, predict(model, data), empirical_predict(meta["empirical"], data),
                                                               meta["padding"], meta["empirical_padding"])}
        print(json.dumps(result, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
