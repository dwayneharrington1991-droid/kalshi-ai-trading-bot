"""Compare existing Engine C encoders with shared 240 s and 300 s executable-bid heads."""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c import build_models, hand_features, load_levels, tensor_at
from research_engine_c_examples import orient
from research_engine_c_streamed import moments, preflight, slices
from research_lower_price_scalps import DELAYS, asof_quote, opportunities
from research_master_coordination import entry_bands, guard_cohort
from research_road90 import HORIZONS as SCALP_HORIZONS, fit_predict, label_paths, phase_quotes, scores
from research_road90_breakthrough import TARGETS
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote
from research_sledgehammer_cohort import pinned_json, registry, utc_now

HORIZONS = (240, 300)
DEFAULT_TASKS = tuple((h, None) for h in HORIZONS)
BATCH = 64
MAX_ROWS = 4096
MIN_MARKETS = 30
VARIANTS = ("standard", "robust_norm", "rare_hit_weighted")


def protocol_sha256():
    files = closure((Path(__file__).stem,))
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


@dataclass
class Examples:
    tensors: np.ndarray
    quote_features: np.ndarray
    labels: np.ndarray
    metadata: list
    counts: dict
    tasks: tuple = DEFAULT_TASKS


def build_examples(markets, depth, delay, window, tasks=DEFAULT_TASKS):
    sequence, quote_features, labels, metadata = [], [], [], []
    counts = Counter()
    for market in markets:
        for sample, rows, times, multiplier, entry in opportunities(market, delay):
            ask = sample["ask"]
            if not .20 <= ask <= .65:
                continue
            counts["eligible"] += 1
            side, decision, opened = (sample[key] for key in ("side", "decision", "opened"))
            spread = sample["features"]["spread"]
            bid = ask - spread
            target = []
            path_labels = {}
            for horizon, cents in tasks:
                if cents is not None:
                    if horizon not in path_labels:
                        path_labels[horizon] = label_paths(rows, times, side, decision, horizon, delay, ask,
                                                           entry, multiplier, bid)[0]
                    value = path_labels[horizon].get(f"gross_hit_{cents}c", np.nan)
                    counts[f"{horizon}_plus{cents}c_observed"] += np.isfinite(value).item()
                    target.append(value)
                    continue
                arrival = decision + horizon + delay
                if arrival + ARRIVAL_WINDOW >= 900:
                    raise ValueError("bid label crosses market close")
                quote = first_order_quote(rows, times, side, arrival, arrival + ARRIVAL_WINDOW)
                counts[f"{horizon}_observed"] += quote is not None
                target.append(float(quote[1] > bid + 1e-9) if quote is not None else np.nan)
            tensor = tensor_at(*depth, opened + decision, W=window)
            if tensor is None:
                counts["missing_depth"] += 1
                continue
            if not np.isfinite(target).any():
                counts["both_labels_unobserved"] += 1
                continue
            if len(sequence) >= MAX_ROWS:
                raise ValueError("phase exceeds off-box sequence row cap")
            sequence.append(orient(tensor, side))
            counts["paired"] += 1
            prior = asof_quote(rows, times, side, decision - 30)
            momentum = bid - prior[0] if prior is not None else 0.
            quote_features.append((bid, ask, spread, decision / 900., momentum, prior is None, side == "UP"))
            labels.append(target)
            metadata.append({"ticker": sample["ticker"], "open": opened, "bid": bid, "ask": ask,
                             "momentum": momentum})
    return Examples(np.asarray(sequence, dtype=np.float32), np.asarray(quote_features, dtype=np.float32),
                    np.asarray(labels, dtype=np.float32), metadata, dict(counts), tasks)


def robust_moments(tensors):
    rows = np.linspace(0, len(tensors) - 1, min(64, len(tensors)), dtype=int)
    observed = tensors[rows].reshape(-1, tensors.shape[-1])
    q1, median, q3 = np.percentile(observed, (25, 50, 75), axis=0)
    spread = (q3 - q1) / 1.349
    scale = np.where(spread > 1e-6, spread, np.maximum(observed.std(axis=0), 1e-6))
    return median.astype(np.float32), scale.astype(np.float32)


def masked_objective(logits, targets, valid_counts, weights):
    import torch
    from torch.nn import functional as F

    mask = targets.isfinite()
    clean = torch.where(mask, targets, 0.)
    losses = F.binary_cross_entropy_with_logits(logits, clean, pos_weight=weights, reduction="none")
    return (torch.where(mask, losses, 0.).sum(dim=0) / valid_counts).sum()


