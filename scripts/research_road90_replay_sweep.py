"""Replay sweep: run the read-only inference runner over recorded data at many decision times and check lookahead.

For each recording file, the tickers with the longest valid-book span are sampled at evenly spaced decision times.
At each decision:
  (1) every input receipt must be <= decision_t (static check);
  (2) the record must equal the record produced from a copy of the file truncated to messages received <= decision_t
      (dynamic check: nothing after T can change the output).
Reports counts of probabilities vs abstentions per architecture. Research only; no alert, no order.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_inference_runner as R  # noqa: E402


def valid_spans(path: Path):
    span = defaultdict(lambda: [float("inf"), float("-inf")])
    for rec in BK.iter_records(path):
        if rec.get("type") in ("orderbook_snapshot", "orderbook_delta"):
            tk = rec["msg"]["market_ticker"]
            t = float(rec.get("received_at", 0.0))
            span[tk][0] = min(span[tk][0], t)
            span[tk][1] = max(span[tk][1], t)
    return span


def truncated_copy(path: Path, t: float, dest: Path):
    with open(dest, "w", encoding="utf-8") as fh:
        for rec in BK.iter_records(path):
            if float(rec.get("received_at", 0.0)) <= t:
                fh.write(json.dumps(rec) + "\n")


def sweep(files, per_ticker=5, tickers_per_file=2):
    summary = {"decisions": 0, "lookahead_static_violations": 0, "truncation_mismatches": 0,
               "outputs": 0, "probabilities": 0, "abstain_reasons": defaultdict(int), "per_file": {}}
    tmpdir = Path(tempfile.mkdtemp(prefix="road90_sweep_"))
    for path in files:
        span = valid_spans(path)
        ranked = sorted(span, key=lambda k: span[k][1] - span[k][0], reverse=True)[:tickers_per_file]
        file_stats = {"tickers": ranked, "decisions": 0}
        for tk in ranked:
            t0, t1 = span[tk]
            if t1 - t0 < 1:
                continue
            for i in range(1, per_ticker + 1):
                t = t0 + (t1 - t0) * i / (per_ticker + 1)
                rec = R.run([path], tk, t)
                summary["decisions"] += 1
                file_stats["decisions"] += 1
                for o in rec["outputs"]:
                    summary["outputs"] += 1
                    if any(v > t for v in o["input_receipts"].values()):
                        summary["lookahead_static_violations"] += 1
                    if o["abstain"]:
                        summary["abstain_reasons"][o["abstain_reason"]] += 1
                    else:
                        summary["probabilities"] += 1
                dest = tmpdir / f"trunc_{summary['decisions']}.jsonl"
                truncated_copy(path, t, dest)
                cut = R.run([dest], tk, t)
                if cut["outputs"] != rec["outputs"]:
                    summary["truncation_mismatches"] += 1
        summary["per_file"][path.name] = file_stats
    summary["abstain_reasons"] = dict(summary["abstain_reasons"])
    return summary


if __name__ == "__main__":
    base = Path(os.path.expanduser("~")) / ".kalshi-research" / "recordings"
    files = [base / "ws_1797043383.jsonl.gz", base / "ws_1797043124.jsonl"]
    print(json.dumps(sweep(files), indent=1, default=str))
