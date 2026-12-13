import research_road90_timed_calls as t


def test_first6_distinguishes_preopen_availability_from_late_publication():
    common = {"reference_source": "verified_btc_reference"}
    early = t.first6(900, 910, 900, [898, 899], label_receipt=1267, **common)
    late = t.first6(900, 910, 900, [899, 907], label_receipt=1267, **common)
    assert early.strict_clock_comparable and early.label_anchor == 1260
    assert late.status == "post_open_publication_only" and not late.strict_clock_comparable
    assert t.first6(900, 910, 900, [899], label_receipt=1260, **common).status == "premature_six_minute_label"


def test_final5_preserves_paper_quote_lead_and_strict_score_distinction():
    assert t.final5(900, 1501, 1498, profile="paper").status == "paper_only_quote_lead_excluded_from_strict_score"
    assert t.final5(900, 1501, 1498, profile="live_experimental").status == "missing_or_invalid_quote_receipt"
    assert t.final5(900, 1507, 1505, profile="paper").status == "recorded_grace_window"
    assert t.final5(900, 1507, 1505, profile="live_experimental").status == "outside_profile_grace"


def test_final5_label_anchor_remains_settlement_not_grace_plus_300():
    after_grace = t.final5(900, 1508, 1505, profile="paper", result_receipt=1800,
                           source="official_kalshi_settlement")
    assert after_grace.label_anchor == 1800 and not after_grace.strict_clock_comparable
    assert t.final5(900, 1500, 1500, profile="paper", result_receipt=1799,
                    source="official_kalshi_settlement").status == "unverified_or_premature_settlement"
    assert t.final5(900, 1511, None, profile="paper", unavailable=True).status == "late_wait"