def cpu_train(name, fit, assess, center, scale, epochs, *, variant="standard"):
    import torch
    from torch import nn

    torch.set_num_threads(1)
    torch.manual_seed(0)
    model = build_models(fit.tensors.shape[1])[name]()
    size = fit.labels.shape[1]
    model.head = nn.Linear(model.head.in_features, size)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.001)
    valid_counts = torch.from_numpy(np.isfinite(fit.labels).sum(axis=0)).to(torch.float32).clamp(min=1)
    weights = None
    if variant == "rare_hit_weighted":
        hits = torch.from_numpy((fit.labels == 1).sum(axis=0)).to(torch.float32)
        weights = ((valid_counts - hits) / hits.clamp(min=1)).clamp(min=1., max=4.)

    def normalize(values):
        z = (values - center) / scale
        return torch.from_numpy(np.clip(z, -8., 8.) if variant == "robust_norm" else z)

    for _ in range(epochs):
        model.train()
        order = torch.randperm(len(fit.tensors)).numpy()
        for batch in slices(len(order), BATCH):
            ix = order[batch]
            data = normalize(fit.tensors[ix])
            targets = torch.from_numpy(fit.labels[ix])
            # Each horizon has the same total epoch weight, even with uneven quote coverage.
            if targets.isfinite().any():
                optimizer.zero_grad()
                logits = model(data).reshape(len(ix), size)
                losses = masked_objective(logits, targets, valid_counts, weights)
                (losses * len(fit.tensors) / len(ix)).backward()
                optimizer.step()
    output = np.empty((len(assess.tensors), size), dtype=np.float32)
    model.eval()
    with torch.no_grad():
        for batch in slices(len(assess.tensors), BATCH):
            data = normalize(assess.tensors[batch])
            logits = model(data).reshape(len(data), size)
            if weights is not None:
                logits = logits - torch.log(weights)
            output[batch] = torch.sigmoid(logits).numpy()
    return output, sum(p.numel() for p in model.parameters())


def compare(fit, assess, models, epochs, variants=("standard",)):
    from sklearn.ensemble import HistGradientBoostingClassifier

    if not fit.metadata or not assess.metadata:
        raise ValueError("no eligible paired depth and quote examples")
    if fit.tasks != assess.tasks:
        raise ValueError("fit and assessment tasks differ")
    cutoff = min(r["open"] for r in assess.metadata)
    if ({r["ticker"] for r in fit.metadata} & {r["ticker"] for r in assess.metadata}
            or max(r["open"] for r in fit.metadata) >= cutoff):
        raise ValueError("training and assessment need disjoint chronological markets")
    keep = np.asarray([r["open"] + 900 < cutoff for r in fit.metadata])
    if not keep.all():
        fit = Examples(fit.tensors[keep], fit.quote_features[keep], fit.labels[keep],
                       [r for r, keep_row in zip(fit.metadata, keep) if keep_row],
                       {**fit.counts, "embargoed_rows": int((~keep).sum())}, fit.tasks)
    selected, withheld = [], []
    for i, y in enumerate(fit.labels.T):
        mask = np.isfinite(y)
        n = len({r["ticker"] for i, r in enumerate(fit.metadata) if mask[i]})
        if n >= MIN_MARKETS and len(set(y[mask])) == 2:
            selected.append(i)
        else:
            withheld.append(fit.tasks[i])
    if not selected:
        return {"mode": "development_assessment_only", "withheld_tasks": withheld, "horizons": {},
                "fit_counts": fit.counts, "assessment_counts": assess.counts}
    tasks = tuple(fit.tasks[i] for i in selected)
    fit = Examples(fit.tensors, fit.quote_features, fit.labels[:, selected], fit.metadata, fit.counts, tasks)
    assess = Examples(assess.tensors, assess.quote_features, assess.labels[:, selected], assess.metadata,
                      assess.counts, tasks)
    masks = [np.isfinite(y) for y in fit.labels.T]
    center, scale = moments(fit.tensors)
    fit_depth = np.column_stack((fit.quote_features, [hand_features(x) for x in fit.tensors]))
    assess_depth = np.column_stack((assess.quote_features, [hand_features(x) for x in assess.tensors]))
    candidates, parameters = {}, {}
    robust = robust_moments(fit.tensors) if "robust_norm" in variants else None
    for name in models:
        for variant in variants:
            key = name if variant == "standard" else f"{name}:{variant}"
            if variant == "standard":
                candidates[key], parameters[key] = cpu_train(name, fit, assess, center, scale, epochs)
            else:
                mn, spread = robust if variant == "robust_norm" else (center, scale)
                candidates[key], parameters[key] = cpu_train(name, fit, assess, mn, spread, epochs, variant=variant)
    results = {}
    bands = entry_bands([r["ask"] for r in assess.metadata])
    for i, ((horizon, cents), mask) in enumerate(zip(tasks, masks)):
        head = horizon if cents is None else f"{horizon}s_plus{cents}c"
        y = fit.labels[mask, i]
        hgb = HistGradientBoostingClassifier(max_iter=120, learning_rate=.05, max_leaf_nodes=15,
                                             min_samples_leaf=40, early_stopping=False, random_state=0)
        forecasts = {
            "quote_logistic": fit_predict(fit.quote_features[mask], y, assess.quote_features, True, 1.),
            "depth_logistic": fit_predict(fit_depth[mask], y, assess_depth, True, 1.),
            "quote_hgb": hgb.fit(fit.quote_features[mask], y).predict_proba(assess.quote_features)[:, 1],
            "momentum": np.asarray([float(r["momentum"] > 0) for r in assess.metadata]),
            "bid_persistence_no_rise" if cents is None else "bid_persistence_no_hit": np.zeros(len(assess.metadata)),
            **{name: value[:, i] for name, value in candidates.items()},
        }
        observed = [dict(row, labels={"rise": int(label)} if np.isfinite(label) else {})
                    for row, label in zip(assess.metadata, assess.labels[:, i])]
        groups = {"all": np.ones(len(bands), dtype=bool), "30-35": bands == "30-35", "36-45": bands == "36-45"}
        results[head] = {band: {"eligible_paired_rows": int(sel.sum()),
                                "metrics": scores([row for row, choose in zip(observed, sel) if choose], "rise",
                                                  {name: p[sel] for name, p in forecasts.items()})}
                         for band, sel in groups.items()}
    return {"mode": "development_assessment_only", "architectures": parameters, "fit_counts": fit.counts,
            "assessment_counts": assess.counts, "horizons": results, "withheld_tasks": withheld}


