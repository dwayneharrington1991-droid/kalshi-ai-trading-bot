"""Labelled-row loader (R90-190). DEVELOPMENT ONLY. Research only.

Joins logged engine PROBABILITIES (shadow logs, EngineOutput records) with registered labels (research_road90_labels)
computed ONLY from prices at or after each decision time. Rules:
  - Contract-price forecasts carry no probability and are skipped.
  - Abstentions are skipped. A probability is paired only with a label of the SAME horizon (L_ASK_RISE_2C is 15 s;
    an engine that predicts 180 s is never paired with it).
  - A row without a full label window in the price series is dropped, never labelled from guesses.
  - Output rows: {"t", "label", "engine_id", "probability", "market_ticker", "side", "horizon_s"}.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_labels as LB  # noqa: E402

LABEL_HORIZON_S = float(LB.ASK_RISE_WINDOW_S)  # 15 s


def _items(output):
    return output if isinstance(output, list) else [output]


def iter_probability_rows(shadow_log: Path, horizon_s: float = LABEL_HORIZON_S):
    with open(shadow_log, encoding="utf-8") as fh:
        while line := fh.readline(1024 * 1024 + 1):
            if len(line) > 1024 * 1024:
                raise ValueError("shadow row exceeds streaming budget")
            if not line.endswith("\n"):
                break
            if not line.strip():
                continue
            rec = json.loads(line)
            for o in _items(rec.get("output")):
                if not isinstance(o, dict) or "engine_id" not in o:
                    continue                      # contract-price forecasts and status records carry no engine_id
                if o.get("abstain") or o.get("probability") is None:
                    continue
                if float(o.get("horizon_s") or -1) != float(horizon_s):
                    continue                      # horizon must match the registered label
                yield {"t": float(o["decision_t"]), "engine_id": o["engine_id"], "probability": float(o["probability"]),
                             "market_ticker": o["market_ticker"], "side": o["side"], "horizon_s": float(horizon_s)}


def load_probability_rows(shadow_log: Path, horizon_s: float = LABEL_HORIZON_S) -> list:
    return list(iter_probability_rows(shadow_log, horizon_s))


def attach_ask_rise_labels(rows: list, ask_series: dict) -> list:
    """ask_series: {market_ticker: [(t, executable_ask), ...] sorted by t} for the YES side, or
    {market_ticker: {"yes": [...], "no": [...]}} for both sides. The row's own side selects the series."""
    out = []
    for r in rows:
        src = ask_series.get(r["market_ticker"]) or []
        series = src.get(r["side"], []) if isinstance(src, dict) else (src if r["side"] == "yes" else [])
        if not series or series[-1][0] < r["t"] + LB.ASK_RISE_WINDOW_S:
            continue                              # no full label window: dropped, never guessed
        onset = LB.ask_rise_2c(series, r["t"])
        out.append({**r, "label": 0 if onset is None else 1})
    return out


def build_training_rows(shadow_logs: list, ask_series: dict) -> list:
    rows = []
    for p in shadow_logs:
        rows.extend(load_probability_rows(Path(p)))
    return attach_ask_rise_labels(rows, ask_series)
