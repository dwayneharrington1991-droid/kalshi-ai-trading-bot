"""Tests for the unified FLIP WARNING schema. Pure functions; no network, no files."""
import pytest
import research_road90_flip_schema as F

GOOD = dict(side="YES", current_price=0.42, executable_size=35, window_s=120,
            reversal_condition="fractional-cent reversal after 120 s momentum fade")


def test_valid_record_is_research_only_and_not_an_alert():
    r = F.build(GOOD)
    assert r["research_only"] is True and r["alert"] is False and r["order"] is False
    assert r["schema"] == "road90-flip-warning/1" and r["window_s"] == 120


@pytest.mark.parametrize("missing", F.REQUIRED)
def test_each_missing_field_is_refused(missing):
    fields = dict(GOOD)
    fields.pop(missing)
    with pytest.raises(F.SchemaError, match="missing"):
        F.build(fields)


@pytest.mark.parametrize("bad", [
    dict(side="UP"), dict(current_price=0.0), dict(current_price=1.0), dict(current_price="x"),
    dict(executable_size=0), dict(window_s=90), dict(window_s=True), dict(reversal_condition="short"),
])
def test_invalid_values_are_refused(bad):
    with pytest.raises(F.SchemaError):
        F.build({**GOOD, **bad})


def test_sub_cent_price_is_allowed_for_extreme_reversals():
    r = F.build({**GOOD, "current_price": 0.001})
    assert r["current_price"] == 0.001


def test_text_names_side_price_size_window_and_rule():
    text = F.format_text(F.build(GOOD))
    for part in ("YES", "0.4200", "35", "120s", "fractional-cent"):
        assert part in text
    assert F.LABEL in text
