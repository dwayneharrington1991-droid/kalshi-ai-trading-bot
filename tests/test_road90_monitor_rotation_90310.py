"""COMMAND 90310: a rotated recording is drained in bounded steps, not in one call that blocks heartbeats.
Synthetic tails only; no market data is read."""
from pathlib import Path

import scripts.research_road90_flip_monitor as M

CHUNK = 3


class FakeTail:
    def __init__(self, path, backlog):
        self.path = Path(path)
        self.backlog = list(backlog)
        self.more = False

    def iter_new_records(self, discard=False, max_bytes=None):
        out, self.backlog = self.backlog[:CHUNK], self.backlog[CHUNK:]
        self.more = bool(self.backlog)
        for rec in out:
            yield rec


def test_rotated_file_is_drained_in_bounded_steps_before_live_file(tmp_path, monkeypatch):
    rec_dir = tmp_path / "rec"
    rec_dir.mkdir()
    (rec_dir / "ws_100.jsonl.gz").write_bytes(b"")
    backlogs = {"ws_100.jsonl.gz": [{"n": i} for i in range(10)],
                "ws_200.jsonl.gz": [{"n": "live"}, {"n": "live2"}]}
    monkeypatch.setattr(M, "Tail", lambda p: FakeTail(p, backlogs[Path(p).name]))
    mon = M.Monitor(record_dir=rec_dir, ledger=tmp_path / "ledger.jsonl")
    mon.first = False
    applied = []
    monkeypatch.setattr(mon, "_apply", lambda rec, now: applied.append(rec["n"]))
    monkeypatch.setattr(mon, "prune", lambda now: None)

    mon.step(now=1000.0)                                  # opens ws_100
    (rec_dir / "ws_200.jsonl.gz").write_bytes(b"")        # rotation
    per_step = []
    for i in range(8):
        before = len(applied)
        more = mon.step(now=1001.0 + i)
        per_step.append(len(applied) - before)
        if not mon.old_tails and applied and applied[-1] == "live2":
            break
        if mon.old_tails:
            assert more is True                           # the caller must not sleep while draining

    assert max(per_step) <= CHUNK                         # no single step drains the whole backlog
    assert applied[:10] == list(range(10))                # rotated file first, in order
    assert applied[10:] == ["live", "live2"]              # then the live file
    assert mon.old_tails == []