def verified_depth(path, digest, venue, span):
    if path.is_symlink() or any(Path(str(path) + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        raise ValueError("provide a standalone private depth snapshot")
    lo, hi = span
    if hi - lo > 48 * 3600 or path.stat().st_size > 512 * 1024 ** 2:
        raise ValueError("depth phase exceeds off-box budget")
    with path.open("rb") as stream:
        inode = os.fstat(stream.fileno())
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("depth snapshot digest mismatch")
        levels = load_levels(path, venue, lo, hi)
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest or not os.path.samestat(path.stat(), inode):
            raise ValueError("depth snapshot changed during read")
    return levels


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    for phase in ("fit", "calibration"):
        for suffix in ("quotes", "depth"):
            ap.add_argument(f"--{phase}-{suffix}", type=Path, required=True)
            ap.add_argument(f"--{phase}-{suffix}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(args.registry, plan.digest)["road90_engine_c"]
        venue, delay, window, models, epochs = (spec[k] for k in ("venue", "delay", "window", "models", "epochs"))
        objective = spec.get("objective", "bid_rise")
        variants = spec.get("variants", ["standard"])
        if (spec["protocol_sha256"] != protocol_sha256() or venue not in {"coinbase", "kraken"}
                or delay not in DELAYS or window not in (30, 60, 100) or epochs not in range(1, 9)
                or objective not in {"bid_rise", "large_targets"} or not models or len(models) != len(set(models))
                or not variants or len(variants) != len(set(variants)) or any(v not in VARIANTS for v in variants)):
            raise ValueError("invalid registered Engine C study configuration")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("only released development data in the registered gap are allowed")
        preflight()
        if any(name not in build_models(window) for name in models):
            raise ValueError("unknown existing Engine C architecture")
        examples = []
        tasks = DEFAULT_TASKS if objective == "bid_rise" else tuple((h, c) for h in SCALP_HORIZONS for c in TARGETS)
        for phase in ("fit", "calibration"):
            quotes, qsha, depth, dsha = (getattr(args, f"{phase}_{suffix}")
                                        for suffix in ("quotes", "quotes_sha256", "depth", "depth_sha256"))
            tape = phase_quotes(quotes, qsha, plan, phase)
            examples.append(build_examples(tape, verified_depth(depth, dsha, venue, plan.spans[phase]), delay, window, tasks))
        print(json.dumps({"objective": objective, "variants": variants, **compare(*examples, models, epochs, variants)},
                         allow_nan=False))
    except (ImportError, KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
