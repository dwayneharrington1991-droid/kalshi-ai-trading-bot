"""Run the verifier against local stubs; never contact Oracle or Tailscale."""

import sqlite3
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40
MODEL_SHA = "89b70a769112219d1b3094533de1145422900ab2567ba40fa72aefdb2bee8b0e"


@pytest.fixture
def verifier(tmp_path, monkeypatch):
    root = tmp_path / "state"
    code = root / "scalp_code"
    model = code / "scripts" / "logistic_target_hit.json"
    model.parent.mkdir(parents=True)
    model.write_bytes((ROOT / "research_artifacts/scalp2/logistic_target_hit.json").read_bytes())
    (code / "INSTALLED_COMMIT").write_text(SHA + "\n")
    (root / "scalp").mkdir()
    with sqlite3.connect(root / "scalp" / "scalp.sqlite3") as db:
        db.execute("CREATE TABLE events(id, ts, kind, book, detail)")
    with sqlite3.connect(root / "sent.sqlite3") as db:
        for name in ("deliveries", "minute6_deliveries"):
            db.execute(f"CREATE TABLE {name}(id, ticker, at, status)")

    script = tmp_path / "verify.sh"
    text = (ROOT / "deploy/oracle/verify_smart_scalp.sh").read_text()
    script.write_text(text.replace("/home/opc/dual-ai-alerts", str(root))
                      .replace("/home/opc/kalshi-ai-trading-bot/.venv/bin/python", sys.executable))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "systemctl": '#!/bin/bash\nif [[ "$1" == show ]]; then echo "$PPID"; fi\n',
        "tailscale": '#!/bin/bash\ncase "$1" in\n ip) echo 100.64.0.1;;\n status) '
                     """echo '{"Self":{"DNSName":"test.invalid."}}';;"""
                     '\n funnel) echo "No public routes";;\nesac\n',
        "curl": f'''#!/bin/bash
url=${{@: -1}}
case "$url" in
  */healthz) echo '{{"status":"HEALTHY","build_commit":"{SHA}"}}';;
  */api/status)
    if [[ "${{SCALP_TEST_OUTAGE:-}}" == yes ]]; then exit 22; fi
    printf '%s\\n' '{{"mode":"PAPER / SHADOW","live_trading":"DISABLED","telegram":{{"enabled":false}},'
    printf '"generated_at":"%s","status":"WAIT","target_hit_model_sha256":"{MODEL_SHA}"}}\\n' "$(date -u +%FT%TZ)";;
  */scalp) echo '<div id="tp" id="stale" id="score">I BOUGHT</div>';;
  */) if [[ "${{SCALP_TEST_ROOT_SWAP:-}}" == yes ]]; then echo '<div id="score"></div>'; else
        echo '<div id="minimal-opening-card"></div>'; fi;;
esac
''',
    }
    for name, stub in stubs.items():
        path = bin_dir / name
        path.write_text(stub)
        path.chmod(0o700)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")

    def run(scalp=SHA, opening=SHA):
        return subprocess.run(["bash", str(script), scalp, opening], capture_output=True, text=True, timeout=10)

    return run


def test_readonly_verifier_passes_a_healthy_fixture(verifier):
    result = verifier()
    assert result.returncode == 0, result.stderr
    assert "expected model" in result.stdout


def test_wrong_release_fails_closed_before_dashboard_checks(verifier):
    result = verifier(scalp="b" * 40)
    assert result.returncode != 0 and "release mismatch" in result.stderr
    result = verifier(opening="b" * 40)
    assert result.returncode != 0 and "8768 health or release does not match" in result.stderr


def test_status_http_failure_fails_closed(verifier, monkeypatch):
    monkeypatch.setenv("SCALP_TEST_OUTAGE", "yes")
    assert verifier().returncode != 0


def test_wrong_dashboard_at_tailnet_root_fails_even_with_http_200(verifier, monkeypatch):
    monkeypatch.setenv("SCALP_TEST_ROOT_SWAP", "yes")
    result = verifier()
    assert result.returncode != 0 and "did not render the opening dashboard" in result.stderr


@pytest.mark.parametrize("case,success", [
    ("healthy", True), ("sender_inactive", False), ("http_error", False),
    ("invalid_json", False), ("stale", False), ("wrong_mode", False),
    ("account_inactive", False), ("account_state_missing", False), ("account_state_leaks_credentials", False),
])
def test_installer_only_reports_success_for_both_active_units_and_fresh_paper_state(tmp_path, case, success):
    installer = (ROOT / "deploy/oracle/install_smart_scalp.sh").read_text()
    # Run only the read-only postflight with stub commands. No install actions are executed.
    marker = "for unit in kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account; do"
    postflight = installer[installer.index(marker):].replace(
        "/home/opc/kalshi-ai-trading-bot/.venv/bin/python", sys.executable
    ).replace("/home/opc/dual-ai-alerts", tmp_path.as_posix())
    (tmp_path / "scalp").mkdir()
    if case != "account_state_missing":
        state = {"health": "NOT_CONFIGURED", "reason": "no read-only key configured on the server"}
        if case == "account_state_leaks_credentials":
            state["reason"] = "-----BEGIN PRIVATE KEY-----"
        (tmp_path / "scalp" / "account_state.json").write_text(json.dumps(state))
    commands = """
set -Eeuo pipefail
systemctl() { [[ "$CASE" != sender_inactive || "${@: -1}" != kalshi-scalp-telegram ]] && [[ "$CASE" != account_inactive || "${@: -1}" != kalshi-scalp-account ]]; }
curl() {
  case "$CASE" in
    http_error) return 22 ;;
    invalid_json) echo '<html>unready</html>'; return ;;
  esac
  stamp=$(date -u +%FT%TZ)
  mode='PAPER / SHADOW'
  [[ "$CASE" != stale ]] || stamp='2000-01-01T00:00:00Z'
  [[ "$CASE" != wrong_mode ]] || mode='LIVE'
  printf '{"generated_at":"%s","mode":"%s","live_trading":"DISABLED","status":"WAIT"}\\n' "$stamp" "$mode"
}
"""
    script = tmp_path / "postflight.sh"
    script.write_text(commands + postflight)
    result = subprocess.run(
        ["bash", str(script)], env={"PATH": "/usr/bin:/bin", "CASE": case, "SHA": SHA},
        capture_output=True, text=True, timeout=10,
    )
    assert (result.returncode == 0) is success
    assert ("INSTALL_OK" in result.stdout) is success


def test_verifier_blocks_secret_like_account_state_without_printing_it(verifier, tmp_path):
    path = tmp_path / "state/scalp/account_state.json"
    path.write_text(json.dumps({"health": "CONNECTED", "reason": "KALSHI-ACCESS fixture-sensitive-value"}))
    reply = verifier()
    assert reply.returncode != 0 and "credential material in account state" in reply.stderr
    assert "fixture-sensitive-value" not in reply.stdout + reply.stderr
