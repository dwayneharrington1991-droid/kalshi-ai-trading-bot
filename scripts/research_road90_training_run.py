"""Longer training run (R90-190): a separate scheduled task (2-hour limit) so the 5-minute eligibility task cannot kill it.

Reads the eligibility marker written by research_road90_training_job. With no eligible files it does nothing.
With eligible files it builds labelled rows (research_road90_labelled_loader) from the shadow logs and the price series,
fits MASTER weights on a chronological train split (research_road90_master_fit), and writes a unique registration.
Price series are supplied by ask_series_fn. None is provided yet, so eligible runs report awaiting_data, not a fit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_training_orchestrator as TO  # noqa: E402
import research_road90_master_fit as MF  # noqa: E402
import research_road90_labelled_loader as LL  # noqa: E402

HOME = Path.home() / ".kalshi-research"
MARKER = HOME / "training_eligible.json"
OUT_DIR = HOME / "training"
SHADOW_DIR = HOME / "shadow"


def one_run(ask_series_fn=lambda files: {}, shadow_dir: Path = SHADOW_DIR, out_dir: Path = OUT_DIR,
            marker: Path = MARKER) -> dict:
    def eligible():
        if not marker.exists():
            return False
        return bool(json.loads(marker.read_text(encoding="utf-8")).get("eligible_files"))

    def load_rows():
        files = json.loads(marker.read_text(encoding="utf-8")).get("eligible_files", [])
        logs = sorted(Path(shadow_dir).glob("shadow_*.jsonl"))
        return LL.build_training_rows(logs, ask_series_fn(files))

    def fit(rows):
        if not rows:
            return {"status": "awaiting_data", "reason": "no labelled rows (price series not available)"}
        times = sorted(r["t"] for r in rows)
        cut = times[int(len(times) * 0.7)]          # chronological split: last 30% is never used for the fit
        return MF.fit_weights(rows, train_end_t=cut, scored_start_t=cut)

    return TO.run_once(eligible, load_rows, fit, out_dir)


if __name__ == "__main__":
    print(json.dumps(one_run(), indent=1))
