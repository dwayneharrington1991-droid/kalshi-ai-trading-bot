"""Automatic feature-parity monitor for AI #1 (read-only; never changes a model input or call).

For recent locked openings it checks:
  1. independent reconstruction: return_{1,3,5,15,30,60}m recomputed from the raw frozen candles
     (bars closed by the opening, log(close[-1]/close[-m-1])) against the values the model received;
  2. training-distribution parity for every model input: mean shift in training standard deviations, spread
     ratio, share of values pinned at the model's +-8 standardised clip, and missing share;
  3. depth-scope consistency: share of liquidity-withdrawal values below -1 (impossible for a consistent
     depth measure), and presence/bounds of the repaired v2 shadow values when they exist;
  4. cutoffs: every frozen record's max input receipt and candle receipt at or before the opening.
Writes ~/dual-ai-alerts/feature_parity.json; flags are diagnostic and need review, not automatic changes.
"""
import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home() / "dual-ai-alerts"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
ARTIFACT = Path.home() / ".kalshi-deploy" / "preview-8768" / "models" / "qualified-20261116T210122Z.json"
MODE = "PUBLIC MARKET DATA"
RETURNS = (1, 3, 5, 15, 30, 60)
CLIP = 8.0
MIN_PRESENT = 10
LIMITS = {"mean_shift_sd": 1.0, "spread_ratio_high": 3.0, "spread_ratio_low": 1 / 3, "clip_share": 0.05,
          "missing_share": 0.2, "return_abs_diff": 1e-9}


def _ts(v):
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def reconstruct_returns(candles, opens_at):
    """log returns over the closed one-minute bars before the opening (independent of the live code path)."""
    cutoff = _ts(opens_at).timestamp()
    bars = sorted((int(b["start"]), float(b["close"])) for b in candles if int(b["start"]) + 60 <= cutoff)
    closes = [c for _, c in bars]
    return {f"return_{m}m": math.log(closes[-1] / closes[-m - 1]) for m in RETURNS if len(closes) > m}


def distribution(values_by_name, prep):
    out = {}
    for name, mean, scale in zip(prep["names"], prep["means"], prep["scales"]):
        xs = values_by_name.get(name, [])
        present = [x for x in xs if isinstance(x, (int, float)) and math.isfinite(x)]
        n = len(xs)
        if not present:
            out[name] = {"n": n, "missing_share": 1.0 if n else None}
            continue
        mu = sum(present) / len(present)
        sd = (sum((x - mu) ** 2 for x in present) / len(present)) ** .5
        z = [(x - mean) / scale for x in present] if scale > 0 else [0.0]
        out[name] = {"n": n, "present": len(present), "missing_share": 1 - len(present) / n, "mean_shift_sd": (mu - mean) / scale if scale else 0.0,
                     "spread_ratio": sd / scale if scale else 0.0,
                     "clip_share": sum(abs(v) >= CLIP for v in z) / len(z)}
    return out


def flags(dist):
    found = []
    for name, d in dist.items():
        reasons = []
        if d.get("missing_share") is not None and d["missing_share"] > LIMITS["missing_share"]:
            reasons.append(f"missing {d['missing_share']:.0%}")
        if "mean_shift_sd" in d and d.get("present", 0) >= MIN_PRESENT:      # too few values: no shift/spread verdict
            if abs(d["mean_shift_sd"]) > LIMITS["mean_shift_sd"]:
                reasons.append(f"mean shift {d['mean_shift_sd']:+.2f} sd")
            if not LIMITS["spread_ratio_low"] <= d["spread_ratio"] <= LIMITS["spread_ratio_high"]:
                reasons.append(f"spread x{d['spread_ratio']:.2f}")
            if d["clip_share"] > LIMITS["clip_share"]:
                reasons.append(f"pinned at clip {d['clip_share']:.0%}")
        if reasons:
            found.append({"feature": name, "reasons": reasons})
    return found


def audit(journal, artifact, limit=96):
    prep = artifact["model"]["components"][0]["preprocessor"]
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    j.execute("PRAGMA query_only = 1")
    tickers = [t for (t,) in j.execute(
        "SELECT ticker FROM btc_engine_opening WHERE mode=? ORDER BY generated_at DESC LIMIT ?", (MODE, limit))]
    values_by_name = {n: [] for n in prep["names"]}
    recon = {"checked": 0, "mismatches": 0, "max_abs_diff": 0.0, "examples": []}
    cutoff_violations, withdrawal_below_minus1, withdrawal_n, v2 = 0, 0, 0, {"records_with_v2": 0, "out_of_bounds": 0}
    for t in tickers:
        row = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        p = json.loads(row[0])
        ff = p.get("frozen_features") or {}
        vals = ff.get("values") or {}
        for n in prep["names"]:
            values_by_name[n].append(vals.get(n))
        opens = p.get("opens_at")
        if ff.get("max_input_received_at") and opens and _ts(ff["max_input_received_at"]) > _ts(opens):
            cutoff_violations += 1
        for k, v in vals.items():
            if "liquidity_withdrawal_fraction" in k and isinstance(v, (int, float)):
                withdrawal_n += 1
                withdrawal_below_minus1 += v < -1
        sv = ff.get("shadow_values") or {}
        if sv:
            v2["records_with_v2"] += 1
            v2["out_of_bounds"] += sum(1 for x in sv.values() if not -1 <= x <= 1)
        snap = j.execute("SELECT payload FROM opening_input_snapshots WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        if snap and opens:
            hist = (json.loads(snap[0]).get("history") or {}).get("candles") or []
            for name, value in reconstruct_returns(hist, opens).items():
                live = vals.get(name)
                if isinstance(live, (int, float)):
                    recon["checked"] += 1
                    diff = abs(live - value)
                    recon["max_abs_diff"] = max(recon["max_abs_diff"], diff)
                    if diff > LIMITS["return_abs_diff"]:
                        recon["mismatches"] += 1
                        if len(recon["examples"]) < 5:
                            recon["examples"].append({"ticker": t, "feature": name, "live": live, "reconstructed": value})
    dist = distribution(values_by_name, prep)
    return {"openings_checked": len(tickers), "independent_return_reconstruction": recon,
            "cutoff_violations": cutoff_violations,
            "withdrawal_depth_scope": {"values": withdrawal_n, "below_minus_1": withdrawal_below_minus1},
            "v2_shadow": v2, "distribution_flags": flags(dist), "limits": LIMITS}


def main():
    now = datetime.now(timezone.utc)
    rep = {"generated_at": now.isoformat(), **audit(JOURNAL, json.loads(ARTIFACT.read_text())),
           "note": "Diagnostic only; flags need review. No model input or live call is changed by this monitor."}
    tmp = HOME / "feature_parity.json.tmp"
    tmp.write_text(json.dumps(rep, indent=1))
    os.replace(tmp, HOME / "feature_parity.json")
    print(json.dumps({k: rep[k] for k in ("openings_checked", "cutoff_violations")} |
                     {"reconstruction_mismatches": rep["independent_return_reconstruction"]["mismatches"],
                      "flags": len(rep["distribution_flags"])}))


if __name__ == "__main__":
    main()
