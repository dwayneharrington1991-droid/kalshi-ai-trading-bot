"""EXIT-R: which exit method manages a manual Kalshi scalp best after fees and human delay? (research only)

Entries (1 contract, independent scenarios):
  E_MOM  buy the side whose executable bid rose >= 12c over the last 120 s (frozen HZN-P candidate), 30 s grid,
         one entry per market per 60 s
  E_CTL  control: every 60 s, alternating sides
Entry: first fresh ask at/after decision + L that is <= the decision ask with size >= 1 (else MISSED, $0).
Exit families (trigger on each fresh executable bid; execution at the first executable bid at/after trigger + L;
none before close -> settlement):
  FIXED(T,S,H)   target T / stop S net, max hold H
  TRAIL(A,G,S,H) after net >= A, exit when net falls G below its peak; stop S; hold H
  MDECAY(P,S,H)  when in profit and the side's 30 s bid momentum is <= 0 for P consecutive seconds (hysteresis); stop S
  TIME(H)        exit at H
  SETTLE         hold to settlement
Metrics: net per signal (missed = $0), net per trade, win rate, max drawdown, average profit given back (peak
executable net before the exit minus realized), premature exits (a later executable net within the hold window was
>= realized + 3c), exit slippage (trigger net minus delayed realized net).
Selection on DEV-TRAIN at L = 5 s per family; reported on DEV-VALIDATION and FRESH. SCALP1 TEST is refused.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
from research_scalp3_tpx import markets, TEST_START, _boot  # noqa: E402

DELAYS = (3.0, 5.0, 10.0, 15.0)
POL = ([("FIXED", T, S, H) for T in (.02, .03, .05, .08) for S in (.05, .10, .20) for H in (120, 300)]
       + [("TRAIL", A, G, S, 300) for A in (.02, .03, .05) for G in (.01, .02, .03) for S in (.10, .20)]
       + [("MDECAY", P, S, 300) for P in (0, 10, 20) for S in (.10, .20)]
       + [("TIME", None, None, H) for H in (60, 120, 180, 300)] + [("SETTLE", None, None, None)])


def entries(m, rows, times, kind):
    out, last, d, flip = [], -1e9, 30.0, 0
    while d <= 840:
        i = sc.last_at_or_before(times, d)
        if i >= 0 and sc.fresh(rows[i]) and d - last >= 60:
            pick = None
            if kind == "E_MOM":
                j = sc.last_at_or_before(times, d - 120)
                if j >= 0 and d - 120 - times[j] <= 4:
                    for side in sc.SIDES:
                        b, b0 = rows[i][sc.SIDES[side][2]], rows[j][sc.SIDES[side][2]]
                        if b is not None and b0 is not None and b - b0 >= .12 - 1e-9:
                            pick = side
            else:
                pick = ("UP", "DOWN")[flip % 2]
                flip += 1
            if pick and rows[i][sc.SIDES[pick][0]] is not None:
                out.append((d, pick, rows[i][sc.SIDES[pick][0]]))
                last = d
        d += 30.0
    return out


def mom30(rows, times, t, side):
    i, j = sc.last_at_or_before(times, t), sc.last_at_or_before(times, t - 30)
    if i < 0 or j < 0 or t - 30 - times[j] > 4:
        return None
    a, b = rows[i][sc.SIDES[side][2]], rows[j][sc.SIDES[side][2]]
    return None if a is None or b is None else a - b


def simulate(m, rows, times, d, side, ask_sig, L):
    ak, asz, bk, bsz = sc.SIDES[side]
    fm = m["fee_multiplier"] if m["fee_multiplier"] is not None else 1.0
    k = sc.first_fresh_from(rows, times, d + L, d + L + sc.FILL_WINDOW_S,
                            lambda r: r[ak] is not None and r[asz] is not None)
    if k is None or rows[k][ak] > ask_sig + 1e-9 or rows[k][asz] < 1 or not 0 < rows[k][ak] < 1:
        return None
    a, tf = rows[k][ak], times[k]
    settle = sc.settle_net(m["outcome"], side, a, fm)
    path = [(times[j], sc.exit_net(rows[j][bk], a, fm)) for j in range(k + 1, len(rows))
            if times[j] < 899 and sc.fresh(rows[j]) and rows[j][bk] is not None and (rows[j][bsz] or 0) >= 1]

    def execute(tt):
        j = sc.first_fresh_from(rows, times, tt + L, 899.0,
                                lambda r: r[bk] is not None and r[bsz] is not None and r[bsz] >= 1)
        return (settle, None) if j is None else (sc.exit_net(rows[j][bk], a, fm), times[j])

    res = {}
    for pol in POL:
        kind, H = pol[0], pol[-1]
        p1 = pol[1]
        p2 = pol[2]
        stop = {"FIXED": pol[2], "TRAIL": pol[3] if len(pol) > 4 else None, "MDECAY": pol[2]}.get(kind)
        if kind == "SETTLE":
            res[pol] = (settle, max((v for _, v in path), default=settle), 0.0, False)
            continue
        trig = trig_net = None
        peak, decay_since = -9.0, None
        for tt, net in path:
            peak = max(peak, net)
            hit = False
            if stop is not None and net <= -stop + 1e-9:
                hit = True
            elif tt >= sc.LAST_EXIT_S or tt - tf >= H:
                hit = True
            elif kind == "FIXED" and net >= p1 - 1e-9:
                hit = True
            elif kind == "TRAIL" and peak >= p1 - 1e-9 and net <= peak - p2 + 1e-9:
                hit = True
            elif kind == "MDECAY":
                mo = mom30(rows, times, tt, side)
                if net > 0 and mo is not None and mo <= 0:
                    decay_since = tt if decay_since is None else decay_since
                    hit = tt - decay_since >= p1
                else:
                    decay_since = None
            if hit:
                trig, trig_net = tt, net
                break
        if trig is None:
            res[pol] = (settle, peak if path else settle, 0.0, False)
            continue
        net, t_exec = execute(trig)
        later = [v for tt, v in path if t_exec is not None and t_exec < tt <= tf + (H or 900)]
        premature = bool(later) and max(later) >= net + .03
        before = [v for tt, v in path if tt <= trig]
        res[pol] = (net, max(before) if before else net, trig_net - net, premature)
    return res


def run(paths, lo, hi, kind):
    recs = []
    for m in markets(paths, lo, hi):
        rows = m["rows"]
        if len(rows) < 100 or m["outcome"] not in (0, 1):
            continue
        times = [r["t"] for r in rows]
        for d, side, ask in entries(m, rows, times, kind):
            recs.append({"ticker": m["ticker"], "opens": m["opens_at"], "d": d,
                         "r": {L: simulate(m, rows, times, d, side, ask, L) for L in DELAYS}})
    return recs


def summary(recs, pol, L, ci=False):
    n_sig = len(recs)
    fills = [r["r"][L][pol] for r in recs if r["r"][L] is not None]
    nets = [f[0] for f in fills if f[0] is not None]
    if not n_sig:
        return {"signals": 0}
    cum = peak = dd = 0.0
    for r in sorted(recs, key=lambda x: (x["opens"], x["d"])):
        x = r["r"][L]
        if x is not None and x[pol][0] is not None:
            cum += x[pol][0]; peak = max(peak, cum); dd = min(dd, cum - peak)
    out = {"policy": list(pol), "delay_s": L, "signals": n_sig, "filled": len(fills),
           "missed_entry_rate": round(1 - len(fills) / n_sig, 3),
           "net_per_signal": round(sum(nets) / n_sig, 4), "net_per_trade": round(sum(nets) / len(nets), 4) if nets else None,
           "win_rate": round(sum(v > 0 for v in nets) / len(nets), 3) if nets else None,
           "max_drawdown": round(dd, 2),
           "avg_profit_given_back": round(sum(max(0.0, f[1] - f[0]) for f in fills if f[0] is not None) / len(nets), 4) if nets else None,
           "premature_exit_rate": round(sum(f[3] for f in fills) / len(fills), 3) if fills else None,
           "avg_exit_slippage": round(sum(f[2] for f in fills) / len(fills), 4) if fills else None}
    if ci:
        pm = {}
        for r in recs:
            x = r["r"][L]
            a, b = pm.get(r["ticker"], (0.0, 0))
            pm[r["ticker"]] = (a + ((x[pol][0] or 0.0) if x is not None else 0.0), b + 1)
        out["net_per_signal_ci95_markets"] = _boot(pm, B=1000)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", nargs="+", required=True)
    ap.add_argument("--fresh", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rep = {"study": "EXIT-R exit methods for manual scalps (research)"}
    for kind in ("E_MOM", "E_CTL"):
        dev = run(a.dev, None, TEST_START, kind)
        opens = sorted({r["opens"] for r in dev})
        cut = opens[int(len(opens) * 2 / 3)]
        train, val = [r for r in dev if r["opens"] < cut], [r for r in dev if r["opens"] >= cut]
        fresh = run(a.fresh, "2026-11-30T00:00:00+00:00", None, kind)
        chosen = {}
        for fam in ("FIXED", "TRAIL", "MDECAY", "TIME", "SETTLE"):
            cands = [summary(train, p, 5.0) for p in POL if p[0] == fam]
            chosen[fam] = tuple(max(cands, key=lambda s: s["net_per_signal"])["policy"])
        rep[kind] = {"train_signals": len(train), "validation_signals": len(val), "fresh_signals": len(fresh),
                     "chosen_on_train_at_5s": {k: list(v) for k, v in chosen.items()},
                     "validation": {f: [summary(val, p, L, ci=True) for L in DELAYS] for f, p in chosen.items()},
                     "fresh": {f: [summary(fresh, p, L, ci=True) for L in DELAYS] for f, p in chosen.items()}}
        print("==", kind, "train/val/fresh signals", len(train), len(val), len(fresh))
        for part in ("validation", "fresh"):
            for f, rows in rep[kind][part].items():
                x = rows[1]
                print(f"  {part:10s} {f:6s} {x['policy']} 5s: net/sig {x['net_per_signal']} {x.get('net_per_signal_ci95_markets')}"
                      f" win {x['win_rate']} dd {x['max_drawdown']} giveback {x['avg_profit_given_back']}"
                      f" premature {x['premature_exit_rate']} | 15s net/sig {rows[3]['net_per_signal']}")
    Path(a.out).write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
