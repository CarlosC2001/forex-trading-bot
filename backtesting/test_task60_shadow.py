import hashlib
import json
import socket
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

from backtesting.diagnostics import tarea60_shadow_readonly as shadow
from backtesting.market_data import load_rates_csv
from backtesting.multi_symbol_readiness import load_registry
from backtesting.test_multi_symbol_readiness import api_mock, live_policy, settings, symbol_spec, tick
from indicators import add_indicators
from strategy import generate_signal


class StrategyDiagnosticTests(unittest.TestCase):
    def test_no_signal_logs_rejected_filter_without_sl_tp(self):
        values = {"Open": 1.30, "Close": 1.30, "adx": 21.0, "rsi": 50.0, "ema20": 1.30,
                  "ema50": 1.30, "macd": 0, "macd_signal": 0, "atr": 0.00001}
        frame = pd.DataFrame([values] * 4)
        trace = {}
        self.assertIsNone(generate_signal(frame, "GBPUSD", diagnostic=trace))
        self.assertEqual(trace["filters"][-1], {"name": "minimum_adx", "status": "rejected",
                                               "value": 21.0, "minimum": 25})
        self.assertTrue(any(f["status"] == "passed" for f in trace["filters"]))
        self.assertIn("ADX", trace["reason"])
        self.assertNotIn("scoring", trace)
        self.assertNotIn("sl", trace)
        self.assertNotIn("tp", trace)

    def test_insufficient_data_and_reused_trace_remove_previous_details(self):
        trace = {"sl": 1.2, "previous_other_fields": True}
        self.assertIsNone(generate_signal(pd.DataFrame(), "USDJPY", diagnostic=trace))
        self.assertEqual(trace["filters"][-1]["name"], "closed_bar_input")
        self.assertNotIn("sl", trace)

    def test_archived_m15_candidate_matches_original_with_and_without_trace(self):
        from backtesting import task58_readiness as audit

        folder = load_registry()["GBPUSD"]["historical"]["folder"]
        bars = load_rates_csv(audit.ROOT / folder / "GBPUSD_M15.csv")
        where = bars.index.get_loc(pd.Timestamp("2026-09-04T16:30Z"))
        frame = add_indicators(bars.iloc[where - 248:where + 2])
        trace = {}
        plain = generate_signal(frame, "GBPUSD")
        self.assertEqual(plain, generate_signal(frame, "GBPUSD", diagnostic=trace))
        self.assertAlmostEqual(plain["sl"], 1.3527279024239107, places=10)
        self.assertEqual(trace["scoring"]["sell"], plain["score_sell"])
        self.assertIsNone(trace["reason"])
        self.assertEqual(trace["filters"][-1]["status"], "passed")


