"""Compare verified minute-10 forecasts with a separately sourced official mirror."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from smart_scalp_service import final5_metrics, official_outcomes


def audit(ledger, official, as_of):
    ledger, official = Path(ledger).resolve(), Path(official).resolve()
    if ledger == official:
        raise ValueError("forecast and independent settlement databases must be separate")
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as forecasts, \
            closing(sqlite3.connect(official.as_uri() + "?mode=ro", uri=True)) as settlements:
        rows = forecasts.execute(
            "SELECT ticker,ts,forecast,outcome,p_up_kalshi,p_up_fair,up_bid,up_ask,detail "
            "FROM final5 WHERE ts <= ? ORDER BY ts", (as_of,)
        ).fetchall()
        results, conflicts = official_outcomes(settlements, as_of)
        return final5_metrics(rows, official=results, conflicts=conflicts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--official", required=True, help="Independently sourced official settlement export in outcomes7 format")
    parser.add_argument("--as-of", required=True, help="Outcome cutoff with a UTC offset")
    args = parser.parse_args()
    cutoff = datetime.fromisoformat(args.as_of)
    if cutoff.utcoffset() is None:
        parser.error("--as-of requires an explicit UTC offset")
    print(json.dumps(audit(args.ledger, args.official, cutoff.timestamp()), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
