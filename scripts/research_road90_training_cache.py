"""Disk-backed join for the legacy MASTER development training task."""
from contextlib import closing
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3

import research_road90_ask_series as AS
import research_road90_labelled_loader as LL
import research_road90_labels as LB
import research_road90_master_fit as MF
from research_road90_book import Book

SOURCE_NAME = re.compile(r"ws_[0-9]+(?:\.[0-9]+)?\.jsonl\.gz\Z")


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("training input must be a local regular file")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_books(books):
    return json.dumps({ticker: [book.valid, book.last_received,
                               [[p, str(s)] for p, s in book.yes.items()],
                               [[p, str(s)] for p, s in book.no.items()]] for ticker, book in books.items()})


def load_books(raw):
    return {ticker: Book(ticker, dict((p, Decimal(s)) for p, s in yes),
                         dict((p, Decimal(s)) for p, s in no), valid, last_received=received)
            for ticker, (valid, received, yes, no) in json.loads(raw).items()}


def build_cache(db, recordings, shadows, protected, row_clear):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS files (kind TEXT, path TEXT, sha TEXT, PRIMARY KEY(kind,path));
        CREATE TABLE IF NOT EXISTS decisions (t REAL, ticker TEXT, side TEXT, engine TEXT, p REAL,
                                               PRIMARY KEY(t,ticker,side,engine));
        CREATE INDEX IF NOT EXISTS decisions_market ON decisions(ticker);
        CREATE TABLE IF NOT EXISTS quotes (ticker TEXT, t REAL, bid REAL, ask REAL, PRIMARY KEY(ticker,t));
        CREATE TABLE IF NOT EXISTS state (id INT PRIMARY KEY, books TEXT);
    """)
    for path, sha in shadows:
        key = ("shadow", str(path), sha)
        if db.execute("SELECT 1 FROM files WHERE kind=? AND path=? AND sha=?", key).fetchone():
            continue
        with db:
            for row in LL.iter_probability_rows(path):
                if (not math.isfinite(row["t"]) or not 0 <= row["probability"] <= 1 or row["side"] not in ("yes", "no")
                        or not row_clear(row["t"], protected, engine_id=row["engine_id"], horizon_s=row["horizon_s"])):
                    continue
                values = (row["t"], row["market_ticker"], row["side"], row["engine_id"], row["probability"])
                db.execute("INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?)", values)
                stored, = db.execute("SELECT p FROM decisions WHERE t=? AND ticker=? AND side=? AND engine=?",
                                     values[:4]).fetchone()
                if stored != row["probability"]:
                    raise ValueError("conflicting shadow probability")
            if digest(path) != sha:
                raise ValueError("shadow log changed during scan")
            db.execute("INSERT INTO files VALUES (?,?,?)", key)
    if not db.execute("SELECT 1 FROM decisions LIMIT 1").fetchone():
        return
    state = db.execute("SELECT books FROM state WHERE id=1").fetchone()
    books = load_books(state[0]) if state else {}

    @lru_cache(maxsize=512)
    def allowed(ticker):
        return db.execute("SELECT 1 FROM decisions WHERE ticker=? LIMIT 1", (ticker,)).fetchone() is not None

    # Filter protected receipt times before touching order-book state.
    def receipt_allowed(t):
        return math.isfinite(t) and not any(a <= t <= b for a, b in protected)

    for path, sha in recordings:
        key = ("recording", str(path), sha)
        if db.execute("SELECT 1 FROM files WHERE kind=? AND path=? AND sha=?", key).fetchone():
            continue
        with db:
            for point in AS.iter_top_series([path], books, allowed, row_allowed=receipt_allowed):
                db.execute("INSERT OR REPLACE INTO quotes VALUES (?,?,?,?)", point)
            if digest(path) != sha:
                raise ValueError("recording changed during scan")
            db.execute("INSERT OR REPLACE INTO state VALUES (1,?)", (save_books(books),))
            db.execute("INSERT INTO files VALUES (?,?,?)", key)


def label_rows(db):
    # Keep the same 15-second ask-rise label as the original training job.
    # All joins use indexed range scans and one market/decision at a time.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS labels (t REAL, ticker TEXT, side TEXT, engine TEXT, p REAL, y INTEGER,
                                           PRIMARY KEY(t,ticker,side,engine));
        CREATE TABLE IF NOT EXISTS label_markets (ticker TEXT PRIMARY KEY);
    """)
    market_query = """SELECT DISTINCT ticker FROM decisions WHERE ticker NOT IN (SELECT ticker FROM label_markets)
                      ORDER BY ticker"""
    for (ticker,) in db.execute(market_query):
        with db:
            for t, side, engine, p in db.execute("SELECT t, side, engine, p FROM decisions WHERE ticker=?", (ticker,)):
                end = t + LB.ASK_RISE_WINDOW_S
                if not db.execute("SELECT 1 FROM quotes WHERE ticker=? AND t>=? LIMIT 1", (ticker, end)).fetchone():
                    continue
                start = db.execute("SELECT bid,ask FROM quotes WHERE ticker=? AND t<=? ORDER BY t DESC LIMIT 1",
                                   (ticker, t)).fetchone()
                if start is None:
                    continue
                bounds = db.execute("SELECT MIN(bid),MAX(ask) FROM quotes WHERE ticker=? AND t>? AND t<=?",
                                    (ticker, t, end)).fetchone()
                low, high = bounds
                y = (high is not None and high-start[1] >= LB.ASK_RISE_DELTA-1e-12 if side == "yes" else
                     low is not None and round(1-low, 4)-round(1-start[0], 4) >= LB.ASK_RISE_DELTA-1e-12)
                db.execute("INSERT INTO labels VALUES (?,?,?,?,?,?)", (t, ticker, side, engine, p, int(y)))
            db.execute("INSERT INTO label_markets VALUES (?)", (ticker,))


