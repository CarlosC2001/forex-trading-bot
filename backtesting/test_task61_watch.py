import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.diagnostics import tarea60_shadow_readonly as shadow
from backtesting.diagnostics import tarea61_shadow_watch as watch
from backtesting.test_multi_symbol_readiness import api_mock, settings, symbol_spec, tick
from strategy import generate_signal


OBSERVED = Path(__file__).parent / "diagnostics/tarea60_runs/20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237"


class SavedEvidenceTests(unittest.TestCase):
    def test_saved_rejections_match_actual_strategy_on_recorded_features(self):
        for symbol, distance in (("GBPUSD", -2.5279842000307644), ("USDJPY", -1.727803166344824)):
            with self.subTest(symbol=symbol):
                payload = json.loads((OBSERVED / f"{symbol}.json").read_text("utf-8"))
                saved = payload["filters"]
                inputs = dict(saved["inputs"])
                prior = inputs.pop("macd_previous")
                index = pd.date_range("2026-11-19T16:30:00Z", periods=4, freq="15min")
                data = pd.DataFrame([{}, {"macd": prior}, inputs, {}], index=index)
                trace = {}
                self.assertIsNone(generate_signal(data, symbol, diagnostic=trace))
                self.assertEqual(trace, saved)
                self.assertAlmostEqual(trace["filters"][-1]["value"], distance)
                self.assertEqual(trace["filters"][-1]["name"], "ema20_distance_in_atr")


class VirtualClock:
    def __init__(self):
        self.epoch = datetime(2026, 11, 19, 17, 14, 55, tzinfo=timezone.utc).timestamp()
        self.elapsed = 0

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds

    def ntp(self):
        return {"estimated_epoch_at_receipt": self.epoch + self.elapsed, "mono_at_receipt": self.elapsed,
                "round_trip_seconds": 0.10, "system_minus_independent_seconds": 0.20}


