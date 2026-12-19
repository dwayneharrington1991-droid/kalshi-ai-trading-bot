"""Development-only cross-source price discovery on Polymarket book and Bitstamp bars."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road94_book_regimes import BOOK_SHA, MARKET_SECONDS, START, candidate_rows, load

BITSTAMP_SHA = "d3a20645ae9d23a6fe41ad4864ce7a4088f1c713affa12b4c4bb8958b88900c9"
LAST = START + 4 * MARKET_SECONDS
CHECK = START + 2 * MARKET_SECONDS


def spot(path):
    data = []
    raw = _pinned(path, BITSTAMP_SHA, 70_000_000)
    for line in raw.splitlines()[1:]:
        start, _, rest = line.partition(b",")
        t = int(start)
        if START - 900 <= t < LAST:
            _, _, _, close, volume = (float(x) for x in rest.split(b","))
            if volume > 0 and close > 0:
                data.append((t + 60, close))
    columns = np.array(data)
    if not len(columns) or not np.isfinite(columns).all() or (np.diff(columns[:, 0]) <= 0).any():
        raise ValueError("spot minute chronology unavailable")
    return columns


def context(tape, decision, direction, extra_delay):
    """Use completed minutes only, under a stated availability delay."""
    stamps = tape[:, 0]
    visible = decision - extra_delay
    bins = np.searchsorted(stamps, [visible, visible - 60, visible - 180, visible - 300], side="right") - 1
    if bins[-1] < 0 or np.any(visible - np.array([0, 60, 180, 300]) - stamps[bins] >= 60):
        return None
    i = bins[0]
    if i < 5 or np.any(np.diff(stamps[i - 5:i + 1]) != 60):
        return None
    log_close = np.log(tape[i - 5:i + 1, 1])
    returns = direction * np.log(tape[i, 1] / tape[bins[1:], 1]) * 10_000
    return (*returns, float(np.std(np.diff(log_close)) * 10_000))


def candidates(book, btc, horizon):
    rows = []
    for market, side, second, quote, path, _ in book:
        if market >= LAST:
            raise ValueError("previously assessed market loaded into development experiment")
        at = market + second
        direction = 1 if side == "UP" else -1
        active = context(btc, at, direction, 5)
        slow = context(btc, at, direction, 65)
        if active is None or slow is None:
            continue
        # Maintain the same eligible paths for all comparators and both price targets.
        target = (float(np.max(path[1:, 0])), float(path[-1, 0])) if np.isfinite(path[:, 0]).all() else None
        rows.append((market, side, quote, active, slow, target))
    return rows


def fit_check(rows):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    fit = [row for row in rows if row[0] < CHECK and row[-1] is not None]
    check = [row for row in rows if row[0] >= CHECK]
    observed = [row for row in check if row[-1] is not None]
    counts = {"fit_matched_rows": len(fit), "check_matched_rows": len(observed),
              "check_eligible_rows": len(check), "check_unobserved_paths": len(check) - len(observed),
              "check_markets": len({r[0] for r in observed})}
    if len(fit) < 50 or len(observed) < 20:
        return {**counts, "status": "INSUFFICIENT_COMMON_PATHS"}
    anchor_fit = np.array([r[2][0] for r in fit])
    anchor_test = np.array([r[2][0] for r in observed])
    y = np.array([r[-1] for r in fit]) - anchor_fit[:, None]
    actual = np.array([r[-1] for r in observed])
    output = {}
    # BTC-only forecast is an adjustment to the same quote anchor used by all models.
    modes = {
        "spot_only_adjustment": lambda row: row[3],
        "quote_only": lambda row: row[2],
        "quote_and_spot": lambda row: (*row[2], *row[3]),
        "quote_and_delayed_spot": lambda row: (*row[2], *row[4]),
    }
    predictions = {"persistence": np.broadcast_to(anchor_test[:, None], actual.shape)}
    for name, transform in modes.items():
        x = np.array([transform(row) for row in fit])
        z = np.array([transform(row) for row in observed])
        forecast = make_pipeline(StandardScaler(), Ridge(alpha=15)).fit(x, y)
        predictions[name] = np.clip(anchor_test[:, None] + forecast.predict(z), 0, 1)
    baseline_error = np.abs(predictions["quote_only"] - actual)
    for name, v in predictions.items():
        error = np.abs(v - actual)
        output[name] = {"peak_mae_fraction": float(error[:, 0].mean()),
                        "terminal_mae_fraction": float(error[:, 1].mean()),
                        "price_action_mae_delta_by_market": [
                            {"market_order": i, "rows": int(mask.sum()),
                             "peak_delta_fraction": float(np.mean((error - baseline_error)[mask, 0])),
                             "terminal_delta_fraction": float(np.mean((error - baseline_error)[mask, 1]))}
                            for i, opened in enumerate(sorted({r[0] for r in observed}), 1)
                            if (mask := np.array([r[0] == opened for r in observed])).any()]}
    return {**counts, "comparisons": output}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--book", type=Path, required=True)
    p.add_argument("--bitstamp", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    dev = {k: v for k, v in load(args.book).items() if k[0] < LAST}
    quotes = candidate_rows(dev)
    btc = spot(args.bitstamp)
    out = {h: fit_check(candidates(quotes[h], btc, h)) for h in sorted(quotes)}
    _new_file(args.out, _json_bytes({"scope": "retrospective_development_4h_cross_source_price_proxy",
                                    "book_sha256": BOOK_SHA, "spot_sha256": BITSTAMP_SHA, "results": out}))


if __name__ == "__main__":
    main()
