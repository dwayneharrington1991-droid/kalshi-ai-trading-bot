#!/bin/bash
# Read-only post-install verification of the paper Smart Scalp service (no writes, no restarts).
set -u
P=/home/opc/kalshi-ai-trading-bot/.venv/bin/python
echo "== time $(date -u +%FT%TZ)"
echo "== installed commit: $(cat /home/opc/dual-ai-alerts/scalp_code/INSTALLED_COMMIT 2>/dev/null)"
echo "== model sha256: $(sha256sum /home/opc/dual-ai-alerts/scalp_code/scripts/logistic_target_hit.json 2>/dev/null | cut -c1-16)"
systemctl is-active kalshi-smart-scalp kalshi-scalp-telegram kalshi-dual-ai-alerts kalshi-paper-trader kalshi-crossmarket kalshi-orderbook | paste -sd' '
PID=$(systemctl show -p MainPID --value kalshi-smart-scalp); ps -o etimes=,times=,rss= -p "$PID" | awk '{print "== scalp pid: up "$1" s, cpu "$2" s, rss "$3" KB"}'
curl -s -m 5 http://127.0.0.1:8768/healthz | grep -o '"status": "[A-Z]*"\|"build_commit": "[0-9a-f]\{7\}' | head -2 | paste -sd' ' | sed 's/^/== 8768 /'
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
try:
    n = sqlite3.connect("file:/home/opc/dual-ai-alerts/scalp/notify.sqlite3?mode=ro", uri=True)
    print("== scalp notices by kind/status (24 h):", n.execute("SELECT kind, status, COUNT(*), ROUND(AVG(latency_s),2), "
          "ROUND(MAX(latency_s),2) FROM notices WHERE created_at > strftime('%s','now')-86400 GROUP BY kind, status").fetchall())
    print("== duplicate dedup keys (must be 0):", n.execute("SELECT COUNT(*) - COUNT(DISTINCT dedup_key) FROM notices").fetchone()[0])
    print("== BUY sent after expiry (must be 0):", n.execute("SELECT COUNT(*) FROM notices WHERE kind='PAPER_BUY' AND "
          "status='SENT' AND sent_at > expires_at").fetchone()[0])
except sqlite3.Error as exc:
    print("== notify outbox:", exc)
try:
    print("== scalp telegram status:", open("/home/opc/dual-ai-alerts/scalp/scalp_telegram_status.json").read()[:400])
except OSError as exc:
    print("== scalp telegram status: missing", exc)
EOF
$P - <<'EOF'
import json, sqlite3
a = sqlite3.connect("file:/home/opc/dual-ai-alerts/sent.sqlite3?mode=ro", uri=True)
print("== production openings (last 2):", a.execute("SELECT ticker, at, status FROM deliveries ORDER BY id DESC LIMIT 2").fetchall())
print("== production minute-6 (last 2):", a.execute("SELECT ticker, at, status FROM minute6_deliveries ORDER BY rowid DESC LIMIT 2").fetchall())
EOF
IP=$(tailscale ip -4 | head -1); H=$(tailscale status --json 2>/dev/null | $P -c "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))")
for path in / /scalp /scalp/api/status; do
  curl -s -m 8 --resolve "$H:443:$IP" -o /tmp/vs.out -w "== https://$H$path -> %{http_code} %{size_download} B (tls verify ok)\n" "https://$H$path"
done
grep -c 'id="tp"\|id="stale"\|id="score"\|I BOUGHT' /tmp/vs.out >/dev/null; curl -s -m 8 --resolve "$H:443:$IP" "https://$H/scalp" | grep -o 'id="tp"\|id="stale"\|id="score"\|I BOUGHT' | sort -u | paste -sd' ' | sed 's/^/== page sections: /'
tailscale funnel status 2>&1 | head -2 | sed 's/^/== funnel: /'
