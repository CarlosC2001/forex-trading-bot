import ctypes
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from backtesting.diagnostics import mt5_existing_terminal as guard
from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.test_multi_symbol_readiness import api_mock, settings


TERMINAL = r"C:\MT5\terminal64.exe"


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.api = api_mock()
        self.api.initialize.return_value = True
        self.cfg = settings()
        self.running = Mock()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def execute(self, **kwargs):
        return probe.run_session(self.api, self.cfg, self.out, TERMINAL, self.running, **kwargs)

    def summary(self):
        return json.loads((self.out / "summary.json").read_text("utf-8"))

    def stages(self):
        return [json.loads(line) for line in (self.out / "initialize.jsonl").read_text("utf-8").splitlines()]

    def test_10005_attempted_once_and_no_trade_or_account_reads(self):
        self.api.initialize.return_value = False
        self.api.last_error.return_value = (-10005, "sensitive message")
        self.assertEqual(self.execute(), 2)
        self.api.initialize.assert_called_once_with(path=TERMINAL, timeout=10_000)
        report = self.summary()
        self.assertEqual((report["error_code"], report["failure_category"]), (-10005, "ipc_timeout"))
        self.assertGreaterEqual(report["elapsed_ms"], 0)
        self.assertNotIn("sensitive message", str(report))
        self.assertEqual([x["stage"] for x in self.stages()], ["initialize_started", "initialize_failed"])
        self.api.account_info.assert_not_called()
        self.api.symbol_info.assert_not_called()
        self.api.shutdown.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_successful_ipc_uses_one_session_including_isolated_symbol_failure(self):
        # This only needs valid UTC metadata because quote sampling is mocked.
        reference = {"round_trip_seconds": 0.1, "system_minus_independent_seconds": 0,
                     "source": "mock", "estimated_utc_at_receipt": "2026-11-19T10:00:00Z"}
        original = probe.collect_symbol

        def one_fails(api, cfg, symbol, ntp, report, stage):
            if symbol == "XAUUSD":
                raise ValueError("mock failure")
            return original(api, cfg, symbol, ntp, report, stage)

        with (
            patch.object(probe, "collect_symbol", side_effect=one_fails),
            patch.object(probe, "capture_ticks", return_value=([], "insufficient_advancing_quotes")),
        ):
            self.assertEqual(self.execute(ntp_query=Mock(return_value=reference)), 0)
        statuses = self.summary()["symbols"]
        self.assertEqual(set(statuses), set(probe.SYMBOLS))
        self.assertEqual(statuses["XAUUSD"], "symbol_error")
        for symbol in ("GBPUSD", "USDJPY", "BTCUSD"):
            self.assertEqual(statuses[symbol], "live_evidence_incomplete")
        for symbol in probe.SYMBOLS:
            self.assertTrue((self.out / f"{symbol}.json").is_file())
        self.assertEqual(self.stages()[1]["stage"], "initialize_finished")
        self.api.initialize.assert_called_once_with(path=TERMINAL, timeout=10_000)
        self.api.shutdown.assert_called_once_with()
        self.api.login.assert_not_called()
        self.api.order_send.assert_not_called()
        self.api.order_check.assert_not_called()

    def test_account_identity_blocks_before_ntp_or_symbol_reads(self):
        self.api.account_info.return_value.login = 9
        ntp = Mock()
        self.assertEqual(self.execute(ntp_query=ntp), 2)
        self.assertEqual(self.summary()["failure_reason"], "authorized_demo_usd_identity_not_confirmed")
        self.api.initialize.assert_called_once()
        self.api.shutdown.assert_called_once()
        self.api.symbol_info.assert_not_called()
        self.api.order_send.assert_not_called()
        ntp.assert_not_called()

    def test_terminal_disappearing_before_and_after_attach(self):
        for after in (False, True):
            with self.subTest(after=after), tempfile.TemporaryDirectory() as directory:
                self.out = Path(directory)
                self.api.reset_mock()
                lost = guard.TerminalChanged("original_terminal_no_longer_running")
                self.running.side_effect = [None, lost] if after else lost
                self.assertEqual(self.execute(), 2)
                self.assertEqual(self.summary()["phase"], "after_initialize" if after else "before_initialize")
                self.assertEqual(self.api.initialize.call_count, int(after))
                self.assertEqual(self.api.shutdown.call_count, int(after))
                self.api.symbol_info.assert_not_called()

    def test_unsafe_mode_never_initializes(self):
        self.cfg.TRADING_MODE = "demo"
        self.assertEqual(self.execute(), 2)
        self.assertEqual(self.summary()["status"], "unsafe_configuration")
        self.api.initialize.assert_not_called()

    def test_readonly_flow_preserves_configuration_and_latches(self):
        state = self.out / "state"
        state.mkdir()
        sentinels = {
            "config.py": b"TRADING_MODE = 'signals'\n",
            "demo_test_state.json.claimed": b"one attempt retained",
            "conservative_risk_state.json.locked": b"risk lock retained",
        }
        for name, payload in sentinels.items():
            (state / name).write_bytes(payload)
        self.cfg.DEMO_TEST_STATE_FILE = str(state / "demo_test_state.json")
        self.cfg.CONSERVATIVE_RISK_STATE_FILE = str(state / "conservative_risk_state.json")
        before = vars(self.cfg).copy()
        self.assertEqual(self.execute(ntp_query=Mock(side_effect=ValueError("no reference"))), 2)
        self.assertEqual(vars(self.cfg), before)
        self.assertEqual({p.name: p.read_bytes() for p in state.iterdir()}, sentinels)
        self.api.order_send.assert_not_called()


