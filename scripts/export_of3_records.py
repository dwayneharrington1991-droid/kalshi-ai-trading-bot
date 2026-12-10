"""OF3 export: receipt-proven order-flow records with strict target cutoffs (research only, append-only).

OF3 corrects the provenance limits of OF1/OF2 (which stay frozen and unchanged) using the collector's raw
trade log (exchange event time, local receipt time, trade id, taker side; 2026-11-28 onward) and its explicit
trade-capture START/END transitions:
  * trades family: Codex's build_trade_family on raw trades. Every second of the 300 s before the cutoff must
    lie inside one unbroken capture interval on BOTH venues (a START at or before cutoff-300 s, no END before the
    cutoff), and the collector must show complete capture in its last row at or before the cutoff.
  * cutoffs: opening->final and FIRST 6 MIN use the exact opening second (nothing from the market's own first
    seconds or minutes); MINUTE-6 uses min(lock, opens + 367 s).
  * book family (walls, imbalance, depth) and price family (Kraken mid returns) from collector rows at or before
    the cutoff; their exchange time is derived as row time minus the recorded exchange-event age.
  * baseline: a naive 0.5 (a recorded model probability is generated after a strict opening cutoff, so it
    cannot be a point-in-time baseline here); recorded production calls are reported separately for context.
Raw trades are kept 7 days, so each settled market is exported ONCE and appended; existing records are never
rewritten. Decisions whose evidence is incomplete are appended to the exclusions file with a reason.
"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
from research_trade_windows import build_trade_family  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"
START = datetime(2026, 11, 29, 3, 0, tzinfo=timezone.utc)
VENUES = ("coinbase", "kraken")
MAX_ROW_AGE_S = 2.0
PRODUCTS = {"coinbase": "BTC-USD", "kraken": "BTC/USD"}


def _ts(v):
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Evidence:
    def __init__(self, path):
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)

    def coverage(self, venue, start, cutoff):
        """True when one capture interval covers (start, cutoff] for the venue."""
        events = self.db.execute("SELECT event, at FROM trade_coverage WHERE venue=? AND at<=? ORDER BY at",
                                 (venue, cutoff)).fetchall()
        began = None
        for event, at in events:
            if event == "START" and began is None:
                began = at
            elif event == "END":
                began = None
        return began is not None and began <= start

    def rows(self, venue, cutoff, seconds):
        return self.db.execute(
            "SELECT ts, status, mid, imb_010, imb_025, bid_025, ask_025, top_bid_wall, top_bid_wall_px, "
            "top_ask_wall, top_ask_wall_px, event_age, trade_cov_s FROM book_seconds "
            "WHERE venue=? AND ts>? AND ts<=? ORDER BY ts", (venue, cutoff - seconds, cutoff)).fetchall()

    def trades(self, venue, cutoff):
        return [{"trade_id": tid, "event_at": iso(ev), "received_at": iso(rc), "aggressor": side, "price": px,
                 "btc": size}
                for tid, ev, rc, side, size, px in self.db.execute(
                    "SELECT trade_id, event_ts, received_ts, side, size, price FROM trades "
                    "WHERE +venue=? AND received_ts<=? AND received_ts>? ORDER BY received_ts",  # +venue: range on trades_received
                    (venue, cutoff, cutoff - 330))]

    def families(self, target, opens, cutoff):
        c = cutoff.timestamp()
        latest, rows = {}, {}
        for v in VENUES:
            rows[v] = self.rows(v, c, 310)
            if not rows[v] or rows[v][-1][1] != "LIVE" or c - rows[v][-1][0] > MAX_ROW_AGE_S:
                return None, f"{v} book not LIVE/fresh at the cutoff"
            if rows[v][-1][12] is None or rows[v][-1][12] < 1.0:
                return None, f"{v} trade capture not complete at the cutoff"
            if not self.coverage(v, c - 300, c):
                return None, f"{v} no unbroken trade capture over the 300 s before the cutoff"
            latest[v] = rows[v][-1]
        captures = {v: {"product": PRODUCTS[v], "continuous_coverage": True,
                        "coverage_started_at": iso(c - 300), "coverage_through_at": cutoff.isoformat(),
                        "coverage_verified_at": cutoff.isoformat(), "trades": self.trades(v, c)} for v in VENUES}
        trades = build_trade_family(target, opens.isoformat(), cutoff.isoformat(), captures)
        if trades is None:
            return None, "no executed trades in the window on a venue"
        k = rows["kraken"]
        older = lambda sec: [r for r in k if r[0] <= c - sec]
        price = {}
        for sec in (60, 300):
            o = older(sec)
            if o and o[-1][2]:
                price[f"return_{sec}s"] = k[-1][2] / o[-1][2] - 1
        if len(price) < 2:
            return None, "not enough Kraken mid history before the cutoff"
        book = {}
        for v in VENUES:
            r = latest[v]
            book[f"{v}_imb_010"], book[f"{v}_imb_025"] = r[3] or 0.0, r[4] or 0.0
            book[f"{v}_depth_025_btc"] = (r[5] or 0) + (r[6] or 0)
            book[f"{v}_bid_wall_btc"], book[f"{v}_ask_wall_btc"] = r[7] or 0.0, r[9] or 0.0
            book[f"{v}_bid_wall_dist"] = (r[8] / r[2] - 1) if r[8] and r[2] else 0.0
            book[f"{v}_ask_wall_dist"] = (r[10] / r[2] - 1) if r[10] and r[2] else 0.0
            past = [x for x in rows[v] if x[0] <= c - 60]
            book[f"{v}_bid_wall_held_60s"] = 1.0 if past and past[-1][8] and r[8] and r[8] >= past[-1][8] else 0.0
            book[f"{v}_ask_wall_held_60s"] = 1.0 if past and past[-1][10] and r[10] and r[10] <= past[-1][10] else 0.0
        book["agree_imb_025"] = 1.0 if (book["coinbase_imb_025"] > 0) == (book["kraken_imb_025"] > 0) else 0.0
        received = max(r[0] for r in latest.values())
        event = min(r[0] - (r[11] or 0) for r in latest.values())
        stamp = {"received_at": iso(received), "event_at": iso(min(event, received))}
        return {"price": {**stamp, "values": price}, "book": {**stamp, "values": book},
                "trades": {"received_at": trades["received_at"], "event_at": trades["event_at"],
                           "values": trades["values"]}}, None


def _done(path):
    if not path.exists():
        return set()
    return {json.loads(line)["sample_id"] for line in path.read_text().splitlines() if line.strip()}


def export(alerts, flow_path, out_dir, start=START):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    ev = Evidence(flow_path)
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    official = {t: (o, s) for t, o, s in a.execute("SELECT ticker, outcome, seen_at FROM outcomes7") if o in ("UP", "DOWN")}
    f6 = {t: (o, r) for t, o, r in a.execute("SELECT ticker, outcome, recorded_at FROM first6_outcomes")
          if o in ("UP", "DOWN")}
    recorded = {t: (live, up) for t, live, up in a.execute("SELECT ticker, live, live_up FROM openings WHERE kind='READY'")}
    plans = {
        "opening_final": [(t, _ts(o), _ts(o), official.get(t)) for t, o in
                          a.execute("SELECT ticker, opens_at FROM openings WHERE kind='READY'")],
        "first6": [(t, _ts(o), _ts(o), f6.get(t)) for t, o in a.execute("SELECT ticker, opens_at FROM first6")],
        "minute6_final": [(t, _ts(o), min(_ts(lk), _ts(o) + timedelta(seconds=367)), official.get(t))
                          for t, o, lk in a.execute("SELECT ticker, opens_at, locked_at FROM minute6")],
    }
    counts = {}
    for target, rows in plans.items():
        rec_path, exc_path = out / f"{target}.jsonl", out / f"{target}.exclusions.jsonl"
        done = _done(rec_path) | _done(exc_path)
        new_rec, new_exc = [], []
        for ticker, opens, cutoff, label in rows:
            if opens < start or ticker in done or label is None:
                continue
            fams, why = ev.families(target, opens, cutoff)
            if fams is None:
                new_exc.append({"sample_id": ticker, "target": target, "decision_at": cutoff.isoformat(), "reason": why})
                continue
            rec = {"sample_id": ticker, "target": target, "decision_at": cutoff.isoformat(),
                   "label_observed_at": _ts(label[1]).isoformat(), "label": label[0],
                   "baseline_probability": 0.5, "baseline_generated_at": cutoff.isoformat(), "families": fams,
                   "context": {"recorded_ai1": recorded.get(ticker)}}
            new_rec.append(rec)
        with rec_path.open("a") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in new_rec)
        with exc_path.open("a") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in new_exc)
        counts[target] = {"records": len(_done(rec_path)), "excluded": len(_done(exc_path)),
                          "added": len(new_rec), "added_excluded": len(new_exc)}
    return counts


if __name__ == "__main__":
    print(json.dumps(export(HOME / "sent.sqlite3", HOME / "orderbook_research.sqlite3", HOME / "of3")))
