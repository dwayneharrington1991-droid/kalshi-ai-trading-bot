from dataclasses import replace

import pytest

import research_road90_flip_gate as g

PIN = "a" * 64
SCOPE = g.Scope(PIN, 20, 2, 5, 10, 1)


def row(index, *, p=.96, verified=True):
    opened = 3600 * index
    t = opened + 60
    return g.Observation(str(index), opened, "UP", t, t + 1, PIN, 20, p, .004, False,
                         t + 15 if verified else None, t + 20 if verified else None,
                         t + 40 if verified else t + 2, g.EntryReceipt(t + 9, .004, 3) if verified else None)


def test_entry_and_usable_lead_are_distinct_from_correct_direction():
    original = row(0)
    assert g.verdict(original, SCOPE) == "usable_correct"
    assert g.verdict(replace(original, onset_at=65), SCOPE) == "correct_too_late"
    assert g.verdict(replace(original, entry=replace(original.entry, ask=.005)), SCOPE) == "correct_but_unexecutable"
    assert g.verdict(replace(original, entry=None), SCOPE) == "correct_entry_unobserved"
    assert g.verdict(replace(original, emitted_at=76), SCOPE) == "already_developing"
    assert g.verdict(row(0, verified=False), SCOPE) == "unresolvable"


def test_repeated_rows_cannot_qualify_a_tiny_number_of_markets():
    cohort = [replace(row(i), side=side) for i in range(13) for side in ("UP", "DOWN")]
    gate, report = g.qualify(cohort, SCOPE)
    assert gate.threshold is None
    assert report[.90]["called_markets"] == 13
    assert report[.90]["repeated_rows_excluded"] == 13


def test_frozen_gate_and_chronological_unresolvable_counts():
    gate, _ = g.qualify([row(i) for i in range(1, 220)], SCOPE)
    assert gate.threshold == .65
    with pytest.raises(ValueError, match="overlaps"):
        g.assess(gate, [row(219)])
    results = g.assess(gate, [row(220), row(221, verified=False), row(222, p=.60)])
    assert results["called_markets"] == 2 and results["abstained_markets"] == 1
    assert results["statuses"] == {"usable_correct": 1, "unresolvable": 1}
    assert results["usable_precision_all_called"] == .5


def test_different_model_and_overlapping_markets_are_refused():
    with pytest.raises(ValueError, match="producer"):
        g.qualify([replace(row(0), model_sha256="b" * 64)], SCOPE)
    with pytest.raises(ValueError, match="overlapping"):
        g.qualify([row(0), replace(row(0), market="other", opened_at=10)], SCOPE)


def test_band_and_hour_blocks_are_fixed_before_qualification():
    cheap = replace(SCOPE, band_low=.001, band_high=.005)
    with pytest.raises(ValueError, match="forecast clock or producer"):
        g.qualify([replace(row(1), entry_ask=.50)], cheap)
    # Same count, but four decisions per hour are not four independent hour blocks.
    originals = [row(i) for i in range(125)]
    compressed = []
    for i, x in enumerate(originals):
        shift = i * 2700
        compressed.append(replace(x, opened_at=x.opened_at-shift, decision_at=x.decision_at-shift,
                                  emitted_at=x.emitted_at-shift, onset_at=x.onset_at-shift,
                                  confirmed_at=x.confirmed_at-shift, observed_through=x.observed_through-shift,
                                  entry=replace(x.entry, received_at=x.entry.received_at-shift)))
    gate, details = g.qualify(compressed, cheap)
    assert details[.90]["called_markets"] == 125 and details[.90]["called_hour_blocks"] == 32
    assert gate.threshold is None
