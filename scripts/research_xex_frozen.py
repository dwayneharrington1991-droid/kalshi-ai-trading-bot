"""Frozen prospective evaluator for XEX-TOX and XEX-CHART2 (research; ONE look at the end of each test).

Applies a frozen parameter file AS-IS (no refit) to the first N complete markets opening at/after the test start,
with the research_xex feature code. Primary: net per BUY call at the frozen horizon after both fees, human delay 5 s
and 10 s, entry at an ask <= the decision ask with size >= 1 (missed entry = $0, still counted), exit at the first
executable bid at decision + delay + horizon. Decision: SUPPORTED only if the market-clustered 95% bootstrap CI
lower bound of net per call > 0 at BOTH delays.

Market inclusion: Kalshi capture present (>= 100 rows) and Coinbase book coverage >= 95% of the market's seconds;
excluded markets and their gaps are listed, never filled.

Use --dry-run-before <iso> to reproduce the DEVELOPMENT evidence on pre-freeze data (pipeline check only; it must
not be run on prospective markets before the sample is complete).
"""
import argparse
import bisect
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_xex as rx  # noqa: E402
import scalp_opportunity as so  # noqa: E402

TESTS = {
    "XEX-TOX": {"model": "research_artifacts/hznp/xex_tox_model.json", "start": "2026-12-02T03:30:00+00:00",
                "floor": None,
                "sha256": "02df9a18552e58034861bd98f2f6b1a927bc04f41f16fc872ddb1e5e330630fd"},
    "XEX-CHART2": {"model": "research_artifacts/hznp/xex_chart2_model.json", "start": "2026-12-02T16:30:00+00:00",
                   "floor": 0.70,
                   "sha256": "22f6b5a2ad74986f5f093402a5fe9da7c653df255bf9e9f3c203df82a7a88038"},
}


def load_frozen_model(path, expected_sha):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(f"Frozen model digest mismatch: expected {expected_sha}, got {actual_sha}")
    return raw, json.loads(raw)


