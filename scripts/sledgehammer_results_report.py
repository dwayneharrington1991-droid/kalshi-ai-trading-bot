"""Dec 11 results package: render the registered r3 prospective evaluation (desktop results/summary.json) as a report.

Reads ONLY what the registered evaluators produced. Every metric the r3 protocol does not measure is stated as
"not measured by r3", never estimated. The 85% objective is reported as established only when the registered
lower 95% bound of profitable-call fraction reaches 0.85 AND the lower 95% bound of net after-fee expectancy is
positive; otherwise it is reported as not established. Nothing here promotes a model or enables an alert.
"""
import argparse
import json
from pathlib import Path

DELAYS = (3, 5, 10, 15)
TARGET = 0.85


def _pct(x, digits=1):
    return "n/a" if x is None else f"{100 * x:.{digits}f}%"


def _c(x):
    return "n/a" if x is None else f"{100 * x:+.2f}c"


def _ci(ci, fmt):
    return "n/a (fewer than 5 markets)" if not ci else f"[{fmt(ci[0])}, {fmt(ci[1])}]"


def _job_table(jobs):
    rows = ["| Job | Status |", "|---|---|"]
    for name in sorted(jobs):
        rows.append(f"| {name} | {jobs[name].get('status')} |")
    return rows


def scalp_section(name, econ):
    """Economics block from research_lower_price_scalps.economics (exit confirmation study)."""
    if not econ or not econ.get("selected"):
        return [f"- **{name}**: no verified selected calls."], None
    bounds = econ.get("profitable_fraction_bounds") or [None, None]
    hit = (econ["verified_hits"] / econ["verified_target_labels"]) if econ.get("verified_target_labels") else None
    out = [f"- **{name}**: {econ['selected']} calls in {econ['markets']} markets "
           f"(coverage {_pct(econ.get('coverage'))} of {econ['eligible']} eligible opportunities)",
           f"  - profitable-call fraction: {_pct(bounds[0])} (all unresolved counted as losses) to {_pct(bounds[1])}"
           f" (unresolved counted as wins); lower-bound 95% CI {_ci(econ.get('profit_fraction_lower_bound_ci95'), _pct)}",
           f"  - net after fees per call (conservative): {_c(econ.get('lower_net_per_call'))}, 95% CI "
           f"{_ci(econ.get('lower_net_ci95'), _c)}; per eligible opportunity {_c(econ.get('lower_net_per_eligible'))}",
           f"  - average win {_c(econ.get('average_win'))}, average loss {_c(econ.get('average_loss'))}, "
           f"max drawdown (conservative path) {_c(econ.get('max_drawdown_lower_path'))}",
           f"  - target hit: {_pct(hit)} of {econ.get('verified_target_labels', 0)} verified target labels; "
           f"median time to target {econ.get('median_seconds_given_hit')} s; unresolved P&L {econ.get('pnl_unresolved')}"]
    verdict = {"lower_frac_ci": (econ.get("profit_fraction_lower_bound_ci95") or [None])[0],
               "net_ci_low": (econ.get("lower_net_ci95") or [None])[0], "coverage": econ.get("coverage"),
               "point": bounds[0]}
    return out, verdict


def bid_section(tag, delay, res):
    if not res:
        return [f"- {tag} d{delay}s: no validated result"]
    out = []
    if tag == "bid":
        for h, sc in sorted((res.get("horizons") or {}).items(), key=lambda kv: int(kv[0])):
            if sc.get("status") != "SCORED":
                out.append(f"- bid d{delay}s h{h}s: {sc.get('status')} ({sc.get('opportunities', 0)} opportunities)")
                continue
            b = sc.get("baselines", {})
            out.append(f"- bid d{delay}s h{h}s: median-forecast MAE {_c(sc['median_mae'])} vs bid persistence "
                       f"{_c(b.get('bid_persistence', {}).get('mae'))} (paired 95% CI of difference "
                       f"{_ci(b.get('bid_persistence', {}).get('paired95'), _c)}) and midpoint "
                       f"{_c(b.get('current_midpoint', {}).get('mae'))}; calibrated interval coverage "
                       f"{_pct(sc.get('calibrated_interval', {}).get('observed_row_coverage'))}; "
                       f"{sc['observations']} observations in {sc['observed_markets']} markets")
    else:
        cond = (res.get("conditional") or {}).get("horizons", {})
        for h, sc in sorted(cond.items(), key=lambda kv: int(kv[0])):
            if not sc.get("observations"):
                continue
            out.append(f"- joint d{delay}s h{h}s: MAE {_c(sc['median_mae'])} vs persistence {_c(sc['persistence_mae'])}"
                       f" / midpoint {_c(sc['midpoint_mae'])}; interval coverage {_pct(sc['coverage'])}; "
                       f"{sc['observations']} observations")
        for policy, e in (res.get("entry") or {}).items():
            c = e.get("counts", {})
            decided = c.get("profitable", 0) + c.get("not_profitable", 0)
            out.append(f"- joint d{delay}s entry policy {policy}: {e.get('selected')}/{e.get('opportunities')} selected, "
                       f"profitable {c.get('profitable', 0)}/{decided} observed exits, conservative net per "
                       f"opportunity {_c(e.get('net_lower_bound_per_opportunity'))}, max drawdown "
                       f"{_c(e.get('max_drawdown_on_conservative_path'))}")
    return out


