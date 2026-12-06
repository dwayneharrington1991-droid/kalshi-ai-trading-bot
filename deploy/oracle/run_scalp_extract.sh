#!/bin/bash
# SCALP1 retrospective path extraction (research only; read-only journal access; one UTC day per process so no
# connection stays open for long; resumable). Run under a CPU-capped transient unit, e.g.
#   sudo systemd-run --unit scalp-extract -p CPUQuota=25% -p Nice=19 -p IOSchedulingClass=idle --uid=opc \
#        /bin/bash /home/opc/dual-ai-alerts/research/scalp1/run_scalp_extract.sh
# Stop: sudo systemctl stop scalp-extract   (completed days are kept; a partial day is redone next run)
set -u
D=/home/opc/dual-ai-alerts/research/scalp1
P=/home/opc/kalshi-ai-trading-bot/.venv/bin/python
J=/home/opc/kalshi-preview-upgrade/logs/upgraded-live-8768.db
cd "$D" || exit 1
mkdir -p days
for day in $(seq 0 40); do
  start=$(date -u -d "2026-11-16 + $day days" +%Y-%m-%dT00:00:00+00:00)
  end=$(date -u -d "2026-11-16 + $((day + 1)) days" +%Y-%m-%dT00:00:00+00:00)
  [[ $start > ${UNTIL:-2026-11-30T00:00:00+00:00} || $start == ${UNTIL:-2026-11-30T00:00:00+00:00} ]] && break
  out=days/${start:0:10}.jsonl.gz
  [[ -e $out ]] && continue
  echo "$(date -u +%FT%TZ) extracting ${start:0:10}"
  if "$P" -P scripts/research_scalp.py extract --journal "$J" --since "$start" --until "$end" --out "$out.partial"; then
    mv "$out.partial" "$out"
  else
    echo "$(date -u +%FT%TZ) FAILED ${start:0:10} (partial kept as $out.partial)"; exit 1
  fi
done
echo "$(date -u +%FT%TZ) DONE"
