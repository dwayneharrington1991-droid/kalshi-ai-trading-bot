import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_xex_frozen as frozen  # noqa: E402


def test_frozen_models_match_the_preregistered_digests():
    root = Path(__file__).resolve().parents[1]
    for spec in frozen.TESTS.values():
        raw, _ = frozen.load_frozen_model(root / spec["model"], spec["sha256"])
        assert hashlib.sha256(raw).hexdigest() == spec["sha256"]


def test_changed_frozen_model_is_rejected(tmp_path):
    model = tmp_path / "model.json"
    model.write_text('{"threshold": 0.6}\n')

    with pytest.raises(ValueError, match="Frozen model digest mismatch"):
        frozen.load_frozen_model(model, "0" * 64)
