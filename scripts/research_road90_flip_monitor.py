"""Live FLIP V0 monitor (90285). RESEARCH ONLY. Records shadow predictions; never actionable, never sent to Telegram.

Tails the newest Kalshi recording incrementally (gzip stream, saved byte offset), replays the executable books, and
feeds each market's executable asks to the unchanged V0 rule (research_road90_flip_research.FlipRule). Candidates are
written to the prospective ledger with decision time = receipt time. Expired markets are rejected. A per-market, per-side
cooldown suppresses duplicate episodes. Heartbeats go to ~/.kalshi-research/flip_monitor_heartbeat.jsonl.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import research_road90_book as BK  # noqa: E402
import research_road90_flip_research as FR  # noqa: E402
import research_road90_shadow_score as SS  # noqa: E402  (market_close_epoch: fail-closed ticker close time)

RECORD_DIR = Path(os.path.expanduser("~/.kalshi-research/recordings"))
LEDGER = Path(os.path.expanduser("~/.kalshi-research/prospective/flip_v0.jsonl"))
HEARTBEAT = Path(os.path.expanduser("~/.kalshi-research/flip_monitor_heartbeat.jsonl"))


def _beat(**fields):
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    with open(HEARTBEAT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}) + "\n")


class Tail:
    """Incremental reader for one recording file. Gzip members are decompressed as bytes arrive."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = 0
        self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self.buf = ""

    def _resolve(self):
        """The recorder renames ws_<epoch>.jsonl.gz.partial to ws_<epoch>.jsonl.gz when it rotates. Follow the rename
        (same bytes, same offset) instead of failing forever (90286)."""
        if self.path.exists():
            return
        stem = self.path.name.split(".jsonl")[0]
        for cand in sorted(self.path.parent.glob(stem + ".jsonl*")):
            self.path = cand
            return

    def read_new_lines(self, discard: bool = False):
        self._resolve()
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            raw = fh.read()
        self.offset += len(raw)
        if not raw:
            return []
        try:
            text = self.dec.decompress(raw).decode("utf-8", "replace")
        except zlib.error:
            return []                      # corrupt tail: skip this chunk, never guess
        if discard:                        # startup: skip existing content without evaluating it
            self.buf = ""
            return []
        self.buf += text
        *complete, self.buf = self.buf.split("\n")
        out = []
        for x in complete:
            if x.strip():
                try:
                    out.append(json.loads(x))
                except json.JSONDecodeError:
                    continue
        return out


class Monitor:
    def __init__(self, record_dir: Path = RECORD_DIR, ledger: Path = LEDGER, cooldown_s: float = FR.COOLDOWN_S):
        self.record_dir = record_dir
        self.ledger = ledger
        self.books: dict = {}
        self.rule = FR.FlipRule()
        self.cooldown_s = cooldown_s
        self.last_candidate: dict = {}
        self.tail = None
        self.first = True
        self.counts = {"records": 0, "rejected_expired": 0, "candidates": 0, "refused_lag": 0}

    def _newest(self):
        files = glob.glob(str(self.record_dir / "ws_*.jsonl*"))
        return Path(max(files, key=lambda p: int(os.path.basename(p).split("_")[1].split(".")[0]))) if files else None

    def step(self, now=None):
        now = time.time() if now is None else now
        newest = self._newest()
        if newest is None:
            return
        if self.tail is not None and self.tail.path.name.split(".jsonl")[0] == newest.name.split(".jsonl")[0]:
            newest = self.tail.path                     # same recording (renamed on rotation): keep following it
        if self.tail is None or self.tail.path != newest:
            if self.tail is not None:
                for rec in self.tail.read_new_lines():     # finish the rotated file
                    self._apply(rec, now)
                self.books = {}                             # new file: books re-initialize from its snapshots
            self.tail = Tail(newest)
            if self.first:                                   # startup: skip backlog, wait for fresh snapshots
                self.tail.read_new_lines(discard=True)
                self.first = False
        for rec in self.tail.read_new_lines():
            self._apply(rec, now)

    def _apply(self, rec: dict, now: float):
        self.counts["records"] += 1
        rtype = rec.get("type")
        received = float(rec.get("received_at", 0.0))
        if rtype == "orderbook_snapshot":
            tk = rec["msg"]["market_ticker"]
            self.books.setdefault(tk, BK.Book(tk)).apply_snapshot(rec["msg"], received)
            self._evaluate(tk, received, now)
        elif rtype == "orderbook_delta":
            tk = rec["msg"]["market_ticker"]
            book = self.books.setdefault(tk, BK.Book(tk))
            if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                book.invalidate()
            book.apply_delta(rec["msg"], received)
            self._evaluate(tk, received, now)
        elif rtype in ("gap_invalidated", "connected"):
            for b in self.books.values():
                b.invalidate()

    def _evaluate(self, tk: str, t: float, now: float):
        book = self.books.get(tk)
        if book is None or not book.valid:
            return
        ya, yb = book.best_yes_ask(), book.best_yes_bid()
        if ya is None or yb is None:
            return
        na = round(1.0 - yb, 4)                     # NO executable ask = 1 - YES bid
        close = SS.market_close_epoch(tk)
        if close is None or t >= close:
            self.counts["rejected_expired"] += 1
            return
        cand = self.rule.update(tk, t, ya, na)
        if not cand or cand.get("abstain"):
            return
        key = (tk, cand["away_from"])
        if key in self.last_candidate and t - self.last_candidate[key] < self.cooldown_s:
            return
        try:
            FR.record_candidate(self.ledger, tk, t, cand, now=now)
        except Exception:                           # ledger refusal (e.g. lag) is counted, never forced or logged per record
            self.counts["refused_lag"] += 1
            return
        self.last_candidate[key] = t
        self.counts["candidates"] += 1
        _beat(event="candidate", market=tk, side=cand["away_from"], band=cand.get("band"),
              price_c=round((ya if cand["away_from"] == "yes" else na) * 100, 3))


def run(poll_s: float, max_steps: int | None, record_dir: Path, ledger: Path):
    mon = Monitor(record_dir, ledger)
    _beat(event="start", pid=os.getpid(), record_dir=str(record_dir))
    n = 0
    last_beat = 0.0
    while True:
        try:
            mon.step()
        except Exception as exc:                    # recover from ordinary failures: log, keep running
            _beat(event="error", pid=os.getpid(), reason=f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(max(poll_s, 5.0))
        n += 1
        if time.time() - last_beat >= 60.0:
            last_beat = time.time()
            _beat(event="heartbeat", pid=os.getpid(), **mon.counts,
                  file=(mon.tail.path.name if mon.tail else None))
        if max_steps is not None and n >= max_steps:
            break
        time.sleep(poll_s)
    _beat(event="stop", pid=os.getpid(), **mon.counts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--poll", type=float, default=5.0)
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--record-dir", default=str(RECORD_DIR))
    ap.add_argument("--ledger", default=str(LEDGER))
    a = ap.parse_args(argv)
    run(a.poll, a.max_steps, Path(a.record_dir), Path(a.ledger))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
