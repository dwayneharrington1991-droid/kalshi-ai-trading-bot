#!/usr/bin/env bash
# Guarded 8768 CPU repair: 363a4af -> ebc02cd (363a4af + exact-parity readiness/coverage/asset memoization only).
# 1. exact-SHA hosted test run must have succeeded; staged root must be clean and at the target
# 2. switch_preview_8768.sh (opening-window guard, 3x consecutive full readiness, automatic rollback on failure)
# 3. 10 min post-switch measurement vs the 10 min pre-switch baseline; automatic rollback to the exact previous
#    launch (argv, cwd, env persisted by the switch) on any regression
# Model artifact, threshold, port, journal and prediction formats are carried over unchanged by the switch.
set -Eeuo pipefail
TARGET=ebc02cd63fee1a8baf77f9195abeabfb3be1ad4c
OLD=363a4af8ab72aff3e29aa1ce55b48cf909c59eb3
ROOT=/home/opc/kalshi-preview-repair-${TARGET:0:7}
D=/home/opc/dual-ai-alerts/ops/perf8768
STATE=/home/opc/.kalshi-deploy/preview-8768
say(){ python3 - "$1" <<'PY'
import sys, time
sys.path.insert(0, "/home/opc/dual-ai-alerts/ops")
import sledgehammer_ops as o
o.notify({}, "upgrade8768", "SLEDGEHAMMER 8768 CPU REPAIR\n" + sys.argv[1], time.time())
o.log("upgrade_8768_cpu_memo", result=sys.argv[1])
PY
}
health(){ curl -fsS --max-time 10 http://127.0.0.1:8768/healthz | python3 -c 'import json,sys; print(json.load(sys.stdin).get("build_commit"))'; }

[ "$(git -C "$ROOT" rev-parse HEAD)" = "$TARGET" ] && [ -z "$(git -C "$ROOT" status --porcelain)" ] || { echo "staged root mismatch"; exit 2; }
[ "$(health)" = "$OLD" ] || { echo "running build is not $OLD"; exit 2; }
ci=$(curl -fsS --max-time 20 "https://api.github.com/repos/dwayneharrington1991-droid/kalshi-ai-trading-bot/actions/runs?head_sha=$TARGET" \
     | python3 -c 'import json,sys; rs=json.load(sys.stdin)["workflow_runs"]; print("GREEN" if any(r["status"]=="completed" and r["conclusion"]=="success" for r in rs) else "NO")')
[ "$ci" = GREEN ] || { echo "exact-SHA hosted tests not green"; exit 3; }
[ -s "$D/before.json" ] || { echo "baseline missing"; exit 2; }

PREVIEW_TARGET_COMMIT=$TARGET PREVIEW_TARGET_ROOT=$ROOT bash "$ROOT/deploy/oracle/switch_preview_8768.sh" 2>&1 | tee "$D/switch.log"
rc=${PIPESTATUS[0]}
if [ "$rc" -ne 0 ]; then
  say "NOT installed: switch failed (rc $rc); previous build $( health || echo unknown ) running. Owner action: none"; exit 4
fi
nice -n 5 python3 "$D/measure.py" 600 after > "$D/after.json"
verdict=$(python3 - "$D/before.json" "$D/after.json" <<'PY'
import json, sys
b, a = (json.load(open(p)) for p in sys.argv[1:])
bad = []
if a["cpu_pct"] > b["cpu_pct"] + 5: bad.append(f"cpu {b['cpu_pct']}->{a['cpu_pct']}%")
if a["healthz_failures"] > b["healthz_failures"]: bad.append(f"healthz failures {a['healthz_failures']}")
if (a["healthz_p95_ms"] or 1e9) > 2 * (b["healthz_p95_ms"] or 0) + 50: bad.append(f"healthz p95 {b['healthz_p95_ms']}->{a['healthz_p95_ms']} ms")
if (a["processing_ms_p95"] or 1e9) > 1.5 * (b["processing_ms_p95"] or 0) + 200: bad.append(f"processing p95 {b['processing_ms_p95']}->{a['processing_ms_p95']} ms")
if (a["state_age_p95_s"] or 1e9) > max(5.0, 2 * (b["state_age_p95_s"] or 0)): bad.append(f"state age p95 {a['state_age_p95_s']} s")
if a["rss_mb_max"] > b["rss_mb_max"] + 300: bad.append(f"rss {b['rss_mb_max']}->{a['rss_mb_max']} MB")
if min(a["collector_coverage_pct"].values() or [0]) < 99.0: bad.append(f"collector coverage {a['collector_coverage_pct']}")
print("REGRESSION: " + "; ".join(bad) if bad else
      f"OK cpu {b['cpu_pct']}->{a['cpu_pct']}%, processing p50 {b['processing_ms_p50']}->{a['processing_ms_p50']} ms, "
      f"p95 {b['processing_ms_p95']}->{a['processing_ms_p95']} ms, healthz p95 {b['healthz_p95_ms']}->{a['healthz_p95_ms']} ms, "
      f"rss {b['rss_mb_max']}->{a['rss_mb_max']} MB, coverage {a['collector_coverage_pct']}")
PY
)
echo "$verdict" | tee "$D/verdict.txt"
if [[ $verdict == REGRESSION* ]]; then
  new=$(sudo -n ss -H -ltnp "sport = :8768" | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' | head -1)
  source "$ROOT/deploy/oracle/opening_window_guard.sh"; opening_window_wait "8768 rollback" || true
  kill -TERM "$new"; for i in $(seq 1 300); do kill -0 "$new" 2>/dev/null || break; sleep 0.1; done
  for i in $(seq 1 100); do sudo -n ss -H -ltn "sport = :8768" | grep -q . || break; sleep 0.1; done
  bash "$STATE/rollback.sh"
  for i in $(seq 1 120); do [ "$(health 2>/dev/null)" = "$OLD" ] && break; sleep 5; done
  say "ROLLED BACK automatically ($verdict); running $(health || echo unknown). Owner action: none"; exit 5
fi
say "INSTALL_OK ${TARGET:0:7} (exact-parity CPU memo on 363a4af; model, threshold 0.55, port 8768 unchanged). $verdict. Owner action: none"
