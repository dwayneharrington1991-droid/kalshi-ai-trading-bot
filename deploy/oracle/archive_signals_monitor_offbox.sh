#!/bin/bash
# Off-box, resource-bounded archive of the RETIRED 8765 journal (kalshi-ai-trading-bot/data/signals_monitor.db).
# Streams the file once over SSH: server side nice 19 + idle I/O class for cat, sha256sum AND gzip -1; the SHA-256
# of the original bytes is computed in the same pass. Nothing is written on the server except a small .sha256 file,
# and NOTHING IS DELETED (removal of the original needs explicit owner approval after verification).
# Local safety: the stream is stopped if the archive would leave less than MIN_FREE_GB free on the destination.
# Usage (desktop, Git Bash): archive_signals_monitor_offbox.sh DEST_DIR [SRC]   (SRC only for a small dry run)
set -euo pipefail
dest=${1:?dest dir}
src=${2:-kalshi-ai-trading-bot/data/signals_monitor.db}
key=~/.ssh/oracle-codespace-deploy
host=opc@129.146.120.195
min_free_gb=${MIN_FREE_GB:-6}
tag=$(basename "$src")
remote_sha=/tmp/$tag.archive.sha256
ssh_() { ssh -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=30 "$host" "$@"; }
mkdir -p "$dest"
# preconditions: retired service inactive, no process holds the file, no live WAL content
ssh_ "systemctl is-active --quiet kalshi-signals && exit 10; fuser $src >/dev/null 2>&1 && exit 11; [ ! -s $src-wal ] || exit 12; rm -f $remote_sha; stat -c '%s %Y' $src" > "$dest/source_stat.txt"
read -r size mtime < "$dest/source_stat.txt"
free_kb=$(df -Pk "$dest" | awk 'NR==2{print $4}')
(( free_kb / 1048576 > size / 4 / 1073741824 + min_free_gb )) || { echo "REFUSED: not enough local space" >&2; exit 13; }
limit=$(( free_kb * 1024 - min_free_gb * 1073741824 ))     # bytes the archive may occupy
part="$dest/$tag.gz.partial"
ssh_ "set -o pipefail; nice -n 19 ionice -c3 cat $src | tee >(nice -n 19 sha256sum > $remote_sha.tmp && mv $remote_sha.tmp $remote_sha) | nice -n 19 gzip -1" > "$part" &
pid=$!
while kill -0 "$pid" 2>/dev/null; do
    sleep 30
    got=$(stat -c %s "$part" 2>/dev/null || echo 0)
    if (( got > limit )); then kill "$pid"; echo "STOPPED: archive would leave < ${min_free_gb} GB free (at $got bytes)" >&2; exit 16; fi
done
wait "$pid" || { echo "STREAM FAILED" >&2; exit 17; }
for _ in $(seq 1 60); do      # the hash finishes just after the stream; wait for the completed file
    h=$(ssh_ "cat $remote_sha 2>/dev/null" | awk '{print $1}')
    [[ $h =~ ^[0-9a-f]{64}$ ]] && break
    sleep 5
done
[[ ${h:-} =~ ^[0-9a-f]{64}$ ]] || { echo "SOURCE HASH UNAVAILABLE" >&2; exit 18; }
echo "$h" > "$dest/source.sha256"
ssh_ "stat -c '%s %Y' $src" | cmp -s - "$dest/source_stat.txt" || { echo "SOURCE CHANGED during archive" >&2; exit 14; }
mv "$part" "$dest/$tag.gz"
# full recoverability check: decompress and hash every byte locally
gzip -t "$dest/$tag.gz"
got=$(gzip -dc "$dest/$tag.gz" | sha256sum | awk '{print $1}')
[[ "$got" == "$h" ]] || { echo "VERIFY FAILED" >&2; exit 15; }
sha256sum "$dest/$tag.gz" > "$dest/archive.sha256"
echo "ARCHIVE_VERIFIED src=$src size=$size archive_bytes=$(stat -c %s "$dest/$tag.gz") source_sha256=$got"
