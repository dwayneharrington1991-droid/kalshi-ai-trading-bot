#!/usr/bin/env bash
# Score the pre-registered forward tests on Oracle while nobody is at the Windows PC.
# Same inputs as scripts/Run-ForwardEvalV2/V3/V4.ps1: the evaluator file is taken byte-for-byte from its FREEZE
# commit (git show), imports come from the currently deployed release, the journal is exported read-only by
# scripts/export_opening_research.py, and the live artifact is the production one. Research only: nothing is
# trained, tuned or changed. When a test reaches a decision the report is kept and one Telegram line is sent,
# once (a .decided marker prevents repeats). Never runs inside an opening window; one run at a time (flock).
set -uo pipefail
REPO=/home/opc/kalshi-ai-trading-bot
PY=$REPO/.venv/bin/python
OUT=/home/opc/dual-ai-alerts/forward
ART=/home/opc/.kalshi-deploy/preview-8768/models/qualified-20261116T210122Z.json
mkdir -p "$OUT" && chmod 700 "$OUT"
exec 9>"$OUT/run.lock"; flock -n 9 || { echo "another forward-test run is active"; exit 0; }
min=$(date -u +%M); sec=$(date -u +%S); m=$(( (10#$min % 15) * 60 + 10#$sec ))
if (( m < 150 || m > 810 )); then echo "inside an opening window; skipped"; exit 0; fi
# --- failure tracking: a run counts only if the evaluator exited 0 AND wrote valid JSON with its required field.
# Two consecutive failures of a test send one Telegram line; the next success sends one recovery line.
notify() {
  PYTHONPATH=/home/opc/dual-ai-alerts/vendor "$PY" -c '
import sys
from src.signals_display import phone_alerts as p
cfg = p.load_config()
if "telegram" in p.channels(cfg):
    p.send("telegram", cfg, sys.argv[1])
' "$1" || true
}
check_report() {   # $1 report json, $2 required top-level field, $3 exit code -> prints OK or a reason
  "$PY" - "$1" "$2" "$3" <<'PY'
import json, sys
path, field, rc = sys.argv[1], sys.argv[2], int(sys.argv[3])
if rc != 0:
    print(f"evaluator exit code {rc}"); sys.exit()
try:
    r = json.load(open(path))
except Exception as e:
    print(f"unreadable or empty report ({type(e).__name__})"); sys.exit()
print("OK" if isinstance(r, dict) and r.get(field) not in (None, "") else f"report missing '{field}'")
PY
}
record() {          # $1 test, $2 OK|reason
  f="$OUT/$1.failures"
  if [[ $2 == OK ]]; then
    if [[ -f $f.alerted ]]; then notify "8768 RESEARCH JOB RECOVERED: $1 forward test runs again"; rm -f "$f.alerted"; fi
    rm -f "$f"; return
  fi
  echo "$(date -u +%FT%TZ) $2" >> "$f"; echo "$1: FAILED - $2"
  if (( $(wc -l < "$f") >= 2 )) && [[ ! -f $f.alerted ]]; then
    notify "8768 RESEARCH JOB FAILING: $1 forward test failed twice in a row ($2). Live bot unaffected."; touch "$f.alerted"
  fi
}
BUILD=$(curl -s --max-time 10 http://127.0.0.1:8768/readyz | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("build_commit","")[:7])' 2>/dev/null)
SRC=/home/opc/kalshi-preview-repair-$BUILD
[[ -n $BUILD && -d $SRC/src ]] || { echo "deployed release not found ($BUILD)"; exit 3; }
now=$(date -u +%s)
# Daily read-only stability report (scripts/stability_report.py): first run of each UTC day, low priority.
REP=/home/opc/dual-ai-alerts/reports
mkdir -p "$REP"
if ! ls "$REP"/stability-$(date -u +%Y%m%d)*.json >/dev/null 2>&1; then
  nice -n 19 ionice -c3 timeout 300 python3 /home/opc/dual-ai-alerts/stability_report.py > "$REP/stability-$(date -u +%Y%m%dT%H%M%SZ).json" 2>"$REP/stability.err" || true
fi
dump=""
for spec in "v2 2d4d007 forward_eval_v2.py 2026-11-23T02:00:00Z" \
            "v3 30a5ee8 forward_eval_v3.py 2026-11-24T03:00:00Z" \
            "v4 2798cef forward_eval_v4.py 2026-11-24T05:30:00Z"; do
  set -- $spec; name=$1; freeze=$2; ev=$3; due=$(date -u -d "$4" +%s)
  [[ -f $OUT/$name.decided ]] && continue
  (( now >= due )) || continue
  W=$(mktemp -d)
  # The frozen evaluator resolves files relative to its own location (ROOT = parent of scripts/), so give it the
  # repository layout it expects: frozen bytes in scripts/, src and research_artifacts from the deployed release.
  mkdir -p "$W/scripts" && ln -s "$SRC/src" "$W/src" && ln -s "$SRC/research_artifacts" "$W/research_artifacts"
  git -C "$REPO" show "$freeze:scripts/$ev" > "$W/scripts/$ev" || { echo "$name: frozen evaluator missing"; rm -rf "$W"; continue; }
  if [[ -z $dump ]]; then
    dump="$OUT/journal_dump-$(date -u +%Y%m%dT%H%M%SZ).json"
    ( cd "$SRC" && nice -n 19 ionice -c3 timeout 900 "$PY" scripts/export_opening_research.py ) > "$dump" || { record export "journal export failed"; rm -f "$dump"; rm -rf "$W"; exit 4; }
  fi
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  ( cd "$SRC" && PYTHONPATH="$SRC" nice -n 19 timeout 900 "$PY" "$W/scripts/$ev" --journal "$dump" --artifact "$ART" ) > "$OUT/$name-$stamp.json" 2> "$OUT/$name-$stamp.err"
  rc=$?
  rm -rf "$W"
  status=$(check_report "$OUT/$name-$stamp.json" decision "$rc")
  record "$name" "$status"
  [[ $status == OK ]] || continue
  decision=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("decision",""))' "$OUT/$name-$stamp.json" 2>/dev/null)
  echo "$name: $decision"
  if [[ -n $decision && $decision != "NOT ENOUGH FORWARD DATA" ]]; then
    cp "$OUT/$name-$stamp.json" "$OUT/$name.decided"
    PYTHONPATH=/home/opc/dual-ai-alerts/vendor "$PY" -c '
import sys
from src.signals_display import phone_alerts as p
cfg = p.load_config()
if "telegram" in p.channels(cfg):
    p.send("telegram", cfg, "8768 FORWARD TEST " + sys.argv[1] + ": " + sys.argv[2] + " (research only; no model changed)")
' "$name" "$decision" || true
  fi
done
# v5 clean-data retrain (docs/preregistration-v5-retrain-20261122.md): walk-forward on full-window openings,
# holdout from 2026-11-24 06:30 UTC, decision at >= 300 holdout openings. The script itself refuses to run
# earlier. Research only: the report is kept and one Telegram line sent at the decision; nothing is promoted.
v5_due=$(date -u -d "2026-11-24T06:35:00Z" +%s)
if [[ ! -f $OUT/v5.decided ]] && (( now >= v5_due )); then
  if [[ -z $dump ]]; then
    dump="$OUT/journal_dump-$(date -u +%Y%m%dT%H%M%SZ).json"
    ( cd "$SRC" && nice -n 19 ionice -c3 timeout 900 "$PY" scripts/export_opening_research.py ) > "$dump" || { echo "export failed"; rm -f "$dump"; exit 4; }
  fi
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  # v5 needs scikit-learn: a separate research venv, never the production one (deploy/oracle/research-venv.txt).
  RPY=/home/opc/dual-ai-alerts/research-venv/bin/python
  # v5 is pinned to its pre-registered script (332aa31) like v2-v4, so later edits (e.g. Codex PR #5's fold-local
  # preprocessing) cannot change the test mid-evaluation; such edits are reported separately, labelled.
  W5=$(mktemp -d); mkdir -p "$W5/scripts" && ln -s "$SRC/src" "$W5/src"
  git -C "$REPO" show "332aa31:scripts/train_v5.py" > "$W5/scripts/train_v5.py"
  ( cd "$SRC" && PYTHONPATH="$SRC" nice -n 19 timeout 1200 "$RPY" "$W5/scripts/train_v5.py" --journal "$dump" --artifact "$ART" --mode v5 ) > "$OUT/v5-$stamp.json" 2> "$OUT/v5-$stamp.err"
  rm -rf "$W5"
  rc=$?
  status=$(check_report "$OUT/v5-$stamp.json" evaluation "$rc")
  record v5 "$status"
  decision=""
  [[ $status == OK ]] && decision=$("$PY" - "$OUT/v5-$stamp.json" <<'PY'
import json, sys
try:
    r = json.load(open(sys.argv[1])); e = r.get("evaluation") or {}
except Exception:
    print(""); sys.exit()
n = e.get("openings") or 0
if n < 300:
    print(f"NOT ENOUGH FORWARD DATA ({n}/300)")
else:
    passed = [k for k, v in (e.get("candidates") or {}).items() if v.get("passes")]
    print("PASSED: " + ", ".join(passed) if passed else "NO CANDIDATE PASSED")
PY
)
  echo "v5: $decision"
  if [[ -n $decision && $decision != NOT\ ENOUGH* ]]; then
    cp "$OUT/v5-$stamp.json" "$OUT/v5.decided"
    PYTHONPATH=/home/opc/dual-ai-alerts/vendor "$PY" -c '
import sys
from src.signals_display import phone_alerts as p
cfg = p.load_config()
if "telegram" in p.channels(cfg):
    p.send("telegram", cfg, "8768 v5 CLEAN-DATA RETRAIN: " + sys.argv[1] + " (research only; nothing promoted without approval)")
' "$decision" || true
  fi
fi
# OF1 order-flow forward test (AI A / B / C, research only): pinned copy in of1_code (git commit in of1_code/COMMIT);
# exports point-in-time records from the alert DB + collector file and writes of1_status.json for the dashboard.
OF1=/home/opc/dual-ai-alerts/of1_code
if [[ -f $OF1/scripts/of1_status.py ]]; then
  nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python "$OF1/scripts/of1_status.py" \
    > "$OUT/of1.last" 2> "$OUT/of1.err"
  rc=$?; if (( rc == 0 )); then record of1 OK; echo "of1: $(cat "$OUT/of1.last")"; else record of1 "of1_status exit $rc"; fi
fi
# OF2 (pre-registered 2026-11-28, separate from frozen OF1): extended executed-volume features, pinned copy in of2_code.
OF2=/home/opc/dual-ai-alerts/of2_code
if [[ -f $OF2/scripts/of2_status.py ]]; then
  nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python "$OF2/scripts/of2_status.py"     > "$OUT/of2.last" 2> "$OUT/of2.err"
  rc=$?; if (( rc == 0 )); then record of2 OK; echo "of2: $(cat "$OUT/of2.last")"; else record of2 "of2_status exit $rc"; fi
fi
# MK1 (pre-registered 2026-11-29): market-relative and error-pattern rules scored prospectively; pinned copy in mk1_code.
MK1=/home/opc/dual-ai-alerts/mk1_code
if [[ -f $MK1/scripts/mk1_status.py ]]; then
  nice -n 19 ionice -c3 timeout 300 /home/opc/dual-ai-alerts/research-venv/bin/python "$MK1/scripts/mk1_status.py" > "$OUT/mk1.last" 2> "$OUT/mk1.err"
  rc=$?; if (( rc == 0 )); then record mk1 OK; echo "mk1: $(cat "$OUT/mk1.last")"; else record mk1 "mk1_status exit $rc"; fi
fi
# OF3 (pre-registered 2026-11-29): receipt-proven order-flow cohort, strict cutoffs, append-only; pinned copy in of3_code.
OF3=/home/opc/dual-ai-alerts/of3_code
if [[ -f $OF3/scripts/of3_status.py ]]; then
  ( cd "$OF3" && nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/of3_status.py > "$OUT/of3.last" 2> "$OUT/of3.err" )
  rc=$?; if (( rc == 0 )); then record of3 OK; echo "of3: $(cat "$OUT/of3.last")"; else record of3 "of3_status exit $rc"; fi
fi
# FX1 (pre-registered 2026-11-29): AI #1 vs AI #1 with drifted liquidity-withdrawal inputs neutralised; pinned fx1_code.
FX1=/home/opc/dual-ai-alerts/fx1_code
if [[ -f $FX1/scripts/fx1_status.py ]]; then
  ( cd "$FX1" && nice -n 19 ionice -c3 timeout 600 /home/opc/kalshi-ai-trading-bot/.venv/bin/python scripts/fx1_status.py > "$OUT/fx1.last" 2> "$OUT/fx1.err" )
  rc=$?; if (( rc == 0 )); then record fx1 OK; echo "fx1: $(cat "$OUT/fx1.last")"; else record fx1 "fx1_status exit $rc"; fi
fi
# IND1 (pre-registered 2026-11-29): frozen independent BTC-only opening model vs AI #1 and the Kalshi benchmark.
IND1=/home/opc/dual-ai-alerts/ind1_code
if [[ -f $IND1/scripts/ind1_status.py ]]; then
  ( cd "$IND1" && nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/ind1_status.py > "$OUT/ind1.last" 2> "$OUT/ind1.err" )
  rc=$?; if (( rc == 0 )); then record ind1 OK; echo "ind1: $(cat "$OUT/ind1.last")"; else record ind1 "ind1_status exit $rc"; fi
fi
# CAND2 (pre-registered 2026-11-29): CAL1 + GBX1 vs AI #1 and the Kalshi benchmark; pinned cand2_code.
CAND2=/home/opc/dual-ai-alerts/cand2_code
if [[ -f $CAND2/scripts/cand2_status.py ]]; then
  ( cd "$CAND2" && nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/cand2_status.py > "$OUT/cand2.last" 2> "$OUT/cand2.err" )
  rc=$?; if (( rc == 0 )); then record cand2 OK; echo "cand2: $(cat "$OUT/cand2.last")"; else record cand2 "cand2_status exit $rc"; fi
fi
# Feature-parity monitor (diagnostic, read-only): writes feature_parity.json; uses the CAND2 pinned copy.
if [[ -f $CAND2/scripts/feature_parity_8768.py ]]; then
  ( cd "$CAND2" && nice -n 19 ionice -c3 timeout 600 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/feature_parity_8768.py > "$OUT/parity.last" 2> "$OUT/parity.err" )
  rc=$?; if (( rc == 0 )); then record parity OK; else record parity "feature_parity exit $rc"; fi
fi
# Shadow-lock prospective report (only locks recorded before each close count); pinned shadow_code.
SHADOW=/home/opc/dual-ai-alerts/shadow_code
if [[ -f $SHADOW/scripts/shadow_lock_report.py ]]; then
  ( cd "$SHADOW" && nice -n 19 timeout 300 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/shadow_lock_report.py > "$OUT/shadow.last" 2> "$OUT/shadow.err" )
  rc=$?; if (( rc == 0 )); then record shadow OK; else record shadow "shadow_lock_report exit $rc"; fi
fi
# FX2 (v2 liquidity inputs substituted into AI #1, research only); scores nothing until v2 values are frozen.
if [[ -f $SHADOW/scripts/fx2_status.py && -f $SHADOW/research_artifacts/fx2/spec.json ]]; then
  ( cd "$SHADOW" && nice -n 19 timeout 300 /home/opc/dual-ai-alerts/research-venv/bin/python scripts/fx2_status.py > "$OUT/fx2.last" 2> "$OUT/fx2.err" )
  rc=$?; if (( rc == 0 )); then record fx2 OK; else record fx2 "fx2_status exit $rc"; fi
fi
# Keep no more than the export just used: each is tens of MB and is re-created on every run.
[[ -n $dump ]] && rm -f "$dump"
find "$OUT" -name 'journal_dump-*.json' -mmin +60 -delete 2>/dev/null
# Keep only the 6 newest raw reports per test (decisions are kept in *.decided).
for t in v3 v4 v5; do ls -t "$OUT"/$t-*.json 2>/dev/null | tail -n +7 | while read -r f; do rm -f "$f" "${f%.json}.err"; done; done
exit 0
