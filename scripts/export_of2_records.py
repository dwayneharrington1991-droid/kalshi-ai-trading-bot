"""OF2 export: OF1's point-in-time records plus an extended executed-volume "flow" family (research only).

OF1 (pre-registered 2026-11-27) is frozen and keeps running unchanged. OF2 is a separate, later-registered test
of the richer executed-volume features requested on 2026-11-28, with one data-quality rule OF1 lacks: every
second of the 300 s lookback must have complete trade capture on both venues (collector column trade_cov_s,
added 2026-11-28). Rows from before that column existed are therefore excluded, never filled with zeros.

Per venue v (coinbase, kraken), using only collector rows at or before the decision (minute-6 target: at or
before min(lock, opens + 367 s), via the OF1 exporter):
  buy_{W}s / sell_{W}s / net_{W}s / aggr_{W}s   executed aggressive BTC and buy share, W in 1, 5, 15, 60, 300
  cvd_change_60s, cvd_change_300s               change in cumulative volume delta
  cvd_accel_60s                                 (CVD change over the last 60 s) - (over the 60 s before that)
  dominance_shift_60s                           buy-share over the last 60 s minus the 60 s before that
  large_net_300s                                large-trade (>= 1 BTC) buys minus sells over 300 s
  ret_60s_bps, ret_per_net_60s                  mid return over 60 s, and that return per BTC of net volume
  bid_absorb_60s                                sells executed while the top bid wall from 60 s ago held
                                                (a bid wall at or above that price is still present now)
  ask_consume_60s                               buys executed when the top ask wall from 60 s ago was taken out
                                                (mid now above that wall's price)
  agree_net_15s, agree_net_60s                  1 when both venues' net volume has the same sign
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_orderflow_records as ex  # noqa: E402

START = datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc)   # first decisions after the coverage column is live
WINDOWS = (1, 5, 15, 60, 300)
LOOKBACK = 300
MIN_ROWS = 295            # the collector writes one row per venue per second; allow a few skipped seconds
COLS = ("ts, status, mid, buy_1s, sell_1s, cvd, top_bid_wall_px, top_ask_wall_px, trade_cov_s, "
        "large_buy_1s, large_sell_1s")


class Flow(ex.Flow):
    def rows(self, venue, end_ts):
        return self.db.execute(f"SELECT {COLS} FROM book_seconds WHERE venue=? AND ts>? AND ts<=? ORDER BY ts",
                               (venue, end_ts - LOOKBACK, end_ts)).fetchall()

    def families(self, decision):
        fams, why = super().families(decision)
        if fams is None:
            return None, why
        d = decision.timestamp()
        values = {}
        for v in ex.VENUES:
            rows = self.rows(v, d)
            if len(rows) < MIN_ROWS or any(r[8] is None or r[8] < 1.0 for r in rows):
                return None, f"{v} trade capture incomplete in the {LOOKBACK} s window"
            values.update(venue_features(v, rows, d))
        for w in (15, 60):
            a, b = values[f"coinbase_net_{w}s"], values[f"kraken_net_{w}s"]
            values[f"agree_net_{w}s"] = 1.0 if (a > 0) == (b > 0) and a != 0 and b != 0 else 0.0
        fams["flow"] = {"received_at": fams["trades"]["received_at"], "event_at": fams["trades"]["event_at"],
                        "values": values}
        return fams, None


def _sum(rows, lo, hi, i):
    return sum(r[i] or 0.0 for r in rows if lo < r[0] <= hi)


def _at(rows, t):
    older = [r for r in rows if r[0] <= t]
    return older[-1] if older else None


def venue_features(v, rows, d):
    out = {}
    for w in WINDOWS:
        buy, sell = _sum(rows, d - w, d, 3), _sum(rows, d - w, d, 4)
        out[f"{v}_buy_{w}s"], out[f"{v}_sell_{w}s"], out[f"{v}_net_{w}s"] = buy, sell, buy - sell
        out[f"{v}_aggr_{w}s"] = buy / (buy + sell) if buy + sell else 0.5
    now, back60, back120 = rows[-1], _at(rows, d - 60), _at(rows, d - 120)
    first = rows[0]
    out[f"{v}_cvd_change_300s"] = (now[5] or 0.0) - (first[5] or 0.0)
    c60 = (now[5] or 0.0) - ((back60 or first)[5] or 0.0)
    c_prev = ((back60 or first)[5] or 0.0) - ((back120 or first)[5] or 0.0)
    out[f"{v}_cvd_change_60s"], out[f"{v}_cvd_accel_60s"] = c60, c60 - c_prev
    pb, ps = _sum(rows, d - 120, d - 60, 3), _sum(rows, d - 120, d - 60, 4)
    out[f"{v}_dominance_shift_60s"] = out[f"{v}_aggr_60s"] - (pb / (pb + ps) if pb + ps else 0.5)
    out[f"{v}_large_net_300s"] = _sum(rows, d - 300, d, 9) - _sum(rows, d - 300, d, 10)
    ret = (now[2] / back60[2] - 1) * 1e4 if back60 and back60[2] and now[2] else 0.0
    out[f"{v}_ret_60s_bps"] = ret
    out[f"{v}_ret_per_net_60s"] = ret / (abs(out[f"{v}_net_60s"]) + 1.0)
    bid_then, ask_then = (back60[6], back60[7]) if back60 else (None, None)
    out[f"{v}_bid_absorb_60s"] = out[f"{v}_sell_60s"] if bid_then and now[6] and now[6] >= bid_then else 0.0
    out[f"{v}_ask_consume_60s"] = out[f"{v}_buy_60s"] if ask_then and now[2] and now[2] > ask_then else 0.0
    return out


def export(alerts, flow_path, out_dir):
    return ex.export(alerts, flow_path, out_dir, flow_cls=Flow, start=START)


if __name__ == "__main__":
    home = ex.HOME
    print(json.dumps(export(home / "sent.sqlite3", home / "orderbook_research.sqlite3", home / "of2")))
