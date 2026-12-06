from pathlib import Path
import hashlib
import json
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from research_master_recorder_identity import candidate_identity, canonical_sha, match  # noqa: E402


def test_registry_selection_checks_engine_artifacts_and_transform_code(tmp_path):
    (tmp_path / "scalp_master.py").write_bytes(b"# recorder\r\n")
    (tmp_path / "smart_scalp_service.py").write_bytes(b"# service\n")
    (tmp_path / "scalp_opportunity.py").write_text("MODEL_SHA='tox-id'\nCHART2_SHA='chart-id'\n")
    observed = {"tox": "xex-tox:tox-id", "chart2": "xex-chart2:chart-id",
                "flow": "flow:" + canonical_sha([tmp_path / "scalp_master.py"]),
                "mom": "mom:" + canonical_sha([tmp_path / "scalp_master.py", tmp_path / "smart_scalp_service.py"])}
    keys = candidate_identity(tmp_path, observed)
    paths = []
    for index, versions in enumerate((keys, {**keys, "D": "different"})):
        p = tmp_path / f"proposal{index}.json"
        raw = json.dumps({"master_v1": {"versions_by_head": {"future_bid_120": versions}}}).encode()
        p.write_bytes(raw)
        p.with_suffix(".json.sha256").write_text(f"{hashlib.sha256(raw).hexdigest()}  {p.name}\n")
        paths.append(p)
    assert match(keys, paths)["registry"] == str(paths[0])
    with pytest.raises(ValueError, match="artifact"):
        candidate_identity(tmp_path, {**observed, "tox": "unknown"})
    (tmp_path / "smart_scalp_service.py").write_text("# new hook\n")
    with pytest.raises(ValueError, match="transform"):
        candidate_identity(tmp_path, observed)
