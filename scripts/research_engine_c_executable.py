"""Compare Engine C models on checksum-pinned executable-bid fit and calibration tensors."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from research_engine_c import build_models, hand_features, train_eval
from research_sledgehammer_cohort import registry, utc_now

MIN_MARKETS = 30


def load(path, digest, plan, phase):
    if path.is_symlink():
        raise ValueError("use a standalone example file")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("example digest mismatch")
        stream.seek(0)
        with np.load(stream, allow_pickle=False) as archive:
            meta = json.loads(archive["metadata"].item())
            lo, hi = plan.spans[phase]
            if (meta["schema"] != "engine-c-executable.v1" or meta["phase"] != phase
                    or meta["registry_sha256"] != plan.digest):
                raise ValueError("example cohort provenance mismatch")
            t, tickers, side = (archive[k] for k in ("t", "ticker", "side"))
            X, bid, future, y = (archive[k] for k in ("sequence", "bid", "future_bid", "bid_rise"))
            n = len(t)
            if (X.shape != (n, meta["window"], 10, 5) or not 20 <= meta["window"] <= 300 or meta["window"] % 10
                    or any(arr.shape != (n,) for arr in (t, tickers, side, bid, future, y))
                    or not all(np.isfinite(arr).all() for arr in (X, t, bid, future))
                    or not np.all((lo <= t) & (t < hi))
                    or not np.isin(side, ["UP", "DOWN"]).all()
                    or any(np.any((arr <= 0) | (arr >= 1)) for arr in (bid, future))
                    or not np.array_equal(y, future > bid)
                    or len(set(zip(tickers, t))) != n):
                raise ValueError("invalid point-in-time examples or executable bid labels")
            if len(set(tickers)) < MIN_MARKETS:
                raise ValueError("insufficient distinct markets for Engine C comparison")
    return meta, X, bid, y, set(tickers)


def metrics(p, y):
    predicted = np.asarray(p, float)
    clipped = np.clip(predicted, 1e-12, 1 - 1e-12)
    return {"brier": float(np.mean((predicted - y) ** 2)),
            "log_loss": float(-np.mean(np.where(y, np.log(clipped), np.log1p(-clipped)))),
            "mean_probability": float(predicted.mean()), "rise_rate": float(y.mean())}


def compare(fit, cal):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    meta, train, train_bid, y_train, fit_markets = fit
    meta_cal, test, test_bid, y_test, cal_markets = cal
    if (fit_markets & cal_markets or any(meta[k] != meta_cal[k] for k in ("window", "delay", "horizon", "venue"))):
        raise ValueError("training and assessment must use disjoint markets and one feature specification")
    if len(np.unique(y_train)) < 2:
        raise ValueError("fit requires examples from both label classes")
    rates = {"fit_rate": metrics(np.full(len(y_test), y_train.mean()), y_test)}
    for name, include_depth in (("quote_logistic", False), ("depth_logistic", True)):
        train_features = train_bid[:, None]
        test_features = test_bid[:, None]
        if include_depth:
            train_features = np.column_stack([train_features, [hand_features(x) for x in train]])
            test_features = np.column_stack([test_features, [hand_features(x) for x in test]])
        classifier = make_pipeline(StandardScaler(), LogisticRegression()).fit(train_features, y_train)
        rates[name] = metrics(classifier.predict_proba(test_features)[:, 1], y_test)
    for name in build_models(train.shape[1]):
        prob, size = train_eval(name, train, y_train, test, y_test)
        rates[name] = {**metrics(prob, y_test), "parameters": size}
    return {"status": "DEVELOPMENT_CALIBRATION_DIAGNOSTIC", "label": "future_executable_bid_strictly_above_decision_bid",
            "fit_markets": len(fit_markets), "calibration_markets": len(cal_markets),
            "fit_rows": len(y_train), "calibration_rows": len(y_test), "models": rates}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    for phase in ("fit", "calibration"):
        ap.add_argument(f"--{phase}", type=Path, required=True)
        ap.add_argument(f"--{phase}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("compare after calibration maturity and before the prospective opening")
        fit = load(args.fit, args.fit_sha256, plan, "fit")
        cal = load(args.calibration, args.calibration_sha256, plan, "calibration")
        print(json.dumps(compare(fit, cal), allow_nan=False, indent=2))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
