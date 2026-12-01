#!/bin/bash
# Install the PAPER/SHADOW Smart Scalp service from an exact CI-green commit. Touches nothing of 8768, the alert
# service, 8765/8767 or any journal. Refuses unless resource checks pass. Usage: install_smart_scalp.sh <40-char sha>
set -Eeuo pipefail
SHA=${1:?sha}
[[ $SHA =~ ^[0-9a-f]{40}$ ]] || { echo "REFUSED: need a full lowercase sha"; exit 2; }
REPO=/home/opc/kalshi-ai-trading-bot
BR=fix/opening-selection-learning
D=/home/opc/dual-ai-alerts/scalp_code
free_mib=$(df -BM --output=avail / | tail -1 | tr -dc 0-9)
mem_mib=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
health=$(curl -s -m 5 http://127.0.0.1:8768/healthz | grep -o '"status": "[A-Z]*"' | head -1)
echo "CHECK disk_free_mib=$free_mib mem_available_mib=$mem_mib 8768=$health"
(( free_mib >= 10240 )) || { echo "REFUSED: disk below 10240 MiB"; exit 3; }
(( mem_mib >= 1000 )) || { echo "REFUSED: memory below 1000 MiB"; exit 3; }
[[ $health == '"status": "HEALTHY"' ]] || { echo "REFUSED: 8768 not healthy"; exit 3; }
ss -ltn | grep -q ':8770 ' && ! systemctl is-active --quiet kalshi-smart-scalp && { echo "REFUSED: port 8770 in use"; exit 3; }
git -C "$REPO" fetch --quiet --no-tags origin "+refs/heads/$BR:refs/remotes/origin/$BR"
git -C "$REPO" merge-base --is-ancestor "$SHA" "refs/remotes/origin/$BR" || { echo "REFUSED: $SHA not on $BR"; exit 2; }
new=$(mktemp -d /home/opc/dual-ai-alerts/.scalp_code.XXXXXX)
mkdir -p "$new/scripts"
for f in smart_scalp_service.py smart_scalp_page.html research_scalp.py scalp_alert_preview.py scalp_notify.py scalp_account.py scalp_live.py; do
  git -C "$REPO" show "$SHA:scripts/$f" > "$new/scripts/$f"
done
git -C "$REPO" show "$SHA:research_artifacts/scalp2/logistic_target_hit.json" > "$new/scripts/logistic_target_hit.json"
echo "$SHA" > "$new/INSTALLED_COMMIT"
/home/opc/kalshi-ai-trading-bot/.venv/bin/python -P -c "import sys; sys.path.insert(0, '$new/scripts'); import smart_scalp_service, scalp_notify, scalp_account" \
  || { echo "REFUSED: import check failed"; mv "$new" "$new.failed"; exit 4; }
ts=$(date -u +%Y%m%dT%H%M%SZ)
if [[ -e $D ]]; then mv "$D" "$D.prev-$ts"; fi
mv "$new" "$D"
git -C "$REPO" show "$SHA:deploy/oracle/kalshi-smart-scalp.service" > "/home/opc/dual-ai-alerts/.kalshi-smart-scalp.service.$ts"
sudo cp "/home/opc/dual-ai-alerts/.kalshi-smart-scalp.service.$ts" /etc/systemd/system/kalshi-smart-scalp.service
git -C "$REPO" show "$SHA:deploy/oracle/kalshi-scalp-telegram.service" > "/home/opc/dual-ai-alerts/.kalshi-scalp-telegram.service.$ts"
sudo cp "/home/opc/dual-ai-alerts/.kalshi-scalp-telegram.service.$ts" /etc/systemd/system/kalshi-scalp-telegram.service
git -C "$REPO" show "$SHA:deploy/oracle/kalshi-scalp-account.service" > "/home/opc/dual-ai-alerts/.kalshi-scalp-account.service.$ts"
sudo cp "/home/opc/dual-ai-alerts/.kalshi-scalp-account.service.$ts" /etc/systemd/system/kalshi-scalp-account.service
# the scalp notice stream starts DISABLED unless telegram.json already exists (enabling is a separate, logged step)
S=/home/opc/dual-ai-alerts/scalp; test -e "$S/telegram.json" || echo '{"enabled": false}' > "$S/telegram.json"
sudo systemctl daemon-reload
sudo systemctl enable kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account >/dev/null 2>&1
sudo systemctl restart kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account
echo "$(date -u +%FT%TZ) installed kalshi-smart-scalp + kalshi-scalp-telegram + kalshi-scalp-account (read-only) $SHA (paper/shadow; no orders; scalp notices per $S/telegram.json). UNDO: sudo systemctl disable --now kalshi-scalp-account kalshi-scalp-telegram kalshi-smart-scalp" >> /home/opc/dual-ai-alerts/OPS_CHANGES.log
sleep 8
for unit in kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account; do
  systemctl is-active --quiet "$unit" || { echo "POSTFLIGHT FAILED: $unit is inactive" >&2; exit 5; }
done
curl -fsS -m 5 http://127.0.0.1:8770/api/status | /home/opc/kalshi-ai-trading-bot/.venv/bin/python -P -c '
import json, sys
from datetime import datetime, timezone
state = json.load(sys.stdin)
age = (datetime.now(timezone.utc) - datetime.fromisoformat(state["generated_at"])).total_seconds()
if (state.get("mode") != "PAPER / SHADOW"
        or not state.get("live_trading", "").startswith("DISABLED")
        or state.get("status") in (None, "STARTING", "SYSTEM INACTIVE") or not 0 <= age <= 15):
    raise SystemExit("POSTFLIGHT FAILED: Smart Scalp state is inactive, stale, or outside paper mode")
'
/home/opc/kalshi-ai-trading-bot/.venv/bin/python -P -c '
import json
raw = open("/home/opc/dual-ai-alerts/scalp/account_state.json").read()
state = json.loads(raw)
if "KALSHI-ACCESS" in raw or "PRIVATE KEY" in raw:
    raise SystemExit("POSTFLIGHT FAILED: credential material in account state")
print("account sync:", state.get("health"), "-", state.get("reason") or "")
'
echo INSTALL_OK "$SHA"
