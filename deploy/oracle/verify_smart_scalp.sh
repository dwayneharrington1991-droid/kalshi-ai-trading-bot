#!/bin/bash
# Read-only post-install verification of the paper Smart Scalp service (no writes, no restarts).
set -euo pipefail
P=/home/opc/kalshi-ai-trading-bot/.venv/bin/python
MODEL_SHA=89b70a769112219d1b3094533de1145422900ab2567ba40fa72aefdb2bee8b0e
if [[ $# != 2 || ! ${1:-} =~ ^[a-f0-9]{40}$ || ! ${2:-} =~ ^[a-f0-9]{40}$ ]]; then
    echo "Usage: $0 <expected Smart Scalp commit> <expected 8768 commit>" >&2
    exit 2
fi
scalp_commit=$1
opening_commit=$2
installed=$(cat /home/opc/dual-ai-alerts/scalp_code/INSTALLED_COMMIT)
if [[ $installed != "$scalp_commit" ]]; then
    echo "Smart Scalp release mismatch: expected $scalp_commit, got $installed" >&2
    exit 1
fi
read -r model_digest _ < <(sha256sum /home/opc/dual-ai-alerts/scalp_code/scripts/logistic_target_hit.json)
if [[ $model_digest != "$MODEL_SHA" ]]; then
    echo "Frozen Smart Scalp artifact digest mismatch" >&2
    exit 1
fi
echo "== time $(date -u +%FT%TZ)"
echo "== installed commit: $installed"
echo "== model sha256: $model_digest"
for unit in kalshi-smart-scalp kalshi-scalp-telegram kalshi-scalp-account kalshi-dual-ai-alerts kalshi-paper-trader kalshi-crossmarket kalshi-orderbook; do
    systemctl is-active --quiet "$unit"
    echo "== $unit active"
done
PID=$(systemctl show -p MainPID --value kalshi-smart-scalp); ps -o etimes=,times=,rss= -p "$PID" | awk '{print "== scalp pid: up "$1" s, cpu "$2" s, rss "$3" KB"}'
curl -fsS -m 5 http://127.0.0.1:8768/healthz | "$P" -c '
import json, sys
health = json.load(sys.stdin)
if health.get("status") != "HEALTHY" or health.get("build_commit") != sys.argv[1]:
    raise SystemExit("8768 health or release does not match")
print("== 8768 healthy:", health["build_commit"])
' "$opening_commit"
df -BM --output=avail / | tail -1 | sed 's/^/== disk free /'; awk '/MemAvailable/{print "== mem available " int($2/1024) " MiB"}' /proc/meminfo; uptime
$P - <<'EOF'
import json, sqlite3
d = sqlite3.connect("file:/home/opc/dual-ai-alerts/scalp/scalp.sqlite3?mode=ro", uri=True)
r = d.execute("SELECT detail FROM events WHERE kind='RESTART' ORDER BY id DESC LIMIT 1").fetchone()
print("== last RESTART:", r[0][:300] if r else None)
s = d.execute("SELECT detail FROM events WHERE kind='START' ORDER BY id DESC LIMIT 1").fetchone()
print("== last START:", s[0][:200] if s else None)
k = dict(d.execute("SELECT kind, COUNT(*) FROM events GROUP BY kind").fetchall())
fills, exits = k.get("PAPER_FILL", 0), k.get("PAPER_EXIT", 0) + k.get("PAPER_SETTLED", 0)
print("== ledger:", k)
print("== reconcile: signals", k.get("PAPER_SIGNAL", 0), "= fills", fills, "+ missed", k.get("PAPER_MISSED", 0),
      "(+ pending in memory); fills - exits/settled =", fills - exits, "open")
a = d.execute("SELECT kind, datetime(ts,'unixepoch'), book, substr(detail,1,90) FROM events "
              "WHERE kind IN ('ALERT','TELEGRAM_SENT') LIMIT 1").fetchall()
print("== ledger Telegram send rows (must be none; delivery lives in notify.sqlite3):", a)
if a:
    raise SystemExit("Unexpected Telegram send found in the Smart Scalp ledger")
try:
    n = sqlite3.connect("file:/home/opc/dual-ai-alerts/scalp/notify.sqlite3?mode=ro", uri=True)
    print("== scalp notices by kind/status (24 h):", n.execute("SELECT kind, status, COUNT(*), ROUND(AVG(latency_s),2), "
          "ROUND(MAX(latency_s),2) FROM notices WHERE created_at > strftime('%s','now')-86400 GROUP BY kind, status").fetchall())
    dup = n.execute("SELECT COUNT(*) - COUNT(DISTINCT dedup_key) FROM notices").fetchone()[0]
    late = n.execute("SELECT COUNT(*) FROM notices WHERE kind IN ('PAPER_BUY','LIVE_BUY','LIVE_SELL') AND status='SENT' AND sent_at > expires_at").fetchone()[0]
    print("== duplicate dedup keys (must be 0):", dup, "· BUY delivered after expiry (must be 0):", late)
    if dup or late:
        raise SystemExit("Scalp notice dedup/expiry invariant violated")
except sqlite3.Error as exc:
    print("== notify outbox:", exc)
try:
    acct = json.load(open("/home/opc/dual-ai-alerts/scalp/account_state.json"))
    payload = json.dumps(acct).upper()
    if "KALSHI-ACCESS" in payload or "PRIVATE KEY" in payload:
        raise SystemExit("credential material in account state")
    print("== read-only account sync:", acct.get("health"), "· open", len(acct.get("open") or []))
except (OSError, ValueError):
    print("== read-only account sync: state missing or malformed")
try:
    tg = json.load(open("/home/opc/dual-ai-alerts/scalp/scalp_telegram_status.json"))
    print("== scalp telegram enabled:", tg.get("enabled") is True, "· credentials present:", tg.get("credentials") is True)
except (OSError, ValueError, AttributeError):
    print("== scalp telegram status: missing or malformed")
EOF
$P - <<'EOF'
import json, sqlite3
a = sqlite3.connect("file:/home/opc/dual-ai-alerts/sent.sqlite3?mode=ro", uri=True)
print("== production openings (last 2):", a.execute("SELECT ticker, at, status FROM deliveries ORDER BY id DESC LIMIT 2").fetchall())
print("== production minute-6 (last 2):", a.execute("SELECT ticker, at, status FROM minute6_deliveries ORDER BY rowid DESC LIMIT 2").fetchall())
EOF
ips=$(tailscale ip -4)
IP=${ips%%$'\n'*}
H=$(tailscale status --json | "$P" -c "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))")
curl -fsS -m 8 --resolve "$H:443:$IP" "https://$H/" | "$P" -c '
import sys
if "id=\"minimal-opening-card\"" not in sys.stdin.read():
    raise SystemExit("Tailnet root did not render the opening dashboard")
print("== Opening dashboard route verified")
'
curl -fsS -m 8 --resolve "$H:443:$IP" "https://$H/scalp" | "$P" -c '
import sys
page = sys.stdin.read()
missing = [name for name in ("tp", "stale", "score") if ("id=\"" + name + "\"") not in page]
if missing or "I BOUGHT" not in page:
    raise SystemExit("Smart Scalp page missing required sections")
print("== Smart Scalp page verified")
'
curl -fsS -m 8 --resolve "$H:443:$IP" "https://$H/scalp/api/status" | "$P" -c '
import json, sys
from datetime import datetime, timezone
state = json.load(sys.stdin)
if (state.get("mode") != "PAPER / SHADOW"
        or not state.get("live_trading", "").startswith("DISABLED")
        or not isinstance(state.get("telegram"), dict)
        or state.get("target_hit_model_sha256") != sys.argv[1]):
    raise SystemExit("Unexpected Smart Scalp mode or loaded model")
age = (datetime.now(timezone.utc) - datetime.fromisoformat(state["generated_at"])).total_seconds()
if not 0 <= age <= 15 or state.get("status") in (None, "STARTING", "SYSTEM INACTIVE"):
    raise SystemExit("Smart Scalp status is stale or inactive")
print("== Smart Scalp API responding in paper mode with the expected model")
' "$MODEL_SHA"
echo "== Funnel configuration (review for unintended public exposure):"
tailscale funnel status
