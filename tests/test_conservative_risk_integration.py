import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import MetaTrader5 as mt5
import order_manager
import csv_storage
import config
from conservative_risk import (
    count_scheduled_rollovers,
    swap_debit_only,
    value_swap_in_account_currency,
)
from config import account_state_namespace

with patch.object(csv_storage, "ensure_csv_schema"):
    import trade_manager


class ConservativeRiskOrderFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".conservative-risk-test-", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.state_path = root / "conservative_risk_state.json"
        self.demo_state_path = root / "demo_test_state.json"
        self.pending_path = root / "pending.json"
        self.risk_state_path = root / "daily_risk.json"
        self.position = self.make_position()
        self.positions_calls = 0
        self.position_fill_ready = True
        self.info = SimpleNamespace(
            visible=True,
            trade_mode=mt5.SYMBOL_TRADE_MODE_FULL,
            trade_exemode=mt5.SYMBOL_TRADE_EXECUTION_MARKET,
            filling_mode=1,
            digits=5,
            point=0.0001,
            trade_tick_size=0.0001,
            trade_tick_value_loss=1.0,
            trade_tick_value_profit=1.0,
            trade_contract_size=100_000.0,
            currency_base="EUR",
            currency_profit="USD",
            currency_margin="USD",
            trade_stops_level=1,
            trade_freeze_level=0,
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
            volume_limit=0.0,
        )
        tick_time_msc = int(datetime.now(timezone.utc).timestamp() * 1000)
        self.tick = SimpleNamespace(
            bid=1.1000,
            ask=1.1002,
            time_msc=tick_time_msc,
            time=tick_time_msc // 1000,
        )
        order_manager._conservative_last_tick_msc.clear()
        self.account = SimpleNamespace(
            trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO,
            margin_mode=getattr(mt5, "ACCOUNT_MARGIN_MODE_RETAIL_NETTING", 0),
            login=12345,
            server="Broker-Demo",
            trade_allowed=True,
            trade_expert=True,
            currency="USD",
            equity=10_000.0,
            margin_free=10_000.0,
        )
        self.terminal = SimpleNamespace(connected=True, trade_allowed=True)
        self.result = self.make_result()
        self.config_patch = patch.multiple(
            order_manager,
            TRADING_MODE="demo",
            ALLOW_REAL_TRADING=False,
            ENABLE_CONSERVATIVE_RISK=True,
            EXPECTED_ACCOUNT_LOGIN=12345,
            EXPECTED_SERVER="Broker-Demo",
            ACCOUNT_STATE_NAMESPACE=account_state_namespace("Broker-Demo", 12345),
            CONSERVATIVE_RISK_STATE_FILE=str(self.state_path),
            CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS={"EURUSD": 5.0},
            CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS={"EURUSD": 5.0},
            CONSERVATIVE_RISK_EXECUTION_COSTS={"EURUSD": {
                "currency": "USD",
                "commission_entry_per_lot": 0.0,
                "commission_exit_per_lot": 0.0,
                "fee_entry_per_lot": 0.0,
                "fee_exit_per_lot": 0.0,
                "execution_cost_source": "mock verified Standard execution tariff",
                "execution_cost_as_of_utc": datetime.now(timezone.utc).isoformat(),
                "swap_currency": "USD",
                "swap_reserve_by_direction": {"BUY": 0.10, "SELL": 0.12},
                "swap_worst_case_debit_per_rollover_by_direction": {"BUY": 0.01, "SELL": 0.02},
                "swap_rollovers_covered": 3,
                "swap_rollover_units_covered": 5,
                "swap_horizon_hours": 48.0,
                "swap_triple_rollover_included": True,
                "swap_rollover_timezone": "America/New_York",
                "swap_rollover_hour": 17,
                "swap_rollover_minute": 0,
                "swap_rollover_weekdays": (0, 1, 2, 3, 4),
                "swap_triple_rollover_weekday": 2,
                "swap_reserve_source": "mock worst-case reserve",
                "swap_reserve_as_of_utc": datetime.now(timezone.utc).isoformat(),
            }},
            DEMO_TEST_STATE_FILE=str(self.demo_state_path),
            DEMO_TEST_MAX_OPEN_POSITIONS=1,
            PENDING_ORDERS_FILE=str(self.pending_path),
            RISK_STATE_FILE=str(self.risk_state_path),
            MAX_OPEN_POSITIONS=3,
            MAX_TOTAL_RISK_PCT=1.0,
            RISK_PER_TRADE_PCT=0.25,
            DAILY_LOSS_LIMIT_PCT=1.0,
        )
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.install_mt5_mocks()
        self.helpers = [
            patch.object(order_manager, "_daily_loss_allowed", return_value=(True, "")),
            patch.object(order_manager, "_portfolio_risk", return_value=0.0),
            patch.object(order_manager, "get_filling_mode", return_value=mt5.ORDER_FILLING_FOK),
        ]
        for patcher in self.helpers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_position(self, *, price=1.1007, volume=0.04, sl=1.0950, tp=1.1150, ticket=700, direction="BUY"):
        return SimpleNamespace(
            ticket=ticket,
            identifier=ticket,
            symbol="EURUSD",
            magic=order_manager.BOT_MAGIC,
            type=mt5.POSITION_TYPE_BUY if direction == "BUY" else mt5.POSITION_TYPE_SELL,
            price_open=price,
            sl=sl,
            tp=tp,
            volume=volume,
            time=int(datetime.now(timezone.utc).timestamp()),
            profit=0.0,
        )

    def make_result(self, *, code=None, price=1.1007, volume=0.04):
        return SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_DONE if code is None else code,
            order=700,
            position=700,
            deal=800,
            volume=volume,
            price=price,
            comment="mock fill",
        )

    def install_mt5_mocks(self):
        def positions_get(symbol=None, ticket=None):
            if ticket is not None:
                return (self.position,) if self.position_fill_ready and int(ticket) == self.position.ticket else ()
            self.positions_calls += 1
            # Preflight symbol and portfolio checks must see no existing risk.
            # _find_position and the post-fill reconciler then see the fill.
            if self.positions_calls <= 2:
                return ()
            return (self.position,) if self.position_fill_ready else ()

        self.mt5 = {
            "terminal_info": patch.object(order_manager.mt5, "terminal_info", return_value=self.terminal),
            "account_info": patch.object(order_manager.mt5, "account_info", return_value=self.account),
            "symbol_info": patch.object(order_manager.mt5, "symbol_info", return_value=self.info),
            "symbol_info_tick": patch.object(order_manager.mt5, "symbol_info_tick", return_value=self.tick),
            "symbol_select": patch.object(order_manager.mt5, "symbol_select", return_value=True),
            "positions_get": patch.object(order_manager.mt5, "positions_get", side_effect=positions_get),
            "orders_get": patch.object(order_manager.mt5, "orders_get", return_value=()),
            "last_error": patch.object(order_manager.mt5, "last_error", return_value=(0, "")),
            "order_calc_profit": patch.object(order_manager.mt5, "order_calc_profit", side_effect=self.calc_profit),
            "order_calc_margin": patch.object(order_manager.mt5, "order_calc_margin", side_effect=lambda action, symbol, volume, price: volume * 100.0),
            "order_check": patch.object(order_manager.mt5, "order_check", return_value=SimpleNamespace(retcode=0, comment="ok")),
            "order_send": patch.object(order_manager.mt5, "order_send", return_value=self.result),
        }
        for name, patcher in self.mt5.items():
            self.mt5[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def calc_profit(self, action, symbol, volume, entry, exit_price):
        delta = exit_price - entry if action == mt5.ORDER_TYPE_BUY else entry - exit_price
        return delta * volume * self.info.trade_contract_size

    def test_mode_signals_never_calls_order_send(self):
        with patch.object(order_manager, "TRADING_MODE", "signals"):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "blocked")
        self.mt5["order_send"].assert_not_called()

    def test_send_flow_accepts_recent_icmarkets_tick_with_calibrated_two_hour_offset(self):
        self.account.server = "ICMarketsSC-Demo"
        tick_time_msc = int(datetime.now(timezone.utc).timestamp() * 1000) + 7_200_000
        self.tick.time_msc = tick_time_msc
        self.tick.time = tick_time_msc // 1000
        with patch.object(order_manager, "EXPECTED_SERVER", "ICMarketsSC-Demo"), patch.object(
            order_manager, "ACCOUNT_STATE_NAMESPACE", account_state_namespace("ICMarketsSC-Demo", 12345)
        ):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "filled")
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_disabled_protection_keeps_legacy_rejection_of_raw_two_hour_future_tick(self):
        self.account.server = "ICMarketsSC-Demo"
        tick_time_msc = int(datetime.now(timezone.utc).timestamp() * 1000) + 7_200_000
        self.tick.time_msc = tick_time_msc
        self.tick.time = tick_time_msc // 1000
        with patch.object(order_manager, "EXPECTED_SERVER", "ICMarketsSC-Demo"), patch.object(
            order_manager, "ENABLE_CONSERVATIVE_RISK", False
        ), patch.object(order_manager, "calibrate_live_tick_timestamp") as calibrate:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        calibrate.assert_not_called()
        self.mt5["order_send"].assert_not_called()

    def test_enabled_protection_rejects_real_mode_before_mt5_order_api(self):
        with patch.object(order_manager, "TRADING_MODE", "real"):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "blocked")
        self.mt5["order_send"].assert_not_called()

    def test_previous_demo_identity_is_rejected_after_authorized_identity_changes(self):
        with patch.object(order_manager, "EXPECTED_ACCOUNT_LOGIN", 67890), patch.object(
            order_manager, "ACCOUNT_STATE_NAMESPACE", account_state_namespace("Broker-Demo", 67890)
        ):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertIn(outcome.status, ("blocked", "rejected"))
        self.assertIn("login activo no coincide", outcome.message)
        self.mt5["order_send"].assert_not_called()

    def test_missing_cost_configuration_locks_and_never_falls_back(self):
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {}), patch.object(
            order_manager, "calculate_volume"
        ) as legacy_sizing:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "blocked")
        self.assertTrue(order_manager.conservative_risk_locked())
        legacy_sizing.assert_not_called()
        self.mt5["order_send"].assert_not_called()

    def test_unknown_additional_fee_locks_before_order_even_with_standard_commission_zero(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["fee_exit_per_lot"] = None
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("explicit_commission_and_fee_estimates_required", outcome.message)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_unknown_swap_cost_locks_before_order(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        for field in (
            "swap_currency", "swap_reserve_by_direction", "swap_rollovers_covered",
            "swap_worst_case_debit_per_rollover_by_direction", "swap_rollover_units_covered",
            "swap_horizon_hours", "swap_triple_rollover_included",
            "swap_rollover_timezone", "swap_rollover_hour", "swap_rollover_minute",
            "swap_rollover_weekdays", "swap_triple_rollover_weekday",
            "swap_reserve_source", "swap_reserve_as_of_utc",
        ):
            costs.pop(field)
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("explicit_directional_swap_reserve_required", outcome.message)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_real_configuration_has_confirmed_execution_fees_but_blocks_missing_swap(self):
        self.assertEqual(
            config.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"]["commission_entry_per_lot"], 0.0
        )
        self.assertEqual(
            config.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"]["commission_exit_per_lot"], 0.0
        )
        with patch.object(
            order_manager,
            "CONSERVATIVE_RISK_EXECUTION_COSTS",
            config.CONSERVATIVE_RISK_EXECUTION_COSTS,
        ):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("explicit_directional_swap_reserve_required", outcome.message)
        self.mt5["order_send"].assert_not_called()

    def test_stale_execution_cost_source_rejects_before_order(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["execution_cost_as_of_utc"] = (datetime.now(timezone.utc) - timedelta(days=91)).isoformat()
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("execution_cost_source_stale", outcome.message)
        self.mt5["order_send"].assert_not_called()

    def test_swap_reserve_must_match_direction_and_rollover_horizon(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_reserve_by_direction"] = {"BUY": 0.10}
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            missing_side = order_manager.send_order("EURUSD", "SELL", 1.1050, 1.0800)
        self.assertEqual(missing_side.status, "rejected")
        self.assertIn("explicit_directional_swap_reserve_required", missing_side.message)
        self.mt5["order_send"].assert_not_called()

        self.setUp_clean_risk_state()
        self.tick.time_msc += 1000
        self.tick.time = self.tick.time_msc // 1000
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_rollovers_covered"] = 2
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            insufficient_horizon = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(insufficient_horizon.status, "rejected")
        self.assertIn("swap_reserve_rollover_coverage_insufficient", insufficient_horizon.message)
        self.mt5["order_send"].assert_not_called()

        self.setUp_clean_risk_state()
        self.tick.time_msc += 1000
        self.tick.time = self.tick.time_msc // 1000
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_triple_rollover_included"] = False
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            triple_not_covered = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(triple_not_covered.status, "rejected")
        self.assertIn("explicit_directional_swap_reserve_required", triple_not_covered.message)
        self.mt5["order_send"].assert_not_called()

    def test_swap_reserve_must_cover_triple_units_and_declared_debit_rate(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_rollover_units_covered"] = 4
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            units_rejected = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(units_rejected.status, "rejected")
        self.assertIn("swap_reserve_triple_rollover_coverage_insufficient", units_rejected.message)
        self.mt5["order_send"].assert_not_called()

        self.setUp_clean_risk_state()
        self.tick.time_msc += 1000
        self.tick.time = self.tick.time_msc // 1000
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_reserve_by_direction"] = {"BUY": 0.04, "SELL": 0.12}
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            amount_rejected = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(amount_rejected.status, "rejected")
        self.assertIn("swap_reserve_amount_below_declared_rollover_cost", amount_rejected.message)
        self.mt5["order_send"].assert_not_called()

    def test_swap_monitor_persistently_blocks_exposure_without_closing_position(self):
        position = self.make_position()
        position.time = int((datetime.now(timezone.utc) - timedelta(hours=49)).timestamp())
        position.swap = 0.0
        original_sl = position.sl
        allowed = order_manager.monitor_swap_reserve((position,))
        self.assertFalse(allowed)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(position.sl, original_sl)
        self.mt5["order_send"].assert_not_called()

    def test_swap_monitor_blocks_when_realized_carry_uses_reserve(self):
        position = self.make_position()
        position.swap = -0.01
        allowed = order_manager.monitor_swap_reserve((position,))
        self.assertFalse(allowed)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_swap_calendar_counts_new_york_rollover_and_wednesday_triple(self):
        # July is EDT: 17:00 New York == 21:00 UTC. Wednesday is three units.
        start = datetime(2026, 7, 1, 20, 59, tzinfo=timezone.utc)
        end = datetime(2026, 7, 1, 21, 1, tzinfo=timezone.utc)
        result = count_scheduled_rollovers(
            start, end,
            timezone_name="America/New_York",
            rollover_hour=17,
            rollover_minute=0,
            weekdays=(0, 1, 2, 3, 4),
            triple_weekday=2,
        )
        self.assertEqual(result["event_count"], 1)
        self.assertEqual(result["weighted_units"], 3)
        self.assertEqual(result["events"][0]["time_utc"], "2026-07-01T21:00:00+00:00")

        # The crypto calendar uses Friday triple rollover; the helper accepts
        # that symbol-specific weekday rather than hardcoding FX behavior.
        friday = count_scheduled_rollovers(
            datetime(2026, 7, 3, 20, 59, tzinfo=timezone.utc),
            datetime(2026, 7, 3, 21, 1, tzinfo=timezone.utc),
            timezone_name="America/New_York",
            rollover_hour=17,
            rollover_minute=0,
            weekdays=(0, 1, 2, 3, 4, 5, 6),
            triple_weekday=4,
        )
        self.assertEqual(friday["event_count"], 1)
        self.assertEqual(friday["weighted_units"], 3)

    def test_swap_points_are_valued_in_account_currency_and_credits_do_not_reduce_reserve(self):
        api = SimpleNamespace(
            ORDER_TYPE_BUY=0,
            order_calc_profit=Mock(return_value=-0.025),
        )
        value = value_swap_in_account_currency(
            api,
            symbol="EURUSD",
            direction="BUY",
            raw_value=-2.5,
            swap_mode="points",
            account_currency="USD",
            reference_price=1.1000,
            point=0.0001,
        )
        self.assertEqual(value, -0.025)
        self.assertEqual(swap_debit_only(value), 0.025)
        self.assertEqual(swap_debit_only(0.025), 0.0)
        api.order_calc_profit.assert_called_once_with(0, "EURUSD", 1.0, 1.1, 1.09975)

    def test_swap_currency_conversion_requires_explicit_valid_converter(self):
        with self.assertRaisesRegex(ValueError, "swap_currency_conversion_unavailable"):
            value_swap_in_account_currency(
                None,
                symbol="EURUSD",
                direction="BUY",
                raw_value=-1.0,
                swap_mode="currency_symbol",
                account_currency="USD",
                swap_currency="EUR",
            )
        converted = value_swap_in_account_currency(
            None,
            symbol="EURUSD",
            direction="BUY",
            raw_value=-1.0,
            swap_mode="currency_symbol",
            account_currency="USD",
            swap_currency="EUR",
            currency_converter=lambda amount, source, target: {
                "amount": amount * 1.1,
                "from_currency": source,
                "to_currency": target,
                "rate_side": "ask",
                "source": "mock current FX conversion quote",
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.assertEqual(converted, -1.1)
        with self.assertRaisesRegex(ValueError, "swap_currency_conversion_stale"):
            value_swap_in_account_currency(
                None,
                symbol="EURUSD",
                direction="BUY",
                raw_value=-1.0,
                swap_mode="currency_symbol",
                account_currency="USD",
                swap_currency="EUR",
                currency_converter=lambda amount, source, target: {
                    "amount": amount * 1.1,
                    "from_currency": source,
                    "to_currency": target,
                    "rate_side": "ask",
                    "source": "mock stale conversion quote",
                    "as_of_utc": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
                },
            )

    def test_unsupported_swap_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported_swap_calculation_mode"):
            value_swap_in_account_currency(
                None,
                symbol="EURUSD",
                direction="BUY",
                raw_value=-1.0,
                swap_mode="interest_open",
                account_currency="USD",
                swap_currency="USD",
            )

    def test_swap_monitor_records_crossed_rollovers_and_keeps_position_managed(self):
        position = self.make_position()
        position.time = int(datetime(2026, 7, 1, 20, 59, tzinfo=timezone.utc).timestamp())
        position.swap = -0.001
        now = datetime(2026, 7, 2, 20, 59, tzinfo=timezone.utc)
        original = (position.sl, position.tp)
        allowed = order_manager.monitor_swap_reserve((position,), now_utc=now)
        self.assertTrue(allowed)
        self.assertFalse(order_manager.conservative_risk_locked())
        self.assertEqual((position.sl, position.tp), original)
        self.mt5["order_send"].assert_not_called()

    def test_swap_monitor_persistently_locks_when_config_cannot_cover_open_position_horizon(self):
        position = self.make_position()
        position.time = int(datetime(2026, 7, 1, 20, 59, tzinfo=timezone.utc).timestamp())
        position.swap = 0.0
        original = (position.sl, position.tp)
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_rollovers_covered"] = 2
        now = datetime(2026, 7, 2, 20, 59, tzinfo=timezone.utc)
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            allowed = order_manager.monitor_swap_reserve((position,), now_utc=now)
        self.assertFalse(allowed)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual((position.sl, position.tp), original)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertTrue(state["locked"])
        self.assertEqual(state["reason"], "swap_reserve_rollover_coverage_insufficient")
        self.mt5["order_send"].assert_not_called()

    def test_stale_swap_reserve_locks_before_order(self):
        costs = dict(order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"])
        costs["swap_reserve_as_of_utc"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        with patch.object(order_manager, "CONSERVATIVE_RISK_EXECUTION_COSTS", {"EURUSD": costs}):
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("stale_swap_reserve", outcome.message)
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_insufficient_equity_rejects_minimum_lot_under_5_point_buffers(self):
        self.account.equity = 115.05
        self.account.margin_free = 115.05
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("minimum_volume_exceeds_risk_budget", outcome.message)
        self.mt5["order_send"].assert_not_called()

    def test_successful_fill_persists_actual_risk_and_protections(self):
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "filled")
        self.assertTrue(outcome.protection_confirmed)
        self.assertEqual(outcome.conservative_risk["post_fill"]["status"], "within_budget")
        self.assertLessEqual(outcome.conservative_risk["post_fill"]["risk_estimate_money"], 25.0)
        self.assertGreater(outcome.conservative_risk["post_fill"]["risk_estimate_money"], 24.8)
        self.assertEqual(outcome.conservative_risk["post_fill"]["swap_reserve_per_lot"], 0.10)
        self.assertEqual(outcome.conservative_risk["post_fill"]["swap_horizon_hours"], 48.0)
        self.assertEqual(outcome.conservative_risk["post_fill"]["swap_rollover_units_covered"], 5)
        self.assertEqual(outcome.conservative_risk["post_fill"]["swap_worst_case_debit_per_rollover"], 0.01)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertFalse(state["locked"])
        self.assertFalse(state["broker_send_started"])
        self.assertEqual(state["risk_effective_money"], outcome.conservative_risk["post_fill"]["risk_estimate_money"])
        pending = json.loads(self.pending_path.read_text(encoding="utf-8"))
        self.assertEqual(pending["EURUSD"]["risk_currency"], "USD")
        self.assertIn("conservative_risk", pending["EURUSD"])

    def test_sell_flow_uses_adverse_bid_fill_and_sl_protection(self):
        self.position = self.make_position(
            price=1.0995, volume=0.04, sl=1.1050, tp=1.0800, direction="SELL"
        )
        self.result = self.make_result(price=1.0995)
        self.mt5["order_send"].return_value = self.result

        outcome = order_manager.send_order("EURUSD", "SELL", 1.1050, 1.0800)

        self.assertEqual(outcome.status, "filled")
        self.assertTrue(outcome.protection_confirmed)
        self.assertEqual(outcome.conservative_risk["post_fill"]["status"], "within_budget")
        self.assertEqual(outcome.conservative_risk["post_fill"]["entry_price"], 1.0995)
        self.assertLessEqual(outcome.conservative_risk["post_fill"]["risk_estimate_money"], 25.0)
        self.mt5["order_send"].assert_called_once()

    def test_adverse_fill_over_budget_locks_after_single_send(self):
        self.position = self.make_position(price=1.1010)
        self.result = self.make_result(price=1.1010)
        self.mt5["order_send"].return_value = self.result
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_partial_fill_is_reconciled_without_a_second_entry(self):
        self.position = self.make_position(volume=0.02)
        self.result = self.make_result(code=mt5.TRADE_RETCODE_DONE_PARTIAL, volume=0.02)
        self.mt5["order_send"].return_value = self.result
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "partial")
        self.assertEqual(outcome.conservative_risk["post_fill"]["status"], "partial_within_budget")
        self.assertEqual(self.mt5["order_send"].call_count, 1)
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_uncertain_fill_latches_persistently_and_is_not_retried(self):
        self.mt5["order_send"].return_value = None
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(Path(f"{self.state_path}.locked").exists())
        self.assertTrue(order_manager.conservative_risk_locked())
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(self.mt5["order_send"].call_count, 1)
        script = (
            "import sys, order_manager; "
            "order_manager.CONSERVATIVE_RISK_STATE_FILE=sys.argv[1]; "
            "print(order_manager.conservative_risk_locked())"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script, str(self.state_path)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("True", completed.stdout)
        with patch.object(order_manager.mt5, "positions_get", return_value=()), patch.object(
            order_manager.mt5, "orders_get", return_value=()
        ):
            self.assertFalse(order_manager.reconcile_and_clear_conservative_risk_lock(operator_acknowledged=True))

    def test_lock_requires_explicit_demo_reconciliation_to_clear(self):
        order_manager._lock_conservative_risk("preflight_review", {
            "symbol": "EURUSD", "broker_send_started": False,
        })
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertFalse(order_manager.reconcile_and_clear_conservative_risk_lock(operator_acknowledged=False))
        with patch.object(order_manager.mt5, "positions_get", return_value=()), patch.object(
            order_manager.mt5, "orders_get", return_value=()
        ):
            self.assertTrue(order_manager.reconcile_and_clear_conservative_risk_lock(operator_acknowledged=True))
        self.assertFalse(order_manager.conservative_risk_locked())

    def test_uncertain_order_needs_verified_terminal_history_before_unlock(self):
        order_manager._lock_conservative_risk("uncertain_fill", {
            "symbol": "EURUSD", "broker_send_started": True,
        })
        with patch.object(order_manager.mt5, "positions_get", return_value=()), patch.object(
            order_manager.mt5, "orders_get", return_value=()
        ):
            self.assertFalse(order_manager.reconcile_and_clear_conservative_risk_lock(operator_acknowledged=True))
        historical_order = SimpleNamespace(
            ticket=999,
            symbol="EURUSD",
            magic=order_manager.BOT_MAGIC,
            state=getattr(mt5, "ORDER_STATE_FILLED", 4),
        )
        with patch.object(order_manager.mt5, "positions_get", return_value=()), patch.object(
            order_manager.mt5, "orders_get", return_value=()
        ), patch.object(order_manager.mt5, "history_orders_get", return_value=(historical_order,)), patch.object(
            order_manager.mt5, "history_deals_get", return_value=(SimpleNamespace(ticket=1001),)
        ):
            self.assertTrue(order_manager.reconcile_and_clear_conservative_risk_lock(
                operator_acknowledged=True,
                verified_order_ticket=999,
            ))
        self.assertFalse(order_manager.conservative_risk_locked())

    def test_partial_fill_volume_mismatch_locks(self):
        self.position = self.make_position(volume=0.01)
        self.result = self.make_result(code=mt5.TRADE_RETCODE_DONE_PARTIAL, volume=0.02)
        self.mt5["order_send"].return_value = self.result
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_active_remainder_order_locks_after_partial_fill(self):
        self.position = self.make_position(volume=0.02)
        self.result = self.make_result(code=mt5.TRADE_RETCODE_DONE_PARTIAL, volume=0.02)
        self.mt5["order_send"].return_value = self.result
        self.mt5["orders_get"].side_effect = [(), (SimpleNamespace(ticket=700, magic=order_manager.BOT_MAGIC, symbol="EURUSD"),)]
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_post_fill_positions_query_none_locks(self):
        self.positions_calls = 0

        def fail_reconcile_query(symbol=None, ticket=None):
            self.positions_calls += 1
            if self.positions_calls <= 2:
                return ()
            if self.positions_calls == 3:
                return (self.position,)
            return None

        self.mt5["positions_get"].side_effect = fail_reconcile_query
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_unconfirmed_sl_tp_does_not_trigger_emergency_close(self):
        self.position = self.make_position(sl=0.0, tp=0.0)
        with patch.object(order_manager, "_ensure_position_protection", return_value=self.position), patch.object(
            order_manager, "_emergency_close_position"
        ) as emergency_close:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertFalse(outcome.protection_confirmed)
        self.assertTrue(order_manager.conservative_risk_locked())
        emergency_close.assert_not_called()

    def test_position_query_failure_after_fill_locks_and_keeps_exposure_closed_to_new_entries(self):
        # The first two queries are preflight; the third is _find_position.
        self.positions_calls = 0
        self.position_fill_ready = False
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_order_calc_profit_failure_locks_instead_of_legacy_fallback(self):
        self.mt5["order_calc_profit"].side_effect = None
        self.mt5["order_calc_profit"].return_value = None
        with patch.object(order_manager, "calculate_volume") as legacy_sizing:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertTrue(order_manager.conservative_risk_locked())
        legacy_sizing.assert_not_called()
        self.mt5["order_send"].assert_not_called()

    def test_cost_currency_mismatch_locks_before_order(self):
        self.account.currency = "EUR"
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_unknown_account_margin_mode_locks_after_fill(self):
        self.account.margin_mode = 999
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_nonterminal_broker_response_locks_without_retry(self):
        self.mt5["order_send"].return_value = SimpleNamespace(
            retcode=getattr(mt5, "TRADE_RETCODE_PLACED", 10008),
            order=701, deal=0, volume=0.0, price=0.0, comment="pending",
        )
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_preflight_position_query_failure_persists_lock(self):
        self.positions_calls = 0

        def fail_first_query(symbol=None, ticket=None):
            self.positions_calls += 1
            return None if self.positions_calls == 1 else ()

        self.mt5["positions_get"].side_effect = fail_first_query
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_insufficient_margin_rejects_before_send(self):
        self.account.margin_free = 1.0
        with patch.object(order_manager, "calculate_volume") as legacy_sizing:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("insufficient_free_margin", outcome.message)
        legacy_sizing.assert_not_called()
        self.mt5["order_send"].assert_not_called()

    def test_daily_loss_and_aggregate_limits_still_reject(self):
        with patch.object(order_manager, "_daily_loss_allowed", return_value=(False, "límite diario")):
            daily = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(daily.status, "rejected")
        self.assertFalse(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()
        self.setUp_clean_risk_state()
        self.tick.time_msc += 1000
        self.tick.time = self.tick.time_msc // 1000
        with patch.object(order_manager, "_portfolio_risk", return_value=100.0):
            aggregate = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(aggregate.status, "rejected")
        self.assertFalse(order_manager.conservative_risk_locked())
        self.mt5["order_send"].assert_not_called()

    def test_conservative_aggregate_uses_persisted_cash_risk_and_fails_closed(self):
        self.helpers[1].stop()
        position = self.make_position(ticket=990)
        saved = {"990": {"conservative_risk": {
            "post_fill": {
                "status": "within_budget",
                "risk_estimate_money": 24.75,
                "account_currency": "USD",
            },
        }}}
        with patch.object(order_manager, "ENABLE_CONSERVATIVE_RISK", True), patch.object(
            order_manager.mt5, "account_info", return_value=self.account
        ), patch.object(order_manager, "_load_json", return_value=saved):
            self.assertEqual(order_manager._portfolio_risk([position]), 24.75)
            self.assertIsNone(order_manager._portfolio_risk([self.make_position(ticket=991)]))

    def test_position_recovery_preserves_risk_record_and_blocks_if_missing(self):
        risk_record = {
            "risk_budget_money": 25.0,
            "post_fill": {
                "status": "within_budget",
                "risk_estimate_money": 24.8,
                "risk_budget_money": 25.0,
                "account_currency": "USD",
            },
        }
        recovered_position = SimpleNamespace(
            **{**self.position.__dict__, "ticket": 911, "identifier": 911}
        )
        original_trades = trade_manager.open_trades[:]
        trade_manager.open_trades.clear()
        self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), original_trades))
        saved = {
            "911": {
                "initial_risk": 0.0057,
                "sl_initial": 1.095,
                "tp_initial": 1.115,
                "conservative_risk": risk_record,
            }
        }
        with patch.object(trade_manager, "ENABLE_CONSERVATIVE_RISK", True), patch.object(
            trade_manager, "RISK_FILE", str(Path(self.temp.name) / "risk_data.json")
        ), patch.object(trade_manager, "load_initial_risks", return_value=saved), patch.object(
            trade_manager.mt5, "positions_get", return_value=(recovered_position,)
        ), patch.object(order_manager, "PENDING_ORDERS_FILE", str(self.pending_path)):
            self.assertTrue(trade_manager.restore_open_positions())
        self.assertEqual(trade_manager.open_trades[0]["conservative_risk"], risk_record)
        stored = json.loads((Path(self.temp.name) / "risk_data.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["911"]["conservative_risk"], risk_record)

        trade_manager.open_trades.clear()
        with patch.object(trade_manager, "ENABLE_CONSERVATIVE_RISK", True), patch.object(
            trade_manager, "RISK_FILE", str(Path(self.temp.name) / "risk_data_missing.json")
        ), patch.object(trade_manager, "load_initial_risks", return_value={}), patch.object(
            trade_manager.mt5, "positions_get", return_value=(recovered_position,)
        ), patch.object(order_manager, "PENDING_ORDERS_FILE", str(self.pending_path)):
            self.assertFalse(trade_manager.restore_open_positions())
        self.assertTrue(order_manager.conservative_risk_locked())

    def setUp_clean_risk_state(self):
        self.positions_calls = 0
        for path in (self.state_path, Path(f"{self.state_path}.locked"), self.demo_state_path,
                     Path(f"{self.demo_state_path}.claimed"), self.pending_path):
            try:
                path.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    unittest.main()
