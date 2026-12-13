"""Audit FIRST 6 MIN and FINAL 5 MIN evidence for research, without changing either service."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Audit:
    status: str
    nominal_decision: float
    label_anchor: float
    feature_cutoff: float
    strict_clock_comparable: bool


def _number(x):
    return type(x) in (float, int) and abs(x) <= 1e12 and math.isfinite(x)


def first6(opened, lock_at, candle_end, receipts, *, reference_source, label_receipt=None):
    """Opening feature intervals and their availability are distinct clocks."""
    if not _number(opened):
        raise ValueError("invalid market opening")
    make = lambda status, strict=False: Audit(status, opened, opened + 360, opened, strict)
    if not all(_number(x) for x in (lock_at, candle_end)) or not opened + 10 <= lock_at <= opened + 90:
        return make("outside_recorded_publication_window")
    if candle_end != opened or reference_source != "verified_btc_reference":
        return make("incorrect_open_reference")
    if not receipts or not all(_number(x) and x <= lock_at for x in receipts):
        return make("missing_or_late_feature_receipts")
    strict = max(receipts) <= opened
    if label_receipt is not None and (not _number(label_receipt) or label_receipt < opened + 367):
        return make("premature_six_minute_label", strict)
    return make("opening_receipts_verified" if strict else "post_open_publication_only", strict)


def final5(opened, lock_at, quote_received, *, profile, unavailable=False, result_receipt=None,
           source=None, conflicts=False):
    """Report generation eligibility independently of the stricter research benchmark."""
    if not _number(opened) or profile not in ("paper", "live_experimental") or type(unavailable) is not bool:
        raise ValueError("invalid FINAL 5 MIN research profile")
    nominal = opened + 600
    latest = nominal + (10 if profile == "paper" else 4)
    make = lambda status, strict=False: Audit(status, nominal, opened + 900, nominal, strict)
    if not _number(lock_at) or not nominal <= lock_at < opened + 900:
        return make("outside_minute10")
    if unavailable:
        return make("late_wait") if lock_at > latest and quote_received is None else make("invalid_wait_provenance")
    if lock_at > latest:
        return make("outside_profile_grace")
    earliest_quote = nominal - (2 if profile == "paper" else 0)
    if not _number(quote_received) or not earliest_quote <= quote_received <= lock_at:
        return make("missing_or_invalid_quote_receipt")
    strict = lock_at == nominal and quote_received == nominal
    if conflicts:
        return make("conflicting_settlement", strict)
    if result_receipt is not None and (not _number(result_receipt) or result_receipt < opened + 900
                                       or source != "official_kalshi_settlement"):
        return make("unverified_or_premature_settlement", strict)
    if quote_received < nominal:
        return make("paper_only_quote_lead_excluded_from_strict_score")
    return make("exact_minute10" if strict else "recorded_grace_window", strict)
