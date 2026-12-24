"""Low-latency worker (R90-235): the fast path never waits on a model; slow results can be stale; busy models skip."""
import threading
import time
import research_road90_lowlatency as LL


def test_fast_path_returns_while_a_slow_model_is_blocked():
    gate = threading.Event()
    def blocked(ctx):
        gate.wait(5)
        return {"p": 0.5}
    w = LL.Worker({"slow": blocked})
    start = time.monotonic()
    for i in range(100):                                          # 64 samples needed before a slow job is submitted
        w.on_tick("KX-1", float(i), 0.40, 0.42)
    elapsed = time.monotonic() - start
    gate.set()
    w.close()
    assert elapsed < 1.0                                          # fast path never waited for the model
    assert w.counts["slow:skipped_busy"] >= 30                   # later ticks skipped instead of queuing


def test_both_sides_have_executable_asks_and_moves():
    w = LL.Worker({})
    w.on_tick("KX-1", 0.0, 0.40, 0.42)
    f = w.on_tick("KX-1", 3.0, 0.44, 0.46)
    assert f["yes_ask"] == 0.46 and f["no_ask"] == 0.56           # NO ask = 1 - YES bid
    assert f["up_move_5s"] == 0.04 and f["down_move_5s"] == 0.04 * -1  # NO ask 0.58 -> 0.56


def test_stale_slow_result_is_rejected():
    sw = LL.SlowWorker("m", lambda c: {"p": 1})
    sw.submit({}, t_data=time.time() - 60.0)
    time.sleep(0.2)
    status, result, timing = sw.collect(time.time())
    sw.close()
    assert status == "stale_rejected" and result is None and timing["data_to_prediction_s"] > LL.MAX_AGE_S


def test_engine_error_is_isolated_and_fresh_result_delivered():
    def boom(ctx):
        raise ValueError("bad input")
    sw = LL.SlowWorker("bad", boom)
    sw.submit({}, t_data=time.time())
    time.sleep(0.2)
    assert sw.collect(time.time())[0] == "engine_error"
    ok = LL.SlowWorker("ok", lambda c: {"p": 0.3})
    ok.submit({}, t_data=time.time())
    time.sleep(0.2)
    status, result, _ = ok.collect(time.time())
    sw.close(); ok.close()
    assert status == "ok" and result == {"p": 0.3}


def test_slow_job_abstains_until_enough_one_second_history():
    seen = []
    w = LL.Worker({"m": lambda ctx: seen.append(len(ctx["values"])) or {"abstain": False}})
    for i in range(10):
        w.on_tick("KX-3", float(i), 0.40, 0.42)
    w.close()
    assert w.counts["slow:insufficient_context"] == 10     # never a made-up prediction before MIN_CONTEXT
    assert seen == []


def _echo_child(conn):
    """Module-level so the spawn start method can pickle it. Mirrors _child_main's request protocol."""
    while True:
        msg = conn.recv()
        if msg is None:
            break
        conn.send(("ok", {"median": [len(msg[0])]}))


def test_process_worker_returns_result_from_a_child_and_keeps_fast_path_free():
    # a real child process with a tiny fake forecaster: exercised through the public submit/collect contract
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_echo_child, args=(child,), daemon=True)
    proc.start()
    pw = LL.ProcessSlowWorker.__new__(LL.ProcessSlowWorker)
    pw.name, pw.parent, pw.proc, pw.busy = "echo", parent, proc, None
    assert pw.submit({"values": [0.4] * 70, "steps": 3}, time.time()) == "submitted"
    assert pw.submit({"values": [0.4] * 70, "steps": 3}, time.time()) == "skipped_busy"
    deadline = time.time() + 20
    res = None
    while res is None and time.time() < deadline:
        res = pw.collect(time.time())
        time.sleep(0.01)
    pw.close()
    assert res is not None and res[0] == "ok" and res[1] == {"median": [70]}


def test_flip_candidates_are_recorded_during_live_ticks(tmp_path):
    ledger = tmp_path / "flip.jsonl"
    w = LL.Worker({}, flip_ledger=ledger)
    # YES ask rises 30 -> 33 cents within 5 s while NO ask (1 - YES bid) stays flat
    base = time.time()                                     # live ticks must be current, or the retro guard refuses them
    w.on_tick("KX-9", base - 5.0, 0.29, 0.30)
    w.on_tick("KX-9", base, 0.32, 0.33)
    w.close()
    assert w.counts["flip:candidate_recorded"] == 1
    import research_road90_ledger as LG
    assert len([r for r in LG.read(ledger) if r.get("kind") == "prediction"]) == 3


def test_flip_duplicates_within_cooldown_are_suppressed(tmp_path):
    import research_road90_flip_research as FR
    base = time.time()
    w = LL.Worker({}, flip_ledger=tmp_path / "f.jsonl")
    w.on_tick("KX-10", base - 5.0, 0.29, 0.30)
    w.on_tick("KX-10", base, 0.32, 0.33)                     # candidate, recorded
    w.on_tick("KX-10", base + 0.5, 0.33, 0.34)               # same episode: suppressed
    w.close()
    assert w.counts["flip:candidate_recorded"] == 1
    assert w.counts["flip:duplicate_suppressed"] >= 1
    assert FR.COOLDOWN_S == 10.0


def test_backlog_seeds_mid_history_without_emitting():
    w = LL.Worker({})
    for i in range(80):
        w.seed("KX-11", float(i), 0.40, 0.42)
    assert len(w.mids["KX-11"]) == 80
    assert w.counts == {}                                      # nothing emitted


def test_v1_candidates_are_recorded_from_live_ticks(tmp_path):
    base = time.time()
    w = LL.Worker({}, v1_ledger=tmp_path / "v1.jsonl")
    w.on_tick("KX-20", base - 5.0, 0.040, 0.050)
    w.on_tick("KX-20", base, 0.044, 0.056)                  # cheap YES rising by 0.6c, NO flat
    w.close()
    assert w.counts["flip_v1:candidate_recorded"] == 1
    import research_road90_ledger as LG
    assert len([r for r in LG.read(tmp_path / "v1.jsonl") if r.get("kind") == "prediction"]) == 3


def test_live_candidate_is_routed_and_suppressed_by_the_closed_gate(tmp_path):
    import research_road90_delivery as D
    import research_road90_v1_gate as G
    base = time.time()
    tr = D.MockTransport()
    pipeline = D.Pipeline(tr, clock=time.time)
    w = LL.Worker({}, v1_ledger=tmp_path / "v1.jsonl",
                  route=lambda tk, t, c: G.route(pipeline, tk, t, c))
    w.on_tick("KX-30", base - 5.0, 0.040, 0.050)
    w.on_tick("KX-30", base, 0.044, 0.056)
    w.close()
    assert w.counts["route:suppressed"] == 1
    assert tr.sent == []
