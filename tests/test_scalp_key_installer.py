"""Rehearse only the server-side Bash stage using an inert payload and a fake verifier."""

from base64 import b64encode
from pathlib import Path
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy/windows/Install-ScalpReadOnlyKey.ps1"


@pytest.mark.parametrize("scenario", ["accept", "reject", "existing"])
def test_owner_key_bootstrap_publishes_only_a_verified_initial_setup(tmp_path, scenario):
    bash = SCRIPT.read_text().split("$remote = @'\n", 1)[1].split("\n'@", 1)[0]
    bootstrap = b64encode(bash.replace("__KEY_ID__", "offline-fixture").encode()).decode()
    config = tmp_path / ".config"
    config.mkdir()
    env_file = config / "kalshi-scalp-readonly.env"
    pem_file = config / "kalshi-scalp-readonly.pem"
    if scenario == "existing":
        env_file.write_text("prior settings")
        pem_file.write_text("prior private data")
    verifier = tmp_path / "kalshi-ai-trading-bot/.venv/bin/python"
    verifier.parent.mkdir(parents=True)
    verifier.write_text("""#!/bin/bash
set -eu
test -f "$KALSHI_READONLY_ENV"
test ! -e "$HOME/.config/kalshi-scalp-readonly.env"
test ! -e "$HOME/.config/kalshi-scalp-readonly.pem"
[[ "$SCENARIO" == accept ]]
""")
    verifier.chmod(0o700)
    result = subprocess.run(
        ["bash", "-c", f"bash <(printf %s {bootstrap} | base64 -d)"], input="inert payload", text=True, capture_output=True,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "SCENARIO": scenario}, timeout=10,
    )
    assert "inert payload" not in result.stdout + result.stderr
    assert [p.name for p in config.glob(".kalshi-scalp-key.*")] == [".kalshi-scalp-key.lock"]
    if scenario == "accept":
        assert result.returncode == 0, result.stderr
        assert pem_file.read_text() == "inert payload"
        assert str(pem_file) in env_file.read_text()
        assert pem_file.stat().st_mode & 0o777 == env_file.stat().st_mode & 0o777 == 0o600
    elif scenario == "existing":
        assert result.returncode != 0
        assert env_file.read_text() == "prior settings" and pem_file.read_text() == "prior private data"
    else:
        assert result.returncode != 0
        assert not env_file.exists() and not pem_file.exists()
