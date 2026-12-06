#!/bin/bash
# Upgrade an existing, healthy PAPER 8770 installation. Run as opc after green hosted CI.
set -Eeuo pipefail
sha=${1:?full release SHA required}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || exit 2
[[ $(id -un) == opc ]] || exit 2
root=/home/opc/dual-ai-alerts
repo=/home/opc/kalshi-ai-trading-bot
py=$repo/.venv/bin/python
code=$root/scalp_code
units=(kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account)
branch=${SMART_SCALP_BRANCH:-codex/smart-scalp-horizon-forecast}
case $branch in codex/smart-scalp-horizon-forecast|fix/opening-selection-learning) ;; *) echo 'Unsupported release branch.' >&2; exit 2;; esac
exec 9>"$root/.smart-scalp-deploy.lock"
flock -n 9 || { echo 'Another Smart Scalp release operation holds the lock.' >&2; exit 3; }
[[ -d $code && ! -L $code && -f $code/INSTALLED_COMMIT ]] || exit 3
prior=$(cat "$code/INSTALLED_COMMIT")
[[ $prior =~ ^[0-9a-f]{40}$ ]] || exit 3
free=$(df -BM --output=avail / | tail -1 | tr -dc 0-9)
memory=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
(( free >= 10240 && memory >= 1000 )) || { echo 'Disk or memory gate failed.' >&2; exit 3; }
sudo -n -l /usr/bin/systemctl restart "${units[@]}" >/dev/null
for u in "${units[@]}"; do systemctl is-active --quiet "$u"; done
"$py" - "$root/scalp/telegram.json" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
if p.exists():
    mode = json.loads(p.read_text()).get("delivery_mode", "legacy")
    if mode != "legacy":
        raise SystemExit("PAPER-only release requires legacy Telegram delivery mode")
PY
opening_identity(){
    curl -fsS --max-time 5 http://127.0.0.1:8768/healthz | "$py" -c '
import json, sys
s = json.load(sys.stdin)
commit = s.get("build_commit")
if s.get("status") != "HEALTHY" or not commit or commit == "unknown":
    raise SystemExit("Opening dashboard health or build identity is unavailable")
print(commit)'
}
alive_scalp(){
    # soak liveness: services up, fresh status from the expected build, paper-only guards. Market conditions (a
    # one-sided book, a brief quote gap) are NOT service failures (2026-12-03 20:21Z false soak failure).
    local expected=${1:-}
    for u in "${units[@]}"; do systemctl is-active --quiet "$u" || return 1; done
    # the single Oracle core is often saturated: replies can take > 5 s and state can be ~10 s old without a fault
    curl -fsS --max-time 8 http://127.0.0.1:8770/scalp/api/status | "$py" -c '
import datetime, json, sys
s = json.load(sys.stdin)
now = datetime.datetime.now(datetime.timezone.utc)
age = (now - datetime.datetime.fromisoformat(s["generated_at"])).total_seconds()
report_at = s.get("performance_updated_at")
report = s.get("performance")
report_age = None
if isinstance(report_at, str) and report_at:
    report_age = (now - datetime.datetime.fromisoformat(report_at)).total_seconds()
if (not 0 <= age <= 30 or s.get("build_commit") != sys.argv[1] or s.get("mode") != "PAPER / SHADOW"
        or not s.get("live_trading", "").startswith("DISABLED") or s.get("live_signals", {}).get("enabled") is True
        or not isinstance(report, dict) or not isinstance(report.get("books"), dict)
        or report_age is None or not 0 <= report_age <= 150):
    raise SystemExit("not alive")
' "$expected"
}
check_scalp(){
    local expected=${1:-}
    for u in "${units[@]}"; do systemctl is-active --quiet "$u" || return 1; done
    curl -fsS --max-time 5 http://127.0.0.1:8770/scalp/api/status | "$py" -c '
import datetime, json, math, sys
s = json.load(sys.stdin)
now = datetime.datetime.now(datetime.timezone.utc)
age = (now - datetime.datetime.fromisoformat(s["generated_at"])).total_seconds()
if (not 0 <= age <= 12 or s.get("mode") != "PAPER / SHADOW"
        or not s.get("live_trading", "").startswith("DISABLED")
        or s.get("status") in ("STARTING", "SYSTEM INACTIVE", None)
        or s.get("live_signals", {}).get("enabled") is True):
    raise SystemExit("Scalp readiness or paper-only guard failed")
if sys.argv[1]:
    h = s.get("scalp_horizons") or {}
    received = h.get("quote_received_at")
    contracts = h.get("contracts") or {}
    def price(p):
        return type(p) in (int, float) and math.isfinite(p) and 0 < p < 1
    def executable(book):
        bid, ask = book.get("bid"), book.get("ask")
        return price(bid) and price(ask) and bid <= ask
    if (s.get("build_commit") != sys.argv[1] or h.get("version") != "bid-direction-v1"
            or h.get("mode") != "PAPER / SHADOW" or h.get("primary_call") != "WAIT"
            or type(received) not in (int, float) or not 0 <= now.timestamp() - received <= 5
            or not all(executable(contracts.get(side) or {}) for side in ("UP", "DOWN"))):
        raise SystemExit("Scalp build or two-sided horizon pipeline is not ready")
' "$expected"
}
reporting_ready(){
    local expected=${1:-}
    curl -fsS --max-time 8 http://127.0.0.1:8770/scalp/api/status | "$py" -c '
import datetime, json, sys
s = json.load(sys.stdin)
now = datetime.datetime.now(datetime.timezone.utc)
age = (now - datetime.datetime.fromisoformat(s["generated_at"])).total_seconds()
report_at = s.get("performance_updated_at")
report = s.get("performance")
report_age = None
if isinstance(report_at, str) and report_at:
    report_age = (now - datetime.datetime.fromisoformat(report_at)).total_seconds()
if (not 0 <= age <= 30 or s.get("build_commit") != sys.argv[1] or s.get("mode") != "PAPER / SHADOW"
        or not isinstance(report, dict) or not isinstance(report.get("books"), dict)
        or report_age is None or not 0 <= report_age <= 150):
    raise SystemExit("first historical performance report is not ready")
' "$expected"
}
opening=$(opening_identity)
check_scalp
if [[ $prior == "$sha" ]]; then check_scalp "$sha"; echo "ALREADY_INSTALLED $sha"; exit; fi
git -C "$repo" fetch --quiet --no-tags origin "refs/heads/$branch:refs/remotes/origin/$branch"
git -C "$repo" merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch"
git -C "$repo" merge-base --is-ancestor "$prior" "$sha"
stage=$(mktemp -d "$root/.scalp_horizons.XXXXXXXX")
mkdir "$stage/scripts"
chmod 0755 "$stage" "$stage/scripts"
for f in smart_scalp_service.py smart_scalp_page.html research_scalp.py scalp_alert_preview.py scalp_notify.py scalp_account.py scalp_live.py scalp_horizons.py scalp_opportunity.py scalp_chart2.py scalp_master.py scalp_bidshadow.py scalp_bidshadow_v2.py scalp_bidshadow_study.py scalp_relay.py sledgehammer_panel.py telegram_policy.py scalp_targets.py; do
    git -C "$repo" show "$sha:scripts/$f" > "$stage/scripts/$f"
