"""Off-box MASTER v1 benchmark. Train on fit, compare on calibration, never open prospective outcomes."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from research_scalp import num
from research_sledgehammer_cohort import pinned_json, protocol_digest, registry, utc_now

# Name, prediction clock (seconds from open), label type and observation horizon.
HEADS = {
    "opening_settlement": (0, 0, "binary", 900),
    "first6_btc": (0, 0, "binary", 360),
    "minute6_settlement": (360, 367, "binary", 900),
    "minute6_btc_to_close": (360, 367, "binary", 900),
    "final5_settlement": (600, 610, "binary", 900),
    "future_bid_120": (0, 765, "bid", 120),
    "target_hit_120": (0, 765, "binary", 120),
    "adverse_excursion_120": (0, 765, "binary", 120),
    "expected_net_120": (0, 765, "net", 120),
    "deterioration_120": (0, 765, "binary", 120),
    "conditional_time_to_target_120": (0, 765, "time", 120),
}
MIN_MARKETS = 30
LOCAL_QUOTE_CLOCK = "kalshi_journal_local_observation_v1"
EXCHANGE_QUOTE_CLOCK = "exchange_event_and_receipt_v1"
LABEL_KIND = {
    "opening_settlement": "official_settlement",
    "first6_btc": "timestamped_btc_reference_pair",
    "minute6_settlement": "official_settlement",
    "minute6_btc_to_close": "timestamped_btc_reference_pair",
    "final5_settlement": "official_settlement",
    "future_bid_120": "verified_executable_bid",
    "target_hit_120": "verified_executable_path",
    "adverse_excursion_120": "verified_executable_path",
    "expected_net_120": "verified_executable_net",
    "deterioration_120": "verified_executable_path",
    "conditional_time_to_target_120": "verified_executable_time_to_target",
}


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_sledgehammer_cohort.py", "research_scalp.py")


def parse_rows(payload, plan, phase, head, versions, *, permit_prospective=False, quote_clock=EXCHANGE_QUOTE_CLOCK):
    if quote_clock not in (LOCAL_QUOTE_CLOCK, EXCHANGE_QUOTE_CLOCK):
        raise ValueError("unsupported quote clock")
    if quote_clock == LOCAL_QUOTE_CLOCK and (HEADS[head][1] == 0 or payload.get("quote_clock") != quote_clock):
        raise ValueError("local-observation evidence requires an explicitly labeled non-opening head")
    if phase not in ("fit", "calibration") and not (permit_prospective and phase == "prospective"):
        raise ValueError("MASTER development cannot access prospective labels")
    if (payload["schema"] != "master-v1-export.v1" or payload["phase"] != phase
            or payload["registry_sha256"] != plan.digest or payload["head"] != head):
        raise ValueError("MASTER cohort provenance mismatch")
    lo, hi = plan.spans[phase]
    minimum, maximum, target_type, horizon = HEADS[head]
    opens = {}
    market_by_open = {}
    used = set()
    rows = []
    counts = Counter()
    for row in payload["rows"]:
        ticker, side = row["ticker"], row["side"]
        opening, decision = num(row["opens_at"]), num(row["decision_at"])
        contract_head = target_type != "binary" or head in ("target_hit_120", "adverse_excursion_120", "deterioration_120")
        if (not isinstance(ticker, str) or not ticker.startswith("KXBTC15M-") or opening is None
                or opening % 900 or not lo <= opening < opening + 900 <= hi or decision is None
                or not minimum <= decision - opening <= maximum
                or side not in (("UP", "DOWN") if contract_head else ("UP",))):
            raise ValueError("invalid contract or decision clock")
        if (opens.setdefault(ticker, opening) != opening or market_by_open.setdefault(opening, ticker) != ticker
                or (ticker, side, decision) in used):
            raise ValueError("conflicting market identity or duplicate decision")
        used.add((ticker, side, decision))
        counts["eligible"] += 1
        ask = num(row.get("ask"), .20, .65) if contract_head else num(row.get("ask"), .0001, .9999)
        bid = num(row.get("bid"), .0001, .9999)
        quote_at = row.get("quote_at")
        proof = "quote_local_observed_at" if quote_clock == LOCAL_QUOTE_CLOCK else "quote_event_at"
        if (bid is None or ask is None or ask < bid
                or (contract_head and (num(row.get("bid_size"), 1) is None or num(row.get("ask_size"), 1) is None))
                or not _on_time(quote_at, decision, minimum == maximum == 0, 5)
                or num(row.get(proof), decision - 5, quote_at) is None):
            counts["quote_unavailable"] += 1
            continue
        values = []
        for family, version in versions.items():
            item = row["engines"].get(family, {})
            value = num(item.get("value"))
            if (item.get("version") != version or value is None
                    or not _on_time(item.get("received_at"), decision, minimum == maximum == 0, 30)):
                counts[f"engine_{family}_unavailable"] += 1
                values.append(None)
            else:
                values.append(value)
        label = row.get("label")
        if label is None:
            counts["outcome_unavailable"] += 1
        else:
            target_at = decision + horizon if contract_head else opening + horizon
            limits = {"binary": (0, 1), "bid": (0, 1), "net": (-2, 1), "time": (0, horizon)}
            outcome = num(label.get("value"), *limits[target_type])
            # The source records the full observation deadline for a path label.
            # Early target hits cannot shorten the information embargo.
            if (label.get("kind") != LABEL_KIND[head] or label.get("target_at") != target_at
                    or num(label.get("known_at"), target_at, hi) is None
                    or outcome is None or (target_type == "binary" and outcome not in (0, 1))):
                raise ValueError("invalid, mismatched or cross-phase label")
            if head == "first6_btc":
                validate_reference_pair(label, outcome, "opening", opening, "minute6", target_at)
            elif head == "minute6_btc_to_close":
                validate_reference_pair(label, outcome, "minute6", opening + 360, "close", target_at)
            if all(v is not None for v in values):
                rows.append((ticker, bid, ask, values, outcome))
    counts["common_observed_rows"] = len(rows)
    counts["common_observed_markets"] = len({row[0] for row in rows})
    return rows, counts


def validate_reference_pair(label, outcome, first, start, last, end):
    initial = num(label.get(f"{first}_price"), .0001)
    final = num(label.get(f"{last}_price"), .0001)
    if (initial is None or final is None or initial == final or outcome != (final > initial)
            or num(label.get(f"{first}_observed_at"), start - 2, start) is None
            or num(label.get(f"{last}_observed_at"), end - 2, end) is None):
        raise ValueError("invalid BTC reference pair")


def _on_time(receipt, decision, strict, max_age):
    stamp = num(receipt, decision - max_age, decision)
    return stamp is not None and (not strict or stamp < decision)


def benchmark(fit, calibration, head, versions):
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    fit_markets = {row[0] for row in fit}
    cal_markets = {row[0] for row in calibration}
    if fit_markets & cal_markets or min(len(fit_markets), len(cal_markets)) < MIN_MARKETS:
        raise ValueError("requires disjoint fit and calibration market support")
    train_quotes, cal_quotes = (np.asarray([r[1:3] for r in rows]) for rows in (fit, calibration))
    engines, cal_engines = (np.asarray([r[3] for r in rows]) for rows in (fit, calibration))
    y, truth = (np.asarray([r[4] for r in rows]) for rows in (fit, calibration))
    target = HEADS[head][2]
    if target == "binary" and len(np.unique(y)) < 2:
        raise ValueError("fit requires both classes")

    def score(p):
        p = np.asarray(p)
        out = {"mae": float(np.mean(abs(p - truth))), "mean_prediction": float(np.mean(p)),
               "mean_outcome": float(truth.mean())}
        if target == "binary":
            clipped = np.clip(p, 1e-8, 1 - 1e-8)
            out["brier"] = float(np.mean((p - truth) ** 2))
            out["log_loss"] = float(-np.mean(np.where(truth, np.log(clipped), np.log1p(-clipped))))
        return out

    metrics = {"fit_mean": score(np.full(len(truth), y.mean()))}
    if target == "bid" or (target == "binary" and head.endswith("settlement")):
        metrics["decision_bid"] = score(cal_quotes[:, 0])
        metrics["decision_midpoint"] = score(cal_quotes.mean(axis=1))
    for i, name in enumerate(("price_only", "stack", "price_interaction", *(f"without_{v}" for v in versions))):
        xs = []
        for quotes, features in ((train_quotes, engines), (cal_quotes, cal_engines)):
            mid = quotes.mean(axis=1, keepdims=True)
            z = np.column_stack((mid, quotes[:, 1] - quotes[:, 0]))
            if i == 1:
                z = np.column_stack((z, features))
            elif i == 2:
                z = np.column_stack((z, features, features * (mid - .5)))
            elif i > 2:
                z = np.column_stack((z, np.delete(features, i - 3, axis=1)))
            xs.append(z)
        estimator = LogisticRegression() if target == "binary" else Ridge()
        model = make_pipeline(StandardScaler(), estimator).fit(xs[0], y)
        prediction = model.predict_proba(xs[1])[:, 1] if target == "binary" else model.predict(xs[1])
        if target == "bid":
            prediction = np.clip(prediction, 0, 1)
        if not np.isfinite(prediction).all():
            raise ValueError("nonfinite benchmark forecast")
        metrics[name] = score(prediction)
    return metrics


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    ap.add_argument("--head", choices=HEADS, required=True)
    for phase in ("fit", "calibration"):
        ap.add_argument(f"--{phase}", type=Path, required=True)
        ap.add_argument(f"--{phase}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        declaration = pinned_json(args.registry, plan.digest).get("master_v1")
        if not declaration or declaration["protocol_sha256"] != protocol_sha256():
            raise ValueError("MASTER v1 requires a separately registered exact protocol")
        versions = declaration["versions_by_head"][args.head]
        if not versions or any(k not in "ABCDEFGHIJK" or len(k) != 1 or not isinstance(v, str) or not v
                               for k, v in versions.items()):
            raise ValueError("invalid master engine/version declaration")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("use mature development cohorts before the prospective opening")
        data = [parse_rows(pinned_json(getattr(args, phase), getattr(args, phase + "_sha256")), plan, phase, args.head, versions, quote_clock=declaration.get("quote_clock", EXCHANGE_QUOTE_CLOCK))
                for phase in ("fit", "calibration")]
        scores = benchmark(data[0][0], data[1][0], args.head, versions)
        print(json.dumps({"status": "CALIBRATION_DIAGNOSTIC_ONLY", "head": args.head,
                          "fit": data[0][1], "calibration": data[1][1], "scores": scores},
                         allow_nan=False))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
