"""Synthetic tests of the corrected per-horizon labeller (COMMAND 90310). They test the logic only, not any market result."""
from scripts.research_road90_target_relabel_90310 import LABEL_VERSION, differs_across_horizons, horizon_confirm_labels

H = ("30", "60", "120", "240")


def net(bid):                       # fixed fill at 0.50, no fee: net = bid - fill
    return None if bid is None else bid - 0.50


def run(quotes, horizons=H, **kw):
    args = dict(net=net, target=0.10, stop=0.20, latency_s=2.0, last_exit_s=900.0)
    args.update(kw)
    return horizon_confirm_labels(0.0, quotes, horizons, **args)


def test_label_version_is_separate_from_producer():
    assert LABEL_VERSION == "horizon-confirm-v3"


def test_late_confirmation_is_a_miss_for_short_horizons_only():
    # target reached at t=50 and still held at t=55: confirmed inside 60 s, not inside 30 s
    labels = run([(10, 0.50), (50, 0.61), (55, 0.62)])
    assert labels == {"30": False, "60": True, "120": True, "240": True}
    assert differs_across_horizons(labels)


def test_crossing_that_does_not_persist_is_not_confirmed():
    labels = run([(20, 0.61), (21, 0.55), (30, 0.50)])   # crossed at 20, fell back before latency elapsed
    assert all(v is False for v in labels.values())


def test_stop_before_confirmation_sets_false_for_every_pending_horizon():
    labels = run([(5, 0.29), (40, 0.80), (45, 0.80)])     # stop at 5 (net -0.21), then a later target touch
    assert all(v is False for v in labels.values())


def test_no_quotes_is_unscored_not_a_miss():
    assert run([]) == {"30": None, "60": None, "120": None, "240": None}


def test_confirmation_exactly_on_deadline_counts_and_one_after_does_not():
    labels = run([(27.0, 0.61), (30.0, 0.62)], horizons=("30",))   # confirm at 30 >= 27 + 2 and <= deadline 30
    assert labels == {"30": True}
    labels = run([(31.0, 0.61), (33.5, 0.62)], horizons=("30",))   # nothing observed inside the 30 s window
    assert labels == {"30": None}


def test_last_exit_cap_applies_to_long_horizons():
    labels = run([(100, 0.61), (110, 0.62)], last_exit_s=105.0)
    assert labels["240"] is False and labels["120"] is False


def test_identical_flags_are_not_forced_when_paths_differ():
    labels = run([(1, 0.61), (3.5, 0.62), (200, 0.10)])
    assert labels["30"] is True and labels["240"] is True
    assert not differs_across_horizons(labels)