def coverage(mid, t0, t1):
    lo, hi = bisect.bisect_left(mid.t, t0), bisect.bisect_right(mid.t, t1)
    secs = {int(t) for t in mid.t[lo:hi]}
    return len(secs) / max(1, int(t1 - t0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", choices=sorted(TESTS), required=True)
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--markets", type=int, default=100)
    ap.add_argument("--dry-run-before", help="development check: use markets opening before this time instead")
    ap.add_argument("--dry-run-after", default="2026-12-02T00:00:00+00:00")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    spec = TESTS[a.test]
    root = Path(__file__).resolve().parents[1]
    raw, model = load_frozen_model(root / spec["model"], spec["sha256"])
    floor = spec["floor"] if spec["floor"] is not None else 0.5 + model["call_threshold"]
    h = model["horizon_s"]
    books = rx.load_books(a.books)
    ss = rx.build(a.kalshi, books, rx.load_cross(a.cross))
    mid = books[("coinbase", "mid")]
    by_m = {}
    for s in ss:
        by_m.setdefault((s["opens"], s["ticker"]), []).append(s)
    if a.dry_run_before:
        keys = sorted(k for k in by_m if a.dry_run_after <= k[0] < a.dry_run_before)
        mode = f"DEVELOPMENT DRY RUN {a.dry_run_after}..{a.dry_run_before} (not the prospective result)"
    else:
        keys = sorted(k for k in by_m if k[0] >= spec["start"])
        mode = "PROSPECTIVE"
    used, excluded = [], []
    for k in keys:
        t0 = rx.sc.epoch(k[0])
        cov = coverage(mid, t0, t0 + 900)
        if cov < 0.95:
            excluded.append({"market": k[1], "coinbase_coverage": round(cov, 3)})
            continue
        used.append(k)
        if len(used) >= a.markets:
            break
    rep = {"test": a.test, "mode": mode, "model_sha256_lf": hashlib.sha256(raw).hexdigest(), "floor": floor,
           "horizon_s": h, "markets_used": len(used), "markets_required": a.markets,
           "complete": len(used) >= a.markets, "excluded": excluded}
    calls, calls_all = [], []
    for k in used:
        for s in by_m[k]:
            p = so.predict(model, s["f"])
            if not (p >= floor if spec["floor"] is not None else p > floor):
                continue
            calls_all.append((k[1], p, s))
            if s["d"] <= 900 - h - so.DELAY_S - 10:          # same rule as the live scanner: >= h + 15 s must remain
                calls.append((k[1], p, s))
    # STRICT reading of the ORIGINAL freeze text (no post-freeze clarification): every call at any decision time;
    # if there is no executable bid at decision + delay + horizon (including a horizon past the close) the call is a
    # total loss of the entry. The final decision requires BOTH the strict and the clarified readings to pass, so the
    # clarifications (written after interim live-shadow results had been viewed) can only make SUPPORTED harder.
    strict = {}
    for L in (5, 10):
        pm = {}
        for tk, p, s in calls_all:
            e = s["econ"].get(L)
            net = 0.0 if e is None else (e[h] if e.get(h) is not None else -e["paid"] - rx.sc.fee(e["paid"], 1, e["fm"]))
            x = pm.setdefault(tk, [0.0, 0])
            x[0] += net
            x[1] += 1
        n = sum(v[1] for v in pm.values())
        strict[str(L)] = {"calls": n, "net_per_call": round(sum(v[0] for v in pm.values()) / n, 4) if n else None,
                          "ci95_markets": rx.cluster_ci(pm)}
    rep["strict_original_reading"] = strict
    res = {}
    for L in (5, 10):
        # No executable bid at the horizon (clarified 2026-12-02 ~18:45Z, before any prospective look, on development
        # data only): PRIMARY exits at the first LATER executable bid before the close, else at settlement value
        # (research_xex.late_exit); an unknown outcome is scored as a total loss. Secondary excludes those calls.
        pm, pm_ex, no_bid = {}, {}, 0
        for tk, p, s in calls:
            e = s["econ"].get(L)
            if e is None:
                net = 0.0                                   # missed entry: $0, still a call
            elif e.get(h) is None:
                no_bid += 1
                alt = e.get(f"alt{h}")
                net = alt if alt is not None else -e["paid"] - rx.sc.fee(e["paid"], 1, e["fm"])
            else:
                net = e[h]
            for book in ((pm,) if e is not None and e.get(h) is None else (pm, pm_ex)):
                x = book.setdefault(tk, [0.0, 0])
                x[0] += net
                x[1] += 1
        n, n_ex = sum(v[1] for v in pm.values()), sum(v[1] for v in pm_ex.values())
        res[str(L)] = {"calls": n, "no_bid_at_horizon_later_bid_or_settlement": no_bid,
                       "net_per_call": round(sum(v[0] for v in pm.values()) / n, 4) if n else None,
                       "net_total": round(sum(v[0] for v in pm.values()), 2), "ci95_markets": rx.cluster_ci(pm),
                       "secondary_excluding_no_bid": {
                           "calls": n_ex, "net_per_call": round(sum(v[0] for v in pm_ex.values()) / n_ex, 4) if n_ex else None,
                           "ci95_markets": rx.cluster_ci(pm_ex)}}
    lab = [(p, s["labels"].get(h)) for _, p, s in calls if s["labels"].get(h) in ("UP", "DOWN", "FLAT")]
    rep["secondary"] = {"calls": len(calls), "markets_with_calls": len({c[0] for c in calls}),
                        "bid_rose_share": round(sum(l == "UP" for _, l in lab) / len(lab), 3) if lab else None,
                        "mean_p": round(sum(p for p, _ in lab) / len(lab), 3) if lab else None}
    rep["primary"] = res
    ok_clar = all(res[L]["ci95_markets"] and res[L]["ci95_markets"][0] > 0 for L in ("5", "10"))
    ok_strict = all(strict[L]["ci95_markets"] and strict[L]["ci95_markets"][0] > 0 for L in ("5", "10"))
    rep["decision_components"] = {"clarified": ok_clar, "strict_original": ok_strict}
    ok = ok_clar and ok_strict
    rep["decision"] = ("INCOMPLETE — do not interpret" if not rep["complete"] and not a.dry_run_before
                       else ("SUPPORTED" if ok else "NOT SUPPORTED") + ("" if not a.dry_run_before else " (dry run)"))
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: rep[k] for k in ("test", "mode", "markets_used", "decision", "decision_components",
                                           "primary", "strict_original_reading", "secondary")},
                     indent=1))


if __name__ == "__main__":
    main()
