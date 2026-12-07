"""Match exactly one proposed MASTER executable registry to observed recorder identities."""
import argparse
import ast
import hashlib
import json
from pathlib import Path

MAPPING = {"A": "chart2", "B": "flow", "D": "mom", "I": "tox"}


def canonical_sha(parts):
    inner = b"".join(hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).digest() for p in parts)
    return hashlib.sha256(inner).hexdigest()


def candidate_identity(scripts, recorder):
    """Calculate expected transform ids from audited files, without importing live modules."""
    scalp = scripts / "scalp_master.py"
    service = scripts / "smart_scalp_service.py"
    if set(recorder) != set(MAPPING.values()) or not all(isinstance(v, str) and v for v in recorder.values()):
        raise ValueError("incomplete observed engine identities")
    opportunity = scripts / "scalp_opportunity.py"
    constants = {}
    for node in ast.parse(opportunity.read_bytes()).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("MODEL_SHA", "CHART2_SHA"):
                    constants[target.id] = ast.literal_eval(node.value)
    if (recorder["tox"] != "xex-tox:" + constants["MODEL_SHA"]
            or recorder["chart2"] != "xex-chart2:" + constants["CHART2_SHA"]):
        raise ValueError("observed model artifact does not match this build")
    expected = {"mom": "mom:" + canonical_sha([scalp, service]), "flow": "flow:" + canonical_sha([scalp])}
    if any(recorder[k] != value for k, value in expected.items()):
        raise ValueError("observed recorder transform identities do not match this build")
    return {key: recorder[name] for key, name in MAPPING.items()}


def match(observed, proposals):
    if set(observed) != set(MAPPING) or any(not isinstance(value, str) or not value for value in observed.values()):
        raise ValueError("all four exact recorder versions are required")
    choices = []
    for path in proposals:
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        pin = path.with_suffix(".json.sha256").read_text().split()
        if pin != [digest, path.name]:
            raise ValueError(f"proposal checksum mismatch: {path.name}")
        registry = json.loads(raw)
        heads = registry["master_v1"]["versions_by_head"]
        if heads and all(versions == observed for versions in heads.values()):
            choices.append({"registry": str(path), "sha256": digest, "heads": sorted(heads)})
    if len(choices) != 1:
        raise ValueError(f"expected one exact recorder proposal, found {len(choices)}")
    return {"status": "RECORDER_MATCH_ONLY", **choices[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recorded-identities", type=Path, required=True,
                        help="sanitized observed recorder version map from the authorized installed build")
    parser.add_argument("--installed-scripts", type=Path, required=True,
                        help="authorized copy of audited code from the running recorder build")
    parser.add_argument("--proposal", action="append", type=Path, required=True)
    args = parser.parse_args()
    try:
        observed = candidate_identity(args.installed_scripts, json.loads(args.recorded_identities.read_text()))
        print(json.dumps(match(observed, args.proposal), allow_nan=False))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
