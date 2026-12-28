import gzip
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("checkpoint_runner", Path(__file__).with_name("run.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class AtomicCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.target = Path(self.directory.name) / "state.json"
        self.old = b'{"previous":"complete checkpoint"}'
        self.target.write_bytes(self.old)
        self.state = {"block": {}, "accounts": {}, "blocks": [{}], "transactions": [],
                      "best_block_number": 42, "historical_states": None}

    def encoded(self, state=None):
        return "0x" + gzip.compress(json.dumps(state or self.state).encode()).hex()

    def assert_old_retained(self):
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(list(self.target.parent.glob(".state.json.tmp-*")), [])

    def test_current_state_commits_and_excludes_historical_snapshots(self):
        with patch.object(runner, "rpc", return_value=self.encoded()) as rpc:
            self.assertEqual(runner.checkpoint("http://unused", self.target), 42)
        rpc.assert_called_once_with("http://unused", "anvil_dumpState", [False])
        self.assertEqual(json.loads(self.target.read_bytes()), self.state)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)

    def test_truncated_gzip_keeps_previous_checkpoint(self):
        with patch.object(runner, "rpc", return_value=self.encoded()[:-12]):
            with self.assertRaises((EOFError, OSError)):
                runner.checkpoint("http://unused", self.target)
        self.assert_old_retained()

    def test_invalid_json_keeps_previous_checkpoint(self):
        encoded = "0x" + gzip.compress(b'{"block":').hex()
        with patch.object(runner, "rpc", return_value=encoded):
            with self.assertRaises(ValueError):
                runner.checkpoint("http://unused", self.target)
        self.assert_old_retained()

    def test_failed_replace_keeps_previous_checkpoint(self):
        with patch.object(runner, "rpc", return_value=self.encoded()), \
                patch.object(runner.os, "replace", side_effect=OSError("injected failure")):
            with self.assertRaises(OSError):
                runner.checkpoint("http://unused", self.target)
        self.assert_old_retained()

    def test_size_limit_keeps_previous_checkpoint(self):
        with patch.object(runner, "rpc", return_value=self.encoded()), \
                patch.object(runner, "MAX_STATE_BYTES", 10):
            with self.assertRaises(ValueError):
                runner.checkpoint("http://unused", self.target)
        self.assert_old_retained()

    def test_historical_dump_is_not_promoted(self):
        self.state["historical_states"] = {"unexpected": "history"}
        with patch.object(runner, "rpc", return_value=self.encoded()):
            with self.assertRaises(ValueError):
                runner.checkpoint("http://unused", self.target)
        self.assert_old_retained()


if __name__ == "__main__":
    unittest.main()