def render(summary):
    res, jobs = summary.get("results", {}), summary.get("jobs", {})
    done = sum(1 for n, j in jobs.items() if n.startswith("eval-") and j.get("status") == "DONE")
    total = sum(1 for n in jobs if n.startswith("eval-"))
    lines = ["# SLEDGEHAMMER r3 registered prospective results", "",
             f"Registry `{summary.get('registry_sha256')}` · generated {summary.get('generated_at')} · "
             f"validated evaluations {done}/{total}", "",
             "Prospective window 2026-12-10 10:00Z - 2026-12-11 14:00Z. Shadow-only research: no model is promoted, "
             "no alert is enabled, no order is placed.", "", "## Profitable scalps (exit study, 20-40c band, 120 s)"]
    verdicts = []
    exit_res = res.get("exit-confirmation") or {}
    for d in DELAYS:
        block = (exit_res.get("delays") or {}).get(str(d)) or (exit_res.get("delays") or {}).get(d) or {}
        for variant in ("baseline", "midpoint_confirmed"):
            text, verdict = scalp_section(f"reaction delay {d}s · {variant}", block.get(variant))
            lines += text
            if verdict:
                verdicts.append((d, variant, verdict))
        if block.get("paired_verified_delta95") is not None:
            lines.append(f"  - midpoint confirmation minus baseline, paired 95% CI: "
                         f"{_ci(block.get('paired_verified_delta95'), _c)}")
    lines += ["", "## Executable future bid forecasts"]
    for tag in ("bid", "joint"):
        for d in DELAYS:
            lines += bid_section(tag, d, res.get(f"{tag}-d{d}"))
    lines += ["", "## Not measured by r3 (stated, not estimated)",
              "- Directional (UP/DOWN settlement) accuracy: not part of r3; the production opening model's own record "
              "is in the 8768 learning status (journal readiness).",
              "- Engine-specific predictive contribution: not part of r3; this is the separately proposed MASTER v1 "
              "study (fit from 2026-12-14 04:00Z, prospective ends 2026-12-17 18:00Z).",
              "- Engine C (sequence model): calibration diagnostic only in r3 (no prospective test).", "",
              "## Progress toward 85% profitable-scalp accuracy"]
    established = [v for v in verdicts if (v[2]["lower_frac_ci"] or 0) >= TARGET and (v[2]["net_ci_low"] or -1) > 0]
    best = max(verdicts, key=lambda v: v[2]["point"] or 0, default=None)
    if established:
        lines.append("- Registered evidence meets the pre-stated rule (lower 95% bound of profitable fraction >= 85% and "
                     "lower 95% bound of net expectancy > 0) for: "
                     + ", ".join(f"delay {d}s {v}" for d, v, _ in established)
                     + ". One cohort; requires independent replication before any promotion.")
    else:
        lines.append("- **85% is NOT established** by this registered prospective cohort.")
    if best:
        d, v, b = best
        lines.append(f"- Best observed: delay {d}s {v}: profitable fraction (conservative) {_pct(b['point'])}, "
                     f"lower 95% bound {_pct(b['lower_frac_ci'])}, net CI low {_c(b['net_ci_low'])}, "
                     f"coverage {_pct(b['coverage'])}.")
    lines += ["", "## Data completeness and job states", *_job_table(jobs), "",
              "## Remaining weaknesses",
              "- One 28 h prospective cohort; results are cluster-correlated within markets (CIs resample markets).",
              "- Unresolved exits are bounded, not imputed; wide bounds mean missing executable evidence.",
              "- Reaction delays are simulated manual delays; displayed sizes are top-of-book only."]
    return "\n".join(lines) + "\n", ("ESTABLISHED (one cohort)" if established else "NOT established"), done, total


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("summary", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    text, verdict, done, total = render(summary)
    out = args.out or args.summary.with_name("REPORT.md")
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out)
    print(json.dumps({"report": str(out), "eighty_five": verdict, "validated": f"{done}/{total}"}))


if __name__ == "__main__":
    main()
