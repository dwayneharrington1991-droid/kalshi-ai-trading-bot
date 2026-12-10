"""Synthetic, local-only benchmark for the paginated market-history request."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

source_root = Path(
    os.environ.get(
        "SLEDGEHAMMER_BENCH_SOURCE_ROOT",
        str(Path(__file__).resolve().parents[1]),
    )
).resolve()
if not (source_root / "src" / "signals_display" / "monitor.py").is_file():
    raise SystemExit(f"Invalid source root for benchmark: {source_root}")
sys.path.insert(0, str(source_root))

from src.signals_display.monitor import Journal


def benchmark(rows, repeats):
    with tempfile.TemporaryDirectory(prefix="market-history-bench-") as directory:
        journal = Journal(Path(directory) / "synthetic.db")
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with journal.connect() as db:
            db.executemany(
                """INSERT INTO btc_engine_contracts
                   (mode,ticker,closes_at,revisions,latest_at)
                   VALUES('PUBLIC MARKET DATA',?,?,0,NULL)""",
                (
                    (
                        f"KXBTC15M-{index:08d}",
                        (start + timedelta(minutes=15 * index)).isoformat(),
                    )
                    for index in range(rows)
                ),
            )
            db.executemany(
                """INSERT INTO forecast_outcomes(ticker,origin,observed_at,outcome)
                   VALUES(?,'official',?,?)""",
                (
                    (
                        f"KXBTC15M-{index:08d}",
                        (
                            start
                            + timedelta(minutes=15 * index + 15, seconds=1)
                        ).isoformat(),
                        index % 2,
                    )
                    for index in range(rows)
                ),
            )

        statement_count = 0
        original_read = journal.read

        @contextmanager
        def traced_read():
            nonlocal statement_count
            with original_read() as db:
                db.set_trace_callback(lambda _sql: increment_statements())
                yield db

        def increment_statements():
            nonlocal statement_count
            statement_count += 1

        journal.read = traced_read
        wall_times = []
        cpu_times = []
        peak_bytes = []
        tracemalloc.start()
        try:
            for _ in range(repeats):
                statement_count = 0
                before_traced_bytes = tracemalloc.get_traced_memory()[0]
                tracemalloc.reset_peak()
                before_wall = time.perf_counter()
                before_cpu = time.process_time()
                result = journal.market_history_page(
                    limit=20,
                    now=datetime(2026, 12, 5, tzinfo=timezone.utc),
                )
                wall_times.append(time.perf_counter() - before_wall)
                cpu_times.append(time.process_time() - before_cpu)
                peak_bytes.append(
                    max(0, tracemalloc.get_traced_memory()[1] - before_traced_bytes)
                )
                if (
                    result["summary"]["observed_markets"] != rows
                    or result["summary"]["verified_outcomes"] != rows
                ):
                    raise RuntimeError("Synthetic benchmark data was not fully counted")
            return {
                "rows": rows,
                "repeats": repeats,
                "observed_markets": result["summary"]["observed_markets"],
                "verified_outcomes": result["summary"]["verified_outcomes"],
                "sql_statements_last_run": statement_count,
                "median_wall_seconds": statistics.median(wall_times),
                "median_cpu_seconds": statistics.median(cpu_times),
                "median_peak_traced_bytes": statistics.median(peak_bytes),
                "data": "synthetic local SQLite; no production or market data read",
            }
        finally:
            tracemalloc.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=5000)
    parser.add_argument("--repeats", type=int, default=6)
    args = parser.parse_args()
    if not 1 <= args.rows <= 1_000_000:
        parser.error("--rows must be 1..1000000")
    if not 1 <= args.repeats <= 100:
        parser.error("--repeats must be 1..100")
    print(json.dumps(benchmark(args.rows, args.repeats), sort_keys=True))


if __name__ == "__main__":
    main()