done
git -C "$repo" show "$sha:research_artifacts/scalp2/logistic_target_hit.json" > "$stage/scripts/logistic_target_hit.json"
git -C "$repo" show "$sha:research_artifacts/hznp/xex_tox_model.json" > "$stage/scripts/xex_tox_model.json"
git -C "$repo" show "$sha:research_artifacts/hznp/xex_chart2_model.json" > "$stage/scripts/xex_chart2_model.json"
git -C "$repo" show "$sha:research_artifacts/hznp/target_table_v1.json" > "$stage/scripts/target_table_v1.json"
git -C "$repo" show "$sha:research_artifacts/master/master_v0.json" > "$stage/scripts/master_v0.json"
git -C "$repo" show "$sha:research_artifacts/bidshadow2/bidshadow2-study-20261212.json" > "$stage/scripts/bidshadow2-study-20261212.json"
printf '%s\n' "$sha" > "$stage/INSTALLED_COMMIT"
"$py" -P -c 'import sys; sys.path.insert(0,sys.argv[1]); import smart_scalp_service, scalp_account, scalp_notify' "$stage/scripts"
backup=$root/scalp_code.prev-${stage##*.}
rollback(){
    rc=$?
    trap - EXIT
    (( rc != 0 )) || return 0
    if [[ -d $backup ]]; then
        set +e
        if [[ -d $code ]]; then mv -T "$code" "$stage.failed" || exit 12; fi
        mv -T "$backup" "$code" || exit 12
        if sudo -n /usr/bin/systemctl restart "${units[@]}"; then
            for ((i=0;i<15;i++)); do
                if check_scalp; then echo "ROLLED_BACK $prior" >&2; exit "$rc"; fi
                sleep 2
            done
        fi
        echo "ROLLBACK UNVERIFIED $prior" >&2
        exit 12
    fi
    exit "$rc"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
mv -T "$code" "$backup"
mv -T "$stage" "$code"
sudo -n /usr/bin/systemctl restart "${units[@]}"
for ((i=0;i<18;i++)); do
    if check_scalp "$sha"; then
        [[ $(opening_identity) == "$opening" ]] || exit 6
        report_ok=0
        # first report is due ~240 s (PERF_FIRST_DELAY_S) + first fill; measured 316 s after restart on 2026-12-05
        # 04:48Z under ~30% steal, so 540 s gives margin without relaxing what the report must contain
        report_deadline=$((SECONDS + 540))
        while (( SECONDS < report_deadline )); do
            if reporting_ready "$sha"; then report_ok=1; break; fi
            sleep 10
        done
        (( report_ok )) || { echo "SOAK FAILED: first historical performance report not ready" >&2; exit 7; }
        # soak: the service must stay up and never restart for 90 s (2026-12-02 20:46Z: a crash 31 s after start
        # passed a single health probe); any failure rolls back through the EXIT trap
        r0=$(systemctl show -p NRestarts --value kalshi-smart-scalp 2>/dev/null || true)
        for ((j=0;j<${SOAK_CHECKS:-18};j++)); do
            sleep 5
            ok=0
            for _ in 1 2 3; do alive_scalp "$sha" && { ok=1; break; }; sleep 5; done   # 3 tries over ~30 s: slow replies are not a failure
            (( ok )) || { echo "SOAK FAILED: liveness" >&2; exit 7; }
            [[ $(systemctl show -p NRestarts --value kalshi-smart-scalp 2>/dev/null || true) == "$r0" ]] || { echo "SOAK FAILED: restarted" >&2; exit 7; }
        done
        echo "INSTALL_OK $sha previous=$prior backup=$backup"
        exit 0
    fi
    sleep 2
done
exit 5
