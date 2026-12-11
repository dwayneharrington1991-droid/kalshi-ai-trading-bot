"""Opt-in off-thread recorder for a separately approved BIDSHADOW study.

The producer performs no filesystem or SQLite I/O. Always call close() during
graceful shutdown. An interrupted run or a dropped observation invalidates
study completeness even though committed decisions remain recoverable.
"""
import fcntl
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

from scripts import scalp_bidshadow as bid_logic


MAX_OBSERVATION_GAP = 5.0
QUOTE_FIELDS = ("quote_t", *(key for side in bid_logic.SIDES.values() for key in side))


def _marker(path, message):
    with path.open("ab") as stream:
        stream.write(message.encode("ascii") + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def _sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class BufferedBidShadow:
    """One producer, one recorder thread and a bounded FIFO of observation copies."""

    def __init__(self, study, *, capacity=64):
        if not 1 <= capacity <= 1024:
            raise ValueError("invalid shadow queue capacity")
        self.study = study
        self.queue = Queue(maxsize=capacity)
        self._stopping = Event()
        self._error = None
        self._dropped = 0
        self._processed = 0
        self._stale = 0
        self._usable = 0
        self._last_ts = None
        self._finished = False
        self._close_seen = False
        self._pending = None
        ledger = Path(study.ledger)
        self._dirty = ledger.with_suffix(".buffer-running")
        self._gap = ledger.with_suffix(".buffer-incomplete")
        self._lock = ledger.with_suffix(".buffer-lock").open("ab")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self._dirty.exists():
                _marker(self._gap, "UNCLEAN_RESTART")
            self._had_gap = self._gap.exists()
            _marker(self._dirty, "BUFFER_STARTED")
            _sync_directory(ledger.parent)
            self._thread = Thread(target=self._run, daemon=True, name="bidshadow-recorder")
            self._thread.start()
        except BaseException:
            self._lock.close()
            raise

    def submit(self, ts, market, row, fresh):
        """Offer one observation without waiting on the recorder, or fail closed."""
        if self._stopping.is_set() or self._close_seen or self._error or self._dropped:
            return False
        if not isinstance(ts, (int, float)) or not math.isfinite(ts):
            self._dropped += 1
            return False
        if ts < self.study.start:
            return True
        if self._last_ts is not None and ts < self._last_ts:
            self._dropped += 1
            return False
        self._last_ts = ts
        self._close_seen = ts >= self.study.end
        try:
            market_copy = None if market is None else {key: market[key] for key in ("ticker", "opens")}
            quote_copy = None if row is None else {key: row.get(key) for key in QUOTE_FIELDS}
            self.queue.put_nowait((ts, market_copy, quote_copy, bool(fresh)))
        except (Full, KeyError, TypeError, AttributeError):
            self._dropped += 1
            return False
        return True

    def _run(self):
        previous = self.study.start
        last_qualified = previous
        try:
            while True:
                if self._dropped and not self._had_gap:
                    _marker(self._gap, "OBSERVATION_DROPPED")
                    self._had_gap = True
                try:
                    item = self.queue.get(timeout=.1)
                except Empty:
                    if self._stopping.is_set():
                        break
                    continue
                ts, market, row, fresh = item
                boundary = min(ts, self.study.end)
                if boundary - previous > MAX_OBSERVATION_GAP:
                    self._mark_gap("OBSERVATION_GAP")
                if ts < self.study.end:
                    elapsed = ts - market["opens"] if market else None
                    quote_time = row.get("quote_t") if row else None
                    usable = (fresh and elapsed is not None and 0 <= elapsed < 900
                              and bid_logic._num(quote_time, max(0, elapsed - MAX_OBSERVATION_GAP), elapsed)
                              is not None)
                    if boundary - last_qualified > MAX_OBSERVATION_GAP:
                        self._mark_gap("NO_FRESH_QUOTES")
                    if usable:
                        self._usable += 1
                        last_qualified = ts
                    else:
                        self._stale += 1
                elif not self._usable or boundary - last_qualified > MAX_OBSERVATION_GAP:
                    self._mark_gap("NO_FRESH_QUOTES")
                previous = ts
                self.study.step(*item)
                self._processed += 1
                self._finished = self.study.finished
                if self.study.recorder is not None:
                    self._pending = len(self.study.recorder.pending)
        except Exception as exc:
            self._error = type(exc).__name__
            try:
                self._mark_gap("RECORDER_ERROR")
            except OSError:
                pass  # the durable dirty marker survives this failure
        finally:
            try:
                if self._dropped:
                    self._mark_gap("OBSERVATION_DROPPED")
                if self._error is None and not self._dropped:
                    if self._processed and not self._finished:
                        self._mark_gap("STOPPED_BEFORE_STUDY_END")
                    self._dirty.unlink()
                _sync_directory(self._dirty.parent)
            except OSError as exc:
                self._error = type(exc).__name__
            finally:
                self._lock.close()

    def _mark_gap(self, reason):
        if not self._had_gap:
            _marker(self._gap, reason)
            self._had_gap = True

    def close(self, timeout=1.0):
        """Stop submissions and give accepted observations a bounded drain interval."""
        self._stopping.set()
        self._thread.join(timeout)
        return not self._thread.is_alive() and self._error is None and not self._dropped

    def status(self):
        """Return a snapshot without consulting SQLite or touching the filesystem."""
        incomplete = bool(self._had_gap or self._dropped or self._error)
        return {"processed": self._processed, "queued": self.queue.qsize(), "pending": self._pending,
                "dropped": self._dropped, "stale": self._stale, "usable": self._usable, "recorder_error": self._error,
                "finished": self._finished, "complete": self._finished and not incomplete,
                "incomplete": incomplete}