class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.api, self.cfg = api_mock(), settings()
        self.cfg.CANDLES = 250
        self.api.TIMEFRAME_M15 = 15
        self.api.symbol_info.side_effect = lambda symbol: symbol_spec(symbol)
        self.cfg_clock = pd.Timestamp("2026-11-19T16:49:54Z")
        self.epoch = self.cfg_clock.timestamp()
        self.ntp = {"estimated_epoch_at_receipt": self.epoch, "mono_at_receipt": 10.0,
                    "round_trip_seconds": 0.1, "system_minus_independent_seconds": 0.1}

    def sample(self, bid=1.30, ask=1.30009, age=0.2):
        return shadow.probe.observed_tick(tick(self.epoch + 7200 - age, bid, ask), self.epoch, self.epoch)

    def assert_readonly(self):
        for name in ("order_send", "order_check", "symbol_select", "login", "copy_ticks_range"):
            getattr(self.api, name).assert_not_called()

    def price(self, symbol, signal, bid, ask, age=0.1):
        sample = self.sample(bid, ask)
        self.api.symbol_info_tick.return_value = tick(self.epoch + 7200 - age, bid, ask)
        info = vars(symbol_spec(symbol))
        with patch.object(shadow.time, "monotonic", return_value=10.0):
            return shadow.evaluate_economics(
                self.api, self.cfg, symbol, info, sample, {"latest_closed_utc": "2026-11-19T16:30:00+00:00"},
                signal, {}, self.ntp,
            )

    def test_hypothetical_risk_includes_spread_once_and_reports_unknown_costs(self):
        report = self.price("GBPUSD", {"signal": "BUY", "sl": 1.29910, "tp": 1.302}, 1.30, 1.30009)
        minimum = report["minimum_lot"]
        self.assertEqual(minimum["budget_reference_usd"], 2.50)
        self.assertAlmostEqual(minimum["cases"]["nominal"]["loss_usd"], 0.99)
        self.assertAlmostEqual(minimum["cases"]["illustrative_5_plus_5_points"]["loss_usd"], 1.09)
        self.assertIn("execution_costs:fee_exit_per_lot_missing_or_invalid", report["blockers"])
        self.assertNotIn("minimum_lot_adverse_with_verified_costs_usd", report)
        self.assertFalse(report["authorizes_order"])
        self.assert_readonly()

    def test_usdjpy_money_is_native_mt5_valuation_in_account_currency(self):
        report = self.price("USDJPY", {"signal": "BUY", "sl": 149.750, "tp": 150.400}, 150, 150.009)
        adverse = report["minimum_lot"]["cases"]["illustrative_5_plus_5_points"]
        self.assertEqual(report["profit_currency"], "JPY")
        self.assertEqual(report["account_currency"], "USD")
        self.assertAlmostEqual(adverse["loss_usd"], 269 / 149.745)
        self.assertEqual(adverse["margin_usd"], 10)
        self.assert_readonly()

    def test_insufficient_swap_and_unknown_fees_are_reported_together(self):
        now = datetime.now(timezone.utc)
        live = live_policy(now)
        live["swap"]["swap_rollover_units_covered"] = 1
        live["execution_costs"].pop("fee_exit_per_lot")
        review = shadow.review_costs(live, "BUY", now)
        self.assertIsNone(review["combined_verified_costs_per_lot_usd"])
        self.assertIn("swap:swap_reserve_triple_rollover_coverage_insufficient", review["blockers"])
        self.assertIn("execution_costs:fee_exit_per_lot_missing_or_invalid", review["blockers"])

    def test_expired_rate_and_complete_verified_costs(self):
        now = datetime.now(timezone.utc)
        live = live_policy(now)
        self.assertAlmostEqual(shadow.review_costs(live, "BUY", now)["combined_verified_costs_per_lot_usd"], 6.30)
        live["swap"]["valid_until_utc"] = (now - timedelta(seconds=1)).isoformat()
        review = shadow.review_costs(live, "BUY", now)
        self.assertIn("swap:invalid_or_expired", review["blockers"])
        self.assertIsNone(review["combined_verified_costs_per_lot_usd"])

    def test_quote_stale_blocks_before_monetary_calls(self):
        report = self.price("GBPUSD", {"signal": "SELL", "sl": 1.301, "tp": 1.298}, 1.30, 1.30009, age=15)
        self.assertIn("valuation:valuation_quote_stale_or_clock_unresolved", report["blockers"])
        self.api.order_calc_profit.assert_not_called()
        self.api.order_calc_margin.assert_not_called()
        self.assert_readonly()

    def test_verified_costs_add_to_adverse_loss_without_authorizing_order(self):
        now = datetime.now(timezone.utc)
        self.epoch = now.timestamp()
        self.ntp["estimated_epoch_at_receipt"] = self.epoch
        sample = self.sample()
        self.api.symbol_info_tick.return_value = tick(self.epoch + 7200 - 0.1, 1.30, 1.30009)
        with patch.object(shadow.time, "monotonic", return_value=10.0):
            report = shadow.evaluate_economics(
                self.api, self.cfg, "GBPUSD", vars(symbol_spec("GBPUSD")), sample,
                {"latest_closed_utc": shadow.latest_m15_cutoff(sample).isoformat()},
                {"signal": "BUY", "sl": 1.29910, "tp": 1.302}, live_policy(now), self.ntp,
            )
        self.assertEqual(report["blockers"], [])
        self.assertAlmostEqual(report["minimum_lot_adverse_with_verified_costs_usd"], 1.123)
        self.assertFalse(report["authorizes_order"])
        self.assert_readonly()

    def test_slow_account_read_is_rejected(self):
        with patch.object(shadow.time, "monotonic", side_effect=[0, 6]):
            with self.assertRaisesRegex(ValueError, "account_read_too_old"):
                shadow.timed_account(self.api, self.cfg, self.ntp)
        self.assert_readonly()

    def test_wrong_account_blocks_before_network_symbol_reads_and_shadow_store(self):
        self.api.account_info.return_value.login = 2
        ntp = Mock(return_value=self.ntp)
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "run"
            output.mkdir()
            self.assertEqual(shadow.collect_shadow(self.api, self.cfg, output, ntp_query=ntp), 2)
            self.assertFalse((output.parent / "shadow_m15.sqlite3").exists())
        ntp.assert_not_called()
        self.api.symbol_info.assert_not_called()
        self.assert_readonly()

    def test_dedup_between_invocations_preserves_trading_state_and_sends_no_messages(self):
        def spec_for(symbol):
            info = symbol_spec(symbol)
            info.select = True
            return info

        raw = pd.date_range(end="2026-11-19T18:45:00Z", periods=250, freq="15min")
        self.api.symbol_info.side_effect = spec_for
        self.api.copy_rates_from_pos.return_value = pd.DataFrame({
            "time": [int(t.timestamp()) for t in raw], "open": 1.30, "high": 1.30,
            "low": 1.30, "close": 1.30, "tick_volume": 5,
        })
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shadow_dir = root / "tarea60_runs"
            shadow_dir.mkdir()
            for name in ("demo_test_state.json", "demo_test_state.json.claimed", "conservative_risk_state.json.latch"):
                (root / name).write_text("trading sentinel", encoding="utf-8")
            before = {p.name: hashlib.sha256(p.read_bytes()).digest() for p in root.iterdir() if p.is_file()}
            with (
                patch.object(shadow.time, "monotonic", return_value=10.0),
                patch.object(shadow, "capture_missing_quotes", return_value={
                    "status": "advancing_and_offset_observed", "samples": [self.sample()]}),
                patch.object(shadow, "generate_signal", wraps=generate_signal) as evaluate,
                patch.object(socket, "socket", side_effect=AssertionError("unexpected network message")),
            ):
                for name, status in (("first", "no_signal"), ("second", "already_processed")):
                    output = shadow_dir / name
                    output.mkdir()
                    self.assertEqual(shadow.collect_shadow(self.api, self.cfg, output, ntp_query=lambda: self.ntp), 0)
                    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
                    self.assertEqual(summary["symbols"], dict.fromkeys(shadow.SYMBOLS, status))
                    self.assertFalse(summary["telegram_sent"])
                self.assertEqual(evaluate.call_count, 2)
            self.assertEqual(before, {p.name: hashlib.sha256(p.read_bytes()).digest()
                                      for p in root.iterdir() if p.is_file()})
            self.assertTrue((shadow_dir / "shadow_m15.sqlite3").exists())
        self.api.order_calc_profit.assert_not_called()
        self.assert_readonly()
