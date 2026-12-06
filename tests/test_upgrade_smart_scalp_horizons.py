"""Exercise release/rollback with stubbed Oracle commands and a temporary tree."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA, PRIOR = "a" * 40, "b" * 40


@pytest.mark.parametrize(
    "case,expected",
    [("pass", 0), ("bad_postflight", 5), ("stale_horizon", 5), ("live_mode", 1),
     ("missing_performance", 7), ("stale_performance", 7)],
)
def test_upgrade_only_restarts_scalp_and_restores_previous_code(tmp_path, case, expected):
    root = tmp_path / "ops"
    repo = tmp_path / "repo"
    code = root / "scalp_code"
    code.mkdir(parents=True)
    (root / "scalp").mkdir()
    (root / "scalp" / "telegram.json").write_text(
        '{"delivery_mode":"live_experimental"}' if case == "live_mode" else '{"delivery_mode":"legacy"}')
    journal = root / "scalp" / "scalp.sqlite3"
    journal.write_bytes(b"historical evidence")
    (code / "INSTALLED_COMMIT").write_text(PRIOR + "\n")
    (code / "previous").write_text("prior files")
    repo.mkdir()
    template = (ROOT / "deploy/oracle/upgrade_smart_scalp_horizons.sh").read_text()
    launch = template.replace("/home/opc/dual-ai-alerts", str(root)).replace(
        "/home/opc/kalshi-ai-trading-bot", str(repo)).replace("py=$repo/.venv/bin/python", f"py={sys.executable}")
    stub = r'''
id() { echo opc; }
systemctl() { [[ "$1 $2" == "is-active --quiet" ]]; }
sleep() { SECONDS=$((SECONDS + ${1:-0})); }
sudo() {
  [[ "$*" == '-n -l /usr/bin/systemctl restart kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account' ]] && return 0
  [[ "$*" == '-n /usr/bin/systemctl restart kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account' ]] || return 91
  echo "$*" >> "$OPS/restarts"
}
df() { printf 'Avail\n30000M\n'; }
git() {
  if [[ "$3" == show ]]; then cat "$SOURCE/${4#*:}"; fi
}
curl() {
  case "${@: -1}" in
    */8768/healthz|*:8768/healthz) echo '{"status":"HEALTHY","build_commit":"opening"}';;
    *:8770/scalp/api/status)
      local sha
      sha=$(cat "$OPS/scalp_code/INSTALLED_COMMIT")
      if [[ $CASE == bad_postflight && $sha == "$NEW_SHA" ]]; then return 22; fi
      local receipt
      receipt=$(date +%s)
      if [[ $CASE == stale_horizon ]]; then receipt=$((receipt-20)); fi
      local report_time
      report_time=$(date -u +%FT%TZ)
      if [[ $CASE == missing_performance ]]; then report_time=""; fi
      if [[ $CASE == stale_performance ]]; then report_time=$(date -u -d '5 minutes ago' +%FT%TZ); fi
      printf '{"generated_at":"%s","mode":"PAPER / SHADOW","status":"WAIT","live_trading":"DISABLED","build_commit":"%s","performance":{"books":{}},"performance_updated_at":"%s","scalp_horizons":{"version":"bid-direction-v1","mode":"PAPER / SHADOW","primary_call":"WAIT","quote_received_at":%s,"contracts":{"UP":{"bid":0.4,"ask":0.42},"DOWN":{"bid":0.58,"ask":0.6}}}}\n' "$(date -u +%FT%TZ)" "$sha" "$report_time" "$receipt";;
    *) return 87;;
  esac
}
'''
    script = tmp_path / "test-upgrade.sh"
    script.write_text(stub + launch)
    env = dict(os.environ, OPS=str(root), SOURCE=str(ROOT), CASE=case, NEW_SHA=SHA, PYTHONDONTWRITEBYTECODE="1",
               SOAK_CHECKS="2")
    result = subprocess.run(["bash", str(script), SHA], env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == expected, result.stdout + result.stderr
    assert journal.read_bytes() == b"historical evidence"
    assert (code / "INSTALLED_COMMIT").read_text().strip() == (SHA if case == "pass" else PRIOR)
    assert ("INSTALL_OK" in result.stdout) == (case == "pass")
    if case in ("bad_postflight", "stale_horizon", "missing_performance", "stale_performance"):
        assert "ROLLED_BACK" in result.stderr and (code / "previous").is_file()
    if case in ("missing_performance", "stale_performance"):
        assert "first historical performance report not ready" in result.stderr
    if case == "live_mode":
        assert not (root / "restarts").exists()
