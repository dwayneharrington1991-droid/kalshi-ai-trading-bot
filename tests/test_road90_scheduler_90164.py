"""Portable tests for the isolated 90164 scheduler candidate."""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "road90_scheduler_candidate",
    Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "road90_scheduler.py",
)
S = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(S)


def task(ident, status="READY", owner="CLAUDE", priority=10, deps=(), **extra):
    return dict(id=ident, title=ident, status=status, owner=owner,
                priority=priority, depends_on=list(deps), **extra)


class SchedulerTests(unittest.TestCase):
    def test_ci_never_blocks_master_even_when_due(self):
        ci = task("R90-101", "WAITING FOR CI", priority=0, next_check_at=1)
        master = task("R90-207", priority=2)
        p = S.plan([ci, master], now=100)
        self.assertEqual([master], p["ready"])
        self.assertEqual([ci], p["due"])

    def test_external_owner_and_suffix_ids(self):
        codex = task("R90-131F", "WAITING FOR CODEX", "CODEX", 0)
        parent = task("R90-131", "COMPLETED", evidence="classification report")
        master = task("MASTER", priority=1)
        p = S.plan([codex, parent, master])
        self.assertEqual([master], p["ready"])
        self.assertIn(codex, p["waiting"])

    def test_data_dependent_in_progress_task_does_not_hold_ready_slot(self):
        waiting_on_data = task("R90-189", "IN PROGRESS", priority=9, data_dependent=True)
        self.assertEqual(["R90-230"], [t["id"] for t in S.plan(
            [waiting_on_data, task("R90-230", priority=1)])["ready"]])

    def test_data_wait_does_not_block_implementation(self):
        fitting = task("R90-116F", "WAITING FOR DATA")
        self.assertEqual(["F-INTEGRATE"], [t["id"] for t in
                         S.plan([fitting, task("F-INTEGRATE")])["ready"]])

    def test_dependency_requires_evidenced_completion(self):
        source = task("source")
        consumer = task("consumer", deps=["source"], priority=0)
        self.assertEqual([source], S.plan([source, consumer])["ready"])
        source.update(status="COMPLETED", evidence="verified output")
        self.assertEqual([consumer], S.plan([source, consumer])["ready"])

    def test_cycle_unknown_duplicate_and_false_completion_rejected(self):
        examples = [
            [task("a", deps=["b"]), task("b", deps=["a"])],
            [task("a", deps=["missing"])],
            [task("a"), task("a")],
            [task("a", "COMPLETED")],
        ]
        for items in examples:
            with self.subTest(items=items), self.assertRaises(ValueError):
                S.plan(items)

    def test_punctuation_and_priority(self):
        ci = task("ci", "WAITING FOR CI", priority=0)
        ci["title"] = "CI failed; retry; interval=900s"
        a, b = task("a", priority=3), task("b", priority=2)
        self.assertEqual([b, a], S.plan([ci, a, b])["ready"])

    def test_hook_reentry_checkpoints_and_does_not_loop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue, stop, checkpoint = root / "queue.json", root / "stop", root / "checkpoint.json"
            queue.write_text(json.dumps({"tasks": [task("MASTER")]}))
            with patch.multiple(S, QUEUE=queue, STOP=stop, CHECKPOINT=checkpoint):
                output = io.StringIO()
                with patch("sys.stdin", io.StringIO("{}")), redirect_stdout(output):
                    self.assertEqual(0, S.main(["hook"]))
                self.assertEqual("block", json.loads(output.getvalue())["decision"])
                output = io.StringIO()
                with patch("sys.stdin", io.StringIO('{"stop_hook_active": true}')), redirect_stdout(output):
                    self.assertEqual(0, S.main(["hook"]))
                self.assertEqual("", output.getvalue())
                self.assertEqual(["MASTER"], json.loads(checkpoint.read_text())["ready_ids"])

    def test_emergency_stop_and_waiting_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue, stop, checkpoint = root / "queue.json", root / "stop", root / "checkpoint.json"
            queue.write_text(json.dumps({"tasks": [task("ci", "WAITING FOR CI", next_check_at=0)]}))
            with patch.multiple(S, QUEUE=queue, STOP=stop, CHECKPOINT=checkpoint):
                output = io.StringIO()
                with patch("sys.stdin", io.StringIO("{}")), redirect_stdout(output):
                    self.assertEqual(0, S.main(["hook"]))
                self.assertEqual("", output.getvalue())
                stop.touch()
                queue.unlink()
                self.assertEqual(0, S.main(["hook"]))

    def test_due_checks_require_dependencies_and_ignore_other_owners(self):
        source = task("source")
        ci = task("ci", "WAITING FOR CI", deps=["source"], next_check_at=0)
        external = task("external", "WAITING FOR CI", "CODEX", next_check_at=0)
        self.assertEqual([], S.plan([source, ci, external], now=100)["due"])
        source.update(status="COMPLETED", evidence="verified")
        self.assertEqual([ci], S.plan([source, ci, external], now=100)["due"])

    def test_check_recording_does_not_reset_or_complete_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue = root / "queue.json"
            queue.write_text(json.dumps({"tasks": [task("ci", "WAITING FOR CI")]}))
            with patch.multiple(S, QUEUE=queue, STOP=root / "stop"):
                self.assertEqual(0, S.main(["record-check", "--id", "ci",
                                           "--evidence", "run pending; checked once"]))
                saved = json.loads(queue.read_text())["tasks"][0]
                self.assertEqual("WAITING FOR CI", saved["status"])
                self.assertEqual(900, saved["next_check_at"] - saved["last_checked_at"])
                self.assertEqual([], S.plan([saved], now=saved["last_checked_at"])["due"])
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(1, S.main(["record-check", "--id", "ci",
                                               "--evidence", "premature check"]))

    def test_invalid_queue_is_not_reported_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple(S, QUEUE=root / "missing", STOP=root / "stop",
                                CHECKPOINT=root / "checkpoint"):
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(1, S.main(["hook"]))
                self.assertFalse(S.CHECKPOINT.exists())


if __name__ == "__main__":
    unittest.main()
