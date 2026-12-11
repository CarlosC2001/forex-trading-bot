import ast
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from backtesting import test_task63_economics as economics
from backtesting.diagnostics import tarea63_economics_readonly as read_only
from backtesting.market_data import load_rates_csv
from backtesting.multi_symbol_readiness import load_registry, preview_sizing
from demo_sessions import load_dated_calendar
from demo_time_limit import HORIZON
from indicators import add_indicators
from strategy import generate_signal
from tests import test_conservative_risk_integration as integration
from tests.test_demo_gbpusd_trial import calendar_payload


order_manager = integration.order_manager
mt5 = integration.mt5
QUOTE_OFFSET_HOURS = 2
SYMBOL = "GBPUSD"
ROOT = Path(__file__).resolve().parents[1]


class PreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = load_registry()[SYMBOL]["historical"]["folder"]
        cls.archive = load_rates_csv(economics.ROOT / folder / f"{SYMBOL}_M15.csv")

    def setUp(self):
        fixture = integration.ConservativeRiskOrderFlowTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.root = Path(fixture.temp.name)
        self.clock = datetime.now(timezone.utc)
        self.positions = []
        self.deals = []
        self.account = fixture.account
        self.account.server = "ICMarketsSC-Demo"
        self.account.margin_mode = mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
        self.account.equity = self.account.margin_free = 1000.0
        fixture.terminal.tradeapi_disabled = False
        info = fixture.info
        info.name = SYMBOL
        info.currency_base = "GBP"
        info.currency_margin = "GBP"
        info.point = info.trade_tick_size = 0.00001
        info.swap_mode, info.swap_rollover3days = 1, 3
        info.swap_long, info.swap_short = -3.872, -4.136
        info.trade_stops_level = 0
        old_costs = order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS["EURUSD"]
        costs = dict(old_costs, swap_horizon_hours=12, swap_rollovers_covered=1,
                     swap_rollover_units_covered=3, swap_reserve_by_direction={"BUY": 12, "SELL": 13},
                     swap_worst_case_debit_per_rollover_by_direction={"BUY": 4, "SELL": 13 / 3})
        namespace = integration.account_state_namespace(self.account.server, self.account.login)
        self.journal = self.root / f"demo_time_limit.acct-{namespace}.sqlite3"
        validity = dict(source="mock dated evidence",
                        valid_from_utc=(self.clock - timedelta(hours=1)).isoformat(),
                        valid_until_utc=(self.clock + timedelta(hours=20)).isoformat())
        self.policy = {
            "deal_clock": dict(validity, offset_hours=QUOTE_OFFSET_HOURS),
            "market": dict(validity, sessions_utc=[[validity["valid_from_utc"], validity["valid_until_utc"]]]),
            "swap": dict(validity, BUY=info.swap_long, SELL=info.swap_short, triple_day_mt5=3,
                         regular_schedule_without_exceptions_verified=True,
                         schedule=dict(timezone_name="America/New_York", rollover_hour=17,
                                       rollover_minute=0, weekdays=[0, 1, 2, 3, 4], triple_weekday=2)),
        }
        settings = patch.multiple(
            order_manager, EXPECTED_SERVER=self.account.server, PREVIOUS_DEMO_ACCOUNT_LOGIN=98765,
            ACCOUNT_STATE_NAMESPACE=namespace, DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE=namespace,
            ENABLE_DEMO_TIME_LIMIT=True, DEMO_TIME_LIMIT_EVIDENCE=self.policy,
            DEMO_TIME_LIMIT_STATE_FILE=str(self.journal),
            CONSERVATIVE_RISK_EXECUTION_COSTS={SYMBOL: costs},
            CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS={SYMBOL: 5},
            CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS={SYMBOL: 5},
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.old_latch = self.root / "previous-demo-unchanged.json"
        self.old_latch.write_bytes(b'{"locked":true,"sentinel":"old-demo"}')
        self.addCleanup(self.assert_previous_latch)
        self.broker = fixture.mt5
        self.broker["symbol_info_tick"].side_effect = self.quote
        self.broker["positions_get"].side_effect = self.open_positions
        self.broker["order_send"].side_effect = self.broker_fill
        self.broker["order_calc_margin"].side_effect = lambda action, symbol, lots, price: 1000 * price * lots
        history = patch.object(mt5, "history_deals_get", side_effect=self.history)
        history.start()
        self.addCleanup(history.stop)
        self.initialize = patch.object(mt5, "initialize", side_effect=AssertionError("Native IPC is prohibited"))
        self.mock_initialize = self.initialize.start()
        self.addCleanup(self.mock_initialize.assert_not_called)
        self.addCleanup(self.initialize.stop)
        self.native_controller = order_manager._time_limit_controller
        clock = patch.object(order_manager, "_time_limit_controller", side_effect=self.controller)
        clock.start()
        self.addCleanup(clock.stop)
        self.entry_code = mt5.TRADE_RETCODE_DONE
        self.close_code = mt5.TRADE_RETCODE_DONE
        self.fill_offset = QUOTE_OFFSET_HOURS
        self.bid, self.ask = 1.30856, 1.30866

    def assert_previous_latch(self):
        self.assertEqual(self.old_latch.read_bytes(), b'{"locked":true,"sentinel":"old-demo"}')

    def controller(self):
        controller = self.native_controller()
        controller.now = lambda: self.clock
        return controller

    def quote(self, symbol):
        timestamp = int((self.clock + timedelta(hours=QUOTE_OFFSET_HOURS)).timestamp() * 1000)
        return SimpleNamespace(time=timestamp // 1000, time_msc=timestamp, bid=self.bid, ask=self.ask)

    def open_positions(self, symbol=None, ticket=None):
        return tuple(p for p in self.positions
                     if (symbol is None or p.symbol == symbol) and (ticket is None or p.ticket == ticket))

    def history(self, *args, **keys):
        return tuple(deal for deal in self.deals if
                     (not keys.get("ticket") or deal.order == keys["ticket"]) and
                     (not keys.get("position") or deal.position_id == keys["position"]))

    def broker_fill(self, request):
        if "position" not in request:
            if self.entry_code is None:
                return None
            self.assertTrue(order_manager.demo_test_entry_locked())
            self.assertEqual(order_manager.get_demo_test_state()["status"], "submitting")
            self.clock = datetime.now(timezone.utc)
            position = SimpleNamespace(ticket=700, identifier=750, symbol=SYMBOL, magic=request["magic"],
                                       type=request["type"], volume=request["volume"], price_open=request["price"],
                                       sl=request["sl"], tp=request["tp"], profit=0.0, swap=0.0)
            if self.entry_code == mt5.TRADE_RETCODE_DONE_PARTIAL:
                position.volume = round(position.volume - 0.01, 2)
                self.assertGreater(position.volume, 0)
            self.positions = [position]
            self.deals.append(self.deal(800, 700, mt5.DEAL_ENTRY_IN, position.type, position.volume, position.price_open))
            return SimpleNamespace(retcode=self.entry_code, order=700, deal=800,
                                   price=position.price_open, volume=position.volume)
        self.assertEqual(self.controller().read()["status"], "close_about_to_send")
        self.assertEqual(request["position"], self.positions[0].ticket)
        self.assertEqual(request["volume"], self.positions[0].volume)
        self.assertNotIn("sl", request)
        self.assertNotIn("tp", request)
        if self.close_code is None:
            return None
        volume = request["volume"]
        if self.close_code == mt5.TRADE_RETCODE_DONE_PARTIAL:
            volume = 0.01
            self.positions[0].volume = round(self.positions[0].volume - volume, 2)
        else:
            self.positions.clear()
        self.deals.append(self.deal(801, 701, mt5.DEAL_ENTRY_OUT, request["type"], volume, request["price"]))
        return SimpleNamespace(retcode=self.close_code, order=701, deal=801)

    def deal(self, ticket, order, entry, side, volume, price, reason=None):
        raw = int((self.clock + timedelta(hours=self.fill_offset)).timestamp() * 1000)
        return SimpleNamespace(ticket=ticket, order=order, entry=entry, type=side,
                               magic=order_manager.BOT_MAGIC, symbol=SYMBOL, position_id=750,
                               time=raw // 1000, time_msc=raw, volume=volume, price=price, reason=reason)

    def closed_m15(self, valid=True):
        end = self.archive.index.get_loc(pd.Timestamp("2026-09-07T18:00Z"))
        bars = add_indicators(self.archive.iloc[end - 248:end + 2].copy())
        if not valid:
            bars.loc[bars.index[-2], "Close"] = float("nan")
        return generate_signal(bars, SYMBOL)

    def enter(self, valid=True):
        signal = self.closed_m15(valid)
        if signal is None:
            return None
        self.assertEqual(signal["signal"], "BUY")
        self.assertAlmostEqual(signal["sl"], 1.3535904103, places=9)
        return order_manager.send_order(SYMBOL, signal["signal"],
                                        self.bid + signal["sl"] - signal["entry"],
                                        self.bid + signal["tp"] - signal["entry"])

    def expiry(self):
        state = self.controller().read()
        fill, deadline = (datetime.fromisoformat(state[k]) for k in ("fill_utc", "expires_utc"))
        self.assertEqual(deadline - fill, HORIZON)
        self.assertEqual(round(fill.timestamp() * 1000),
                         self.deals[0].time_msc - self.fill_offset * 3_600_000)
        return deadline

    def use_dated_break(self, start_delta, end_delta, units):
        start, end = self.clock + start_delta, self.clock + end_delta
        periods = [(self.clock - timedelta(minutes=1), start, "open"),
                   (start, end, "daily_break"), (end, self.clock + timedelta(hours=19), "open")]
        payload = calendar_payload(self.clock, periods, [(start, units)])
        self.policy["market"] = load_dated_calendar(payload, self.clock, server=self.account.server, symbol=SYMBOL)
        self.policy["swap"].pop("regular_schedule_without_exceptions_verified")
        self.policy["swap"]["dated_calendar_trial"] = True
        self.policy["pilot_volume"] = 0.01
        return start, end

    def test_dated_normal_rollover_with_position_before_expiry(self):
        start, end = self.use_dated_break(timedelta(hours=4), timedelta(hours=4, minutes=2), 1)
        self.assertEqual(self.enter().status, "filled")
        sizing = order_manager.get_demo_test_state()["time_limit_costs"]
        self.assertEqual(sizing["swap_dated_rollovers_utc"], [[start.isoformat(), 1]])
        self.assertEqual(sizing["swap_delay_buffer_units"], 0)
        self.clock = start
        self.assertEqual(order_manager.monitor_demo_time_limit(), "tracking")
        self.assertTrue(order_manager.monitor_swap_reserve(self.positions, self.clock))
        self.clock = end
        self.assertEqual(order_manager.monitor_demo_time_limit(), "tracking")
        self.broker["order_send"].assert_called_once()

    def test_expiry_inside_break_reserves_triple_plus_unit_and_closes_after_restart(self):
        start, end = self.use_dated_break(HORIZON - timedelta(minutes=1), HORIZON + timedelta(minutes=5), 3)
        self.assertEqual(self.enter().status, "filled")
        deadline = self.expiry()
        costs = order_manager.get_demo_test_state()["time_limit_costs"]
        self.assertEqual(costs["swap_dated_rollovers_utc"], [[start.isoformat(), 3]])
        self.assertEqual(costs["swap_rollover_units_covered"], 4)
        self.assertEqual(costs["swap_funded_until_utc"], (end + timedelta(minutes=15)).isoformat())
        self.assertEqual(costs["swap_reserve_by_direction"]["BUY"], 16)
        self.clock = deadline
        self.assertEqual(order_manager.monitor_demo_time_limit(), "overdue_market_closed_daily_break")
        self.assertTrue(order_manager.monitor_swap_reserve(self.positions, self.clock))
        self.assertTrue(order_manager.demo_test_entry_locked())
        self.broker["order_send"].assert_called_once()
        self.assertEqual(self.expiry(), deadline)
        self.clock = end
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_pending_reconciliation")
        self.assertEqual(order_manager.monitor_demo_time_limit(), "closed")
        self.assertEqual(self.broker["order_send"].call_count, 2)

    def test_extra_swap_for_break_is_charged_to_budget_before_claim(self):
        self.use_dated_break(HORIZON - timedelta(minutes=1), HORIZON + timedelta(minutes=5), 3)
        self.account.equity = 425
        self.assertIn("minimum_volume_exceeds_risk_budget", self.enter().message)
        self.broker["order_send"].assert_not_called()
        self.assertFalse(order_manager.demo_test_entry_locked())

    def test_session_can_close_between_precheck_and_send_without_consuming_exit_attempt(self):
        start, end = self.use_dated_break(HORIZON + timedelta(minutes=1), HORIZON + timedelta(minutes=5), 3)
        self.assertEqual(self.enter().status, "filled")
        self.clock = self.expiry()

        def check_then_market_closes(_request):
            self.clock = start
            return SimpleNamespace(retcode=0)

        self.broker["order_check"].side_effect = check_then_market_closes
        self.assertEqual(order_manager.monitor_demo_time_limit(), "overdue_market_closed_daily_break")
        self.assertFalse(self.controller().read()["submission_started"])
        self.broker["order_send"].assert_called_once()
        self.broker["order_check"].side_effect = None
        self.clock = end
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_pending_reconciliation")
        self.assertEqual(order_manager.monitor_demo_time_limit(), "closed")
        self.assertEqual(self.broker["order_send"].call_count, 2)

    def test_valid_m15_through_full_fill_restart_deadline_and_close(self):
        self.assertEqual(self.enter().status, "filled")
        self.assertEqual(order_manager.get_demo_test_state()["position_ticket"], 700)
        self.assertEqual(order_manager.monitor_demo_time_limit(), "tracking")
        self.assertTrue(order_manager.demo_time_limit_pending())
        deadline = self.expiry()
        self.clock = deadline - timedelta(milliseconds=1)
        self.assertEqual(order_manager.monitor_demo_time_limit(), "expires_within_15m")
        self.broker["order_send"].assert_called_once()
        self.clock = deadline
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_pending_reconciliation")
        self.assertEqual(order_manager.monitor_demo_time_limit(), "closed")
        self.assertEqual(order_manager.get_demo_test_state()["reconciliation"], "time_limit_history_confirmed")
        self.assertFalse(order_manager.demo_time_limit_pending())
        self.assertEqual(self.enter().status, "blocked")
        self.assertEqual(self.broker["order_send"].call_count, 2)

    def test_no_valid_signal_leaves_entry_unclaimed(self):
        self.assertIsNone(self.enter(valid=False))
        self.assertFalse(order_manager.demo_test_entry_locked())
        self.broker["order_send"].assert_not_called()

    def test_unknown_fee_blocks_even_with_valid_signal_and_swap(self):
        order_manager.CONSERVATIVE_RISK_EXECUTION_COSTS[SYMBOL]["fee_exit_per_lot"] = None
        self.assertIn("explicit_", self.enter().message)
        self.broker["order_send"].assert_not_called()
        self.assertFalse(order_manager.demo_test_entry_locked())

    def test_minimum_lot_too_large_for_adverse_risk(self):
        self.account.equity = 200
        self.assertIn("minimum_volume_exceeds_risk_budget", self.enter().message)
        self.broker["order_send"].assert_not_called()

    def test_changed_swap_blocks_before_claim(self):
        self.fixture.info.swap_short -= 1
        self.assertIn("directional_swap_rate_changed", self.enter().message)
        self.assertFalse(order_manager.demo_test_entry_locked())
        self.broker["order_send"].assert_not_called()

    def test_swap_reserve_exhaustion_locks_entries_but_keeps_timed_supervision(self):
        self.assertEqual(self.enter().status, "filled")
        self.clock += timedelta(hours=1)
        self.assertTrue(order_manager.monitor_swap_reserve(self.positions, self.clock))
        self.positions[0].swap = -5.0
        self.assertFalse(order_manager.monitor_swap_reserve(self.positions, self.clock))
        self.assertTrue(order_manager.conservative_risk_locked())
        self.assertEqual(order_manager.monitor_demo_time_limit(), "tracking")
        self.broker["order_send"].assert_called_once()

    def test_account_changed_after_order_check_blocks_before_claim(self):
        def switch(_):
            self.account.login = 98765
            return SimpleNamespace(retcode=0)
        self.broker["order_check"].side_effect = switch
        self.assertIn("time_limit_wrong_account", self.enter().message)
        self.assertFalse(order_manager.demo_test_entry_locked())
        self.broker["order_send"].assert_not_called()

    def test_invalid_fill_clock_keeps_entry_latch_and_disables_close(self):
        self.fill_offset = 3
        self.assertEqual(self.enter().status, "uncertain")
        self.assertTrue(order_manager.conservative_risk_locked())
        self.clock += HORIZON
        self.assertEqual(order_manager.monitor_demo_time_limit(), "fill_timestamp_outside_claim")
        self.broker["order_send"].assert_called_once()

    def test_attested_plus_three_deal_clock_keeps_an_exact_twelve_hour_deadline(self):
        self.policy["deal_clock"]["offset_hours"] = self.fill_offset = 3
        self.assertEqual(self.enter().status, "filled")
        self.assertGreater(self.expiry(), self.clock)
        self.broker["order_send"].assert_called_once()

    def test_pilot_uses_fixed_micro_lot_and_audits_deals_with_unknown_offset(self):
        self.policy["pilot_volume"] = 0.01
        self.policy["deal_clock"].pop("offset_hours")
        self.policy["deal_clock"]["offset_candidates_hours"] = [0, 2, 3]
        self.fill_offset = 3
        self.assertEqual(self.enter().status, "filled")
        opening = self.controller().read()
        self.assertEqual(opening["initial_volume"], 0.01)
        self.assertEqual(opening["deal_offset_hours"], 3)
        self.assertEqual(opening["opening_deal_details"][0]["time_msc"], self.deals[0].time_msc)
        self.assertIsNone(opening["opening_deal_details"][0]["fee"])
        self.clock = self.expiry()
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_pending_reconciliation")
        self.deals[-1].fee = -0.07
        self.deals[-1].commission = 0.0
        self.assertEqual(order_manager.monitor_demo_time_limit(), "closed")
        event = self.controller().read()
        self.assertEqual(event["exit_deal_details"][0]["fee"], -0.07)
        self.assertEqual(event["exit_deal_details"][0]["commission"], 0.0)

    def test_early_sl_reconciled_without_timed_close(self):
        self.assertEqual(self.enter().status, "filled")
        original = self.positions.pop()
        self.clock += timedelta(hours=1)
        self.deals.append(self.deal(801, 701, mt5.DEAL_ENTRY_OUT, mt5.DEAL_TYPE_SELL, original.volume,
                                    original.sl, mt5.DEAL_REASON_SL))
        self.assertEqual(order_manager.monitor_demo_time_limit(), "closed")
        self.assertEqual(self.controller().read()["close_reason"], "SL")
        self.broker["order_send"].assert_called_once()

    def test_partial_open_and_partial_close_receive_no_duplicate_requests(self):
        self.account.equity = 2000.0
        self.entry_code = self.close_code = mt5.TRADE_RETCODE_DONE_PARTIAL
        self.assertEqual(self.enter().status, "partial")
        self.clock = self.expiry()
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_partial_pending_reconciliation")
        self.assertEqual(order_manager.monitor_demo_time_limit(), "partial_reconciled_manual")
        self.assertEqual(self.broker["order_send"].call_count, 2)
        self.assertTrue(order_manager.demo_test_entry_locked())

    def test_ambiguous_entry_cannot_attach_or_modify_a_foreign_position(self):
        self.entry_code = None
        self.assertEqual(self.enter().status, "uncertain")
        self.positions = [self.fixture.make_position()]
        self.positions[0].symbol = SYMBOL
        with patch.object(order_manager, "_ensure_position_protection") as change:
            order_manager.reconcile_demo_test_state()
            self.assertEqual(order_manager.monitor_demo_time_limit(), "authorized_entry_claim_not_reconciled")
            change.assert_not_called()
        self.broker["order_send"].assert_called_once()

    def test_foreign_exposure_merged_into_position_blocks_timed_close(self):
        self.assertEqual(self.enter().status, "filled")
        self.clock = self.expiry()
        foreign = self.deal(802, 702, mt5.DEAL_ENTRY_IN, mt5.DEAL_TYPE_BUY, 0.01, self.ask)
        self.deals.append(foreign)
        self.positions[0].volume += 0.01
        self.assertEqual(order_manager.monitor_demo_time_limit(), "position_history_mixed_or_reversed")
        self.assertIsNone(order_manager.verified_demo_managed_position(self.positions[0]))
        self.broker["order_send"].assert_called_once()

    def test_restore_after_restart_adopts_only_the_verified_position_and_utc(self):
        self.assertEqual(self.enter().status, "filled")
        first_fill = datetime.fromisoformat(self.controller().read()["fill_utc"])
        manager = integration.trade_manager
        with patch.multiple(manager, ENABLE_DEMO_TIME_LIMIT=True, ENABLE_CONSERVATIVE_RISK=True,
                            RISK_FILE=str(self.root / "recovered_initial_risk.json"), open_trades=[]):
            self.assertTrue(manager.restore_open_positions())
            self.assertEqual(manager.open_trades[0]["position_ticket"], 700)
            self.assertEqual(manager.open_trades[0]["open_time"], first_fill)
            original = self.positions[0]
            self.positions[0] = SimpleNamespace(**vars(original))
            self.positions[0].identifier = 999
            manager.open_trades.clear()
            self.assertFalse(manager.restore_open_positions())
            self.assertEqual(manager.open_trades, [])
        self.broker["order_send"].assert_called_once()

    def test_reconnect_and_reopen_after_expiry_then_ambiguous_close_is_not_retried(self):
        self.assertEqual(self.enter().status, "filled")
        deadline = self.expiry()
        self.clock = deadline
        self.fixture.terminal.connected = False
        self.assertEqual(order_manager.monitor_demo_time_limit(), "overdue_terminal_disconnected")
        self.fixture.terminal.connected = True
        opens = (deadline + timedelta(hours=1)).isoformat()
        self.policy["market"]["sessions_utc"] = [[opens, self.policy["market"]["valid_until_utc"]]]
        self.assertEqual(order_manager.monitor_demo_time_limit(), "market_closed_by_verified_calendar")
        self.broker["order_send"].assert_called_once()
        self.clock = deadline + timedelta(hours=1)
        self.close_code = None
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_uncertain")
        self.assertEqual(order_manager.monitor_demo_time_limit(), "close_response_uncertain")
        self.assertEqual(self.broker["order_send"].call_count, 2)

    def test_signals_and_disabled_gate_never_transmit(self):
        with patch.object(order_manager, "TRADING_MODE", "signals"):
            self.assertEqual(self.enter().status, "blocked")
            self.assertEqual(order_manager.monitor_demo_time_limit(), "time_limit_authorization_not_configured")
        with patch.multiple(order_manager, TRADING_MODE="signals",
                            ENABLE_DEMO_TIME_LIMIT=False, ENABLE_CONSERVATIVE_RISK=False):
            self.assertEqual(self.enter().status, "rejected")
            self.assertEqual(order_manager.monitor_demo_time_limit(), "disabled")
        self.broker["order_send"].assert_not_called()


class SavedSensitivityTests(unittest.TestCase):
    def test_six_archived_stops_at_fixed_micro_lot(self):
        cases = economics.EconomicCasesTests()
        cases.registry = load_registry()
        cases.now = datetime.now(timezone.utc)
        archive = cases.registry[SYMBOL]["historical"]["folder"]
        cases.archives = {SYMBOL: load_rates_csv(economics.ROOT / archive / f"{SYMBOL}_M15.csv")}
        cases.observations = {SYMBOL: json.loads((economics.OBSERVATION / f"{SYMBOL}.json").read_text("utf-8"))}
        cases.api = economics.api_mock()
        spec = economics.symbol_spec(SYMBOL)
        spec.volume_max = 0.01
        cases.api.symbol_info.side_effect = None
        cases.api.symbol_info.return_value = spec
        policy = economics.live_policy(cases.now)
        cases.registry[SYMBOL]["live"] = policy
        policy["execution_costs"].update(commission_entry_per_lot=0, commission_exit_per_lot=0,
                                         fee_entry_per_lot=0, fee_exit_per_lot=0)
        policy["swap"].update(swap_horizon_hours=12, swap_rollovers_covered=1,
                              swap_rollover_units_covered=3)
        print("label | side | SL | nominal | 5+5 | 10+10 | 20+20 | triple reserve | headroom at 20+20")
        for case in (c for c in economics.CASES if c[0] == SYMBOL):
            _, label, side, original_sl = case
            request = cases.candidate(case)
            reference = request["ask"] if side == "BUY" else request["bid"]
            nominal = abs(reference - request["stop_loss"]) * 1000
            values = []
            for points in (5, 10, 20):
                policy["slippage"].update(entry_points=points, stop_points=points)
                policy["swap"].update(swap_reserve_by_direction={"BUY": 12, "SELL": 13},
                                      swap_worst_case_debit_per_rollover_by_direction={"BUY": 4, "SELL": 13 / 3})
                result = preview_sizing(cases.registry, cases.api, **request)
                self.assertTrue(result.accepted, result)
                self.assertEqual(result.volume, 0.01)
                gross = round(nominal + 2 * points * 0.01, 3)
                reserve = 0.12 if side == "BUY" else 0.13
                self.assertAlmostEqual(result.adverse_risk_money, gross + reserve)
                self.assertLess(result.adverse_risk_money, 2.50)
                values.append(f"{gross:.3f}/{result.adverse_risk_money:.3f}")
            remaining = 2.50 - result.adverse_risk_money
            print(f"{label} | {side} | {original_sl:.10f} | {nominal:.3f} | "
                  f"{' | '.join(values)} | {reserve:.2f} | {remaining:.3f}")
        cases.api.order_send.assert_not_called()

    def test_actual_files_keep_production_flags_disabled(self):
        literals = dict.fromkeys(("TRADING_MODE", "ALLOW_REAL_TRADING", "ENABLE_CONSERVATIVE_RISK", "ENABLE_DEMO_TIME_LIMIT"))
        for statement in ast.parse((ROOT / "config.py").read_text(encoding="utf-8-sig")).body:
            if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
                name = statement.targets[0].id
                if name in literals:
                    literals[name] = ast.literal_eval(statement.value)
        self.assertEqual(literals, dict(TRADING_MODE="signals", ALLOW_REAL_TRADING=False,
                                        ENABLE_CONSERVATIVE_RISK=False, ENABLE_DEMO_TIME_LIMIT=False))


class ReadOnlyPreflightTests(unittest.TestCase):
    def setUp(self):
        self.api = economics.api_mock()
        self.cfg = economics.settings()
        self.cfg.ENABLE_DEMO_TIME_LIMIT = False
        self.epoch = datetime(2026, 11, 19, 17, tzinfo=timezone.utc).timestamp()
        self.ntp = dict(estimated_epoch_at_receipt=self.epoch, mono_at_receipt=10.0,
                        round_trip_seconds=0.10, system_minus_independent_seconds=0.1)
        self.api.symbol_info.side_effect = lambda symbol: SimpleNamespace(
            **vars(economics.symbol_spec(symbol)), select=True, swap_mode=1, swap_long=-3.872, swap_short=-4.136,
        )

    def test_only_gbpusd_and_no_trading_methods(self):
        sample = read_only.probe.observed_tick(
            economics.tick(self.epoch + 7199.9, 1.30856, 1.30866), self.epoch, self.epoch
        )
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(read_only.time, "monotonic", return_value=10.0),
              patch.object(read_only, "capture_missing_quotes",
                           return_value={"status": "advancing_and_offset_observed", "samples": [sample]})):
            path = Path(folder)
            self.assertEqual(read_only.collect_gbpusd_preflight(self.api, self.cfg, path,
                                                              ntp_query=lambda: self.ntp), 0)
            summary = json.loads((path / "summary.json").read_text("utf-8"))
            self.assertEqual(summary["status"], "snapshot_complete_no_go")
            self.assertFalse(summary["authorizes_order"])
            self.assertIn("deal_clock", summary["external_evidence_required"])
            self.assertEqual({file.name for file in path.iterdir()}, {"GBPUSD.json", "summary.json"})
        self.api.symbol_info.assert_called_once_with(SYMBOL)
        self.assertEqual(self.api.order_calc_profit.call_count, 2)
        for name in ("order_check", "order_send", "symbol_select", "login", "history_deals_get", "copy_ticks_range"):
            getattr(self.api, name).assert_not_called()

    def test_existing_exposure_blocks_without_valuing(self):
        self.api.positions_get.return_value = (SimpleNamespace(volume=0.01),)
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(read_only.time, "monotonic", return_value=10.0)):
            path = Path(folder)
            self.assertEqual(read_only.collect_gbpusd_preflight(self.api, self.cfg, path,
                                                              ntp_query=lambda: self.ntp), 2)
            summary = json.loads((path / "summary.json").read_text("utf-8"))
            self.assertEqual(summary["reason"], "account_has_existing_exposure_or_pending_orders")
        self.api.symbol_info.assert_not_called()
        self.api.order_send.assert_not_called()