class WindowsProcessGuardTests(unittest.TestCase):
    def setUp(self):
        self.kernel = Mock()
        self.kernel.OpenProcess.return_value = 101
        self.kernel.CreateJobObjectW.return_value = 202
        self.kernel.GetCurrentProcess.return_value = 303
        self.kernel.WaitForSingleObject.return_value = 258

        def creation(*args):
            args[1]._obj.dwLowDateTime = 11
            return True

        def image(*args):
            args[2].value = TERMINAL
            return True

        def session(*args):
            args[1]._obj.value = 2
            return True

        self.kernel.GetProcessTimes.side_effect = creation
        self.kernel.QueryFullProcessImageNameW.side_effect = image
        self.kernel.ProcessIdToSessionId.side_effect = session
        mock = patch.object(guard, "_windows_calls", return_value=self.kernel)
        mock.start()
        self.addCleanup(mock.stop)

    def test_only_the_auxiliary_joins_a_non_breakaway_one_process_job(self):
        with guard.guarded_terminal(123, TERMINAL, 11) as require_running:
            require_running()
            call = self.kernel.SetInformationJobObject.call_args.args
            self.assertEqual(call[:2], (202, 2))
            limits = ctypes.cast(call[2], ctypes.POINTER(guard._BasicJobLimits)).contents
            self.assertEqual((limits.flags, limits.active_process_limit), (8, 1))
            self.kernel.AssignProcessToJobObject.assert_called_once_with(202, 303)
        self.assertEqual([call.args[0] for call in self.kernel.CloseHandle.call_args_list], [202, 101])

    def test_replaced_pid_or_stopped_terminal_does_not_create_a_job(self):
        with self.assertRaisesRegex(guard.TerminalChanged, "identity_changed"):
            with guard.guarded_terminal(123, TERMINAL, 12):
                self.fail("Reused PID accepted")
        self.kernel.WaitForSingleObject.return_value = 0
        with self.assertRaisesRegex(guard.TerminalChanged, "no_longer_running"):
            with guard.guarded_terminal(123, TERMINAL, 11):
                self.fail("Stopped terminal accepted")
        self.kernel.CreateJobObjectW.assert_not_called()
