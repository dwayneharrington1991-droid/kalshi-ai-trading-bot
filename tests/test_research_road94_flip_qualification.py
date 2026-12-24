from dataclasses import replace
from hashlib import sha256
import json

import pytest

from research_road90_dynamic_flip import Sample
from research_road90_reversal_events import Point
from research_road94_dynamic_horizon import observed_lead, paired_failures, score_horizons
from research_road94_flip_appreciation import TARGET
from research_road94_flip_release import Warning, load_qualification, warning_preview


def tape():
    rows = []
    for t in range(241):
        bid = .008 if t < 20 else .20 if t < 42 else .42
        ask = .01 if t < 20 else bid+.01
        rows.append({"t": t, "receipt_t": t, "quote_age": 0., "ub": bid, "ua": ask, "ubs": 4., "uas": 4.})
    return rows


def test_each_dynamic_horizon_uses_its_own_target_deadline_and_retained_exit():
    rows = tape()
    times = [r["t"] for r in rows]
    path = [Point(q["t"], q["t"], q["ub"], q["ua"], 4., 4.) for q in rows[1:]]
    samples = [Sample("K", 1800000000., "UP", 0, 0, h, .01, .008, (), tuple(path[:h]), None, False, True, 0.)
               for h in (30, 60, 120, 240)]
    cases = [(sample, rows, times) for sample in samples]
    result = score_horizons(cases, {30: .23, 60: .35, 120: .9, 240: .40}, .001)
    assert [result[h]["delays"][5]["retained"] for h in (30, 60, 120, 240)] == [0, 1, 0, 1]
    assert [result[h]["deadline"] for h in (30, 60, 120, 240)] == [30, 60, 120, 240]
    assert result[60]["delays"][5]["usable_at_least"][10] is True
    assert result[60]["delays"][5]["usable_at_least"][15] is False
    assert result[60]["delays"][10]["usable_at_least"][10] is False
    assert sum(entry["count"] for entry in paired_failures(result, result, 5)) == 4
    foreign = {**result, 30: {**result[30], "decision": ("other-market", "UP", 0)}}
    with pytest.raises(ValueError, match="identical registered"):
        paired_failures(result, foreign, 5)
    off = replace(samples[0], future=tuple(path))
    with pytest.raises(ValueError, match="wrong quote path"):
        score_horizons([(off, rows, times)], {30: .23}, .001)


def test_actual_lead_deducts_delivery_and_manual_delay_and_requires_observed_clocks():
    fields = dict(source=100., cutoff=101., inference_start=101.25, inference_end=101.75,
                  emitted=102., delivered=104., executable_entry=109., onset=120., reaction=5)
    assert observed_lead(**fields) == {"data_age_at_cutoff_s": 1., "inference_s": .5, "processing_s": .5,
                                      "delivery_s": 2., "lead_s": 11.}
    assert observed_lead(**dict(fields, delivered=None)) is None
    assert observed_lead(**dict(fields, delivered=106.)) is None
    assert observed_lead(**dict(fields, onset=108.))["lead_s"] == -1.


def test_qualification_is_pinned_and_preserves_unresolved_in_denominator(tmp_path):
    path = tmp_path/"qualification.json"
    base = dict(schema="road94-flip-qualification/1", status="APPROVED_FOR_REVIEWED_DELIVERY",
                target=TARGET, cohort="HIGH_UPSIDE", assessment="INDEPENDENT_KALSHI_WITH_COSTS",
                model="queue", model_sha256="a"*64, assessment_sha256="b"*64, registry_sha256="c"*64,
                warning_markets=200, utc_days=7, hits=198, misses=1, unresolved=1,
                conservative_lower_bound=.95, net_lower_bound_dollars=.01, threshold=.94,
                valid_from=10., valid_until=2000., assessment_ended=9., slippage=.001,
                delivery_budget_s=1., reaction_s=5, horizon_s=60)

    def load(fields):
        blob = json.dumps(fields).encode()
        path.write_bytes(blob)
        return load_qualification(path, sha256(blob).hexdigest(), 1002.)

    q = load(base)
    with pytest.raises(ValueError, match="insufficient"):
        load(dict(base, unresolved=41, hits=158))
    with pytest.raises(ValueError, match="digest mismatch"):
        load_qualification(path, "f"*64, 1002.)
    warning = Warning("KXBTC15M-FIXTURE", "DOWN", "queue", "a"*64, 900., 1800., 1001., 1000.,
                      1000., 1001.2, 1001.6, 999.5, .001, .0005, 2., .25, .96, 30., 45., 60, 1010., 1.)
    out = warning_preview(warning, q, 1002.)
    assert out["text"].splitlines() == ["FLIP WARNING — DOWN · KXBTC15M-FIXTURE", "0.1% | Dynamic target 25%",
                                        "Estimated reversal 30s | Time to target 45s"]
    assert warning_preview(warning, q, 1004.) is None
    assert warning_preview(replace(warning, model_sha256="c"*64), q, 1002.) is None
    assert warning_preview(replace(warning, onset_s=15.), q, 1002.) is None
    assert warning_preview(replace(warning, displayed_size=.5), q, 1002.) is None
    assert warning_preview(replace(warning, bid=.005), q, 1002.) is None
