"""SMART SCALP research (BTC KXBTC15M only; research/paper only: no alerts, no orders, no live change).

Question: inside a 15-minute market, when is buying UP or DOWN at the EXECUTABLE ask followed, within 30-240 s, by an
EXECUTABLE bid high enough to exit at a profit after Kalshi fees, and can any causal signal select such entries better
than chance and better than the market's own contemporaneous price?

Data: the 8768 journal's per-tick `predictions` rows (top-of-book Kalshi bid/ask WITH sizes for UP and DOWN, quote
observation time, Coinbase reference, strike, live engine probability, per-tick BTC order-flow features). Only the
best level of the Kalshi book is archived, so depth beyond the touch is unknown: an order larger than the displayed
touch size is treated as NOT filled (never as filled at a worse invented price).

  extract   one indexed range query per market (json_extract, no full-payload parse) -> one JSON line per market
  label     causal entry/exit simulation on the archived quotes -> per decision-time outcomes (no model, no fitting)

Everything a decision uses must have been OBSERVED (quote observed_at, reference observed_at) at or before the
decision time; the fill uses the first quote observed at or after decision + latency.
"""
import argparse
import gzip
import json
import math
import sqlite3
from datetime import datetime, timezone

MODE = "PUBLIC MARKET DATA"
QUOTE_COLS = ("ub", "ua", "ubs", "uas", "db", "da", "dbs", "das")
# Per-tick BTC features (Coinbase-primary micro windows). Absent/None stays None (never 0).
FEATURES = (
    "micro_15s_return_fraction", "micro_1m_return_fraction", "micro_5m_return_fraction",
    "micro_15s_trade_flow_imbalance", "micro_1m_trade_flow_imbalance",
    "micro_15s_depth_imbalance", "micro_1m_depth_imbalance",
    "micro_15s_acceleration_dollars_per_second_squared",
    "micro_1m_realized_volatility_per_sqrt_second",
)
MIN_SPACING_S = 1.0


def ts(s):
    return datetime.fromisoformat(s)


def epoch(s):
    return ts(s).timestamp()


def fee(price, qty=1, multiplier=1.0):
    """Kalshi quadratic taker fee, rounded UP to the cent (same rule as src/paper_trading/engine.fee)."""
    raw = 0.07 * multiplier * qty * price * (1 - price)
    return math.ceil(round(raw * 100, 9)) / 100


def path_sql(features):
    cols = ["timestamp", "probability_up",
            "json_extract(payload,'$.market.observed_at')",
            "json_extract(payload,'$.reference.price')", "json_extract(payload,'$.reference.observed_at')",
            "json_extract(payload,'$.market.strike')", "json_extract(payload,'$.market.fee_multiplier')"]
    for side in ("up", "down"):
        for k in ("bid", "ask", "bid_size", "ask_size"):
            cols.append(f"json_extract(payload,'$.market.quotes.{side}.{k}')")
    cols += [f"json_extract(payload,'$.model.candidate_features.values.{f}')" for f in features]
    return ("SELECT " + ", ".join(cols) + " FROM predictions WHERE mode=? AND ticker=? AND timestamp>=? "
            "AND timestamp<=? ORDER BY timestamp")


def num(v, lo=-math.inf, hi=math.inf):
    return float(v) if type(v) in (int, float) and math.isfinite(v) and lo <= v <= hi else None


def market_path(db, ticker, opens, closes, features=FEATURES):
    rows = db.execute(path_sql(features), (MODE, ticker, opens, closes)).fetchall()
    out, last_t, fee_mult = [], None, None
    o = epoch(opens)
    for r in rows:
        t = epoch(r[0]) - o
        if last_t is not None and t - last_t < MIN_SPACING_S:
            continue
        try:
            q_age = epoch(r[0]) - epoch(r[2]) if r[2] else None
            ref_age = epoch(r[0]) - epoch(r[4]) if r[4] else None
        except (TypeError, ValueError):
            q_age = ref_age = None
        fm = num(r[6], 0, 10)
        fee_mult = fee_mult if fm is None else fm
        quotes = [num(v, 0, 1) for v in r[7:9]] + [num(v, 0) for v in r[9:11]] + \
                 [num(v, 0, 1) for v in r[11:13]] + [num(v, 0) for v in r[13:15]]
        out.append([round(t, 3), num(r[1], 0, 1), q_age, num(r[3], 0), ref_age, num(r[5], 0)] + quotes +
                   [num(v) for v in r[15:]])
        last_t = t
    return out, fee_mult


COLS = ("t", "engine", "quote_age", "ref", "ref_age", "strike") + QUOTE_COLS + FEATURES


