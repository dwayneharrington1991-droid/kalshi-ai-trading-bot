from dataclasses import replace

import pytest

import research_road90_kalshi_bridge as bridge
from research_road90_dynamic_flip import Sample
from research_road90_reversal_events import Point
from research_road90_settlement_scenario import Rule, Tick


def sample(i=0, *, event=43, side="UP", known=True, developing=False):
    features = (.04, .05, .01, .96, 1., 1., float(i % 3), 0., .1, .2, .3, 0., 0.)
    return Sample(f"BTC-{i}", i * 900, side, 0, 30, 15, .05, .04, features, (),
                  event, developing, known, 1.0)


def inputs():
    ticks = tuple(Tick("INDEX", s, s + .5, 50_000 + s) for s in range(-2, 29, 5))
    return bridge.Context("BTC-0", 30, 28, 28.1, 28.2, 28.3, .7, .6, ticks[-1], (), ticks[:-1])


def terms():
    return Rule("BTC-0", "INDEX", "a" * 64, 900, 50_000, "greater_or_equal", 60, 1, 1)


def test_bridge_uses_actual_feature_and_forecast_receipts():
    context = inputs()
    up, reason = bridge.attach(sample(), context, terms())
    down, _ = bridge.attach(sample(side="DOWN"), context, terms())
    assert reason == "matched"
    assert up[:3] == pytest.approx([-v for v in down[:3]])
    assert up[3] > 0 and up[3] == down[3]
    assert bridge.attach(sample(), replace(context, btc_available=30.001), terms())[0] is None
    assert bridge.attach(sample(), replace(context, reference=replace(context.reference, receipt_t=31)), terms())[0] is None
    assert bridge.attach(sample(), replace(context, volatility=context.volatility[:-1]), terms())[0] is None
    with pytest.raises(ValueError, match="match"):
        bridge.attach(sample(), replace(context, ticker="OTHER"), terms())


def test_bridge_scores_early_late_duplicate_unverifiable_and_existing_warnings():
    s = sample()
    before_reaction = Point(36, 33, .04, .05, 10, 10)
    after_reaction = Point(37, 36, .04, .05, 10, 10)
    replay = [(replace(s, future=(before_reaction, after_reaction)), ()),
              (replace(s, t=35), ()), (sample(1, developing=True), ()),
              (sample(2, event=None), ()), (sample(3, event=None, known=False), ()),
              (sample(4), ())]
    report = bridge.warning_metrics(replay, [.9, .9, .9, .9, .9, .3])
    assert report["counts"] == {"advance": 1, "repeat": 1, "existing_or_late": 1, "false": 1, "unverifiable": 1}
    assert report["recall"] == .5 and report["missed_events"] == 1
    assert report["coverage"] == pytest.approx(5 / 6)
    assert report["precision_including_repeat_burden"] == .25
    assert report["fresh_pre_onset_quote_without_delivery"][5] == 1
    assert report["fresh_pre_onset_quote_without_delivery"][10] == 0
    first = bridge.warning_metrics([(replace(s, future=(before_reaction,)), ())], [.9])
    assert first["fresh_pre_onset_quote_without_delivery"][5] == 0


def test_real_estimators_record_matched_replay_and_keep_outcomes_out_of_predictions():
    def phase(start, flip=False):
        return [(sample(i, event=43 if (i % 2 == 0) != flip else None),
                 (i % 2 - .5, .1, i % 3, 1., .25, .2))
                for i in range(start, start + 32)]

    records = []
    fit, calibration, assessment = phase(0), phase(40), phase(80)
    report = bridge.evaluate(fit, calibration, assessment, 15, records.append)
    assert report["groups"]["all"]["resolved"] == 32
    assert report["groups"]["strictly_below_10c"]["variants"]["combined"]["brier"] is not None
    assert report["groups"]["all"]["paired_brier_delta"]["book_btc_minus_book"]["interval"]
    assert len(records) == 32 and set(bridge.FAMILIES) < set(records[0]["probabilities"])
    alternative = []
    bridge.evaluate(fit, calibration, phase(80, flip=True), 15, alternative.append)
    assert alternative == records
    with pytest.raises(ValueError, match="chronological"):
        bridge.evaluate(fit, calibration, calibration, 15, records.append)


