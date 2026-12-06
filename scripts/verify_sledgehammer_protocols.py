"""Verify a registered study's protocol, relevant local imports, and policy before research."""
import argparse
import ast
import hashlib
import json
from pathlib import Path

import research_bid_intervals
import research_exit_confirmation
import research_joint_bid
import research_master_v1_frozen
import telegram_policy
from research_sledgehammer_cohort import pinned_json, registry

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ("scripts/research_bid_intervals.py", "scripts/research_exit_confirmation.py", "scripts/research_joint_bid.py",
         "scripts/research_master_v1_frozen.py", "scripts/export_executed_flow.py", "scripts/snapshot_registered_quotes.py",
         "scripts/export_sledgehammer_registered_quotes.py", "research_artifacts/hznp/target_table_v1.json")
POLICY = ("SCALP_MIN_BUY", "SCALP_PREFERRED_MAX_BUY", "SCALP_MAX_BUY", "SCALP_HIGH_PRICE_MIN_NET",
          "SCALP_VALIDATED_BELOW_MIN", "SCALP_VALIDATED_HIGH_BAND")


def source_hashes():
    found = {}
    pending = [ROOT / name for name in SEEDS]
    while pending:
        path = pending.pop()
        rel = path.relative_to(ROOT).as_posix()
        if rel in found:
            continue
        raw = path.read_bytes()
        found[rel] = hashlib.sha256(raw).hexdigest()
        if path.suffix != ".py":
            continue
        for node in ast.walk(ast.parse(raw)):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for name in modules:
                module = name.replace(".", "/") + ".py"
                for folder in (path.parent, ROOT, ROOT / "src"):
                    local = folder / module
                    if local.is_file():
                        pending.append(local)
                        break
    return dict(sorted(found.items()))


def current():
    return {"bid_protocol_sha256": research_bid_intervals.protocol_sha256(),
            "exit_protocol_sha256": research_exit_confirmation.protocol_sha256(),
            "joint_bid_protocol_sha256": research_joint_bid.protocol_sha256(),
            "master_v1_candidate_protocol_sha256": research_master_v1_frozen.protocol_sha256(),
            "dependency_sha256": source_hashes(),
            "entry_policy": {k: getattr(telegram_policy, k) for k in POLICY}}


def check(path, digest):
    plan = registry(path, digest)
    captured = pinned_json(path, plan.digest)
    mismatches = [key for key, value in current().items() if captured.get(key) != value]
    if mismatches:
        raise ValueError(f"study fingerprints differ: {', '.join(mismatches)}")
    return {"status": "PROTOCOLS_MATCH", "registry_sha256": plan.digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("digest")
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.registry, args.digest)))
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