def extract(args):
    db = sqlite3.connect(f"file:{args.journal}?mode=ro", uri=True, timeout=5)
    now = datetime.now(timezone.utc).isoformat()
    markets = db.execute(
        "SELECT b.ticker, b.cutoff, b.closes_at, b.up, o.outcome FROM btc_engine_opening b "
        "LEFT JOIN forecast_outcomes o ON o.ticker=b.ticker AND o.origin='official' "
        "WHERE b.mode=? AND b.cutoff>=? AND b.cutoff<? AND b.closes_at<=? ORDER BY b.cutoff",
        (MODE, args.since, args.until or "9999", now)).fetchall()
    done = set()
    if args.resume_from:
        try:
            with gzip.open(args.resume_from, "rt") as f:
                prior = [line for line in f if line.strip()]
        except FileNotFoundError:
            prior = []
    else:
        prior = []
    n_new = 0
    with gzip.open(args.out, "wt") as out:
        for line in prior:
            try:
                rec = json.loads(line)
            except ValueError:
                continue          # a truncated last line from an interrupted run is dropped and re-extracted
            done.add(rec["ticker"])
            out.write(line if line.endswith("\n") else line + "\n")
        for ticker, opens, closes, ai1, y in markets:
            if ticker in done or (epoch(closes) - epoch(opens)) != 900:
                continue
            path, fm = market_path(db, ticker, opens, closes)
            out.write(json.dumps({"ticker": ticker, "opens_at": opens, "closes_at": closes,
                                  "outcome": y if y in (0, 1) else None,
                                  "ai1": ai1 if num(ai1, 0, 1) is not None else None,
                                  "fee_multiplier": fm, "cols": COLS, "rows": path},
                                 separators=(",", ":")) + "\n")
            out.flush()
            n_new += 1
    print(json.dumps({"extracted_at": now, "markets_considered": len(markets), "reused": len(done), "new": n_new}))


def load(path):
    with gzip.open(path, "rt") as f:
        for line in f:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            idx = {c: i for i, c in enumerate(m["cols"])}
            m["rows"] = [{c: r[i] for c, i in idx.items()} for r in m["rows"]]
            yield m


# ----------------------------------------------------------------------------------------------- causal simulation
LATENCY_S = 2.0            # decision -> order reaches Kalshi (entry and exit)
FILL_WINDOW_S = 5.0        # a fill must happen within this long after decision + latency, else MISSED
MAX_QUOTE_AGE_S = 10.0
LAST_EXIT_S = 870.0        # forced exit decision no later than close - 30 s
DECISION_STEP_S = 15.0
FIRST_DECISION_S = 15.0
LAST_DECISION_S = 840.0
PATH_STEP_S = 10.0
BASIS_MAX_T_S = 30.0       # opening anchor must be observed within 30 s of the open
PATH_MAX_S = 240.0
SIDES = {"UP": ("ua", "uas", "ub", "ubs"), "DOWN": ("da", "das", "db", "dbs")}
TARGETS = (0.01, 0.03, 0.05, 0.10, 0.15, 0.20)     # $ per contract, NET of entry and exit fees
STOPS = (0.05, 0.10, 0.20)


def fresh(r):
    qa = r["quote_age"]
    return num(qa, 0, MAX_QUOTE_AGE_S) is not None


def last_at_or_before(times, t):
    from bisect import bisect_right
    return bisect_right(times, t) - 1


def first_fresh_from(rows, times, t, until, ok):
    from bisect import bisect_left
    for k in range(bisect_left(times, t), len(rows)):
        if times[k] > until:
            return None
        if fresh(rows[k]) and ok(rows[k]):
            return k
    return None


def fill_entry(rows, times, d, side, qty=1, limit=None):
    """(row index, price) of a taker BUY placed at decision time d, or None if not filled.
    Price is the ask of the first fresh quote observed at/after d + latency; filled only if that ask is <= the limit
    (default: the ask seen at the decision, i.e. 'this price or better') and its displayed size covers qty."""
    ask_k, size_k = SIDES[side][0], SIDES[side][1]
    i = last_at_or_before(times, d)
    if i < 0 or not fresh(rows[i]) or rows[i][ask_k] is None:
        return None
    lim = rows[i][ask_k] if limit is None else limit
    k = first_fresh_from(rows, times, d + LATENCY_S, d + LATENCY_S + FILL_WINDOW_S,
                         lambda r: r[ask_k] is not None and r[size_k] is not None)
    if k is None or rows[k][ask_k] > lim + 1e-9 or rows[k][size_k] < qty or not 0 < rows[k][ask_k] < 1:
        return None
    return k, rows[k][ask_k]


def exit_net(bid, entry, fm, qty=1):
    return qty * (bid - entry) - fee(bid, qty, fm) - fee(entry, qty, fm)


