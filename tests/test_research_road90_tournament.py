import numpy as np

import research_road90_tournament as tournament


def tape(n=100):
    t = np.arange(n) * 60
    p = 10_000.0 * np.exp(np.arange(n) * .0002)
    return np.column_stack((t, p, p * 1.001, p * .999, np.ones(n)))


def test_catalogue_first_batch_and_unique_definitions():
    rows = tournament.strategies()
    assert len({s.id for s in rows}) == 100
    assert {s.family for s in rows[:25]} == set(tournament.FAMILIES)
    assert {s.confidence for s in rows[:25]} == {.5}


def test_features_are_causal_and_gap_is_not_relabelled_as_a_flat_move():
    data = tape()
    features = tournament.feature_matrices(data)
    modified = data.copy()
    modified[61:, 1:4] *= 2
    after = tournament.feature_matrices(modified)
    for key, before in features[4].items():
        np.testing.assert_array_equal(before[:31], after[4][key][:31])
    data[62, 4] = 0
    shared = tournament.feature_matrices(data)
    times, _, known, _, _ = tournament.samples(data, 2, "direction", shared)
    assert not known[np.where(times == (60 + 1) * 60)[0][0]]
    assert (63 + 1) * 60 not in times


def test_abstentions_and_unresolved_calls_do_not_become_correct():
    p = np.array([.8, .8, .52, .8])
    base = np.array([.55, .45, .52, .55])
    y = np.array([True, False, True, True])
    known = np.array([True, True, True, False])
    report = tournament.metrics(p, base, y, known, .6, reversal=True)
    assert report["calls"] == 3
    assert report["correct"] == report["wrong"] == report["unresolved_calls"] == 1
    assert report["recall_positive"] == .5
    assert report["matched_accuracy_gain"] == -.5


def test_assessment_blocks_do_not_claim_small_samples():
    p = np.full(20, .8)
    assert tournament._interval(p, p, p > 0, p > 0, np.arange(20) * 60, .7, False, 10) is None
