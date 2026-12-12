"""Frozen label tests (R90-182). Synthetic series only; no predictive claim."""
import research_road90_labels as LB


def test_ask_rise_detects_first_onset_within_15_s():
    ask = [(0.0, 0.40), (4.0, 0.41), (9.0, 0.42), (12.0, 0.45)]
    assert LB.ask_rise_2c(ask, t0=0.0) == 9.0


def test_ask_rise_ignores_moves_after_15_s():
    ask = [(0.0, 0.40), (16.0, 0.50)]
    assert LB.ask_rise_2c(ask, t0=0.0) is None


def test_ask_rise_uses_price_known_at_t0_not_later():
    ask = [(-5.0, 0.30), (0.0, 0.40), (3.0, 0.42)]
    assert LB.ask_rise_2c(ask, t0=0.0) == 3.0   # 0.42 - 0.40 >= 0.02


def test_exec_reversal_needs_a_bid_drop_of_two_cents():
    assert LB.exec_reversal([(0.0, 0.50), (5.0, 0.48)], 0.0, 10.0) is True
    assert LB.exec_reversal([(0.0, 0.50), (5.0, 0.49)], 0.0, 10.0) is False


def test_scalp_profit_requires_bid_above_entry_plus_fee():
    # entry ask 0.40; bid 0.60 gives gross 0.20 far above fee; bid 0.41 gives gross 0.01 below fee
    assert LB.scalp_profit([(0.0, 0.39), (5.0, 0.60)], entry_ask=0.40, t0=0.0, horizon_s=10.0) is True
    assert LB.scalp_profit([(0.0, 0.39), (5.0, 0.41)], entry_ask=0.40, t0=0.0, horizon_s=10.0) is False


def test_settlement_label_is_none_without_official_result():
    assert LB.settle_reversal(0.6, None) is None
    assert LB.settle_reversal(0.6, "no") is True
    assert LB.settle_reversal(0.6, "yes") is False


def test_warning_must_lead_onset_by_5_to_120_seconds():
    assert LB.is_anticipatory(tw=10.0, t_onset=20.0) is True     # 10 s lead
    assert LB.is_anticipatory(tw=19.0, t_onset=20.0) is False    # 1 s lead: too late to count
    assert LB.is_anticipatory(tw=10.0, t_onset=None) is False


def test_registered_digest_is_stable():
    assert LB.registered_digest() == LB.registered_digest()
    assert len(LB.registered_digest()) == 64
