from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "backtesting" / "collection_runs" / "run_bounded_collection_month.ps1"


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    TIMEFRAME_M15 = 15
    COPY_TICKS_INFO = 2

    def __init__(self, *, rates=None, ticks=None, error=(0, "success")):
        self.rates = rates
        self.ticks = ticks
        self.error = error
        self.shutdown_called = False
        self.login = 987654321
        self.password = "must-not-be-logged"

    def initialize(self, timeout):
        return True

    def account_info(self):
        import config

        return SimpleNamespace(
            login=config.EXPECTED_ACCOUNT_LOGIN,
            server=config.EXPECTED_SERVER,
            trade_mode=self.ACCOUNT_TRADE_MODE_DEMO,
            password=self.password,
        )

    def symbol_info(self, symbol):
        return SimpleNamespace(name=symbol)

    def copy_rates_range(self, symbol, timeframe, start, end):
        if callable(self.rates):
            return self.rates(symbol, timeframe, start, end)
        return self.rates if self.rates is not None else []

    def copy_ticks_range(self, symbol, start, end, flags):
        if callable(self.ticks):
            return self.ticks(symbol, start, end, flags)
        return self.ticks if self.ticks is not None else []

    def last_error(self):
        return self.error

    def shutdown(self):
        self.shutdown_called = True


_fake_import_module = types.ModuleType("MetaTrader5")
_import_log_temp = tempfile.TemporaryDirectory()
_import_log_path = Path(_import_log_temp.name) / "module_import.jsonl"
with patch.dict(os.environ, {"FOREX_BOT_COLLECTION_STAGE_LOG": str(_import_log_path)}):
    with patch.dict(sys.modules, {"MetaTrader5": _fake_import_module}):
        _collector = importlib.import_module("backtesting.collect_mt5_history")


class HistoryCollectionStageLoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "backtesting" / "collection_runs")
        self.root = Path(self.temp.name)
        self.log_path = self.root / "stages.jsonl"
        self.collector = _collector
        self.collector._STAGE_LOGGER = self.collector.StageLogger(self.log_path)

    def tearDown(self):
        self.temp.cleanup()

    def read_events(self):
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line]

    def run_mocked_cli(self, fake):
        self.collector.mt5 = fake
        output = self.root / "sample"
        args = [
            "collect_mt5_history",
            "--start", "2026-10-03T00:00:00+00:00",
            "--end", "2026-10-04T00:00:00+00:00",
            "--output-dir", str(output),
            "--symbols", "EURUSD",
        ]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
            self.collector.main()
        return output

    def test_module_import_stages_are_flushed_before_mt5_connection(self):
        events = [
            json.loads(line)
            for line in _import_log_path.read_text(encoding="utf-8").splitlines()
            if line
        ]
        pairs = {(event["operation"], event["state"]) for event in events}
        self.assertTrue({
            ("python_process", "started"),
            ("import_metatrader5", "started"),
            ("import_metatrader5", "finished"),
            ("import_other_dependencies", "started"),
            ("import_other_dependencies", "finished"),
        }.issubset(pairs))

    def test_mocked_collection_logs_required_stages_and_excludes_account_secrets(self):
        import config

        fake = FakeMT5(rates=[], ticks=[])
        september_file = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-10-01" / "EURUSD_M15.csv"
        september_mtime = september_file.stat().st_mtime_ns
        output = self.run_mocked_cli(fake)

        events = self.read_events()
        pairs = {(event["operation"], event["state"]) for event in events}
        required = {
            ("collector_main", "started"),
            ("mt5_initialize", "started"),
            ("mt5_initialize", "finished"),
            ("mt5_account_info", "finished"),
            ("account_identity_validation", "finished"),
            ("mt5_symbol_info", "finished"),
            ("copy_rates_range", "started"),
            ("copy_rates_range", "finished"),
            ("copy_ticks_range", "started"),
            ("copy_ticks_range", "finished"),
            ("validate_m15_chunk", "finished"),
            ("validate_tick_chunk", "finished"),
            ("write_m15_file", "finished"),
            ("write_ticks_file", "finished"),
            ("write_manifest", "finished"),
            ("promote_output_directory", "finished"),
            ("mt5_shutdown", "finished"),
            ("python_process", "finished"),
        }
        self.assertTrue(required.issubset(pairs))
        self.assertTrue(fake.shutdown_called)
        self.assertTrue((output / "market_data_manifest.json").is_file())
        self.assertEqual(september_file.stat().st_mtime_ns, september_mtime)
        serialized = self.log_path.read_text(encoding="utf-8")
        self.assertNotIn(str(config.EXPECTED_ACCOUNT_LOGIN), serialized)
        self.assertNotIn(fake.password, serialized)
        for event in events:
            self.assertTrue(event["timestamp_utc"].endswith("+00:00"))
            self.assertIn("elapsed_seconds", event)
            self.assertIn("operation", event)
            self.assertIn("state", event)

    def test_interrupted_process_leaves_last_started_stage_on_disk(self):
        interrupted_log = self.root / "interrupted.jsonl"
        logger = self.collector.StageLogger(interrupted_log)
        logger.record("copy_ticks_range", "started", details={"symbol": "EURUSD"})

        # Reopening as a different process simulates interruption before a finish event.
        recovered = self.collector.StageLogger(interrupted_log)
        events = [json.loads(line) for line in interrupted_log.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(events[-1]["operation"], "copy_ticks_range")
        self.assertEqual(events[-1]["state"], "started")
        self.assertEqual(events[-1]["details"]["symbol"], "EURUSD")
        self.assertEqual(recovered.path, interrupted_log)

    def test_mt5_error_code_is_logged_when_mocked_rates_call_fails(self):
        fake = FakeMT5(rates=None, error=(-10004, "IPC timeout"))
        fake.copy_rates_range = lambda *args: None
        self.collector.mt5 = fake
        output = self.root / "failed_sample"
        start = datetime(2026, 10, 3, tzinfo=UTC)
        with self.assertRaisesRegex(RuntimeError, "error code -10004"):
            self.collector.collect(start, start + timedelta(days=1), output, symbols=("EURUSD",))

        api_events = [e for e in self.read_events() if e["operation"] == "copy_rates_range"]
        self.assertEqual([e["state"] for e in api_events], ["started", "failed"])
        self.assertEqual(api_events[-1]["error_code"], -10004)
        self.assertTrue(fake.shutdown_called)
        self.assertFalse(output.exists())

    def test_supervisor_self_test_recovers_blocked_stage_and_scopes_termination(self):
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if not powershell:
            self.skipTest("PowerShell is unavailable; wrapper self-test is Windows-only.")
        completed = subprocess.run(
            [powershell, "-NoProfile", "-File", str(WRAPPER), "-SelfTestSupervisor"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        record = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertTrue(record["timestamp_utc"].endswith("Z"))
        self.assertEqual(record["last_stage_operation"], "copy_rates_range")
        self.assertEqual(record["last_stage_state"], "started")
        self.assertEqual(record["termination_scope"], "collector_process_only")
        source = WRAPPER.read_text(encoding="utf-8")
        self.assertIn("Stop-Process -Id $process.Id -Force", source)
        self.assertNotIn("Stop-Process -Name", source)
        self.assertNotIn("taskkill", source.casefold())


if __name__ == "__main__":
    unittest.main()
