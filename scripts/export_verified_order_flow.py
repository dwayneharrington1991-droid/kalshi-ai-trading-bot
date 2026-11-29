"""Convert a private receipt-proven capture to a new isolated competition export."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import timedelta
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from research_order_flow_value import TARGETS, _load_spec, _ts, load_records
from research_trade_windows import VENUES, build_trade_family

SCHEMA = "verified-order-flow-v1"


def _coverage(capture, cutoff):
    """Use consecutive verified checkpoints from a single trade-channel session."""
    if capture.get("channel") != "trades" or not capture.get("coverage"):
        return None
    expected_start, coverage_start, session = None, None, None
    for row in capture["coverage"]:
        certified = _ts(row["received_at"], "coverage checkpoint receipt")
        if certified > cutoff:
            continue
        start = _ts(row["from"], "coverage checkpoint start")
        end = _ts(row["through"], "coverage checkpoint end")
        if not start < end <= certified:
            raise ValueError("invalid coverage checkpoint chronology")
        if end <= cutoff - timedelta(seconds=300):
            continue
        if (row.get("gap_free") is not True or not isinstance(row.get("session_id"), str)
                or not row["session_id"].strip()):
            return None
        if expected_start is not None and (start != expected_start or row["session_id"] != session):
            return None
        if coverage_start is None:
            coverage_start, session = start, row["session_id"]
        expected_start = end
    if expected_start != cutoff or coverage_start > cutoff - timedelta(seconds=300):
        return None
    return coverage_start


def _snapshot(family, cutoff, max_age, name):
    if family is None:
        return None
    if family.get("quality") != "VERIFIED" or not family.get("event_at") or not family.get("received_at"):
        return None
    event = _ts(family["event_at"], f"{name} exchange event")
    receipt = _ts(family["received_at"], f"{name} collector receipt")
    if not cutoff - timedelta(seconds=max_age) <= event <= receipt <= cutoff:
        return None
    return family


def _compile(raw, spec, ids, openings):
    if raw.get("schema") != SCHEMA or raw.get("target") != spec["target"]:
        raise ValueError("capture schema or target mismatch")
    earliest, latest, _, _ = TARGETS[spec["target"]]
    opening = _ts(raw["opens_at"], "opening")
    cutoff = _ts(raw["decision_at"], "decision cutoff")
    if (opening.timestamp() % 900 or not spec["isolated_capture_start"] <= cutoff < spec["eval_end"]
            or not opening + timedelta(seconds=earliest) <= cutoff <= opening + timedelta(seconds=latest)):
        raise ValueError("decision outside the registered or target cutoff")
    market = raw["market_id"]
    if not isinstance(market, str) or not market.strip():
        raise ValueError("a canonical market ID is required")
    market = market.strip().upper()
    if market in spec["protected_ids"] or opening in spec["protected_openings"]:
        raise ValueError("capture overlaps a protected market or opening")
    if market in ids or opening in openings:
        raise ValueError("duplicate market or opening")
    ids.add(market)
    openings.add(opening)
    families = {}
    for name in ("price", "walls"):
        family = _snapshot(raw["families"].get(name), cutoff, spec["flow_max_age_s"], name)
        if family is not None:
            families[name] = family

    normalized = {}
    for venue, product in VENUES.items():
        capture = raw["trade_captures"].get(venue, {})
        if capture.get("product") != product:
            continue
        start = _coverage(capture, cutoff)
        if start is not None:
            normalized[venue] = {"product": product, "continuous_coverage": True,
                                 "coverage_started_at": start.isoformat(), "coverage_through_at": cutoff.isoformat(),
                                 "coverage_verified_at": cutoff.isoformat(), "trades": capture["trades"]}
    trade = build_trade_family(spec["target"], opening.isoformat(), cutoff.isoformat(), normalized)
    if trade is not None and _snapshot(trade, cutoff, spec["flow_max_age_s"], "executions") is not None:
        families["trades"] = trade
    # Preserve labelled opportunities and recorded calls even where a feature family fails.
    # A legacy aggregate can never be carried forward as raw execution evidence.
    clean = {key: val for key, val in raw.items() if key not in {"families", "trade_captures"}}
    clean.update(sample_id=market, market_id=market, families=families)
    return clean


def export(capture, capture_sha256, spec_path, spec_sha256, out_dir):
    spec_data = spec_path.read_bytes()
    if hashlib.sha256(spec_data).hexdigest() != spec_sha256:
        raise ValueError("registered spec SHA-256 mismatch")
    with capture.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != capture_sha256:
            raise ValueError("capture SHA-256 mismatch")
    spec = _load_spec(spec_path)
    if spec_data != spec_path.read_bytes():
        raise ValueError("registered spec changed while being read")
    if spec.get("isolated_capture_start") is None or spec["trade_lookback_s"] != 300:
        raise ValueError("require a newly registered isolated capture and exactly 300 seconds of trade coverage")
    ids, openings, missing = set(), set(), Counter()
    input_digest, result_digest = hashlib.sha256(), hashlib.sha256()
    with TemporaryDirectory() as private:
        records = Path(private) / "records.jsonl"
        with capture.open("rb") as source, records.open("wb") as output:
            for index, line in enumerate(source, 1):
                input_digest.update(line)
                if not line.strip():
                    continue
                try:
                    clean = _compile(json.loads(line), spec, ids, openings)
                    encoded = (json.dumps(clean, allow_nan=False) + "\n").encode()
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"invalid capture row {index}: {exc}") from exc
                missing.update(name for name in ("price", "walls", "trades") if name not in clean["families"])
                output.write(encoded)
                result_digest.update(encoded)
        if input_digest.hexdigest() != capture_sha256:
            raise ValueError("capture changed while being read")
        if not ids:
            raise ValueError("capture has no market opportunities")
        load_records(records, spec)  # reuse target label, immutable baseline and schema checks
        report = {"schema": SCHEMA, "target": spec["target"], "capture_sha256": capture_sha256,
                  "spec_sha256": spec_sha256, "opportunities": len(ids), "missing_families": dict(missing),
                  "records_sha256": result_digest.hexdigest()}
        out_dir.mkdir(mode=0o700)
        copyfile(records, out_dir / records.name)
        (out_dir / "MANIFEST.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--capture-sha256", required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.capture, args.capture_sha256, args.spec, args.spec_sha256, args.out)))


if __name__ == "__main__":
    main()
