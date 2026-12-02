#!/bin/bash
# Guarded upgrade of the order-book collector (kalshi-orderbook) from a CI-green commit. Restarts ONLY that unit.
# Usage (as opc): bash upgrade_orderbook_collector.sh <40-char sha> [branch]
# Rollback is automatic if collection does not resume; manual undo: restore the printed backup and restart the unit.
set -Eeuo pipefail
sha=${1:?full release SHA required}
branch=${2:-fix/opening-selection-learning}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "REFUSED: need a full sha"; exit 2; }
[[ $(id -un) == opc ]] || exit 2
repo=/home/opc/kalshi-ai-trading-bot
dir=/home/opc/dual-ai-alerts/orderbook
db=/home/opc/dual-ai-alerts/orderbook_research.sqlite3
py=$repo/.venv/bin/python
git -C "$repo" fetch --quiet --no-tags origin "+refs/heads/$branch:refs/remotes/origin/$branch"
git -C "$repo" merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch" || { echo "REFUSED: $sha not on $branch"; exit 2; }
free=$(df -BM --output=avail / | tail -1 | tr -dc 0-9)
(( free >= 10240 )) || { echo "REFUSED: disk below 10 GB"; exit 3; }
stage=$(mktemp "$dir/scripts/.orderbook_service.XXXXXX.py")
git -C "$repo" show "$sha:scripts/orderbook_service.py" > "$stage"
"$py" -m py_compile "$stage"
ts=$(date -u +%Y%m%dT%H%M%SZ)
backup="$dir/scripts/orderbook_service.py.prev-$ts"
cp -p "$dir/scripts/orderbook_service.py" "$backup"
mv "$stage" "$dir/scripts/orderbook_service.py"
chmod 0644 "$dir/scripts/orderbook_service.py"
# newest modification of the database OR its WAL (in WAL mode commits land in the -wal file until a checkpoint)
latest(){ stat -c %Y "$db" "$db-wal" 2>/dev/null | sort -n | tail -1; }
written(){ local m0; m0=$(latest); for _ in $(seq 1 20); do sleep 1; [[ $(latest) -gt $m0 ]] && return 0; done; return 1; }
sudo -n /usr/bin/systemctl restart kalshi-orderbook
sleep 3
if systemctl is-active --quiet kalshi-orderbook && written && written; then
    mode=$(journalctl -u kalshi-orderbook --since "-1 min" --no-pager | grep -o "journal_mode=[a-z]*" | tail -1)
    echo "$(date -u +%FT%TZ) upgraded kalshi-orderbook to $sha ($mode); backup $backup. UNDO: cp $backup $dir/scripts/orderbook_service.py && sudo systemctl restart kalshi-orderbook" >> /home/opc/dual-ai-alerts/OPS_CHANGES.log
    echo "INSTALL_OK $sha $mode backup=$backup"
    exit 0
fi
echo "collection did not resume; rolling back" >&2
cp -p "$backup" "$dir/scripts/orderbook_service.py"
sudo -n /usr/bin/systemctl restart kalshi-orderbook
sleep 3
if written; then echo "ROLLED_BACK (previous collector writing again)" >&2; else echo "ROLLBACK UNVERIFIED" >&2; fi
exit 5
