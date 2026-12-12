"""Live Telegram transport for the gated research pipeline (command 90210). RESEARCH CHANNEL ONLY.

Sends a message to the approved research chat using the stored research config (token is read from the restricted
config, never printed). The gate is in research_road90_delivery.Pipeline: predictive kinds stay suppressed while
predictive_enabled is False, so this transport only carries records the gate has already released.
The transport records every send attempt (timestamp, ok, message_id, latency) to a local log.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_telegram_setup as TS  # noqa: E402

LOG = Path.home() / ".kalshi-research" / "telegram_send_log.jsonl"


class LiveTelegramTransport:
    def __init__(self, config: dict | None = None, log: Path = LOG, call=None):
        self.config = config or TS.load_config()
        self.log = log
        self.call = call or TS._call
        self.sent: list = []

    def send(self, text: str) -> str:
        t0 = time.time()
        try:
            res = self.call(self.config["bot_token"], "sendMessage",
                            {"chat_id": self.config["chat_id"], "text": text})
            ok, mid, err = True, res.get("message_id"), None
        except Exception as exc:  # noqa: BLE001 - failures are logged and raised to the pipeline as RuntimeError
            ok, mid, err = False, None, f"{type(exc).__name__}: {str(exc)[:120]}"
        rec = {"utc": time.time(), "ok": ok, "message_id": mid, "latency_s": round(time.time() - t0, 3),
               "error": err}
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        if not ok:
            raise RuntimeError(err)
        self.sent.append(mid)
        return "ok"
