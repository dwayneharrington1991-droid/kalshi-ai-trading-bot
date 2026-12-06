#!/bin/bash
# Scheduled guarded 8770 install of the MASTER recorder provenance (81635c5), 2026-12-07 00:20Z (after the MASTER v0
# sealed window ends, before the r3 fit window). Same guards as inst_8770.sh: exact-SHA hosted CI (CI + Deploy), branch
# ancestry, minute 3-7 of a market, no open position (waits and retries), installer soak + automatic rollback.
# Every outcome is reported once via the ops Telegram path. Gives up at 2026-12-07T23:00Z.
# Candidates in preference order; the first whose CI AND Deploy runs both succeeded installs:
#   a078c34 = recorder provenance + guarded BIDSHADOW-2 hook (registered Dec 12-14 study; inert until then).
#             Its MASTER "mom" identity is mom:847121ae... (the hash covers smart_scalp_service.py).
#   81635c5 = recorder provenance only (fallback if a078c34 fails CI); mom identity mom:1a1a20a5...
# A failed candidate is skipped; a pending one is waited for (it must not lose to the fallback by timing).
CANDIDATES="a078c342fa3fc64e7f615646c2b241ee5f12e46b 81635c5bd5eabba2fad78ec3883a38c4bcc819ca"
# Each push cancels the previous commit's queued Deploy run, so a later branch tip whose staged 8770 files are
# byte-identical to a078c34 (same code, same MASTER identities) is preferred: it is the commit that gets a full run.
REF=a078c342fa3fc64e7f615646c2b241ee5f12e46b
STAGED="deploy/oracle/upgrade_smart_scalp_horizons.sh research_artifacts/scalp2/logistic_target_hit.json research_artifacts/hznp/xex_tox_model.json research_artifacts/hznp/xex_chart2_model.json research_artifacts/hznp/target_table_v1.json research_artifacts/master/master_v0.json research_artifacts/bidshadow2/bidshadow2-study-20261212.json"
for f in smart_scalp_service.py smart_scalp_page.html research_scalp.py scalp_alert_preview.py scalp_notify.py scalp_account.py scalp_live.py scalp_horizons.py scalp_opportunity.py scalp_chart2.py scalp_master.py scalp_bidshadow.py scalp_bidshadow_v2.py scalp_bidshadow_study.py scalp_relay.py sledgehammer_panel.py telegram_policy.py scalp_targets.py; do STAGED="$STAGED scripts/$f"; done
TIP=$(cd ~/kalshi-ai-trading-bot && git fetch -q --no-tags origin '+refs/heads/fix/opening-selection-learning:refs/remotes/origin/fix/opening-selection-learning'       && git rev-parse refs/remotes/origin/fix/opening-selection-learning)
if [ -n "$TIP" ] && [ "$TIP" != "$REF" ] && (cd ~/kalshi-ai-trading-bot && git merge-base --is-ancestor $REF $TIP && git diff --quiet $REF $TIP -- $STAGED); then
  CANDIDATES="$TIP $CANDIDATES"; echo "branch tip ${TIP:0:7} stages files identical to a078c34: preferred"
