"""Offline feature, identity and clock checks for an unsealed shadow/replay pair."""
import argparse
import json
import math
from pathlib import Path

from research_master_coordination import guard_cohort
from research_road90 import HORIZONS
from research_scalp_execution_audit import ARRIVAL_WINDOW, DELAYS, MAX_AGE
from research_sledgehammer_cohort import pinned_json, registry, utc_now


def finite(value, lo=-math.inf, hi=math.inf):
    return type(value) in (float, int) and math.isfinite(value) and lo <= value <= hi


def is_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def records(packet, source, plan, spec):
    if (packet["schema"] != "road90-shadow-parity.v1" or packet["registry_sha256"] != plan.digest
            or packet["phase"] != "calibration" or packet["source"] != source):
        raise ValueError("shadow packet provenance mismatch")
    lo, hi = plan.spans["calibration"]
    known = {}
    markets = {}
    by_open = {}
    for r in packet["rows"]:
        ticker, opened, decision, horizon, side, target = (r[name] for name in
            ("ticker", "open", "decision", "horizon", "side", "target"))
        key = ticker, decision, horizon, side, target
        if (not isinstance(ticker, str) or not ticker.startswith("KXBTC15M-")
                or not finite(opened, lo, hi - 900) or opened % 900 or not finite(decision, opened, opened + 899)
                or decision - opened not in spec["decision_offsets"] or horizon not in HORIZONS
                or side not in {"UP", "DOWN"} or not finite(target, .01, .99)
                or decision + horizon + spec["delay"] + ARRIVAL_WINDOW >= opened + 900
                or markets.setdefault(ticker, opened) != opened or by_open.setdefault(opened, ticker) != ticker):
            raise ValueError("invalid market, decision or exit clock")
        if key in known:
            raise ValueError("duplicate shadow forecast identity")
        if (r["model_sha256"] != spec["model_sha256"] or r["feature_protocol_sha256"] != spec["feature_protocol_sha256"]
                or r["delay"] != spec["delay"]):
            raise ValueError("shadow model, feature or delay version mismatch")
        if (not finite(r["published"], decision, decision + 2) or
                not finite(r["latest_feature_receipt"], opened, decision) or
                not finite(r["quote_receipt"], decision - MAX_AGE, decision)):
            raise ValueError("late publication, future inputs or stale executable quote")
        ask, bid = r["ask"], r["bid"]
        if (not finite(ask, .01, .70) or not finite(bid, .01, ask) or target <= ask
                or not finite(r["ask_size"], 1.) or not finite(r["bid_size"], 1.)):
            raise ValueError("invalid executable quote or target")
        features = r["features"]
        if (set(features) != set(spec["feature_names"]) or not all(isinstance(v, bool) or finite(v) for v in features.values())
                or not finite(r["target_probability"], 0, 1) or not finite(r["expected_net"], -2, 1)):
            raise ValueError("invalid feature vector or model output")
        known[key] = (r["latest_feature_receipt"], r["quote_receipt"], bid, ask, r["bid_size"], r["ask_size"],
                      features, r["target_probability"], r["expected_net"])
    return known


def audit(shadow, replay, plan, spec):
    if (not is_digest(spec["model_sha256"]) or not is_digest(spec["feature_protocol_sha256"])
            or spec["delay"] not in DELAYS or not spec["feature_names"] or not spec["decision_offsets"]
            or len(set(spec["feature_names"])) != len(spec["feature_names"])):
        raise ValueError("missing registered parity identity")
    actual, expected = records(shadow, "shadow", plan, spec), records(replay, "replay", plan, spec)
    if not actual or actual.keys() != expected.keys():
        raise ValueError("nonempty one-to-one shadow and replay rows are required")
    for key, row in actual.items():
        offline = expected[key]
        feats, known_feats = row[6], offline[6]
        if row[:6] != offline[:6] or any(type(feats[k]) is not type(known_feats[k]) and
                                      (isinstance(feats[k], bool) or isinstance(known_feats[k], bool))
                                      for k in feats) or feats != known_feats:
            raise ValueError("training/replay feature or executable quote mismatch")
        if any(abs(a - b) > 1e-9 for a, b in zip(row[7:], offline[7:])):
            raise ValueError("shadow and replay prediction mismatch")
    return {"status": "OFFLINE_PACKET_PARITY", "predictions": len(actual),
            "markets": len({key[0] for key in actual}), "model_sha256": spec["model_sha256"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for kind in ("registry", "shadow", "replay"):
        p.add_argument(f"--{kind}", type=Path, required=True)
        p.add_argument(f"--{kind}-sha256", required=True)
    a = p.parse_args()
    try:
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("audit only released development calibration packets")
        spec = pinned_json(a.registry, plan.digest)["road90_shadow_parity"]
        output = audit(pinned_json(a.shadow, a.shadow_sha256), pinned_json(a.replay, a.replay_sha256), plan, spec)
        print(json.dumps(output, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
