import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

from backtesting.diagnostics import tarea63_economics_readonly as task
from backtesting.engine import validate_stops
from backtesting.market_data import load_rates_csv
from backtesting.multi_symbol_readiness import load_registry, preview_sizing
from backtesting.task58_readiness import OBSERVATION, ROOT, quote_spec
from backtesting.test_multi_symbol_readiness import api_mock, live_policy, settings, symbol_spec, tick
from conservative_risk import count_scheduled_rollovers
from indicators import add_indicators
from strategy import generate_signal


# Labels are as stored by the archive, not a certification of historical UTC.
CASES = (
    ("GBPUSD", "2026-09-04T16:30Z", "SELL", 1.3527279024),
    ("GBPUSD", "2026-09-07T18:00Z", "BUY", 1.3535904103),
    ("GBPUSD", "2026-09-07T18:15Z", "BUY", 1.3536143095),
    ("GBPUSD", "2026-09-08T16:45Z", "BUY", 1.3541111427),
    ("GBPUSD", "2026-09-08T17:15Z", "BUY", 1.3541188934),
    ("GBPUSD", "2026-09-08T17:30Z", "BUY", 1.3543307582),
    ("USDJPY", "2026-09-08T13:00Z", "BUY", 153.7457760435),
    ("USDJPY", "2026-09-08T13:15Z", "BUY", 153.8190063261),
    ("USDJPY", "2026-09-08T14:30Z", "BUY", 153.9869013214),
)


class EconomicCasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registry = load_registry()
        cls.archives = {symbol: load_rates_csv(ROOT / registry[symbol]["historical"]["folder"] / f"{symbol}_M15.csv")
                        for symbol in task.shadow.SYMBOLS}
        cls.observations = {symbol: json.loads((OBSERVATION / f"{symbol}.json").read_text("utf-8"))
                            for symbol in task.shadow.SYMBOLS}

    def setUp(self):
        self.api = api_mock()
        self.now = datetime.now(timezone.utc)
        self.registry = load_registry()
        for symbol in task.shadow.SYMBOLS:
            policy = live_policy(self.now)
            policy["execution_costs"].update(commission_entry_per_lot=0, commission_exit_per_lot=0,
                                             fee_entry_per_lot=0.2, fee_exit_per_lot=0.3)
            policy["slippage"].update(entry_points=5, stop_points=5)
            policy["swap"].update(swap_horizon_hours=12, swap_rollovers_covered=1,
                                  swap_rollover_units_covered=3,
                                  swap_reserve_by_direction={"BUY": 6, "SELL": 9},
                                  swap_worst_case_debit_per_rollover_by_direction={"BUY": 2, "SELL": 3})
            self.registry[symbol]["live"] = policy

    def candidate(self, case):
        symbol, label, side, sl = case
        bars = self.archives[symbol]
        end = bars.index.get_loc(pd.Timestamp(label))
        signal = generate_signal(add_indicators(bars.iloc[end - 248:end + 2]), symbol)
        self.assertEqual(signal["signal"], side)
        self.assertAlmostEqual(signal["sl"], sl, places=9)
        observation = self.observations[symbol]
        quote = observation["live_samples"][-1]["original"]
        bid, ask = quote["bid"], quote["ask"]
        spec = quote_spec(symbol, observation["specification"])
        stop, _ = validate_stops(side, bid, ask, bid + signal["sl"] - signal["entry"],
                                 bid + signal["tp"] - signal["entry"], spec)
        return {"symbol": symbol, "direction": side, "bid": bid, "ask": ask,
                "stop_loss": stop, "now": self.now, "equity": 1000.0,
                "margin_free_money": 1000.0, "aggregate_risk_remaining_money": 10.0}

    def test_nine_original_stops_with_mock_fees_swap_slippage_and_margin(self):
        for case in CASES:
            with self.subTest(case=case):
                request = self.candidate(case)
                result = preview_sizing(self.registry, self.api, **request)
                self.assertTrue(result.accepted, result)
                self.assertEqual(result.risk_budget_money, 2.5)
                expected_costs = 6.5 if request["direction"] == "BUY" else 9.5
                self.assertAlmostEqual(result.costs_per_lot, expected_costs)
                book_action = self.api.ORDER_TYPE_BUY if request["direction"] == "BUY" else self.api.ORDER_TYPE_SELL
                adverse_loss = -self.api.order_calc_profit.side_effect(
                    book_action, request["symbol"], result.volume, result.adverse_entry_price, result.adverse_stop_price)
                self.assertAlmostEqual(result.adverse_risk_money, adverse_loss + result.volume * expected_costs)
                self.assertGreater(result.margin_required_money, 0)
                self.assertGreaterEqual(result.volume, 0.01)
                self.assertLessEqual(result.adverse_risk_money, 2.50)
        self.api.order_send.assert_not_called()

    def test_minimum_rejected_by_margin_aggregate_and_large_fee(self):
        request = self.candidate(CASES[0])
        for details, reason in (
            ({"margin_free_money": 0.01}, "insufficient_free_margin"),
            ({"aggregate_risk_remaining_money": 0.0}, "aggregate_risk_exhausted"),
            ({"aggregate_risk_remaining_money": 0.50}, "minimum_volume_exceeds_risk_budget"),
        ):
            result = preview_sizing(self.registry, self.api, **dict(request, **details))
            self.assertFalse(result.accepted)
            self.assertEqual(result.reason, reason)
        self.registry["GBPUSD"]["live"]["execution_costs"]["fee_exit_per_lot"] = 500
        self.assertEqual(preview_sizing(self.registry, self.api, **request).reason, "minimum_volume_exceeds_risk_budget")
        self.api.order_send.assert_not_called()

    def test_missing_and_expired_costs_are_blocked(self):
        request = self.candidate(CASES[-1])
        live = self.registry["USDJPY"]["live"]
        live["execution_costs"]["fee_entry_per_lot"] = None
        with self.assertRaisesRegex(ValueError, "explicit_commission_and_fee"):
            preview_sizing(self.registry, self.api, **request)
        live["execution_costs"]["fee_entry_per_lot"] = 0.2
        live["swap"]["valid_until_utc"] = (self.now - timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "swap: invalid or expired"):
            preview_sizing(self.registry, self.api, **request)
        self.api.order_send.assert_not_called()

    def test_twelve_hour_clock_from_confirmed_fill_counts_triple_in_mock_calendar(self):
        options = dict(timezone_name="America/New_York", rollover_hour=17, rollover_minute=0,
                       weekdays=(0, 1, 2, 3, 4), triple_weekday=2)
        fill = datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(count_scheduled_rollovers(fill, fill + timedelta(hours=12), **options)["weighted_units"], 3)
        next_day = fill + timedelta(days=1)
        self.assertEqual(count_scheduled_rollovers(next_day, next_day + timedelta(hours=12), **options)["weighted_units"], 1)
        self.assertEqual(count_scheduled_rollovers(fill - timedelta(hours=14), fill - timedelta(hours=2),
                                                  **options)["weighted_units"], 0)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.api = api_mock()
        self.cfg = settings()
        self.epoch = datetime(2026, 11, 19, 17, tzinfo=timezone.utc).timestamp()
        self.ntp = {"estimated_epoch_at_receipt": self.epoch, "mono_at_receipt": 10.0,
                    "round_trip_seconds": 0.1, "system_minus_independent_seconds": 0.1}

    def test_one_snapshot_covers_both_symbols_without_orders_or_policy(self):
        self.api.symbol_info.side_effect = lambda symbol: SimpleNamespace(
            **vars(symbol_spec(symbol)), select=True, swap_mode=1, swap_long=2, swap_short=-3,
        )

        def capture(api, symbol, ntp):
            prices = (159.8, 159.809) if symbol == "USDJPY" else (1.31, 1.31009)
            quote = task.probe.observed_tick(tick(self.epoch + 7199.9, *prices), self.epoch, self.epoch)
            return {"status": "advancing_and_offset_observed", "samples": [quote]}

        with (tempfile.TemporaryDirectory() as folder, patch.object(task.time, "monotonic", return_value=10.0),
              patch.object(task, "capture_missing_quotes", side_effect=capture)):
            output = Path(folder)
            self.assertEqual(task.collect_economics(self.api, self.cfg, output, ntp_query=lambda: self.ntp), 0)
            for symbol in task.shadow.SYMBOLS:
                report = json.loads((output / f"{symbol}.json").read_text("utf-8"))
                self.assertFalse(report["authorizes_order"])
                self.assertIn("effective_rollover_calendar", report["pending"])
                self.assertEqual(report["calculations"]["BUY"]["normal_debit_at_minimum_usd"], 0)
                self.assertGreater(report["calculations"]["SELL"]["three_units_at_minimum_usd"], 0)
                self.assertGreater(report["calculations"]["SELL"]["margin_usd"], 0)
        for name in ("order_send", "order_check", "symbol_select", "login", "copy_rates_from_pos", "copy_ticks_range"):
            getattr(self.api, name).assert_not_called()

    def test_wrong_demo_identity_blocks_before_ntp_or_symbols(self):
        self.api.account_info.return_value.login = 2
        ntp_query = Mock(return_value=self.ntp)
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(task.collect_economics(self.api, self.cfg, Path(folder), ntp_query=ntp_query), 2)
        ntp_query.assert_not_called()
        self.api.symbol_info.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_expired_shadow_window_blocks_before_economic_reads(self):
        with patch.object(task.time, "monotonic", return_value=10.0):
            outcome = task.shadow.evaluate_economics(
                self.api, self.cfg, "GBPUSD", {}, {}, {}, {"signal": "BUY"}, {}, self.ntp,
                observation_deadline=self.epoch - 1,
            )
        self.assertIn("valuation:observation_window_elapsed_before_valuation", outcome["blockers"])
        self.api.symbol_info_tick.assert_not_called()
        self.api.order_calc_profit.assert_not_called()
        self.api.order_send.assert_not_called()