def net_path(rows, times, k, entry, side, fm, qty=1, horizon=PATH_MAX_S):
    """[(seconds since fill, net $ if sold at that executable bid)] for fresh quotes with bid size >= qty."""
    bid_k, bsz_k = SIDES[side][2], SIDES[side][3]
    tf, out = times[k], []
    for j in range(k + 1, len(rows)):
        t = times[j]
        if t > min(tf + horizon, LAST_EXIT_S):
            break
        r = rows[j]
        if fresh(r) and r[bid_k] is not None and r[bsz_k] is not None and r[bsz_k] >= qty:
            out.append((t - tf, exit_net(r[bid_k], entry, fm, qty)))
    return out


def sell_at(rows, times, t, side, entry, fm, qty=1):
    """Net of a taker SELL decided at t: first fresh executable bid at/after t + latency (None if none before
    close)."""
    bid_k, bsz_k = SIDES[side][2], SIDES[side][3]
    k = first_fresh_from(rows, times, t + LATENCY_S, 899.0,
                         lambda r: r[bid_k] is not None and r[bsz_k] is not None and r[bsz_k] >= qty)
    return None if k is None else (times[k], exit_net(rows[k][bid_k], entry, fm, qty))


# Exposure rules shared by the replay and the live paper service (amendment A).
MAX_OPEN = 3                 # concurrent positions per strategy per market
MAX_OUTSTANDING_COST = 2.00  # $ entry cost incl. entry fees of a strategy's open positions in one market
LOSS_BUDGET = 0.60           # realised P&L minus the loss if every open position exits at its stop must stay >= -this


def stop_risk(entry, qty, stop, fm):
    """Loss if the position exits exactly at its stop (stops are NET of both fees); without a stop, the whole entry
    cost (the contract can settle at $0)."""
    return qty * stop if stop is not None else qty * entry + fee(entry, qty, fm)


def entry_allowed(open_positions, realised, new_entry, qty, stop, fm):
    """open_positions: [(entry price, qty)] still open (pending entries count). Returns (allowed, reason)."""
    if len(open_positions) >= MAX_OPEN:
        return False, "position cap"
    cost = sum(e * q + fee(e, q, fm) for e, q in open_positions) + new_entry * qty + fee(new_entry, qty, fm)
    if cost > MAX_OUTSTANDING_COST + 1e-9:
        return False, "outstanding cost cap"
    risk = sum(stop_risk(e, q, stop, fm) for e, q in open_positions) + stop_risk(new_entry, qty, stop, fm)
    if realised - risk < -LOSS_BUDGET - 1e-9:
        return False, "loss budget"
    return True, None


def settle_net(outcome, side, entry, fm, qty=1):
    if outcome not in (0, 1):
        return None
    won = (outcome == 1) == (side == "UP")
    return qty * ((1.0 if won else 0.0) - entry) - fee(entry, qty, fm)


def observed_ref(r, delay=0):
    age = num(r["ref_age"], 0, 5)
    return num(r["ref"], 1) if age is not None and age + delay <= 5 else None


def basis_and_sigma(rows, times, d):
    """Causal context at decision d: basis (strike - Coinbase reference at the open, the official index anchor),
    $/sqrt(s) volatility from 10-s reference changes over the previous 300 s (observed refs only)."""
    # The anchor must be observed by the decision AND near the open (<= 30 s): a feed that starts mid-market has no
    # valid anchor for that market (strike - reference minutes later is not the official index offset).
    first = next((r for r in rows[:30] if r["t"] <= min(d, BASIS_MAX_T_S)
                  and observed_ref(r) is not None and r["strike"] is not None), None)
    basis = None if first is None else first["strike"] - first["ref"]
    i = last_at_or_before(times, d)
    pts, last = [], None
    for j in range(i, -1, -1):
        r = rows[j]
        if times[j] < d - 300:
            break
        ref = observed_ref(r)
        if ref is None:
            continue
        if last is None or last[0] - times[j] >= PATH_STEP_S:
            last = (times[j], ref)
            pts.append(last)
    diffs = [(a[1] - b[1]) ** 2 / (a[0] - b[0]) for a, b in zip(pts, pts[1:]) if 0 < a[0] - b[0] <= 20]
    sigma = math.sqrt(sum(diffs) / len(diffs)) if len(diffs) >= 10 else None
    return basis, sigma


def ref_change(rows, times, d, lookback):
    i = last_at_or_before(times, d)
    j = last_at_or_before(times, d - lookback)
    if i < 0 or j < 0:
        return None
    current = observed_ref(rows[i], d - times[i])
    previous = observed_ref(rows[j], d - lookback - times[j])
    return current - previous if current is not None and previous is not None else None


def mid(r, side):
    a, b = r[SIDES[side][0]], r[SIDES[side][2]]
    return None if a is None or b is None else (a + b) / 2


