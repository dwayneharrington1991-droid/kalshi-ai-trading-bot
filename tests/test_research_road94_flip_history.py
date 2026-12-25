import io
import json
import sqlite3
from contextlib import closing

import pytest

import research_road94_flip_history as history
from research_road94_recorded_labels import RECORDER_V2_NAMES, load_labelled_rows


def test_v2_recorder_join_corrects_positional_schema_and_preserves_missing_labels():
    row = dict(model_id="flip_specialist_features_v2", feature_names=RECORDER_V2_NAMES,
               features=[.1, .01, .1, *range(3, 15)], market="K", side="UP", ask=.1, bid=.09,
               decision_t=100, recorded_at=101)
    missed = dict(row, decision_t=101)
    outcome = dict(model_id="flip_specialist_outcomes_v2", horizon_s=45, decision_t=100,
                   feature_key="K|UP|100.000000", side="UP", market="K", ask=.1, bid=.3,
                   observed_t=146, status="scored")
    with closing(sqlite3.connect(":memory:")) as db:
        records = list(load_labelled_rows(db, io.StringIO(json.dumps(row)+"\n"+json.dumps(missed)),
                                         io.StringIO(json.dumps(outcome)), start=99, end=103, horizon=45))
    assert records[0]["features"]["own_ask_move_5s"] == 6
    assert records[0]["features"]["bid_add_minus_ask_add"] == 14
    assert "target_minus_ask" not in records[0]["features"]
    assert records[0]["modeled_after_slippage"] == pytest.approx(.19)
    assert records[0]["after_fees"] is None
    assert records[1]["status"] == "missing_outcome"


def test_checkpoint_resume_is_idempotent_and_bound_to_exact_inputs(tmp_path, monkeypatch):
    cache = tmp_path/"fit.sqlite"
    markets = [dict(opens_at="2026-12-21T00:00:00+00:00", ticker="A"),
               dict(opens_at="2026-12-21T00:15:00+00:00", ticker="B")]
    seen = []

    def replay(market, *_):
        seen.append(market["ticker"])
        if market["ticker"] == "B" and seen.count("B") == 1:
            raise RuntimeError("interruption")
        return True, []

    monkeypatch.setattr(history, "replay_market", replay)
    with closing(history.open_cache(cache, {"phase": "fit"})) as db, pytest.raises(RuntimeError):
        history.checkpoint(db, markets, 60, None, 0)
    with closing(history.open_cache(cache, {"phase": "fit"})) as db:
        history.checkpoint(db, markets, 60, None, 0)
        assert db.execute("SELECT COUNT(*) FROM markets").fetchone() == (2,)
    assert seen == ["A", "B", "B"]
    with pytest.raises(ValueError, match="different inputs"):
        history.open_cache(cache, {"phase": "calibration"})


def test_replays_each_delay_with_existing_pr48_label(monkeypatch):
    from types import SimpleNamespace
    from research_road94_selective import Row

    sample = SimpleNamespace(ask=.02, bid=.01, peak=.10, fee_multiplier=0., opened=900., side="UP", t=60,
                             prior_rebound=False)
    monkeypatch.setattr(history, "cases", lambda *_: {30: [(sample, [], [])]})
    monkeypatch.setattr(history, "target_for", lambda *_: .09)
    monkeypatch.setattr(history, "causal_features", lambda *_: (.02,)*16)
    monkeypatch.setattr(history, "classify_appreciation", lambda s, _t, _ts, target, delay, _sl:
                        Row("M", s.opened, s.t, s.side, (), target, (1, 1, 1, 1), 0, delay, .05, 20.))
    _, rows = history.replay_market({"rows": []}, 30, {}, 0.)
    assert [r[3] for r in json.loads(rows[0][4])] == [3, 5, 10, 15]


def test_synthetic_full_quote_path_reaches_target_only_at_usable_delay(tmp_path):
    market = {"ticker": "SYNTHETIC", "opens_at": "2026-12-21T00:00:00+00:00",
              "closes_at": "2026-12-21T00:15:00+00:00", "fee_multiplier": 0, "rows": []}
    for t in range(0, 121):
        ub, ua = (.01, .02) if t < 50 else (.12, .13)
        market["rows"].append(dict(t=t, quote_age=0., ub=ub, ua=ua, db=1-ua, da=1-ub,
                                   ubs=4., uas=4., dbs=4., das=4.))
    with closing(history.open_cache(tmp_path/"test.sqlite", {"phase": "fixture"})) as db:
        history.checkpoint(db, [market], 30, {"coef": [0]*15, "intercept": .08, "upper_residual": 0.}, 0.)
        rows = [r for _, r in history.read_rows(db) if r[0].side == "UP" and r[0].t == 30]
        assert history.assess(db, {})["peak_budget"]["observed_markets"] == 1
    assert len(rows) == 1
    assert [row.usable for row in rows[0]] == [1, 1, 0, 0]


