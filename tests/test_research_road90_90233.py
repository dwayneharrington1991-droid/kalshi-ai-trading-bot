from dataclasses import replace

import numpy as np
import pytest

import research_road90_interval_calibration as ic
import research_road90_venue_impact as vi

SCOPE = ic.Scope("a" * 64, 15, "executable_peak_bid")


def _row(i, observed=.80, *, regime="slow"):
    t = i * 900
    return ic.Row(str(i), t, "UP", t + 60, regime, t + 59, .4, .7, observed, t + 75 if observed is not None else None)


def test_price_interval_calibration_is_market_weighted_and_never_uses_assessment():
    rows = [_row(i) for i in range(22)]
    rows.extend(replace(rows[0], side="DOWN", outcome=.9) for _ in range(1))
    model = ic.calibrate(rows, SCOPE)
    assert model.resolved_markets == 22 and model.correction == pytest.approx(.1)
    measures = ic.assess(model, [_row(25, .78), _row(26, None, regime="fast")])["all"]
    assert measures["adjusted_coverage_resolved"] == 1 and measures["raw_coverage_resolved"] == 0
    assert measures["unresolved"] == 1
    with pytest.raises(ValueError, match="overlaps"):
        ic.assess(model, [_row(0)])
    with pytest.raises(ValueError, match="matured"):
        ic.calibrate([replace(rows[0], known_at=70)], SCOPE)


def test_settlement_price_is_not_a_tradable_bid_for_interval_calibration():
    with pytest.raises(ValueError, match="unexecutable"):
        ic.calibrate([_row(0, 1.)], SCOPE)


def test_impact_is_causal_and_target_never_reuses_examined_days():
    price = np.ones(180) * 50_000
    price[57:] = 49_980.
    buy, sell, count = (np.ones(180) for _ in range(3))
    before = vi._impact((price, buy, sell, count), 60, 1)
    price[65:] = 500_000
    buy[63:] = 500.
    assert vi._impact((price, buy, sell, count), 60, 1) == before
    assert vi.DAYS[0] == "2026-10-17"


def test_venue_fit_scores_unseen_fixture_and_uncertainty_on_aligned_rows():
    def period(base):
        return [(base + i * 305, 1, (float(i % 2),) * 16, i % 2) for i in range(160)]
    fit, cal, assess = (period(base) for base in (0, 60_000, 120_000))
    report = vi.evaluate(fit, cal, assess, 15)
    assert report["resolved"] == 160
    assert set(report["scores"]) == set(vi.FAMILIES)
    assert not report["demonstrated_increment"]
    with pytest.raises(ValueError, match="overlap"):
        vi.evaluate(fit, cal, cal, 15)


def test_warning_deducts_each_latency_and_rejects_late_receipt_of_an_old_quote():
    from research_road90_warning_clock import Clock, EntryQuote, measure

    clocks = Clock(100., 101., 102., 103., 104., 106.)
    replay = lambda quote, reaction=5: measure(clocks, 117., reaction, quote, locked_ask=.05, closing=130.)
    assert replay(EntryQuote(109., 112., .05, 3.))["status"] == "entry_unobserved"
    result = replay(EntryQuote(111., 112., .05, 3.))
    assert result["status"] == "usable_with_observed_quote" and result["remaining_lead_s"] == 6
    assert replay(EntryQuote(111., 112., .05, 3.), 15)["status"] == "late_or_developing"


def test_interval_runner_refuses_sealed_outcome_before_opening_files(tmp_path):
    import research_road90_interval_runner as runner
    from research_sledgehammer_cohort import Registry

    plan = Registry("b" * 64, {"prospective": (0, 900)}, -1)
    with pytest.raises(ValueError, match="sealed"):
        runner._packet(tmp_path / "not_present", "a" * 64, plan, "prospective", SCOPE, 899)


def test_different_tickers_cannot_inflate_one_calibration_market():
    first = _row(0)
    with pytest.raises(ValueError, match="duplicate"):
        ic.calibrate([first, replace(first, market="duplicate-under-other-name")], SCOPE)


def test_manifest_builder_pins_only_the_exact_publisher_checksum(tmp_path):
    import hashlib
    import json

    for day in vi.DAYS:
        name = f"BTCUSDT-trades-{day}.zip"
        (tmp_path / (name + ".CHECKSUM")).write_text(f'{"a" * 64}  {name}\n', encoding="ascii")
    path = tmp_path / "manifest.json"
    pin = vi.write_manifest(tmp_path, path)
    assert pin == hashlib.sha256(path.read_bytes()).hexdigest()
    assert set(json.loads(path.read_bytes())["days"]) == set(vi.DAYS)
    with pytest.raises(FileExistsError):
        vi.write_manifest(tmp_path, path)
