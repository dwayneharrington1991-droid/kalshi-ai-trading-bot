"""Live FLIP V0 monitor (90285). RESEARCH ONLY. Records shadow predictions; never actionable, never sent to Telegram.

Tails the newest Kalshi recording incrementally (gzip stream, saved byte offset), replays the executable books, and
feeds each market's executable asks to the unchanged V0 rule (research_road90_flip_research.FlipRule). Candidates are
written to the prospective ledger with decision time = receipt time. Expired markets are rejected. A per-market, per-side
cooldown suppresses duplicate episodes. Heartbeats go to ~/.kalshi-research/flip_monitor_heartbeat.jsonl.
"""
from __future__ import annotations

import argparse
import gc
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


CHUNK_BYTES = 1 << 20            # compressed bytes read per read call of the tail (bounded memory, 90286)
MAX_BYTES_PER_STEP = 4 << 20     # compressed bytes processed per step, so heartbeats and pruning always run (90286)
MEMORY_BUDGET_MB = float(os.environ.get("ROAD90_MEMORY_BUDGET_MB", "256"))
PRUNE_AFTER_CLOSE_S = 120.0      # expired-market state is dropped this long after the market closes


def rss_mb():
    """Resident (working) set of this process in MB, or None if it cannot be read. Windows and Linux only."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):          # PROCESS_MEMORY_COUNTERS_EX
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                            ("PrivateUsage", ctypes.c_size_t)]
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            counters = _PMC()
            counters.cb = ctypes.sizeof(_PMC)
            ok = psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
            return round(counters.WorkingSetSize / 2 ** 20, 1) if ok else None
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except Exception:
        return None
    return None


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

    def iter_new_records(self, discard: bool = False, max_bytes: int | None = None):
        """Yield parsed records of the not-yet-read bytes, reading CHUNK_BYTES of compressed input at a time (90286).

        Memory is bounded by one chunk, never by the size of the backlog. With max_bytes, at most that many compressed
        bytes are read in this call and self.more says whether unread bytes remain; the offset, decompressor and line
        buffer persist, so the next call resumes exactly where this one stopped. The file is closed between calls, so the
        recorder can still rename it on rotation (Windows refuses to rename an open file)."""
        self._resolve()
        self.more = False
        read = 0
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            while True:
                if max_bytes is not None and read >= max_bytes:
                    self.more = True
                    break
                raw = fh.read(CHUNK_BYTES)
                if not raw:
                    break
                read += len(raw)
                self.offset += len(raw)
                data = raw
                while data:
                    try:
                        text = self.dec.decompress(data).decode("utf-8", "replace")
                    except zlib.error:
                        self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)   # corrupt: restart the stream, never guess
                        self.buf = ""
                        break
                    data = self.dec.unused_data if self.dec.eof else b""
                    if self.dec.eof:
                        self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)   # next gzip member
                    if discard:                    # startup: skip existing content without evaluating it
                        self.buf = ""
                        continue
                    self.buf += text
                    *complete, self.buf = self.buf.split("\n")
                    for x in complete:
                        if x.strip():
                            try:
                                yield json.loads(x)
                            except json.JSONDecodeError:
                                continue

    def read_new_lines(self, discard: bool = False):
        """List form kept for callers and tests. Production code uses iter_new_records (bounded memory)."""
        return list(self.iter_new_records(discard))


class Monitor:
    def __init__(self, record_dir: Path = RECORD_DIR, ledger: Path = LEDGER, cooldown_s: float = FR.COOLDOWN_S):
        self.record_dir = record_dir
        self.ledger = ledger
        self.books: dict = {}
        self.rule = FR.FlipRule()
        self.cooldown_s = cooldown_s
        self.last_candidate: dict = {}
        self.tail = None
        self.old_tails: list = []        # 90310: rotated files still being drained, oldest first, in bounded steps
        self.first = True
        self.counts = {"records": 0, "rejected_expired": 0, "candidates": 0, "refused_lag": 0}
        self._last_prune = 0.0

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
                # 90310: the rotated file is queued and finished in bounded steps. Draining it inside one call (as
                # before) blocked heartbeats for minutes on a multi-million-record backlog, and the supervisor then
                # took the worker for stale.
                self.old_tails.append(self.tail)
            self.tail = Tail(newest)
            if self.first:                                   # startup: skip backlog, wait for fresh snapshots
                for _ in self.tail.iter_new_records(discard=True):
                    pass
                self.first = False
        if self.old_tails:
            old = self.old_tails[0]
            for rec in old.iter_new_records(max_bytes=MAX_BYTES_PER_STEP):
                self._apply(rec, now)
            if not old.more:
                self.old_tails.pop(0)
                if not self.old_tails:
                    self.books = {}                         # new file: books re-initialize from its snapshots
            if now - self._last_prune >= 60.0:
                self.prune(now)
            return True                                      # more work pending: the caller must not sleep
        # Bounded work per step: a large backlog is worked off over several steps, so heartbeats and pruning keep running
        # (90286). A step that hit the cap reports more=True and the caller does not sleep before the next one.
        for rec in self.tail.iter_new_records(max_bytes=MAX_BYTES_PER_STEP):
            self._apply(rec, now)
        if now - self._last_prune >= 60.0:
            self.prune(now)
        return self.tail.more

    def _drain_old(self, now: float):
        while True:
            for rec in self.tail.iter_new_records(max_bytes=MAX_BYTES_PER_STEP):
                self._apply(rec, now)
            if not self.tail.more:
                return

    def prune(self, now: float):
        """Drop state for markets that closed more than PRUNE_AFTER_CLOSE_S ago. Bounded by live markets (90286)."""
        self._last_prune = now
        for tk in list(self.books):
            close = SS.market_close_epoch(tk)
            if close is None or now > close + PRUNE_AFTER_CLOSE_S:
                del self.books[tk]
        for key in list(self.last_candidate):
            close = SS.market_close_epoch(key[0])
            if close is None or now > close + PRUNE_AFTER_CLOSE_S:
                del self.last_candidate[key]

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
        more = False
        try:
            more = bool(mon.step())
        except Exception as exc:                    # recover from ordinary failures: log, keep running
            _beat(event="error", pid=os.getpid(), reason=f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(max(poll_s, 5.0))
        n += 1
        rss = rss_mb()
        if rss is not None and rss > MEMORY_BUDGET_MB:   # over budget: shed state, collect, and say so (90286)
            mon.prune(time.time())                 # sheds expired markets only; live books stay
            gc.collect()
            rss_after = rss_mb()
            _beat(event="memory_over_budget", pid=os.getpid(), rss_mb=rss, rss_after_mb=rss_after,
                  budget_mb=MEMORY_BUDGET_MB)
        if time.time() - last_beat >= 60.0:
            last_beat = time.time()
            _beat(event="heartbeat", pid=os.getpid(), rss_mb=rss, **mon.counts,
                  file=(mon.tail.path.name if mon.tail else None))
        if max_steps is not None and n >= max_steps:
            break
        if not more:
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