fi
S=""
DEADLINE=$(date -u -d "2026-12-07T23:00:00Z" +%s)
say(){ python3 - "$1" <<'PY'
import sys, time
sys.path.insert(0, "/home/opc/dual-ai-alerts/ops")
import sledgehammer_ops as o
st = {}
o.notify(st, "inst8770prov", "SLEDGEHAMMER 8770 RECORDER INSTALL\n" + sys.argv[1], time.time())
o.log("inst_8770_prov", result=sys.argv[1])
PY
}
st=WAIT
for c in $(seq 1 40); do
 prev=""
 for S in $CANDIDATES; do
  [ "$prev" = WAIT ] && break
  st=$(curl -fsS --max-time 20 "https://api.github.com/repos/dwayneharrington1991-droid/kalshi-ai-trading-bot/actions/runs?head_sha=$S&per_page=10" | python3 -c '
import sys, json
rs = json.load(sys.stdin).get("workflow_runs", [])
names = {r["name"]: (r["status"], r["conclusion"]) for r in rs}
ci, dep = names.get("CI"), names.get("Deploy Oracle production")
# CI runs the full suite; a Deploy test run cancelled by a later push (concurrency queue) is not a failure.
if (ci and ci[0] == "completed" and ci[1] != "success") or (dep and dep[0] == "completed" and dep[1] not in ("success", "cancelled")): print("FAILED")
elif ci == ("completed", "success") and dep in (("completed", "success"), ("completed", "cancelled")): print("GREEN")
else: print("WAIT")' 2>/dev/null || echo WAIT)
  echo "$(date -u +%T) ${S:0:7} ci=$st"
  [ "$st" = GREEN ] && break 2
  prev=$st
 done
 sleep 150
done
[ "$st" = GREEN ] || { say "NOT installed: no candidate SHA has both hosted CI and Deploy green. Owner action: none"; exit 4; }
attempt=0
while [ $(date +%s) -lt $DEADLINE ]; do
  attempt=$((attempt+1))
  until [ $(( $(date +%s) % 900 )) -ge 180 ] && [ $(( $(date +%s) % 900 )) -le 420 ]; do sleep 5; done
  python3 -c "import json;s=json.load(open('/home/opc/dual-ai-alerts/scalp/scalp_latest.json'));p=(s.get('account') or {}).get('positions');assert not p" \
    || { echo "$(date -u +%T) open position - waiting"; sleep 900; continue; }
  ok=0; for i in $(seq 1 40); do curl -fsS --max-time 2 -o /dev/null http://127.0.0.1:8770/scalp/api/status && { ok=1; break; }; sleep 3; done
  (( ok )) || { echo "attempt $attempt: 8770 not answering"; sleep 600; continue; }
  cd ~/kalshi-ai-trading-bot && git fetch -q --no-tags origin '+refs/heads/fix/opening-selection-learning:refs/remotes/origin/fix/opening-selection-learning' \
    && git merge-base --is-ancestor $S refs/remotes/origin/fix/opening-selection-learning || { say "NOT installed: ${S:0:7} not on branch"; exit 2; }
  git show $S:deploy/oracle/upgrade_smart_scalp_horizons.sh > /tmp/upgrade_8770.sh
  SMART_SCALP_BRANCH=fix/opening-selection-learning bash /tmp/upgrade_8770.sh $S 2>&1 | tee /tmp/upgrade_8770.out; rc=${PIPESTATUS[0]}
  echo "EXIT $rc attempt $attempt"
  if [ $rc -eq 0 ]; then
    nohup bash /home/opc/dual-ai-alerts/ops/verify_8770.sh > /home/opc/dual-ai-alerts/ops/verify_8770.log 2>&1 < /dev/null &
    sleep 120   # let the recorder write a fresh 30 s row, then report the identities actually running
    seen=$(python3 - <<'PY' 2>/dev/null || echo "identity check unavailable"
import json, urllib.request
s = json.load(urllib.request.urlopen("http://127.0.0.1:8770/scalp/api/status", timeout=15))
b = (s.get("bid_shadow2") or {}).get("status", "absent")
with open("/home/opc/dual-ai-alerts/scalp/master_shadow.jsonl", "rb") as f:
    f.seek(0, 2); f.seek(max(0, f.tell() - 65536))
    row = json.loads(f.read().splitlines()[-1])
v = row.get("versions") or {}
print(f"observed: BIDSHADOW-2 {b}; MASTER D {str(v.get('mom'))[:12]}..., flow {str(v.get('flow'))[:13]}...")
PY
)
    echo "$seen"
    say "INSTALL_OK ${S:0:7} (MASTER recorder provenance$([ $S != 81635c5bd5eabba2fad78ec3883a38c4bcc819ca ] && echo ' + BIDSHADOW-2 shadow hook, starts 12-12'); BUY delivery still paused). $seen. Owner action: none"; exit 0
  fi
  grep -q ROLLED_BACK /tmp/upgrade_8770.out && { say "ROLLED BACK automatically; previous build running. Owner action: none (agents will investigate)"; exit 5; }
  [ $attempt -ge 3 ] && { say "NOT installed after 3 attempts (exit $rc); previous build running. Owner action: none"; exit 6; }
  sleep 600
done
say "NOT installed before the 2026-12-07 23:00Z deadline (open position or errors); previous build running. Owner action: none"
