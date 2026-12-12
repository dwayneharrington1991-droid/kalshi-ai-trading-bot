# Recording diagnosis (read-only; originals not modified)

Tool: scripts/research_road90_recording_diagnosis.py (opens files 'rb'; writes nothing to the recordings).
Data: ~/.kalshi-research/recordings, 13 files. Full table: docs/ROAD90_RECORDING_DIAGNOSIS.json.

## Findings
- 5 files READABLE_COMPLETE (gzip ends correctly or plain text complete).
- 7 TRUNCATED_GZIP: decompression stops before the end-of-stream marker, so the writer did not close the stream.
  Their records are readable up to the truncation point (e.g. 1,247,807 records in ws_1797044690). Salvage is possible
  on a COPY; the originals stay untouched.
- 1 ACTIVE_TRUNCATED_GZIP (ws_1797054558): still growing (mtime within 5 minutes). Do not read it as final.
- The gzip failures are consistent with the recorder being stopped or rotated without closing the current stream.
  The cause of the rotation is not confirmed.

## Eligibility
Every one of the 13 recordings overlaps a protected window. Their spans lie within the BIDSHADOW-2 study period
(2026-12-12T00:00Z to 2026-12-14T00:00Z; research_artifacts/bidshadow2/bidshadow2-study-20261212.json). Salvaging
truncated files does NOT make them eligible while that protection holds. The conservative protected span runs to
2026-12-17T18:00Z (MASTER v1 prospective window).

## Caveat
The recording timestamps (2026-12-12) are later than the date stated in this session (2026-12-11). This is not resolved here.