def fitted_result(db, min_n):
    n, = db.execute("SELECT COUNT(*) FROM labels").fetchone()
    if not n:
        return {"status": "awaiting_data", "reason": "no labelled rows (price series not available)"}
    cut, = db.execute("SELECT t FROM labels ORDER BY t LIMIT 1 OFFSET ?", (int(n*.7),)).fetchone()
    groups = list(db.execute("SELECT engine,COUNT(*),AVG((p-y)*(p-y)) FROM labels WHERE t<=? GROUP BY engine", (cut,)))
    result = MF.fit_brier_stats(groups, cut, min_n)
    if result["status"] != "fitted":
        return result
    db.execute("CREATE TEMP TABLE weights (engine TEXT PRIMARY KEY, w REAL)")
    db.executemany("INSERT INTO weights VALUES (?,?)", result["weights"].items())
    held = db.execute("""SELECT SUM(w*p)/SUM(w),MIN(y) FROM labels JOIN weights USING(engine)
                         WHERE t>? GROUP BY t,ticker,side ORDER BY t,ticker,side""", (cut,))
    bins = [[0, 0., 0.] for _ in range(5)]
    total, loss = 0, 0.
    for p, y in held:
        cell = bins[min(4, int(p*5))]
        cell[0] += 1
        cell[1] += p
        cell[2] += y
        loss += (p-y)**2
        total += 1
    ev = {"n_holdout": total, "status": "awaiting_data"} if not total else {
        "n_holdout": total, "status": "evaluated", "brier_master": loss/total,
        "calibration": [{"n": n, "mean_pred": p/n if n else None, "freq": y/n if n else None} for n, p, y in bins],
        "after_fee_profit": "not measured: no executable exit labels"}
    return {**result, "evaluation": ev}


def train(files, recording_dir, shadow_dir, out_dir, protected, row_clear, min_n):
    paths = []
    for name in files:
        if not isinstance(name, str) or SOURCE_NAME.fullmatch(name) is None:
            raise ValueError("eligibility marker names an unsealed recording or invalid path")
        paths.append(Path(recording_dir) / name)
    if len(paths) != len(set(paths)):
        raise ValueError("duplicate recording")
    recordings = [(p, digest(p)) for p in sorted(paths, key=lambda p: float(p.name[3:].split(".jsonl")[0]))]
    shadows = [(p, digest(p)) for p in sorted(Path(shadow_dir).glob("shadow_*.jsonl"))]
    source = [[(str(p), sha) for p, sha in batch] for batch in (recordings, shadows)]
    key = hashlib.sha256(json.dumps(["road90-training-cache/1", protected, source, LB.registered_digest(),
                                     digest(Path(__file__)), digest(Path(row_clear.__code__.co_filename))], sort_keys=True).encode()).hexdigest()
    with closing(sqlite3.connect(Path(out_dir) / f"checkpoint_{key}.sqlite")) as db:
        db.execute("PRAGMA cache_size=-8192")
        db.execute("PRAGMA temp_store=FILE")
        build_cache(db, recordings, shadows, protected, row_clear)
        label_rows(db)
        return fitted_result(db, min_n)