def decision_features(m, rows, times, d, side, *, basis_sigma=None):
    i = last_at_or_before(times, d)
    if i < 0:
        return None
    r = rows[i]
    sgn = 1 if side == "UP" else -1
    basis, sigma = basis_and_sigma(rows, times, d) if basis_sigma is None else basis_sigma
    tau = 900 - d
    ask, bid = r[SIDES[side][0]], r[SIDES[side][2]]
    f = {"elapsed": d, "ask": ask, "bid": bid, "spread": None if ask is None or bid is None else ask - bid,
         "quote_age": r["quote_age"], "sigma": sigma}
    reference = observed_ref(r, d - times[i])
    if basis is not None and reference is not None and r["strike"] is not None and sigma and tau > 60:
        z = (reference + basis - r["strike"]) / math.sqrt(sigma ** 2 * (tau - 60 + 20) + 9.0)
        fair_up = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        f["fair"] = fair_up if side == "UP" else 1 - fair_up
        f["z"] = sgn * z
        f["edge"] = None if ask is None else f["fair"] - ask
    else:
        f["fair"] = f["z"] = f["edge"] = None
    for lb in (15, 30, 60, 120):
        c = ref_change(rows, times, d, lb)
        f[f"ret{lb}"] = None if c is None or not sigma else sgn * c / (sigma * math.sqrt(lb))
    j = last_at_or_before(times, d - 30)
    m_now, m_then = mid(r, side), (mid(rows[j], side) if j >= 0 else None)
    f["qmom30"] = None if m_now is None or m_then is None else m_now - m_then
    f["engine_edge"] = (None if r["engine"] is None or ask is None else
                        (r["engine"] if side == "UP" else 1 - r["engine"]) - ask)
    for name in FEATURES:
        v = r.get(name)
        f[name] = None if v is None else (sgn * v if "volatility" not in name else v)
    bs, as_ = r[SIDES[side][3]], r[SIDES[side][1]]
    f["touch_imb"] = None if not bs or not as_ else (bs - as_) / (bs + as_)
    return f


def label(args):
    """Per decision time and side: fill, net path (10-s grid, up to 240 s), first-hit/first-breach times,
    settlement alternative, and causal decision features. No model, no fitting."""
    n = 0
    with gzip.open(args.out, "wt") as out:
        for m in load(args.paths):
            rows = m["rows"]
            if len(rows) < 100:
                continue
            times = [r["t"] for r in rows]
            fm = m["fee_multiplier"] if m["fee_multiplier"] is not None else 1.0
            d = FIRST_DECISION_S
            while d <= LAST_DECISION_S:
                for side in SIDES:
                    filled = fill_entry(rows, times, d, side)
                    rec = {"ticker": m["ticker"], "opens_at": m["opens_at"], "d": d, "side": side,
                           "outcome": m["outcome"], "filled": filled is not None}
                    i = last_at_or_before(times, d)
                    if i < 0 or not fresh(rows[i]) or rows[i][SIDES[side][0]] is None:
                        continue          # no observed executable quote at the decision: not an opportunity
                    rec["f"] = decision_features(m, rows, times, d, side)
                    if filled:
                        k, a = filled
                        rec["entry"], rec["fill_delay"] = a, times[k] - d
                        p = net_path(rows, times, k, a, side, fm)
                        grid, gi, cur = [], 0, None
                        for s in range(int(PATH_STEP_S), int(PATH_MAX_S) + 1, int(PATH_STEP_S)):
                            while gi < len(p) and p[gi][0] <= s:
                                cur = p[gi][1]
                                gi += 1
                            grid.append(None if times[k] + s > LAST_EXIT_S + PATH_STEP_S else
                                        (None if cur is None else round(cur, 4)))
                        rec["path"] = grid
                        rec["hit"] = {str(x): next((round(t, 1) for t, v in p if v >= x - 1e-9), None) for x in TARGETS}
                        rec["breach"] = {str(s): next((round(t, 1) for t, v in p if v <= -s + 1e-9), None) for s in STOPS}
                        rec["mfe"] = round(max((v for _, v in p), default=float("nan")), 4) if p else None
                        rec["mae"] = round(min((v for _, v in p), default=float("nan")), 4) if p else None
                        rec["settle"] = settle_net(m["outcome"], side, a, fm)
                        rec["fm"] = fm
                    out.write(json.dumps(rec, separators=(",", ":")) + "\n")
                    n += 1
                d += DECISION_STEP_S
    print(json.dumps({"labels": n}))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    x = sub.add_parser("extract")
    x.add_argument("--journal", required=True)
    x.add_argument("--out", required=True)
    x.add_argument("--since", default="")
    x.add_argument("--until", default="")
    x.add_argument("--resume-from", default="")
    lb = sub.add_parser("label")
    lb.add_argument("--paths", required=True)
    lb.add_argument("--out", required=True)
    a = ap.parse_args()
    {"extract": extract, "label": label}[a.cmd](a)


if __name__ == "__main__":
    main()