class FollowUpTests(unittest.TestCase):
    def setUp(self):
        self.api = api_mock()
        self.cfg = settings()
        self.cfg.CANDLES = 250
        self.api.TIMEFRAME_M15 = 15
        self.clock = VirtualClock()
        self.require_running = Mock()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "watch_run"
        self.output.mkdir()

    def observe(self, minutes=16, ntp_query=None, sleep=None):
        with patch.object(shadow.time, "monotonic", side_effect=self.clock.monotonic):
            result = watch.collect_watch(
                self.api, self.cfg, self.output, ntp_query=ntp_query or self.clock.ntp,
                require_running=self.require_running, minutes=minutes, monotonic=self.clock.monotonic,
                sleep=sleep or self.clock.sleep,
            )
        summary = json.loads((self.output / "summary.json").read_text("utf-8"))
        log = self.output / "shadow_events.jsonl"
        events = [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.exists() else []
        return result, summary, events

    def assert_no_trading(self):
        for name in ("order_send", "order_check", "symbol_select", "login", "positions_get", "orders_get"):
            getattr(self.api, name).assert_not_called()

    def test_starts_at_future_close_and_evaluates_once_per_symbol_per_window(self):
        with patch.object(shadow, "evaluate_symbol", side_effect=lambda *a, **kw: {
            "symbol": a[2], "status": "no_signal"}) as evaluator:
            result, summary, events = self.observe()
        self.assertEqual(result, 0)
        self.assertEqual(summary["windows_observed"], 2)
        self.assertEqual(summary["reason"], "duration_elapsed")
        self.assertEqual([c.kwargs["expected_bar"] for c in evaluator.call_args_list],
                         ["2026-11-19T17:00:00+00:00"] * 2 + ["2026-11-19T17:15:00+00:00"] * 2)
        self.assertEqual([e["close_utc"] for e in events if e["event"] == "symbol_assessed"],
                         ["2026-11-19T17:15:00.000+00:00"] * 2 + ["2026-11-19T17:30:00.000+00:00"] * 2)
        self.assert_no_trading()

    def test_stop_marker_prevents_next_symbol_and_runs_ipc_shutdown(self):
        sentinels = [self.root / name for name in ("signal_state.json", "demo_test_state.json.claimed",
                                                  "conservative_risk_state.json.latch")]
        for path in sentinels:
            path.write_bytes(b"production sentinel")
        hashes = [hashlib.sha256(path.read_bytes()).digest() for path in sentinels]

        def evaluator(*args, **kwargs):
            (self.output / "stop.request").touch()
            return {"symbol": args[2], "status": "no_signal"}

        collect = partial(watch.collect_watch, require_running=self.require_running, minutes=15,
                          monotonic=self.clock.monotonic, sleep=self.clock.sleep)
        with (patch.object(shadow.time, "monotonic", side_effect=self.clock.monotonic),
              patch.object(shadow, "evaluate_symbol", side_effect=evaluator) as evaluate):
            result = probe.run_session(self.api, self.cfg, self.output, "terminal64.exe",
                                       self.require_running, ntp_query=self.clock.ntp, collector=collect)
        self.assertEqual(result, 0)
        self.assertEqual(evaluate.call_count, 1)
        self.assertEqual(json.loads((self.output / "summary.json").read_text("utf-8"))["reason"], "stop_requested")
        self.assertEqual(hashes, [hashlib.sha256(path.read_bytes()).digest() for path in sentinels])
        self.api.initialize.assert_called_once()
        self.api.shutdown.assert_called_once()
        self.assert_no_trading()

    def test_lost_reference_is_reported_separately_and_next_close_can_resume(self):
        calls = 0

        def ntp_query():
            nonlocal calls
            calls += 1
            if calls in (2, 3):
                raise TimeoutError("synthetic NTP timeout")
            return self.clock.ntp()

        with patch.object(shadow, "evaluate_symbol", side_effect=lambda *a, **kw: {
            "symbol": a[2], "status": "no_signal"}) as evaluate:
            _, summary, events = self.observe(ntp_query=ntp_query)
        self.assertEqual(summary["windows_observed"], 1)
        self.assertEqual(events[1]["event"], "window_clock_unavailable")
        self.assertEqual([a["reason"] for a in events[1]["attempts"]], ["TimeoutError", "TimeoutError"])
        self.assertEqual(evaluate.call_count, 2)
        self.assertEqual(evaluate.call_args.kwargs["expected_bar"], "2026-11-19T17:15:00+00:00")

    def test_timeout_then_fresh_retry_recovers_the_same_window(self):
        calls = 0

        def ntp_query():
            nonlocal calls
            calls += 1
            if calls == 2:
                raise TimeoutError("synthetic timeout at close")
            return self.clock.ntp()

        with patch.object(shadow, "evaluate_symbol", side_effect=lambda *a, **kw: {
            "symbol": a[2], "status": "no_signal"}) as evaluate:
            _, summary, events = self.observe(minutes=1, ntp_query=ntp_query)
        self.assertEqual(summary["windows_clock_recovered"], 1)
        self.assertEqual(summary["windows_clock_unavailable"], 0)
        self.assertEqual(events[1]["event"], "window_clock_recovered")
        self.assertEqual(events[1]["failed_attempts"][0]["detail"], "synthetic timeout at close")
        self.assertEqual(evaluate.call_count, 2)
        self.assertEqual(evaluate.call_args.kwargs["expected_bar"], "2026-11-19T17:00:00+00:00")

    def test_stale_receipt_cannot_be_used_for_a_new_window(self):
        references = iter((self.clock.ntp(), self.clock.ntp()))
        with patch.object(shadow, "evaluate_symbol") as evaluate:
            _, summary, events = self.observe(minutes=1, ntp_query=lambda: next(references))
        self.assertEqual(summary["windows_observed"], 0)
        self.assertEqual(summary["windows_clock_unavailable"], 1)
        self.assertEqual(events[1]["attempts"][0]["detail"], "ntp_receipt_stale_or_in_future")
        evaluate.assert_not_called()

    def test_delayed_wakeup_skips_older_candles_instead_of_replaying_them(self):
        def sleep(seconds):
            self.clock.sleep(65 if self.clock.elapsed == 0 else seconds)

        with patch.object(shadow, "evaluate_symbol", side_effect=lambda *a, **kw: {
            "symbol": a[2], "status": "no_signal"}) as evaluate:
            _, summary, events = self.observe(sleep=sleep)
        self.assertEqual(events[1]["event"], "window_missed")
        self.assertEqual(summary["windows_observed"], 1)
        self.assertEqual(evaluate.call_args.kwargs["expected_bar"], "2026-11-19T17:15:00+00:00")

    def test_wrong_account_blocks_before_clock_or_symbol_access(self):
        self.api.account_info.return_value.login = 2
        ntp_query = Mock(return_value=self.clock.ntp())
        result, summary, _ = self.observe(ntp_query=ntp_query)
        self.assertEqual(result, 2)
        self.assertEqual(summary["reason"], "authorized_demo_usd_identity_not_confirmed")
        self.assertFalse((self.root / "shadow_m15.sqlite3").exists())
        ntp_query.assert_not_called()
        self.api.symbol_info.assert_not_called()
        self.assert_no_trading()

    def test_event_cap_retains_existing_log_and_guard_stops_watch(self):
        path = self.output / "shadow_events.jsonl"
        path.write_bytes(b'{"event":"previous"}\n')
        before = path.read_bytes()
        with patch.object(watch, "MAX_EVENT_BYTES", len(before) + 1):
            result, summary, _ = self.observe()
        self.assertEqual(result, 2)
        self.assertEqual(summary["reason"], "shadow_event_log_limit")
        self.assertEqual(path.read_bytes(), before)
        self.api.symbol_info.assert_not_called()

    def test_shared_store_rejects_wrong_or_late_bar_and_deduplicates_valid_candidate(self):
        self.clock.elapsed = 10
        epoch = self.clock.epoch + self.clock.elapsed
        price = tick(epoch + 7199.9, 1.30, 1.30009)
        sample = probe.observed_tick(price, epoch, epoch)
        self.api.symbol_info.side_effect = lambda symbol: SimpleNamespace(**vars(symbol_spec(symbol)), select=True)
        self.api.symbol_info_tick.return_value = price
        index = pd.date_range(end="2026-11-19T19:15Z", periods=250, freq="15min")
        self.api.copy_rates_from_pos.return_value = pd.DataFrame({
            "time": [int(t.timestamp()) for t in index], "open": 1.30, "high": 1.30,
            "low": 1.30, "close": 1.30, "tick_volume": 5,
        })
        candidate = {"signal": "BUY", "entry": 1.30, "sl": 1.29910, "tp": 1.302}
        expected = "2026-11-19T17:00:00+00:00"
        base = (self.api, self.cfg, "GBPUSD", self.clock.ntp(), {})
        with (patch.object(shadow.time, "monotonic", side_effect=self.clock.monotonic),
              patch.object(shadow, "capture_missing_quotes", return_value={
                  "status": "advancing_and_offset_observed", "samples": [sample]}),
              patch.object(shadow, "generate_signal", return_value=candidate) as strategy):
            with closing(shadow.open_shadow_store(self.root)) as db:
                wrong = shadow.evaluate_symbol(*base, db, expected_bar="2026-11-19T16:45:00+00:00")
                late = shadow.evaluate_symbol(*base, db, expected_bar=expected, observation_deadline=epoch - 1)
                live = shadow.evaluate_symbol(*base, db, expected_bar=expected, observation_deadline=epoch + 1)
            with closing(shadow.open_shadow_store(self.root)) as db:
                repeated = shadow.evaluate_symbol(*base, db)
        self.assertEqual(wrong["status"], "unexpected_closed_bar")
        self.assertEqual(late["status"], "observation_window_elapsed")
        self.assertEqual(live["status"], "candidate_shadow_only")
        self.assertIn("swap:missing_provenance", live["economics"]["blockers"])
        self.assertEqual(repeated["status"], "already_processed")
        strategy.assert_called_once()
        self.assert_no_trading()
