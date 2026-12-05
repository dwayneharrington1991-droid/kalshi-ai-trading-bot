#!/bin/bash
# Off-box, resource-bounded archive of the RETIRED 8765 journal (kalshi-ai-trading-bot/data/signals_monitor.db).
# Streams the file once over SSH: server side nice 19 + idle I/O class, one gzip -1 process, SHA-256 of the
# original bytes computed in the same pass. Nothing is written on the server except a small .sha256 file, and
# NOTHING IS DELETED (removal of the original needs explicit owner approval after verification).
# Usage (desktop, Git Bash): archive_signals_monitor_offbox.sh DEST_DIR
set -euo pipefail
dest=${1:?dest dir}
key=~/.ssh/oracle-codespace-deploy
host=opc@129.146.120.195
src=kalshi-ai-trading-bot/data/signals_monitor.db
min_free_gb=6
ssh_() { ssh -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes "$host" "$@"; }
# preconditions: retired service inactive, no process holds the file, no live WAL content
ssh_ "systemctl is-active --quiet kalshi-signals && exit 10; fuser $src >/dev/null 2>&1 && exit 11; [ ! -s $src-wal ] || exit 12; stat -c '%s %Y' $src" > "$dest/source_stat.txt"
read -r size mtime < "$dest/source_stat.txt"
free_kb=$(df -Pk "$dest" | awk 'NR==2{print $4}')
(( free_kb / 1048576 > size / 4 / 1073741824 + min_free_gb )) || { echo "REFUSED: not enough local space" >&2; exit 13; }
ssh_ "set -o pipefail; nice -n 19 ionice -c3 cat $src | tee >(sha256sum > /tmp/signals_monitor.db.sha256) | nice -n 19 gzip -1" > "$dest/signals_monitor.db.gz.partial"
sleep 2
ssh_ "cat /tmp/signals_monitor.db.sha256" | awk '{print $1}' > "$dest/source.sha256"
ssh_ "stat -c '%s %Y' $src" | cmp -s - "$dest/source_stat.txt" || { echo "SOURCE CHANGED during archive" >&2; exit 14; }
mv "$dest/signals_monitor.db.gz.partial" "$dest/signals_monitor.db.gz"
# full recoverability check: decompress and hash every byte locally
got=$(gzip -dc "$dest/signals_monitor.db.gz" | sha256sum | awk '{print $1}')
[[ "$got" == "$(cat "$dest/source.sha256")" ]] || { echo "VERIFY FAILED" >&2; exit 15; }
sha256sum "$dest/signals_monitor.db.gz" > "$dest/archive.sha256"
echo "ARCHIVE_VERIFIED size=$size source_sha256=$got"
