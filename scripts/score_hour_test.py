"""Score the frozen next-hour test (research_artifacts/hznp/frozen_candidate.json) on the extracted markets."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_horizon_predictors as hp  # noqa: E402

LO, HI = "2026-12-01T21:45:00+00:00", "2026-12-01T22:45:00+00:00"


def factors(ss, rule, t):
    g = {}
    for s in ss:
        p = hp.predict(s, rule, t)
        if p == "WAIT":
            continue
        for h, a in s["labels"].items():
            if a is None:
                continue
            ok = p == a
            d = s["deltas"].get(120)
            for key, lab in (("minute", "0-5" if s["d"] < 300 else "5-10" if s["d"] < 600 else "10-15"),
                             ("bid_level", "<25c" if s["bid"] < .25 else "25-75c" if s["bid"] <= .75 else ">75c"),
                             ("move120", "n/a" if d is None else "<5c" if abs(d) < .05 else "5-12c" if abs(d) < .12 else ">=12c"),
                             ("actual_flat", str(a == "FLAT"))):
                x = g.setdefault(key, {}).setdefault(lab, [0, 0])
                x[0] += ok
                x[1] += 1
    return {k: {lab: f"{c}/{n}={c / n:.2f}" for lab, (c, n) in v.items()} for k, v in g.items()}


def main(paths):
    ss = hp.samples(paths, LO, HI)
    out = {"markets": sorted({s["ticker"] for s in ss}),
           "MOM30_installed_rule_replay": hp.score(ss, "MOM30"),
           "MOM120_12c_frozen_candidate": hp.score(ss, "MOM120", 0.12),
           "factors_MOM30": factors(ss, "MOM30", 0.0),
           "factors_MOM120_12c": factors(ss, "MOM120", 0.12)}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
