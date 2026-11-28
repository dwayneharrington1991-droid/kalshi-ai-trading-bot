"""Kraken spot candle history is archived once instead of repeated in every feed_observations row."""
import json
from datetime import datetime, timedelta, timezone

from src.signals_display.monitor import CANDLE_INLINE_TAIL, Journal, expand_feed_candles

T0 = datetime(2026, 11, 28, 22, 0, 5, tzinfo=timezone.utc)
BASE = 1795860300


def bars(first, n, forming_close="59300.0"):
    out = [
        {"start": str(first + 60 * i), "open": "1", "high": "2", "low": "0.5",
         "close": str(59000 + (first - BASE) // 60 + i), "volume": "0.5"}   # a bar's values depend on its start
        for i in range(n)
    ]
    out[-1]["close"] = forming_close
    return out


def kraken(at, candles):
    return {
        "status": "LIVE",
        "age_seconds": 0.4,
        "data": {
            "name": "Kraken BTC/USD spot", "price": 59300.0, "bid": 59299.9, "ask": 59300.1,
            "observed_at": at.isoformat(), "candles": candles,
            "candle_source": "Kraken BTC/USD public OHLC", "candle_received_at": at.isoformat(),
        },
    }


def stored(journal, at):
    with journal.read() as db:
        return json.loads(db.execute(
            "SELECT payload FROM feed_observations WHERE source='Kraken spot' AND timestamp=?",
            (at.isoformat(),)).fetchone()[0])


def test_round_trip_is_exact_and_row_is_small(tmp_path):
    journal = Journal(tmp_path / "j.db")
    feed = kraken(T0, bars(BASE, 721))
    original = json.loads(json.dumps(feed))
    journal.record_feeds({"Kraken spot": feed})
    assert feed == original                                 # live coverage object untouched
    row = stored(journal, T0)
    assert len(json.dumps(row)) < 2000
    assert len(row["data"]["candles"]) == CANDLE_INLINE_TAIL
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM feed_candles").fetchone()[0] == 721 - CANDLE_INLINE_TAIL
        assert expand_feed_candles(db, row) == original["data"]["candles"]
    # Everything except the candle list is stored exactly as before.
    row["data"].pop("candles_archived")
    row["data"]["candles"] = original["data"]["candles"]
    assert row == original


def test_rolling_window_only_appends_new_closed_bars_and_old_rows_still_rebuild(tmp_path):
    journal = Journal(tmp_path / "j.db")
    first = bars(BASE, 721, forming_close="1.0")
    journal.record_feeds({"Kraken spot": kraken(T0, first)})
    t1 = T0 + timedelta(seconds=65)
    second = bars(BASE + 60, 721, forming_close="2.0")     # window moved one minute; new forming bar
    journal.record_feeds({"Kraken spot": kraken(t1, second)})
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM feed_candles").fetchone()[0] == 720
        first_receipt = db.execute(
            "SELECT first_received_at FROM feed_candles WHERE start=?", (BASE,)).fetchone()[0]
        assert first_receipt == T0.isoformat()              # point-in-time: first receipt is kept
        assert expand_feed_candles(db, stored(journal, T0)) == first
        assert expand_feed_candles(db, stored(journal, t1)) == second


def test_restart_resumes_from_the_archive_without_duplicates(tmp_path):
    Journal(tmp_path / "j.db").record_feeds({"Kraken spot": kraken(T0, bars(BASE, 721))})
    restarted = Journal(tmp_path / "j.db")
    t1 = T0 + timedelta(seconds=125)
    later = bars(BASE + 120, 721)
    restarted.record_feeds({"Kraken spot": kraken(t1, later)})
    with restarted.read() as db:
        assert db.execute("SELECT COUNT(*) FROM feed_candles").fetchone()[0] == 721
        assert expand_feed_candles(db, stored(restarted, t1)) == later


def test_unexpected_candle_shapes_are_stored_unchanged(tmp_path):
    journal = Journal(tmp_path / "j.db")
    unsorted = bars(BASE, 10)
    unsorted[3], unsorted[4] = unsorted[4], unsorted[3]
    missing = bars(BASE, 10)
    del missing[2]["start"]
    for i, candles in enumerate((unsorted, missing, bars(BASE, CANDLE_INLINE_TAIL), "not a list")):
        at = T0 + timedelta(seconds=i)
        feed = kraken(at, candles)
        journal.record_feeds({"Kraken spot": feed})
        assert stored(journal, at) == json.loads(json.dumps(feed))
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM feed_candles").fetchone()[0] == 0


def test_legacy_rows_with_full_lists_expand_unchanged(tmp_path):
    journal = Journal(tmp_path / "j.db")
    legacy = kraken(T0, bars(BASE, 721))
    with journal.connect() as db:
        db.execute("INSERT INTO feed_observations VALUES (?,?,?)",
                   ("Kraken spot", T0.isoformat(), json.dumps(legacy)))
    with journal.read() as db:
        assert expand_feed_candles(db, stored(journal, T0)) == legacy["data"]["candles"]


def test_feeds_without_candles_are_stored_exactly_as_before(tmp_path):
    journal = Journal(tmp_path / "j.db")
    stream = {"status": "LIVE", "data": {"observed_at": T0.isoformat(), "bid": 1.0, "ask": 2.0}}
    journal.record_feeds({"Coinbase BTC/USD stream": stream})
    with journal.read() as db:
        row = db.execute("SELECT payload FROM feed_observations").fetchone()[0]
    assert row == json.dumps(stream, allow_nan=False)
