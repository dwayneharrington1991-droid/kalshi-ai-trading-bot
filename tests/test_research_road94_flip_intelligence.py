from dataclasses import replace
from hashlib import sha256
import json

import pytest

from research_road90_dynamic_flip import Sample
from research_road94_flip_intelligence import causal_features, fit_family, ledger_row
from research_road94_flip_roster import frozen_model_ids
from research_road94_selective import Row
from research_sledgehammer_cohort import Registry


def test_causal_spike_and_queue_inputs_ignore_later_quotes_and_refuse_a_gap():
    tape = []
    for t in range(26):
        tape.append({"t": t, "quote_age": 0, "ub": .10, "ua": .11, "db": .87, "da": .88,
                     "ubs": 10+t, "uas": 8, "dbs": 9, "das": 12})
    tape[21].update(ub=.40, ua=.41, db=.58, da=.59)
    sample = Sample("m", 1000., "UP", 0, 20, 60, .11, .10, (), (), None, False, False, 1.)
    times = [r["t"] for r in tape]
    vector = causal_features(sample, tape, times, .24)
    assert vector[4] == 0
    assert vector[13] > 0
    assert vector == causal_features(sample, tape[:21], times[:21], .24)
    truncated = tape[:12] + tape[20:]
    assert causal_features(sample, truncated, [r["t"] for r in truncated], .24) is None
    assert causal_features(replace(sample, ask=.12), tape, times, .24) is None


def test_specialist_needs_resolved_independent_correct_and_wrong_markets():
    def dataset(prefix):
        return [(Row(prefix+str(i), 1., 20, "UP", (), .2, (int(i >= 5),),
                     None, None, None, None), (float(i),)) for i in range(10)]
    fit, cal = dataset("fit"), dataset("cal")
    artifact = fit_family(fit, cal, 1)
    assert artifact["calibrator"]["probability"][0] == 0
    assert artifact["calibrator"]["probability"][-1] == 1
    censored = [(replace(r, labels=(None,)) if r.usable == 0 else r, v) for r, v in cal]
    assert fit_family(fit, censored, 1) is None
    assert fit_family(fit, cal[:5] * 20, 1) is None


def test_detached_model_manifest_prevents_late_or_unplanned_artifacts(tmp_path):
    plan = Registry("registry", {"calibration": (1, 10), "prospective": (20, 40)}, 0)
    path = tmp_path / "roster.json"

    def write(at, models):
        raw = json.dumps({"schema": "road94-flip-model-roster/1", "registry_sha256": plan.digest,
                          "target_freeze_sha256": "target", "frozen_at": at, "models": models}).encode()
        path.write_bytes(raw)
        return sha256(raw).hexdigest()

    spec = {"planned_models": ["quote_momentum"]}
    ids = {"quote_momentum": "1" * 64}
    assert frozen_model_ids(spec, plan, "target", path, write(14, ids))[0] == ids
    with pytest.raises(ValueError, match="before prospective"):
        frozen_model_ids(spec, plan, "target", path, write(20, ids))
    with pytest.raises(ValueError, match="every planned"):
        frozen_model_ids(spec, plan, "target", path, write(14, {"A": "2" * 64}))


def test_ledger_abstains_if_quote_or_forecast_arrives_after_its_claimed_clock(monkeypatch):
    monkeypatch.setattr("research_road94_flip_intelligence.predict", lambda *a: {
        "target_price": .24, "probability_by_family": {"quote_momentum": .50}})
    sample = Sample("m", 1000., "UP", 0, 20, 60, .11, .10, (), (), None, False, False, 1.)
    args = ({"frozen_at": 1000.}, "a"*64, "quote_momentum", "quote_momentum", sample, [], [19.])
    assert ledger_row(*args, cutoff=1019., emitted=1019.5, available=1020.)["probability"] == .50
    assert ledger_row(*args, cutoff=1018., emitted=1019.5, available=1020.) is None
    assert ledger_row(*args, cutoff=1019., emitted=1019.5, available=1020.1) is None
