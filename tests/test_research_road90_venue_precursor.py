from hashlib import sha256
import zipfile

import numpy as np
import pytest

import research_road90_venue_precursor as b


def test_target_is_rebound_after_cutoff_and_future_changes_do_not_change_features():
    base = np.ones(180) * 50_000
    base[57:] = 49_980
    changed = base.copy()
    changed[64:67] = 49_984
    changed[67:] = 49_995
    other = np.ones(180)
    never = {(t, side): (x, y) for t, side, x, y in b.features_and_labels((base, other, other, other), 10)}
    real = {(t, side): (x, y) for t, side, x, y in b.features_and_labels((changed, other, other, other), 10)}
    assert never[60, 1][0] == real[60, 1][0]
    assert never[60, 1][1] == 0 and real[60, 1][1] == 1
    assert (65, 1) not in real


def test_verified_archive_rejects_sequence_gap(tmp_path):
    day = b.DAYS[0]
    ts = b.day_epoch(day) * 1_000_000
    path = tmp_path / f"BTCUSDT-trades-{day}.zip"
    with zipfile.ZipFile(path, "w") as f:
        f.writestr(f"BTCUSDT-trades-{day}.csv",
                   f"12,50000,1,50000,{ts},true,true\n14,50001,1,50001,{ts+1},false,true\n")
    with pytest.raises(ValueError, match="checksum|SHA"):
        b.read_day(path, day, "0" * 64)
    with pytest.raises(ValueError, match="sequence gap"):
        b.read_day(path, day, sha256(path.read_bytes()).hexdigest())


def test_real_estimators_and_hour_blocks_run_with_controlled_labels():
    def phase(offset):
        return [(offset + i * 305, 1, (.1, .2, .3, .4, float(i % 2), .2, -.1, .1, .5, .6), i % 2)
                for i in range(160)]
    output = b.evaluate([phase(0), phase(60_000), phase(120_000)], 15)
    assert output["assessment_rows"] == 160 and output["positive_rows"] == 80
    assert set(output["models"]) == {"price_only", "price_plus_executed_pressure"}
    assert output["corrected_block_interval"] is not None


def test_missing_followup_is_retained_as_unresolved_in_venue_opportunities():
    price = np.ones(140) * 50_000
    price[57:] = 49_980
    price[75] = np.nan
    volume = np.ones(len(price))
    rows = b.features_and_labels((price, volume, volume, volume), 10)
    assert next(y for t, side, _, y in rows if t == 60 and side == 1) is None