def test_bridge_fails_closed_without_enough_positive_markets():
    rows = [(sample(0), (0,) * 6)]
    report = bridge.evaluate(rows, [], [], 15, lambda r: pytest.fail("emitted on missing support"))
    assert report["status"] == "INSUFFICIENT_MATCHED_CLASS_SUPPORT"


def test_runner_refuses_sealed_phase_before_opening_any_market_packet(monkeypatch, tmp_path, capsys):
    import sys

    from research_sledgehammer_cohort import Registry

    start = bridge.NEW_RECORDING_START + 900
    spans = {phase: (start + i * 1800, start + i * 1800 + 900)
             for i, phase in enumerate(bridge.PHASES)}
    registry = Registry("a" * 64, spans, start - 10)
    monkeypatch.setattr(bridge, "preflight", lambda: None)
    monkeypatch.setattr(bridge, "guard_cohort", lambda plan: None)
    monkeypatch.setattr(bridge, "registry", lambda path, digest: registry)
    monkeypatch.setattr(bridge, "protocol_sha256", lambda: "b" * 64)
    monkeypatch.setattr(bridge, "utc_now", lambda: spans["prospective"][1] - 1)
    monkeypatch.setattr(bridge, "pinned_json", lambda path, pin: {
        "kalshi_bridge_90235": {"protocol_sha256": "b" * 64, "btc_frozen_at": start - 5}
    })
    monkeypatch.setattr(bridge, "phase_quotes", lambda *args: pytest.fail("opened sealed quote packet"))
    monkeypatch.setattr(bridge, "load_context", lambda *args: pytest.fail("opened sealed context packet"))
    argv = ["bridge", "--registry", str(tmp_path / "registry"), "--registry-sha256", "a" * 64,
            "--predictions", str(tmp_path / "result")]
    for name in (*bridge.PHASES, *(phase + "-context" for phase in bridge.PHASES)):
        argv.extend(("--" + name, str(tmp_path / name), "--" + name + "-sha256", "a" * 64))
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as error:
        bridge.main()
    assert error.value.code == 2
    assert "matured dataset" in capsys.readouterr().err
    assert not (tmp_path / "result").exists()


