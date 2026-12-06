"""FX2 prospective shadow test (research only; no live call changes): AI #1 as recorded vs AI #1 with the four
`micro_*_liquidity_withdrawal_fraction` inputs REPLACED by the repaired v2 values frozen in the same opening record
(frozen_features.shadow_values; consistent multi-level depth, bounded). FX1 (neutralised inputs) is unchanged.

Why: in live inputs those fractions are computed as 1 - depth_now/depth_start where a source's depth can switch
between a top-of-book aggregate and a 20-level sum inside a window (advanced_flow), so 31-34% of live values are
below -1 (min -230,376) against a training scale of ~0.4. Retrospectively (Nov 22-29, same markets, nothing
fitted) neutralising them moved Brier 0.2487 -> 0.2474. FX1 tests that on markets opening from its start only.

Both probabilities are recomputed from each market's immutable frozen opening record with the production
artifact; the recomputed AI #1 must equal the recorded one (checked). Writes ~/dual-ai-alerts/fx2_status.json.
"""
import json
import math
import os
import random
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from src.signals_display import opening_models  # noqa: E402

SPEC = json.loads((HERE.parent / "research_artifacts" / "fx2" / "spec.json").read_text())
HOME = Path.home() / "dual-ai-alerts"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
ARTIFACT = Path.home() / ".kalshi-deploy" / "preview-8768" / "models" / "qualified-20261116T210122Z.json"
MODE = "PUBLIC MARKET DATA"
START = datetime.fromisoformat(SPEC["prospective_start"].replace("Z", "+00:00")).isoformat()
INPUTS = SPEC["neutralised_inputs"]


def repaired_values(values, shadow):
    """Replace each v1 withdrawal input with its v2 value; None if any v2 value is missing (market excluded)."""
    out = dict(values)
    for name in INPUTS:
        v2 = (shadow or {}).get(name + "_v2")
        if type(v2) not in (int, float) or not math.isfinite(v2):
            return None
        out[name] = float(v2)
    return out


def metrics(ps, ys, threshold=0.55):
    n = len(ys)
    calls = [(p, y) for p, y in zip(ps, ys) if p >= threshold or p <= 1 - threshold]
    right = sum(1 for p, y in calls if (p >= .5) == (y == 1))
    return {"n": n, "brier": sum((p - y) ** 2 for p, y in zip(ps, ys)) / n if n else None,
            "calls": len(calls), "right": right, "accuracy": right / len(calls) if calls else None,
            "coverage": len(calls) / n if n else None,
            "up_calls": sum(1 for p, _ in calls if p >= threshold), "down_calls": sum(1 for p, _ in calls if p <= 1 - threshold)}


def paired_ci(a, b, ys, reps=2000, seed=7):
    """95% bootstrap CI of mean Brier(b) - Brier(a)."""
    d = [(pb - y) ** 2 - (pa - y) ** 2 for pa, pb, y in zip(a, b, ys)]
    if len(d) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(reps))
    return [means[int(.025 * reps)], means[int(.975 * reps) - 1]]


def score(alerts, journal, artifact):
    model = artifact["model"]
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    j.execute("PRAGMA query_only = 1")
    out = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    actual, fixed, ys, mismatches, missing = [], [], [], 0, 0
    for t, live_up in a.execute("SELECT ticker, live_up FROM openings WHERE kind='READY' AND opens_at>=? "
                                "ORDER BY opens_at", (START,)):
        if t not in out:
            continue
        r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        if not r:
            missing += 1
            continue
        p = json.loads(r[0])
        frozen = p.get("frozen_features") or {}
        values = frozen.get("values") or {}
        base = p.get("baseline_probability_up")
        repaired = repaired_values(values, frozen.get("shadow_values"))
        if repaired is None:
            missing += 1                        # no repaired v2 value frozen for this market
            continue
        try:
            pa = opening_models.predict(model, values, baseline_probability=base)
            pb = opening_models.predict(model, repaired, baseline_probability=base)
        except (ValueError, TypeError, KeyError):
            missing += 1
            continue
        if not isinstance(live_up, (int, float)) or abs(pa - live_up) > 1e-9:
            mismatches += 1                     # recomputation must reproduce the recorded call exactly
            continue
        actual.append(pa); fixed.append(pb); ys.append(1 if out[t] == "UP" else 0)
    ci = paired_ci(actual, fixed, ys)
    n = len(ys)
    return {"settled_scored": n, "reproduction_mismatches": mismatches, "unavailable": missing,
            "ai1_recorded": metrics(actual, ys), "ai1_withdrawal_v2": metrics(fixed, ys),
            "brier_v2_minus_recorded_ci95": ci,
            "shows_value": bool(n >= SPEC["min_markets"] and ci and ci[1] < 0)}


def main():
    now = datetime.now(timezone.utc)
    res = score(HOME / "sent.sqlite3", JOURNAL, json.loads(ARTIFACT.read_text()))
    status = {"generated_at": now.isoformat(), "test": SPEC["name"], "prospective_start": START, **res,
              "status": "COLLECTING DATA" if res["settled_scored"] < SPEC["min_markets"] else "DECISION AVAILABLE",
              "note": "Research only. No live call changes; promotion of any fix needs explicit approval."}
    tmp = HOME / "fx2_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, HOME / "fx2_status.json")
    print(json.dumps({k: status[k] for k in ("settled_scored", "reproduction_mismatches", "status")}))


if __name__ == "__main__":
    main()
