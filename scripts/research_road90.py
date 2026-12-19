"""ROAD TO 90 development comparison with delayed executable quote and transaction labels."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_bid_intervals import band as bid_band
from research_lower_price_scalps import DELAYS, FLOW_FEATURES, asof_quote, economics, opportunities
from research_master_coordination import BANDS, entry_bands, guard_cohort
from research_master_v1 import MIN_MARKETS
from research_scalp import exit_net, fee, num
from research_scalp_adaptive_targets import fixed_bid
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE, execute_exit, first_order_quote, price
from research_road90_setups import group_vector, recognize
from research_sledgehammer_cohort import market_stream, pinned_json, registry, utc_now
from research_xex import cluster_ci

HORIZONS = (180, 210, 240, 270, 300)
TARGET_CENTS = (5, 10, 15, 20)
GROSS_CENTS = (5, 10, 15, 20, 25, 30, 35, 40)
NAMED_PATHS = ((30, 55), (30, 65), (35, 45), (35, 55), (35, 65), (35, 75),
               (40, 65), (40, 75), (45, 65), (45, 75), (45, 85))
TARGET_HEADS = tuple(f"target_hit_{c}c" for c in TARGET_CENTS)
TIME_HEADS = tuple(f"time_to_target_{c}c" for c in TARGET_CENTS)
GROSS_HIT = tuple(f"gross_hit_{c}c" for c in GROSS_CENTS)
GROSS_TIME = tuple(f"gross_time_{c}c" for c in GROSS_CENTS)
GROSS_NET = tuple(f"gross_net_{c}c" for c in GROSS_CENTS)
HEADS = ("bid", "rise", "target_hit", "time_to_target", "adverse", "max_adverse_net", "max_favorable_net",
         "deterioration", "net", "profit", *TARGET_HEADS, *TIME_HEADS, *GROSS_HIT, *GROSS_TIME, *GROSS_NET)
BINARY = {"rise", "target_hit", "adverse", "deterioration", "profit", *TARGET_HEADS, *GROSS_HIT}
BOOK_FIELDS = ("book_imbalance", "spread_change", "imbalance_change", "bid_acceleration", "failed_breakout",
               "volatility_ratio")
KEYS = ("ticker", "opens_at", "decision_at", "side")
CUTS = ((.50, 0.), (.60, .01), (.70, .03), (.75, .03), (.80, .03), (.85, .03), (.90, .03))
OBJECTIVE = 3
STOP = -.10
EXIT_RULES = ("fixed_time", "fixed_target", "target_with_stop", "target_with_deterioration")


def protocol_sha256():
    files = closure((Path(__file__).stem,))
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def index_engines(packet, plan, phase, versions):
    if (packet["schema"] != "road90-engine-outputs.v1" or packet["phase"] != phase
            or packet["registry_sha256"] != plan.digest):
        raise ValueError("engine packet provenance mismatch")
    lo, hi = plan.spans[phase]
    observed = {}
    for row in packet["rows"]:
        ticker, opened, decision, side = key = tuple(row[name] for name in KEYS)
        if (key in observed or not isinstance(ticker, str) or not ticker.startswith("KXBTC15M-")
                or num(opened, lo, hi - 900) is None or opened % 900
                or decision - opened not in (90, 450) or side not in ("UP", "DOWN")):
            raise ValueError("invalid or duplicate engine snapshot")
        values = {}
        for name, version in versions.items():
            item = row["engines"].get(name, {})
            value = num(item.get("value"))
            if (item.get("version") == version and value is not None
                    and num(item.get("event_at"), decision - 30, decision) is not None
                    and num(item.get("received_at"), item["event_at"], decision) is not None):
                values[name] = value
        observed[key] = values
    return observed


def ladder_labels(rows, times, side, filled, paid, anchor, decision, multiplier, delay):
    output = {}
    for cents in TARGET_CENTS:
        name = f"target_hit_{cents}c"
        target = fixed_bid(paid, multiplier, cents)
        if target is None:
            continue
        result = execute_exit(rows, times, side, filled, paid, target, anchor, multiplier, delay, "target_with_stop")
        if result["reason"] != "TARGET" or result["trigger_at"] + delay > anchor:
            output[name] = 0
        elif result["net"] is not None and result["exit_at"] <= anchor:
            hit = result["net"] >= cents / 100 - 1e-9
            output[name] = int(hit)
            if hit:
                output[f"time_to_target_{cents}c"] = result["exit_at"] - decision
    return output


def gross_target(limit, cents):
    bid = math.ceil(round(100 * limit + cents, 9)) / 100
    return bid if bid <= .99 else None


def gross_ladder_labels(rows, times, side, path, paid, limit, anchor, decision, multiplier, delay):
    targets = {c: gross_target(limit, c) for c in GROSS_CENTS if gross_target(limit, c) is not None}
    remaining = list(targets)
    triggers = {}
    terminal = anchor
    for t, bid, exposure in path:
        while remaining and bid >= targets[remaining[0]] - 1e-9:
            triggers[remaining.pop(0)] = t
        if exposure <= STOP + 1e-9:
            terminal = t
            break
        if not remaining:
            break

    result, exits = {}, {}
    for cents, target in targets.items():
        arrival = triggers.get(cents, terminal) + delay
        if arrival not in exits:
            exits[arrival] = first_order_quote(rows, times, side, arrival, arrival + ARRIVAL_WINDOW)
        quote = exits[arrival]
        if quote is not None:
            result[f"gross_net_{cents}c"] = round(exit_net(quote[1], paid, multiplier), 10)
        if cents not in triggers or arrival > anchor:
            result[f"gross_hit_{cents}c"] = 0
        elif quote is not None and quote[0] <= anchor:
            hit = quote[1] >= target - 1e-9
            result[f"gross_hit_{cents}c"] = int(hit)
            if hit:
                result[f"gross_time_{cents}c"] = quote[0] - decision
    return result


def label_paths(rows, times, side, decision, horizon, delay, limit, entry, multiplier, bid):
    """Unknown and known missed entries remain distinct. Net is per opportunity."""
    anchor = decision + horizon
    arrival = anchor + delay
    deadline = arrival + ARRIVAL_WINDOW
    if deadline >= 900:
        raise ValueError("horizon would use quotes at or after close")
    labels = {}
    quote = first_order_quote(rows, times, side, arrival, deadline)
    if quote is not None:
        labels.update(bid=quote[1], rise=int(quote[1] > bid + 1e-9))
    if entry is None:
        return labels, "entry_unobserved", deadline, {}
    filled, paid = entry
    if paid > limit + 1e-9:
        available = [c for c in GROSS_CENTS if gross_target(limit, c) is not None]
        gross = {f"gross_{name}_{c}c": 0 for c in available for name in ("hit", "net")}
        missed = dict(labels, profit=0, net=0., target_hit=0, **dict.fromkeys(TARGET_HEADS, 0), **gross)
        return missed, "missed", deadline, dict.fromkeys(EXIT_RULES, 0.)
    target = fixed_bid(paid, multiplier, OBJECTIVE)
    if target is None:
        return labels, "target_unavailable", deadline, {}
    previous = filled
    complete = True
    worst = 0.
    path = []
    for i in range(bisect_right(times, filled), bisect_right(times, anchor)):
        quote_bid = price(rows[i], side, times[i])
        if quote_bid is None:
            continue
        exposure = exit_net(quote_bid, paid, multiplier)
        path.append((times[i], quote_bid, exposure))
        receipt = times[i] - rows[i]["quote_age"]
        if receipt <= previous:
            continue
        complete &= receipt - previous <= MAX_AGE
        previous = receipt
        worst = min(worst, exposure)
    complete &= anchor - previous <= MAX_AGE
    adverse = worst <= STOP + 1e-9
    if complete or adverse:
        labels["adverse"] = int(adverse)
    if not complete:
        return labels, "path_unobserved", deadline, {}
    labels["max_adverse_net"] = worst
    labels["max_favorable_net"] = max(0., max((exposure for _, _, exposure in path), default=0.))
    labels.update(ladder_labels(rows, times, side, filled, paid, anchor, decision, multiplier, delay))
    labels.update(gross_ladder_labels(rows, times, side, path, paid, limit, anchor, decision, multiplier, delay))
    outcomes = {rule: execute_exit(rows, times, side, filled, paid, target, anchor, multiplier, delay,
                                   "target_table" if rule == "fixed_target" else rule) for rule in EXIT_RULES}
    comparison = {name: result["net"] for name, result in outcomes.items()}
    labels["deterioration"] = int(outcomes["target_with_deterioration"]["reason"] == "DETERIORATION")
    trade = outcomes["target_with_stop"]
    if trade["net"] is None:
        return labels, "exit_unobserved", deadline, comparison
    hit = trade["reason"] == "TARGET" and trade["target_executed"] and trade["exit_at"] <= anchor
    labels.update(net=trade["net"], profit=int(trade["net"] > 0), target_hit=int(hit))
    if hit:
        labels["time_to_target"] = trade["exit_at"] - decision
    return labels, "observed", deadline, comparison


def proxy_reference(rows, times, decision, side):
    """Causal archive reference features. Archive quotes do not attest to BRTI."""
    samples = []
    for i in range(bisect_right(times, decision - 64), bisect_right(times, decision)):
        row, receipt = rows[i], times[i]
        age = num(row.get("ref_age"), 0., 5.)
        ref, strike = num(row.get("ref"), 1.), num(row.get("strike"), 1.)
        if age is None or ref is None or strike is None or receipt - age < 0:
            continue
        event = receipt - age
        if not samples or event > samples[-1][0]:
            samples.append((event, ref, strike))
    boundary = decision - 60
    starts = [i for i, sample in enumerate(samples) if sample[0] <= boundary]
    if not starts:
        return None
    samples = samples[starts[-1]:]
    if (samples[0][0] < boundary - 5 or samples[-1][0] < decision - 5
            or len({row[2] for row in samples}) != 1
            or any(b[0] - a[0] > 5 for a, b in zip(samples, samples[1:]))):
        return None
    strike = samples[-1][2]
    values = np.asarray([(ref / strike - 1) * (10_000 if side == "UP" else -10_000) for _, ref, _ in samples])
    end = [sample[0] for sample in samples[1:]] + [decision]
    weights = [right - max(boundary, left[0]) for left, right in zip(samples, end)]
    average = float(np.average(values, weights=weights))
    return (float(values[-1]), average, float(values[-1] - values[0]),
            float(values[-1] / max(1., np.std(values))))


def collect(markets, delay, snapshots, flow=None, *, setups=False):
    result = defaultdict(list)
    for market in markets:
        for context, rows, times, multiplier, entry in opportunities(market, delay, flow):
            ask = context["ask"]
            if not .20 <= ask <= .65:
                continue
            ticker, opened, decision, side = (context[k] for k in ("ticker", "opened", "decision", "side"))
            spread = context["features"]["spread"]
            bid = ask - spread
            prior = asof_quote(rows, times, side, decision - 30)
            momentum = bid - prior[0] if prior is not None else None
            engines = snapshots.get((ticker, opened, opened + decision, side), {})
            book = tuple(context["features"].get(name) for name in BOOK_FIELDS)
            pressure = tuple(context["features"].get(name) for name in FLOW_FEATURES)
            reference = proxy_reference(rows, times, decision, side)
            setup_fields = {}
            if setups:
                quote_setups, flow_setups, complement, strata = recognize(rows, times, side, decision, opened, flow)
                setup_fields = {"setup_flags": quote_setups, "setup_context": strata,
                                "setup_fast": group_vector(quote_setups, (15, 30, 60)),
                                "setup_slow": group_vector(quote_setups, (120, 180)),
                                "setup_flow": group_vector(flow_setups, (30, 60)),
                                "complement": complement}
            # With fee multiplier <= 10, the unrounded exit fee is less than sale proceeds.
            # Keep one cent for a possible rounded fee above a fractional-cent sale.
            risk_bound = ask + fee(ask, 1, multiplier) + .01
            for h in HORIZONS:
                labels, status, deadline, exits = label_paths(rows, times, side, decision, h, delay, ask, entry,
                                                              multiplier, bid)
                result[h].append({"ticker": ticker, "open": opened, "decision": opened + decision, "side": side,
                                  "known": opened + deadline, "bid": bid, "ask": ask, "spread": spread,
                                  "age": decision / 900, "momentum": momentum, "engines": engines,
                                  "book": book if None not in book else None, "proxy_reference": reference,
                                  "flow": pressure if None not in pressure else None,
                                  "labels": labels, "status": status, "exit_net": exits,
                                  "risk_bound": risk_bound, **setup_fields})
    return result


def phase_quotes(root, digest, plan, phase):
    manifest = pinned_json(root / "manifest.json", digest)
    if manifest.get("registry_sha256") != plan.digest or manifest.get("phase") != phase:
        raise ValueError("quote manifest registry or phase mismatch")
    return market_stream(root, digest, plan.spans[phase])


def markets_count(rows):
    return len({r["ticker"] for r in rows})


def purged(rows, cutoff):
    # Embargo the entire market, including any outcome that missed observation.
    last = defaultdict(float)
    for row in rows:
        last[row["ticker"]] = max(last[row["ticker"]], row["known"], row["open"] + 900)
    return [r for r in rows if last[r["ticker"]] < cutoff]


def fields(row, names, regime=False):
    m = row["momentum"]
    out = [row["bid"], row["ask"], row["spread"], row["age"], m or 0., m is None, row["side"] == "UP"]
    scores = [row["engines"][name] for name in names]
    if regime:
        wide = row["spread"] > .03
        scores += [wide, *(value * wide for value in scores)]
    return [*out, *scores]


def fit_predict(x, y, evaluation, binary, penalty):
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if binary and len(set(y)) == 1:
        return np.full(len(evaluation), (sum(y) + 1) / (len(y) + 2))
    estimator = LogisticRegression(C=1 / penalty, max_iter=500) if binary else Ridge(alpha=penalty)
    model = make_pipeline(StandardScaler(), estimator).fit(x, y)
    return model.predict_proba(evaluation)[:, 1] if binary else model.predict(evaluation)


def inputs(rows, names):
    return np.asarray([fields(row, names) for row in rows])


def base(train, assess, head, names):
    y = [r["labels"][head] for r in train]
    binary = head in BINARY
    specs = ((), *((name,) for name in names))
    return np.column_stack([fit_predict(inputs(train, spec), y, inputs(assess, spec), binary, 1.) for spec in specs])


def anchored_residual(train, assessment):
    groups = defaultdict(list)
    for row in train:
        groups[bid_band(row)].append(row)

    def median_change(rows):
        return np.median([r["labels"]["bid"] - r["bid"] for r in rows])

    pooled = median_change(train)
    residual = {band: median_change(rows) for band, rows in groups.items() if markets_count(rows) >= MIN_MARKETS}
    return np.clip([r["bid"] + residual.get(bid_band(r), pooled) for r in assessment], 0, 1)


def diverse_engines(predictions, actual, tickers, binary):
    """Keep the quote control and retain improving, nonredundant OOF engine scores."""
    values = predictions - np.asarray(actual)[:, None]
    losses = values ** 2 if binary else abs(values)
    index = defaultdict(list)
    for i, ticker in enumerate(tickers):
        index[ticker].append(i)
    markets = list(index.values())
    market_loss = np.mean([losses[group].mean(axis=0) for group in markets], axis=0)
    residual = np.asarray([values[group].mean(axis=0) for group in markets])
    kept = []
    for column in sorted(range(1, len(market_loss)), key=lambda j: (market_loss[j], j)):
        if market_loss[column] >= market_loss[0]:
            continue
        active = residual[:, column]
        correlated = any(active.std() > 0 and residual[:, k].std() > 0
                         and np.corrcoef(active, residual[:, k])[0, 1] >= .98 for k in kept)
        if not correlated:
            kept.append(column)
    return [0, *kept]


def regime_stack(scores, rows):
    wide = np.asarray([r["spread"] > .03 for r in rows], dtype=float)
    return np.column_stack((scores, wide, scores * wide[:, None]))


def train_forecasts(fit, assess, head, names):
    observed = [r for r in fit if head in r["labels"]]
    if markets_count(observed) < MIN_MARKETS or not assess:
        return {}
    y = np.asarray([r["labels"][head] for r in observed])
    out = base(observed, assess, head, names)
    results = {"quote_logistic" if head in BINARY else "quote_ridge": out[:, 0]}
    if head == "bid":
        results["persistence"] = np.asarray([r["bid"] for r in assess])
        results["momentum"] = np.clip([r["bid"] + (r["momentum"] or 0.) for r in assess], 0, 1)
        results["anchored_quote_residual"] = anchored_residual(observed, assess)
    if head == "rise":
        results["persistence"] = np.zeros(len(assess))
        results["momentum"] = np.asarray([float((r["momentum"] or 0.) > 0) for r in assess])
    if not names:
        return results

    results.update({f"quote_plus_{name}": out[:, i] for i, name in enumerate(names, 1)})
    results["equal_weight"] = np.mean(out, axis=1)
    for label, strength, regime in (("engine_ridge_or_logistic", 1., False), ("engine_regularized", 10., False),
                                    ("engine_regime", 10., True)):
        results[label] = fit_predict([fields(r, names, regime) for r in observed], y,
                                     [fields(r, names, regime) for r in assess], head in BINARY, strength)
    # Meta learners only see predictions produced out of time for each held fit block.
    oof, targets = [], []
    for block in np.array_split(sorted({r["open"] for r in observed}), 4)[1:]:
        if not len(block):
            continue
        earlier = [r for r in purged(fit, block[0]) if head in r["labels"]]
        times = set(block)
        held = [r for r in observed if r["open"] in times]
        if markets_count(earlier) >= MIN_MARKETS:
            oof.extend(base(earlier, held, head, names))
            targets.extend(held)
    if markets_count(targets) >= MIN_MARKETS:
        x = np.asarray(oof)
        actual = [r["labels"][head] for r in targets]
        results["master_oof"] = fit_predict(x, actual, out, head in BINARY, 10.)
        kept = diverse_engines(x, actual, [r["ticker"] for r in targets], head in BINARY)
        results["master_oof_diverse"] = fit_predict(x[:, kept], actual, out[:, kept], head in BINARY, 10.)
        if all(markets_count([r for r in targets if (r["spread"] > .03) == wide]) >= 10 for wide in (False, True)):
            results["master_oof_liquidity_regime"] = fit_predict(regime_stack(x[:, kept], targets), actual,
                                                                regime_stack(out[:, kept], assess), head in BINARY, 10.)
        for i, name in enumerate(names, 1):
            results[f"master_without_{name}"] = fit_predict(np.delete(x, i, axis=1), actual,
                                                            np.delete(out, i, axis=1), head in BINARY, 10.)
    return results


def scores(rows, head, predictions):
    known = [i for i, row in enumerate(rows) if head in row["labels"]]
    if not known:
        return {}
    y = np.asarray([rows[i]["labels"][head] for i in known])
    quote = "quote_logistic" if head in BINARY else "quote_ridge"
    loss = (lambda p: (y - p) ** 2) if head in BINARY else (lambda p: abs(y - p))
    baseline = predictions.get("persistence", predictions[quote])
    results = {}
    for name, predicted in predictions.items():
        p = predicted[known]
        losses = loss(p)
        paired = defaultdict(lambda: [0., 0])
        for i, delta in zip(known, losses - loss(baseline[known])):
            pair = paired[rows[i]["ticker"]]
            pair[0] += float(delta)
            pair[1] += 1
        item = {"rows": len(known), "markets": len(paired), "paired_delta_ci95": cluster_ci(paired),
                ("brier" if head in BINARY else "mae"): float(losses.mean())}
        if name == "anchored_quote_residual" and head == "bid" and "persistence" in predictions:
            from scipy.stats import binomtest

            better = sum(delta < -1e-12 for delta, _ in paired.values())
            worse = sum(delta > 1e-12 for delta, _ in paired.values())
            p = binomtest(better, n=better + worse).pvalue if better + worse else 1.
            item["persistence_market_sign_test"] = {"better": better, "worse": worse,
                                                    "ties": len(paired) - better - worse,
                                                    "p_adjusted_20_cells": min(1., p * len(HORIZONS) * len(DELAYS))}
        if head in BINARY:
            from sklearn.metrics import roc_auc_score

            q = np.clip(p, 1e-6, 1 - 1e-6)
            item["log_loss"] = float(-np.mean(y * np.log(q) + (1 - y) * np.log1p(-q)))
            item["auc"] = float(roc_auc_score(y, p)) if len(set(y)) == 2 else None
            item["binary_accuracy_at_0_5"] = float(np.mean((p >= .5) == y))
            item["calibration"] = [{"lower_inclusive": lo / 10, "upper": (lo + 2) / 10,
                                    "rows": int(mask.sum()), "mean_probability": float(p[mask].mean()),
                                    "observed": float(y[mask].mean())} for lo in range(0, 10, 2)
                                   if np.any(mask := (p >= lo / 10) & (p < (lo + 2) / 10 if lo < 8 else p <= 1))]
        results[name] = item
    return results


def matched_random(records, eligible, selected):
    """Expected uniform-policy net at the same selected count within each market."""
    markets = defaultdict(lambda: [0, 0., 0, 0.])
    for record, include, choose in zip(records, eligible, selected):
        if include:
            bucket = markets[record["ticker"]]
            bucket[0] += 1
            bucket[1] += record["lower"]
            if choose:
                bucket[2] += 1
                bucket[3] += record["lower"]
    expected = 0.
    differences = {}
    for ticker, (available, net, count, observed) in markets.items():
        if count:
            control = count * net / available
            expected += control
            differences[ticker] = observed - control, count
    n = sum(pair[1] for pair in differences.values())
    return {"markets": len(differences), "selected": n,
            "expected_net_per_selected": expected / n if n else None,
            "paired_net_delta_ci95": cluster_ci(differences)}


def policies(rows, heads):
    if not rows:
        return {}
    bands = entry_bands([r["ask"] for r in rows])
    records = []
    for r in rows:
        y = r["labels"]
        net = y.get("net")
        hit = y.get("target_hit")
        records.append({"ticker": r["ticker"], "entry": r["status"], "hit": None if hit is None else bool(hit),
                        "time_hit": y.get("time_to_target"), "net": net,
                        "lower": net if net is not None else -r["risk_bound"]})
    output = {}
    for name in sorted(heads["net"].keys() & heads["profit"].keys()):
        cells = {}
        for prob, net in CUTS:
            chose = (heads["net"][name] > net) & (heads["profit"][name] >= prob)
            for band in ("all", *BANDS):
                eligible = np.ones(len(rows), dtype=bool) if band == "all" else bands == band
                chosen = [r for r, keep in zip(records, eligible & chose) if keep]
                counts = economics(chosen, int(eligible.sum()))
                counts["known_losses_at_least_10c"] = sum(r["net"] is not None and r["net"] <= STOP for r in chosen)
                counts["uniform_within_market_at_matched_coverage"] = matched_random(records, eligible, chose)
                cells[f"{band}/{prob}/{net}"] = counts
        output[name] = cells
    return output


def compare_exits(rows):
    bands = entry_bands([r["ask"] for r in rows])
    out = {}
    for band in ("all", *BANDS):
        eligible = [r for r, name in zip(rows, bands) if band in ("all", name)]
        group = {}
        for name in EXIT_RULES:
            records, paired = [], defaultdict(lambda: [0., 0])
            avoided = sacrificed = 0
            for r in eligible:
                net, reference = (r["exit_net"].get(key) for key in (name, "fixed_target"))
                records.append({"ticker": r["ticker"], "entry": r["status"], "net": net,
                                "lower": net if net is not None else -r["risk_bound"], "hit": None, "time_hit": None})
                if net is not None and reference is not None:
                    pair = paired[r["ticker"]]
                    pair[0] += net - reference
                    pair[1] += 1
                    avoided += reference <= STOP < net
                    sacrificed += net <= 0 < reference
            group[name] = {**economics(records, len(eligible)), "matched_known": sum(p[1] for p in paired.values()),
                           "delta_vs_fixed_target_ci95": cluster_ci(paired),
                           "large_losses_avoided": avoided, "winners_sacrificed": sacrificed}
        out[band] = group
    return out


def target_economics(rows, selected, *, fixed_grid=False):
    bands = entry_bands([r["ask"] for r in rows])
    result = {}
    for band in ("all", *BANDS):
        eligible = [(i, r) for i, r in enumerate(rows) if band in ("all", bands[i])]
        records = []
        for i, r in eligible:
            if i not in selected:
                continue
            cents = selected[i]
            y = r["labels"]
            net = y.get(f"gross_net_{cents}c")
            hit = y.get(f"gross_hit_{cents}c")
            status = r["status"] if r["status"] in ("missed", "entry_unobserved") else "filled"
            records.append({"ticker": r["ticker"], "entry": status, "net": net,
                            "lower": net if net is not None else -r["risk_bound"],
                            "hit": None if hit is None else bool(hit), "time_hit": y.get(f"gross_time_{cents}c")})
        report = economics(records, len(eligible))
        n_verified = report["verified_target_labels"]
        report["verified_target_hit_rate"] = report["verified_hits"] / n_verified if n_verified else None
        if fixed_grid and band != "all":
            from scipy.stats import binomtest

            net_by_market = defaultdict(float)
            for record in records:
                net_by_market[record["ticker"]] += record["lower"]
            up = sum(value > 1e-12 for value in net_by_market.values())
            down = sum(value < -1e-12 for value in net_by_market.values())
            count = up + down
            family = len(GROSS_CENTS) * len(HORIZONS) * len(DELAYS) * len(BANDS)
            report["net_market_sign_test"] = {"positive": up, "negative": down, "planned_cells": family,
                                              "adjusted_p": min(1., binomtest(up, count).pvalue * family) if count else None}
        result[band] = report
    return result


def named_target_paths(rows):
    result = {}
    for entry, exit_ in NAMED_PATHS:
        subset = [r for r in rows if abs(r["ask"] - entry / 100) <= 1e-9]
        result[f"{entry}c_to_{exit_}c"] = target_economics(subset, dict.fromkeys(range(len(subset)), exit_ - entry))["all"]
    return result


def matched_static_targets(rows, selected):
    result = {}
    for fixed in GROSS_CENTS:
        observed = defaultdict(lambda: [0., 0])
        eligible = unresolved = 0
        for i, target in selected.items():
            row = rows[i]
            if gross_target(row["ask"], fixed) is None:
                continue
            eligible += 1
            labels = row["labels"]
            adaptive_net, fixed_net = (labels.get(f"gross_net_{c}c") for c in (target, fixed))
            if adaptive_net is None or fixed_net is None:
                unresolved += 1
                continue
            bucket = observed[row["ticker"]]
            bucket[0] += adaptive_net - fixed_net
            bucket[1] += 1
        n = eligible - unresolved
        result[fixed] = {"same_opportunities": eligible, "unresolved_pairs": unresolved, "observed_pairs": n,
                         "observed_adaptive_minus_fixed_net": sum(k[0] for k in observed.values()) / n if n else None,
                         "observed_paired_delta_ci95": cluster_ci(observed)}
    return result


def plan_targets(fit, assess, names):
    """Fit early, calibrate later within fit, and never choose on assessment outcomes."""
    from sklearn.linear_model import LogisticRegression

    opens = sorted({r["open"] for r in fit})
    if not opens or not assess:
        return {"status": "INSUFFICIENT_TARGET_CALIBRATION"}
    boundary = opens[len(opens) * 2 // 3]
    early = purged(fit, boundary)
    calibration = [r for r in fit if r["open"] >= boundary]
    if min(markets_count(early), markets_count(calibration)) < MIN_MARKETS:
        return {"status": "INSUFFICIENT_TARGET_CALIBRATION"}
    check = calibration + assess
    n_cal = len(calibration)
    p_targets, net_targets, residuals = {}, {}, defaultdict(float)
    for j, (hit_name, net_name) in enumerate(zip(GROSS_HIT, GROSS_NET)):
        cents = GROSS_CENTS[j]
        hits = train_forecasts(early, check, hit_name, names)
        nets = train_forecasts(early, check, net_name, names)
        probabilities = hits.get("master_oof" if names else "quote_logistic")
        predicted_net = nets.get("master_oof" if names else "quote_ridge")
        if probabilities is None or predicted_net is None:
            continue
        resolved = [i for i, r in enumerate(calibration) if hit_name in r["labels"]]
        classes = [{calibration[i]["ticker"] for i in resolved if calibration[i]["labels"][hit_name] == event}
                   for event in (0, 1)]
        if len(set.union(*classes)) < MIN_MARKETS or min(map(len, classes)) < 5:
            continue
        p = np.clip(probabilities, 1e-6, 1 - 1e-6)
        logit = np.log(p / (1 - p)).reshape(-1, 1)
        observed = [calibration[i]["labels"][hit_name] for i in resolved]
        model = LogisticRegression(C=1.).fit(logit[resolved], observed)
        p_targets[cents] = model.predict_proba(logit[n_cal:])[:, 1]
        net_targets[cents] = predicted_net[n_cal:]
        for i, row in enumerate(calibration):
            if gross_target(row["ask"], cents) is not None:
                actual = row["labels"].get(net_name, -row["risk_bound"])
                residuals[row["ticker"]] = max(residuals[row["ticker"]], float(predicted_net[i] - actual))
    rank = math.ceil((len(residuals) + 1) * .90)
    if rank > len(residuals) or len(residuals) < MIN_MARKETS:
        return {"status": "INSUFFICIENT_TARGET_CALIBRATION"}
    margin = sorted(residuals.values())[rank - 1]
    selected = {}
    for i, row in enumerate(assess):
        qualified = [c for c in p_targets if gross_target(row["ask"], c) is not None
                     and p_targets[c][i] >= .50 and net_targets[c][i] > margin]
        if qualified:
            selected[i] = max(qualified, key=lambda c: (net_targets[c][i], -c))
    diagnostics = {}
    for cents, probabilities in p_targets.items():
        name = f"gross_hit_{cents}c"
        observed = [i for i, row in enumerate(assess) if name in row["labels"]]
        actual = np.asarray([assess[i]["labels"][name] for i in observed])
        predicted = probabilities[observed]
        diagnostics[cents] = {"observed": len(observed), "brier": float(np.mean((predicted - actual) ** 2)) if observed else None,
                              "mean_probability": float(predicted.mean()) if observed else None,
                              "hit_rate": float(actual.mean()) if observed else None}
    return {"status": "DEVELOPMENT_ONLY", "calibration_markets": len(residuals), "net_margin": margin,
            "calibrated_gross_targets_cents": list(p_targets), "selected_targets": dict(Counter(selected.values())),
            "assessment_target_calibration": diagnostics, "performance": target_economics(assess, selected),
            "matched_fixed_targets": matched_static_targets(assess, selected)}


def single_engine_comparison(fit, assessment, names):
    result = {}
    for name in names:
        available = [r for r in assessment if name in r["engines"]]
        heads = {}
        for head in ("bid", "net", "profit"):
            train = [r for r in fit if name in r["engines"] and head in r["labels"]]
            if markets_count(train) < MIN_MARKETS or not available:
                continue
            p = base(train, available, head, (name,))
            baseline = "quote_logistic" if head in BINARY else "quote_ridge"
            heads[head] = scores(available, head, {baseline: p[:, 0], f"quote_plus_{name}": p[:, 1]})
        result[name] = {"available_rows": len(available), "available_markets": markets_count(available),
                        "heads": heads}
    return result


def causal_families(fit, assessment):
    result = {}
    for family, keys in (("book", ("book",)), ("proxy_reference", ("proxy_reference",)),
                         ("book_and_proxy_reference", ("book", "proxy_reference"))):
        covered = [r for r in assessment if all(r.get(k) is not None for k in keys)]
        heads = {}
        for head in ("bid", "net", "profit"):
            train = [r for r in fit if head in r["labels"] and all(r.get(k) is not None for k in keys)]
            if markets_count(train) < MIN_MARKETS or not covered:
                continue
            y = [row["labels"][head] for row in train]
            binary = head in BINARY
            control = "quote_logistic" if binary else "quote_ridge"
            x, z = ([fields(r, ()) + [value for k in keys for value in r[k]] for r in group]
                    for group in (train, covered))
            p = {control: fit_predict(inputs(train, ()), y, inputs(covered, ()), binary, 10.),
                 family: fit_predict(x, y, z, binary, 10.)}
            bands = entry_bands([r["ask"] for r in covered])
            masks = {"all": np.ones(len(covered), dtype=bool), "30-35": bands == "30-35", "36-45": bands == "36-45"}
            heads[head] = {name: scores([r for r, yes in zip(covered, mask) if yes], head,
                                       {k: v[mask] for k, v in p.items()}) for name, mask in masks.items()}
        result[family] = {"covered_rows": len(covered), "covered_markets": markets_count(covered), "heads": heads}
    return result


def evaluate(fit, assessment, names):
    if not fit or not assessment:
        return {"status": "NO_ELIGIBLE_ROWS"}
    if set(r["ticker"] for r in fit) & set(r["ticker"] for r in assessment):
        raise ValueError("fit and assessment market identity overlap")
    fit = purged(fit, min(r["open"] for r in assessment))
    quote = {h: train_forecasts(fit, assessment, h, ()) for h in HEADS}
    known = [r for r in assessment if all(n in r["engines"] for n in names)] if names else []
    eligible_fit = [r for r in fit if all(n in r["engines"] for n in names)] if names else []
    matched = {h: train_forecasts(eligible_fit, known, h, names) for h in HEADS}
    return {"status": "DEVELOPMENT_ONLY", "fit_markets": markets_count(fit),
            "outcome_status": dict(Counter(r["status"] for r in assessment)),
            "engine_counts": {n: sum(n in r["engines"] for r in assessment) for n in names},
            "single_engine_matched": single_engine_comparison(fit, assessment, names),
            "causal_families_matched": causal_families(fit, assessment),
            "total_assessed": len(assessment), "matched_rows": len(known), "matched_markets": markets_count(known),
            "quote_heads": {h: scores(assessment, h, p) for h, p in quote.items() if p},
            "matched_heads": {h: scores(known, h, p) for h, p in matched.items() if p},
            "quote_policies": policies(assessment, quote), "matched_policies": policies(known, matched),
            "gross_target_policies": {c: target_economics(assessment, {i: c for i, r in enumerate(assessment)
                                                                     if gross_target(r["ask"], c) is not None}, fixed_grid=True)
                                      for c in GROSS_CENTS},
            "named_target_paths": named_target_paths(assessment),
            "quote_adaptive_target": plan_targets(fit, assessment, ()),
            "master_adaptive_target": plan_targets(eligible_fit, known, names) if names else None,
            "matched_exit_rules": compare_exits(assessment)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--delay", type=int, action="append", choices=DELAYS)
    for item in ("registry", "fit", "calibration", "fit-engines", "calibration-engines"):
        ap.add_argument(f"--{item}", type=Path, required=not item.endswith("engines"))
        ap.add_argument(f"--{item}-sha256", required=not item.endswith("engines"))
    a = ap.parse_args()
    try:
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(a.registry, plan.digest)["road90"]
        if spec["protocol_sha256"] != protocol_sha256():
            raise ValueError("ROAD TO 90 protocol mismatch")
        versions = spec["engine_versions"]
        if any(n not in "ABCDEFGHIJK" or len(n) != 1 or not isinstance(v, str) or not v
               or not isinstance(spec["engine_meanings"].get(n), str) or not spec["engine_meanings"][n].strip()
               for n, v in versions.items()):
            raise ValueError("invalid engine declarations")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("only released development phases in the registered gap are allowed")
        snapshots = {}
        for phase in ("fit", "calibration"):
            path, digest = getattr(a, phase + "_engines"), getattr(a, phase + "_engines_sha256")
            if bool(path) != bool(digest) or bool(path) != bool(versions):
                raise ValueError("engine declarations require both pinned phase packets")
            snapshots[phase] = index_engines(pinned_json(path, digest), plan, phase, versions) if path else {}
        results = {}
        for delay in sorted(set(a.delay or DELAYS)):
            fit, assess = [collect(phase_quotes(getattr(a, phase), getattr(a, phase + "_sha256"), plan, phase),
                                   delay, snapshots[phase]) for phase in ("fit", "calibration")]
            results[delay] = {h: evaluate(fit[h], assess[h], tuple(versions)) for h in HORIZONS}
        print(json.dumps({"registry_sha256": plan.digest, "mode": "development_only", "delays": results},
                         allow_nan=False))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