def test_cli_through_pinned_quote_and_context_packets(monkeypatch, tmp_path, capsys):
    from dataclasses import asdict
    from datetime import datetime, timezone
    import gzip
    import json
    import sys
    from hashlib import sha256

    start = 1_800_000_000
    spans = {phase: (start + i * 6300, start + i * 6300 + 5400)
             for i, phase in enumerate(bridge.PHASES)}
    stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    rule_bytes = b"Synthetic settlement rules, software test only."
    rule_pin = sha256(rule_bytes).hexdigest()
    model_pin = "b" * 64

    def put(path, content):
        blob = json.dumps(content, separators=(",", ":")).encode() if not isinstance(content, bytes) else content
        path.write_bytes(blob)
        return sha256(blob).hexdigest()

    reg_path = tmp_path / "reg.json"
    protocol = bridge.protocol_sha256()
    reg_pin = put(reg_path, {"schema": "sledgehammer-cohort.v1",
                             "windows": {phase: [stamp(lo), stamp(hi)] for phase, (lo, hi) in spans.items()},
                             "registered_at": stamp(start - 10),
                             "protected_windows": {"frozen_other_study": [stamp(start + 99_000), stamp(start + 99_900)]},
                             "kalshi_bridge_90235": {"protocol_sha256": protocol, "btc_frozen_at": start - 20,
                                                    "rule_document_sha256": rule_pin, "btc_model_sha256": model_pin,
                                                    "official_index": "INDEX"}})
    monkeypatch.setattr(bridge, "preflight", lambda: None)
    monkeypatch.setattr(bridge, "utc_now", lambda: spans["prospective"][1] + 1)
    monkeypatch.setattr(bridge, "HORIZONS", (15,))
    destination = tmp_path / "predictions.jsonl"
    argv = ["bridge", "--registry", str(reg_path), "--registry-sha256", reg_pin, "--predictions", str(destination)]
    for phase, (lo, hi) in spans.items():
        quotes = tmp_path / phase
        context = tmp_path / (phase + "-context")
        quotes.mkdir()
        context.mkdir()
        markets, refs, quote_count, terms_list = [], [], 0, []
        for opening in range(lo, hi, 900):
            ticker = str(opening)
            cols = ("t", "quote_age", "ub", "ua", "ubs", "uas", "db", "da", "dbs", "das")
            tape = []
            for t in range(80):
                up = .06 if t < 35 else .035 if t < 38 else .039 if t < 42 else .065
                tape.append([t, 0, up, up + .01, 3, 3, .99 - up, 1. - up, 3, 3])
            markets.append({"opens_at": stamp(opening), "closes_at": stamp(opening + 900), "ticker": ticker,
                            "fee_multiplier": 1., "cols": cols, "rows": tape})
            quote_count += len(tape)
            terms_list.append(asdict(replace(terms(), ticker=ticker, close=opening + 900, rule_sha256=rule_pin)))
            for t in range(30, 66, 5):
                at = opening + t
                ticks = tuple(Tick("INDEX", j, j + .25, 50_000. + j - opening) for j in range(at - 31, at, 5))
                refs.append(asdict(bridge.Context(ticker, at, at - 1, at - .9, at - .8, at - .7,
                                                 .65, .7, ticks[-1], (), ticks[:-1])))
        quote_blob = gzip.compress(b"".join(json.dumps(market, separators=(",", ":")).encode() + b"\n"
                                             for market in markets))
        quote_digest = put(quotes / "kalshi.jsonl.gz", quote_blob)
        quote_pin = put(quotes / "manifest.json", {"registry_sha256": reg_pin, "phase": phase,
                                                  "since": stamp(lo), "until_exclusive": stamp(hi),
                                                  "quote_clock": "actual_local_receipt",
                                                  "market_count": len(markets), "kalshi_quote_rows": quote_count,
                                                  "files": {"kalshi.jsonl.gz": {"sha256": quote_digest,
                                                                               "bytes": len(quote_blob)}}})
        put(context / "rule.txt", rule_bytes)
        terms_pin = put(context / "markets.json", terms_list)
        ref_pin = put(context / "context.jsonl", b"".join(json.dumps(row).encode() + b"\n" for row in refs))
        context_pin = put(context / "manifest.json", {"schema": bridge.SCHEMA, "registry_sha256": reg_pin,
                                                      "phase": phase, "span": [lo, hi], "context_rows": len(refs),
                                                      "context_sha256": ref_pin, "markets_sha256": terms_pin,
                                                      "model_sha256": model_pin, "rule_document_sha256": rule_pin})
        for key, path, pin in ((phase, quotes, quote_pin), (phase + "-context", context, context_pin)):
            argv.extend(("--" + key, str(path), "--" + key + "-sha256", pin))
    monkeypatch.setattr(sys, "argv", argv)
    bridge.main()
    report = json.loads(capsys.readouterr().out)
    assert report["results"]["15"]["status"] == "MATCHED_RESEARCH_REPLAY"
    assert report["results"]["15"]["groups"]["all"]["markets"] == 6
    contents = destination.read_bytes()
    assert report["prediction_sha256"] == sha256(contents).hexdigest()
    assert all("probabilities" in json.loads(line) for line in contents.splitlines())
    with pytest.raises(SystemExit):
        bridge.main()
    assert destination.read_bytes() == contents