def test_four_specialists_fit_and_calibrate_with_matching_feature_schema():
    from research_road94_selective import Row

    def phase(prefix):
        rows = []
        for i in range(12):
            vector = (.04, .01, .1, .05, *(i / 12 for _ in range(12)))
            row = Row(f"{prefix}-{i}", i*900, 810, "DOWN", vector, .09, (int(i >= 6),),
                      None, None, None, None)
            rows.append((row, vector))
        return rows

    fit, cal = phase("fit"), phase("cal")
    models = history.fit_models(fit, cal)
    assert set(models) == set(history.FAMILIES)
    for name, model in models.items():
        assert len(model["coef"]) == history.FAMILIES[name]
        assert history.probability(cal[-2][1], name, model) == 1.
    outside_late_scope = (.15, *cal[-1][1][1:])
    assert history.probability(outside_late_scope, "low_price_late", models["low_price_late"]) is None


def test_preregistered_operating_points_preserve_unresolved_and_use_first_warning_per_market():
    from research_road94_selective import Row

    rows = [
        Row("A", 0., 30, "UP", (.001,), .20, (1, 1, 1, 1), 0, 30., .15, 16.),
        Row("A", 0., 35, "DOWN", (.08,), .3, (1, 1, 1, 1), 0, 30., .14, 16.),
        Row("B", 900., 30, "DOWN", (.006,), .2, (1, None, None, None), None, None, None, None),
        Row("C", 1800., 30, "UP", (.001,), .2, (1, 1, 1, 1), 0, 31., .15, 16.),
    ]
    got = history.operating_points(rows, [.83, .95, .91, None], 5, include_price_bands=True)
    assert list(got) == ["0.80", "0.85", "0.90", "0.94"]
    assert got["0.90"]["precision_conservative"] == .5
    assert got["0.90"]["unresolved_warnings"] == 1
    assert got["0.90"]["precision_goal_diagnostics"] == dict.fromkeys(got, None)
    assert got["0.80"]["recall"] == .5
    assert got["0.80"]["price_bands"]["≤0.1%"]["warning_markets"] == 1
    assert got["0.94"]["price_bands"]["≤0.1%"]["warning_markets"] == 0


def test_subpenny_admission_honors_displayed_liquidity_and_round_trip_fees():
    from research_road94_flip_appreciation import economic_target
    from research_scalp_execution_audit import price

    row = {"t": 10., "quote_age": 0., "ub": .0005, "ua": .001, "ubs": 4., "uas": 1.}
    assert price(row, "UP", 10., entry=True) == .001
    assert price(dict(row, uas=.5), "UP", 10., entry=True) is None
    assert not economic_target(.001, .031, 1., .005)
    assert economic_target(.001, .032, 1., .005)


def test_missing_features_leave_subpenny_decisions_in_checkpoint_coverage(tmp_path):
    labels = [[.09, [1, None, None, None], None, None, None, None]] * len(history.MANUAL)
    with closing(history.open_cache(tmp_path/"coverage.sqlite", {"phase": "fixture"})) as db:
        with db:
            db.execute("INSERT INTO markets VALUES (0, 'X', 1)")
            db.execute("INSERT INTO decisions VALUES (0, 'UP', 30, 'null', ?, .0005, NULL, .001)",
                       (json.dumps(labels),))
        report = history.assess(db, {})
        assert report["entry_price_coverage"]["≤0.1%"] == {"decisions": 1, "missing_features": 1}
        assert report["execution"]["5"]["eligible_rows"] == 1


def test_direct_peak_fits_from_early_quote_paths_only():
    from datetime import datetime, timezone

    epoch = 1800000000

    def book(i, jump):
        opening = epoch + 900*i
        iso = lambda seconds: datetime.fromtimestamp(seconds, timezone.utc).isoformat()
        rows = []
        for t in range(121):
            bid = .02 if t < 50 else jump
            ask = bid + .01
            rows.append(dict(t=t, quote_age=0., ub=bid, ua=ask, db=1-ask, da=1-bid,
                             ubs=4., uas=4., dbs=4., das=4.))
        return {"ticker": f"SYNTHETIC-{i}", "opens_at": iso(opening), "closes_at": iso(opening+900),
                "fee_multiplier": 1., "rows": rows}

    early = [book(i, .06+i*.01) for i in range(6)]
    peak = history.fit_direct_peak(iter(early + [book(6, .90)]), 30, epoch+6*900)
    assert peak == history.fit_direct_peak(iter(early + [book(6, .05)]), 30, epoch+6*900)
    assert len(peak["coef"]) == 15
    with pytest.raises(ValueError, match="insufficient observed peak"):
        history.fit_direct_peak(iter(early[:5]), 30, epoch+6*900)


