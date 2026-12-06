"""Export derivatives.sqlite3 (read-only, WAL-safe) to gzip CSVs for research_xex.load_deriv.
Usage: export_derivatives.py OUT_DIR [--since EPOCH]"""
import csv
import gzip
import sqlite3
import sys
from pathlib import Path

DB = Path.home() / "dual-ai-alerts" / "derivatives" / "derivatives.sqlite3"


def main():
    out = Path(sys.argv[1])
    since = float(sys.argv[sys.argv.index("--since") + 1]) if "--since" in sys.argv else 0.0
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
    for name, q, cols in (
            ("deriv_snapshots.csv.gz", "SELECT ts, venue, mark, index_px, funding, open_interest FROM deriv_snapshots "
             "WHERE ts >= ? ORDER BY ts", ["ts", "venue", "mark", "index_px", "funding", "open_interest"]),
            ("liquidations.csv.gz", "SELECT venue, received_ts, side, pos_side, size FROM liquidations WHERE "
             "received_ts >= ? ORDER BY received_ts", ["venue", "ts", "side", "pos_side", "size"])):
        with gzip.open(out / name, "wt", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            n = 0
            for row in db.execute(q, (since,)):
                w.writerow(row)
                n += 1
        print(name, n)


if __name__ == "__main__":
    main()
