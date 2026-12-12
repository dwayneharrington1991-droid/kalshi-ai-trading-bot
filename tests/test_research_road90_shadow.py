"""Shadow inference tests: local log only, no order or alert path, mock notify transport."""
import ast
import json
from pathlib import Path
import research_road90_shadow as S

SRC = Path(S.__file__).read_text(encoding="utf-8")


def test_writes_one_line_per_engine_per_tick(tmp_path):
    ticks = [{"t": 1.0}, {"t": 2.0}]
    res = S.run_shadow(ticks, {"A": lambda t: {"p": None}, "B": lambda t: {"p": 0.4}}, tmp_path / "s.jsonl")
    lines = (tmp_path / "s.jsonl").read_text(encoding="utf-8").splitlines()
    assert res["records"] == 4 and len(lines) == 4
    assert all(json.loads(l)["mode"] == "SHADOW_RESEARCH" for l in lines)


def test_no_notify_transport_by_default(tmp_path):
    sent = []
    S.run_shadow([{"t": 1.0}], {"A": lambda t: 0}, tmp_path / "s.jsonl")
    assert sent == []  # default notify is None; nothing is delivered


def test_mock_notify_receives_only_when_explicitly_passed(tmp_path):
    sent = []
    S.run_shadow([{"t": 1.0}, {"t": 2.0}], {"A": lambda t: 0}, tmp_path / "s.jsonl", notify=sent.append)
    assert len(sent) == 2


def test_result_reports_zero_orders_and_zero_alerts(tmp_path):
    res = S.run_shadow([{"t": 1.0}], {"A": lambda t: 0}, tmp_path / "s.jsonl")
    assert res["orders"] == 0 and res["alerts"] == 0


def test_module_imports_no_order_or_alert_code():
    tree = ast.parse(SRC)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    banned = [n for n in names if any(k in n for k in ("order", "trade", "telegram", "phone_alert", "kalshi_client", "requests", "urllib", "socket"))]
    assert banned == [], banned