def test_visible_rebound_remains_a_miss_with_each_usable_lead(monkeypatch):
    from types import SimpleNamespace
    from research_road94_selective import Row

    later = Row("X", 0., 30, "UP", (), .09, (1, 1, 1, 1), 0, 45., .07, 25.)
    monkeypatch.setattr(history, "classify_appreciation", lambda *_: later)
    already_moved = history.pre_onset_outcome(SimpleNamespace(prior_rebound=True), [], [], .09, 5, 0)
    for lead in (10, 15, 20):
        assert history.with_lead(already_moved, lead).usable == 0
        assert history.with_lead(later, lead).usable == 1


def test_training_support_reports_insufficient_distinct_markets_and_data_loss(tmp_path):
    positive = [[.09, [1, 1, 1, 1], 0, 40., .01, 15.]] * len(history.MANUAL)
    unresolved = [[.09, [1, 1, 1, None], None, None, None, 15.]] * len(history.MANUAL)
    vector = json.dumps([.001, .0005, .06, *([.04]*13)])
    with closing(history.open_cache(tmp_path/"support.sqlite", {"phase": "fixture"})) as db:
        with db:
            db.execute("INSERT INTO markets VALUES (0, 'X', 1)")
            db.executemany("INSERT INTO decisions VALUES (0,'UP',?,?,?,.0005,NULL,.001)",
                           [(810, vector, json.dumps(positive)), (815, vector, json.dumps(positive)),
                            (820, vector, json.dumps(unresolved)), (825, "null", json.dumps(unresolved))])
        report = history.phase_support(db)
    assert report["economic_rows"] == 4
    assert report["missing_feature_rows"] == 1
    assert report["families"]["low_price_late"] == {"positive_markets": 1, "negative_markets": 0, "unresolved_rows": 1}


def test_direct_cli_freezes_without_shadow_or_external_target_and_assesses_without_refit(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from hashlib import sha256
    import sys

    from research_sledgehammer_cohort import Registry

    base = 1800000000
    boundary = base + 6*900
    spans = {"fit": (base, base+20*900), "calibration": (base+20*900, base+40*900),
             "prospective": (base+50*900, base+60*900)}
    registry_path = tmp_path/"registry.json"
    reg = {"road94_flip_history": {"protocol_sha256": "fixture", "target": history.TARGET, "horizon_s": 30,
           "slippage_fraction_per_fill": .005, "score_cutoffs": list(history.SCORE_CUTS),
           "target_source": history.DIRECT_MODE, "peak_fit_end": datetime.fromtimestamp(boundary, timezone.utc).isoformat()}}
    registry_path.write_text(json.dumps(reg), encoding="utf-8")
    registry_digest = sha256(registry_path.read_bytes()).hexdigest()
    config = tmp_path/"packet.json"
    config.write_text(json.dumps({"schema": "road94-selective-packet/1", "registry": str(registry_path),
                                 "registry_sha256": registry_digest,
                                 "packets": {phase: {"quotes_sha256": "fixture "+phase} for phase in spans}}),
                      encoding="utf-8")
    config_sha = sha256(config.read_bytes()).hexdigest()
    monkeypatch.setattr(history, "preflight", lambda: None)
    monkeypatch.setattr(history, "registry", lambda *_: Registry(registry_digest, spans, base-900))
    monkeypatch.setattr(history, "protocol_sha256", lambda: "fixture")
    monkeypatch.setattr(history, "utc_now", lambda: base+45*900)
    phases = []

    def phase_input(config, plan, phase, now):
        phases.append(phase)
        return phase

    def checkpoint(db, phase, *_):
        if phase == "fit":
            with db:
                db.executemany("INSERT INTO markets VALUES (?,?,1)", [(base+i*900, f"M{i}") for i in range(12)])

    monkeypatch.setattr(history, "load_phase", phase_input)
    monkeypatch.setattr(history, "checkpoint", checkpoint)
    monkeypatch.setattr(history, "fit_direct_peak", lambda *_: {"polar": "fixture coefficients"})
    artifact = tmp_path/"model.json"
    options = ["--config", str(config), "--config-sha256", config_sha, "--checkpoint-dir", str(tmp_path/"cache")]
    monkeypatch.setattr(sys, "argv", ["replay", "freeze", *options, "--out", str(artifact)])
    history.main()
    assert phases == ["fit", "fit", "calibration"]
    saved = json.loads(artifact.read_text())
    assert saved["target_source"] == history.DIRECT_MODE
    assert saved["unfitted_families"] == sorted(history.FAMILIES)
    assert saved["phase_support"]["fit"]["economic_rows"] == 0

    results = tmp_path/"assessment.json"
    monkeypatch.setattr(history, "utc_now", lambda: base+61*900)
    monkeypatch.setattr(history, "fit_direct_peak", lambda *_: pytest.fail("read or fitted development data again"))
    monkeypatch.setattr(sys, "argv", ["replay", "assess", *options, "--out", str(results), "--model", str(artifact),
                                    "--model-sha256", sha256(artifact.read_bytes()).hexdigest()])
    history.main()
    assert phases == ["fit", "fit", "calibration", "prospective"]
    assert json.loads(results.read_text())["results"]["execution"]["5"]["status"] == "no_economic_opportunities"
