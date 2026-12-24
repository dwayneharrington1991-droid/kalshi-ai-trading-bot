from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tracemalloc

import pytest

import research_road90_book as books
import research_road90_inference_runner as inference
import research_road90_price_shadow as shadow
import research_road90_training_cache as cache
import research_road90_training_run as training
import research_road90_worker_budget as budget


def record(t, name="T", ask=.50):
    return {"type": "orderbook_snapshot", "received_at": t,
            "msg": {"market_ticker": name, "yes_dollars_fp": [["0.4", "3"]],
                    "no_dollars_fp": [[str(round(1-ask, 4)), "3"]]}}


def save(path, rows):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def test_gzip_memory_tracks_line_size_instead_of_decoded_recording(tmp_path, monkeypatch):
    path = tmp_path/"ws_1.jsonl.gz"
    row = {"type": "ticker", "msg": {"padding": "x"*4096}}
    save(path, (row for _ in range(10000)))
    monkeypatch.setattr(Path, "read_bytes", lambda _: pytest.fail("whole recording read"))
    tracemalloc.start()
    try:
        assert sum(1 for _ in books.iter_records(path)) == 10000
        assert tracemalloc.get_traced_memory()[1] < 2*1024**2
    finally:
        tracemalloc.stop()


def test_bounded_grid_matches_full_model_context_and_clears_after_gap(tmp_path):
    path = tmp_path/"ws_1.jsonl.gz"
    save(path, (record(t/16, ask=.5 + (t%23)/1000) for t in range(4000)))
    decision = 245.125
    full, _ = inference.snapshot([path], "T", decision)
    bounded, _ = inference.snapshot([path], "T", decision, grid_length=128)
    assert len(full) > 3800 and len(bounded) == 128
    assert shadow.mid_context(full, decision, 128) == shadow.mid_context(bounded, decision, 128)
    save(path, [record(100), {"type": "gap_invalidated", "received_at": 101}, record(102)])
    bounded, _ = inference.snapshot([path], "T", 103., grid_length=128)
    assert [t for t, _ in bounded] == [102]


def test_shared_slot_releases_after_kill_and_memory_ceiling_is_real(tmp_path):
    path = tmp_path/"heavy.lock"
    prog = ("from research_road90_worker_budget import worker_slot; import sys,time;"
            "\nwith worker_slot(sys.argv[1]) as ok:"
            "\n print(bool(ok),flush=True); time.sleep(30)")
    child = subprocess.Popen([sys.executable, "-c", prog, str(path)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "True"
        with budget.worker_slot(path) as acquired:
            assert not acquired
    finally:
        child.kill()
        child.wait(timeout=10)
        child.stdout.close()
    with budget.worker_slot(path) as acquired:
        assert acquired
    if sys.platform == "linux":
        program = ("from research_road90_worker_budget import set_memory_limit;"
                   "\nset_memory_limit(128)"
                   "\ntry: bytearray(256*1024**2)"
                   "\nexcept MemoryError: print('bounded')")
        result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True)
        assert result.stdout.strip() == "bounded"


def test_sql_join_matches_legacy_labels_and_resumes_interrupted_file(tmp_path, monkeypatch):
    first, second = [tmp_path/f"ws_{i}.jsonl.gz" for i in (1, 2)]
    save(first, [record(200), record(207, ask=.54), record(215, ask=.54)])
    save(second, [record(250), record(260), record(265)])
    shadow_path = tmp_path/"shadow_x.jsonl"
    save(shadow_path, ({"output": {"engine_id": "J", "decision_t": t, "horizon_s": 15, "side": "yes",
                                  "market_ticker": "T", "probability": .8}} for t in (200, 250)))
    quotes = [(p, cache.digest(p)) for p in (first, second)]
    inputs = [(shadow_path, cache.digest(shadow_path))]
    real_iter = cache.AS.iter_top_series

    def interrupted(paths, *args, **kwargs):
        yield from real_iter(paths, *args, **kwargs)
        if paths == [second]:
            raise InterruptedError("fixture")

    db_path = tmp_path/"cache.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(cache.AS, "iter_top_series", interrupted)
        with closing(sqlite3.connect(db_path)) as db, pytest.raises(InterruptedError):
            cache.build_cache(db, quotes, inputs, [], training.row_windows_clear)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM quotes").fetchone() == (3,)
        seen = []

        def tracked(paths, *args, **kwargs):
            seen.extend(paths)
            yield from real_iter(paths, *args, **kwargs)

        monkeypatch.setattr(cache.AS, "iter_top_series", tracked)
        cache.build_cache(db, quotes, inputs, [], training.row_windows_clear)
        cache.label_rows(db)
        cache.label_rows(db)
        assert seen == [second]
        assert db.execute("SELECT t,y FROM labels ORDER BY t").fetchall() == [(200., 1), (250., 0)]
        assert cache.fitted_result(db, 1)["weights"] == {"J": 1.}


def test_shadow_batches_once_per_model_and_isolates_failure(monkeypatch):
    import research_road90_shadow_pass as job

    calls = []

    def run(argv, **kwargs):
        requested = json.loads(kwargs["input"])
        name = argv[-1]
        calls.append((name, requested))
        if name == "timesfm":
            raise subprocess.CalledProcessError(1, argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps([{"score": v[-1]} for v in requested]))

    monkeypatch.setattr(job.subprocess, "run", run)
    contexts = [[.21, .25], [.31, .35]]
    ready, failed = job.isolated_forecasters(contexts, 99)
    assert calls == [(model, contexts) for model in job.FORECASTERS]
    assert failed == {"timesfm": "CalledProcessError"}
    assert ready["tirex"](contexts[1], 60) == {"score": .35}
    assert ready["chronos2"](contexts[0], 60) == {"score": .25}
