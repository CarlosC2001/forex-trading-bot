import copy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from demo_time_limit import Authorization, Blocked, HORIZON, SERVER, TimeLimit


class TimeLimitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "trial.sqlite3"
        self.fill = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
        self.now = self.fill
        self.auth = Authorization(True, "demo", False, True, 100, 200, SERVER, "new", "new", 123)
        self.api = Mock(
            ACCOUNT_TRADE_MODE_DEMO=0, ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2,
            ACCOUNT_MARGIN_MODE_RETAIL_NETTING=0, ACCOUNT_MARGIN_MODE_EXCHANGE=1,
            DEAL_ENTRY_IN=0, DEAL_ENTRY_OUT=1, DEAL_ENTRY_OUT_BY=3,
            DEAL_TYPE_BUY=0, DEAL_TYPE_SELL=1, DEAL_REASON_SL=4, DEAL_REASON_TP=5,
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1, ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            SYMBOL_TRADE_MODE_FULL=4, SYMBOL_TRADE_MODE_CLOSEONLY=3,
            SYMBOL_TRADE_MODE_LONGONLY=1, SYMBOL_TRADE_MODE_SHORTONLY=2,
            ORDER_FILLING_FOK=0, ORDER_FILLING_IOC=1, ORDER_TIME_GTC=0, TRADE_ACTION_DEAL=1,
            TRADE_RETCODE_DONE=10009, TRADE_RETCODE_DONE_PARTIAL=10010,
            TRADE_RETCODE_REJECT=10006, TRADE_RETCODE_MARKET_CLOSED=10018,
        )
        self.account = NS(login=100, server=SERVER, trade_mode=0, currency="USD", trade_allowed=True,
                          trade_expert=True, margin_mode=2)
        self.terminal = NS(connected=True, trade_allowed=True, tradeapi_disabled=False)
        self.position = NS(ticket=700, identifier=750, symbol="GBPUSD", magic=123, type=0, volume=0.02)
        self.api.account_info.return_value = self.account
        self.api.terminal_info.return_value = self.terminal
        self.api.positions_get.return_value = (self.position,)
        self.api.orders_get.return_value = ()
        self.info = NS(name="GBPUSD", trade_mode=4, point=0.00001, swap_mode=1,
                       swap_rollover3days=3, swap_long=-3.87, swap_short=-4.14)
        self.tick = NS(bid=1.30, ask=1.30009)
        self.api.symbol_info.return_value = self.info
        self.api.symbol_info_tick.return_value = self.tick
        self.api.order_check.return_value = NS(retcode=0)
        self.api.order_send.return_value = NS(retcode=10009, order=999, deal=990)
        self.api.order_calc_profit.side_effect = lambda action, symbol, volume, price, end: (
            (end - price) * (1 if action == 0 else -1) * 100000 * volume
        )
        self.entry = self.deal(50, 84, 0, 0, 0.02)
        self.deals = [self.entry]
        self.api.history_deals_get.side_effect = lambda **keys: (
            (self.entry,) if keys.get("ticket") == 84 else tuple(self.deals)
        )
        validity = dict(source="mock verified evidence", valid_from_utc=(self.fill - timedelta(hours=2)).isoformat(),
                        valid_until_utc=(self.fill + timedelta(hours=16)).isoformat())
        schedule = dict(timezone_name="America/New_York", rollover_hour=17, rollover_minute=0,
                        weekdays=[0, 1, 2, 3, 4], triple_weekday=2)
        self.evidence = {
            "deal_clock": dict(validity, offset_hours=2),
            "market": dict(validity, sessions_utc=[[validity["valid_from_utc"], validity["valid_until_utc"]]]),
            "swap": dict(validity, BUY=-3.87, SELL=-4.14, triple_day_mt5=3, schedule=schedule,
                         regular_schedule_without_exceptions_verified=True),
        }
        self.trial = dict(attempt_claimed=True, attempt=1, time_limit_namespace="new", symbol="GBPUSD",
                          direction="BUY", position_ticket=700, order_ticket=84, deal_ticket=50,
                          request={"magic": 123, "symbol": "GBPUSD", "action": 1, "type": 0, "volume": 0.02},
                          status="filled_protected", claimed_at_utc=(self.fill - timedelta(seconds=2)).isoformat(),
                          time_limit_deal_clock=copy.deepcopy(self.evidence["deal_clock"]))
        self.calibrate = Mock(return_value={"age_seconds": 0.2})
        self.controller = self.restart()

    def restart(self, auth=None):
        return TimeLimit(self.api, auth or self.auth, self.path, self.evidence,
                         self.calibrate, lambda *_: 1, 20, now=lambda: self.now)

    def deal(self, ticket, order, entry, side, volume, *, reason=3, magic=123):
        raw = int((self.fill + timedelta(hours=2)).timestamp() * 1000)
        return NS(ticket=ticket, order=order, entry=entry, type=side, magic=magic, symbol="GBPUSD",
                  position_id=750, time_msc=raw, time=raw // 1000, volume=volume, price=1.30009, reason=reason)

    def mark_closed(self, reason):
        self.deals.append(self.deal(55, 999, 1, 1, 0.02, reason=reason))
        self.api.positions_get.return_value = ()

    def monitor(self):
        return self.controller.monitor(self.trial)

    def at_expiry(self):
        self.now = self.fill + HORIZON

    def test_already_stopped_before_expiry_from_history(self):
        self.mark_closed(self.api.DEAL_REASON_SL)
        self.assertEqual(self.monitor(), "closed")
        self.assertEqual(self.controller.read()["close_reason"], "SL")
        self.api.order_send.assert_not_called()

    def test_take_profit_before_expiry(self):
        self.assertEqual(self.monitor(), "tracking")
        self.mark_closed(self.api.DEAL_REASON_TP)
        self.assertEqual(self.monitor(), "closed")
        self.assertEqual(self.controller.read()["close_reason"], "TP")
        self.api.order_send.assert_not_called()

    def test_open_at_eleven_hours_alerts_once_without_send(self):
        self.now += timedelta(hours=11)
        self.assertEqual(self.monitor(), "expires_within_60m")
        self.assertEqual(self.monitor(), "expires_within_60m")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 1)
        self.api.order_send.assert_not_called()

    def test_exact_expiry_sends_one_opposite_deal_and_reconciles_success(self):
        self.at_expiry()
        self.assertEqual(self.monitor(), "close_response_pending_reconciliation")
        request = self.api.order_send.call_args.args[0]
        self.assertEqual((request["position"], request["symbol"], request["type"], request["volume"]),
                         (700, "GBPUSD", self.api.ORDER_TYPE_SELL, 0.02))
        self.assertNotIn("sl", request)
        self.assertNotIn("tp", request)
        self.mark_closed(3)
        self.assertEqual(self.restart().monitor(self.trial), "closed")
        self.api.order_send.assert_called_once()

    def test_expiry_during_disconnection_persists_without_send(self):
        self.monitor()
        self.at_expiry()
        self.terminal.connected = False
        self.assertEqual(self.restart().monitor(self.trial), "overdue_terminal_disconnected")
        self.assertFalse(self.controller.read()["submission_started"])
        self.api.order_send.assert_not_called()

    def test_restart_before_expiry_preserves_normalized_utc_and_identity(self):
        self.monitor()
        original = self.controller.read()
        self.now += timedelta(hours=4)
        self.assertEqual(self.restart().monitor(self.trial), "tracking")
        self.assertEqual(original["fill_utc"], self.fill.isoformat())
        self.assertEqual(original["expires_utc"], (self.fill + HORIZON).isoformat())
        self.assertEqual((original["ticket"], original["position_id"], original["entry_price"]), (700, 750, 1.30009))
        self.api.order_send.assert_not_called()

    def test_restart_after_expiry_with_no_prior_attempt_can_close(self):
        self.monitor()
        self.at_expiry()
        self.assertEqual(self.restart().monitor(self.trial), "close_response_pending_reconciliation")
        self.api.order_send.assert_called_once()

    def test_expired_during_market_closure_keeps_tracking(self):
        self.evidence["market"]["sessions_utc"][0][1] = (self.fill + timedelta(hours=11)).isoformat()
        self.at_expiry()
        self.assertEqual(self.monitor(), "market_closed_by_verified_calendar")
        self.assertFalse(self.controller.read()["submission_started"])
        self.api.order_send.assert_not_called()

    def test_partial_fill_reconciles_remaining_volume_and_does_not_resend(self):
        self.at_expiry()
        self.api.order_send.return_value.retcode = self.api.TRADE_RETCODE_DONE_PARTIAL
        self.assertEqual(self.monitor(), "close_partial_pending_reconciliation")
        self.deals.append(self.deal(55, 999, 1, 1, 0.01))
        self.position.volume = 0.01
        self.assertEqual(self.restart().monitor(self.trial), "partial_reconciled_manual")
        self.assertEqual(self.controller.read()["volume"], 0.01)
        self.api.order_send.assert_called_once()

    def test_ambiguous_reply_is_not_repeated(self):
        self.at_expiry()
        self.api.order_send.return_value = None
        self.assertEqual(self.monitor(), "close_response_uncertain")
        self.assertEqual(self.restart().monitor(self.trial), "close_response_uncertain")
        self.api.order_send.assert_called_once()

    def test_timeout_logs_uncertainty_and_reconciles_on_restart(self):
        self.at_expiry()
        self.api.order_send.side_effect = TimeoutError
        self.assertEqual(self.monitor(), "close_response_uncertain")
        self.assertEqual(self.controller.read()["broker_response"]["error_type"], "TimeoutError")
        self.mark_closed(3)
        self.assertEqual(self.restart().monitor(self.trial), "closed")
        self.api.order_send.assert_called_once()

    def test_interruption_during_send_keeps_durable_attempt_and_blocks_emergency(self):
        self.at_expiry()

        def interrupt(request):
            state = self.controller.read()
            self.assertEqual(state["status"], "close_about_to_send")
            self.assertEqual(state["sent_request"], request)
            raise SystemExit

        self.api.order_send.side_effect = interrupt
        with self.assertRaises(SystemExit):
            self.monitor()
        self.assertEqual(self.restart().monitor(self.trial), "close_about_to_send")
        with self.assertRaisesRegex(Blocked, "time_limit_close_already_reserved"):
            with self.restart().emergency_guard():
                self.fail("duplicate emergency")
        self.api.order_send.assert_called_once()

    def test_account_switch_after_order_check_aborts_without_send(self):
        self.at_expiry()

        def switch(_request):
            self.account.login = self.auth.previous_login
            return NS(retcode=0)

        self.api.order_check.side_effect = switch
        self.assertEqual(self.monitor(), "close_aborted_manual")
        self.assertEqual(self.controller.read()["detail"], "time_limit_wrong_account")
        self.api.order_send.assert_not_called()

    def test_broker_market_closed_after_check_cannot_trigger_a_second_send(self):
        self.at_expiry()
        self.api.order_send.return_value.retcode = self.api.TRADE_RETCODE_MARKET_CLOSED
        self.assertEqual(self.monitor(), "close_rejected_market_closed_manual")
        self.assertEqual(self.restart().monitor(self.trial), "close_rejected_market_closed_manual")
        self.api.order_send.assert_called_once()

    def test_definitive_rejection_is_retained_without_retry(self):
        self.at_expiry()
        self.api.order_send.return_value.retcode = self.api.TRADE_RETCODE_REJECT
        self.assertEqual(self.monitor(), "close_rejected_manual")
        self.assertEqual(self.restart().monitor(self.trial), "close_rejected_manual")
        self.api.order_send.assert_called_once()

    def test_wrong_demo_and_old_demo_are_both_refused(self):
        self.at_expiry()
        for wrong in (500, 200):
            self.account.login = wrong
            self.assertEqual(self.monitor(), "time_limit_wrong_account")
        self.assertEqual(self.restart(replace(self.auth, login=200)).monitor(self.trial),
                         "time_limit_authorization_not_configured")
        self.assertFalse(self.path.exists())
        self.api.order_send.assert_not_called()

    def test_wrong_server_is_refused(self):
        self.at_expiry()
        self.account.server = "Other-Demo"
        self.assertEqual(self.monitor(), "time_limit_wrong_account")
        self.api.order_send.assert_not_called()

    def test_wrong_symbol_is_refused(self):
        self.at_expiry()
        self.trial["symbol"] = "EURUSD"
        self.assertEqual(self.monitor(), "authorized_entry_claim_not_reconciled")
        self.api.order_send.assert_not_called()

    def test_position_ticket_or_history_must_identify_position(self):
        self.at_expiry()
        self.position.ticket = 800
        self.assertEqual(self.monitor(), "position_ticket_not_bound_to_trial")
        self.position.ticket = 700
        self.api.history_deals_get.return_value = ()
        self.api.history_deals_get.side_effect = None
        self.assertEqual(self.monitor(), "position_history_unavailable_or_duplicate")
        self.api.order_send.assert_not_called()

    def test_mixed_netting_blocks_even_when_magic_and_volume_appear_valid(self):
        self.at_expiry()
        self.account.margin_mode = self.api.ACCOUNT_MARGIN_MODE_RETAIL_NETTING
        self.deals.append(self.deal(60, 999, 0, 0, 0.01, magic=456))
        self.assertEqual(self.monitor(), "position_history_mixed_or_reversed")
        self.api.order_send.assert_not_called()

    def test_unmixed_netting_targets_the_exact_position(self):
        self.at_expiry()
        self.account.margin_mode = self.api.ACCOUNT_MARGIN_MODE_RETAIL_NETTING
        self.assertEqual(self.monitor(), "netting_ticket_bound_close_not_verified")
        self.evidence["market"]["netting_ticket_close_verified"] = True
        self.assertEqual(self.monitor(), "close_response_pending_reconciliation")
        self.assertEqual(self.api.order_send.call_args.args[0]["position"], 700)

    def test_pending_order_or_emergency_prevents_duplicate_close(self):
        self.at_expiry()
        self.api.orders_get.return_value = (NS(ticket=111),)
        self.assertEqual(self.monitor(), "existing_or_uncertain_close_or_order")
        self.api.orders_get.return_value = ()
        self.trial["emergency_close_attempted"] = True
        self.assertEqual(self.monitor(), "existing_or_uncertain_close_or_order")
        self.api.order_send.assert_not_called()

    def test_stale_quote_refused(self):
        self.at_expiry()
        self.calibrate.return_value = {"age_seconds": 60}
        self.assertEqual(self.monitor(), "close_quote_stale_or_unverified")
        self.api.order_check.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_disabled_or_signals_never_reads_broker_or_creates_state(self):
        self.at_expiry()
        for auth in (replace(self.auth, enabled=False), replace(self.auth, mode="signals"),
                     replace(self.auth, conservative_enabled=False), replace(self.auth, approved_namespace=None)):
            self.restart(auth).monitor(self.trial)
        self.assertFalse(self.path.exists())
        self.api.terminal_info.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_real_account_and_real_mode_never_close(self):
        self.at_expiry()
        self.account.trade_mode = 2
        self.assertEqual(self.monitor(), "time_limit_wrong_account")
        self.assertEqual(self.restart(replace(self.auth, mode="real", real_allowed=True)).monitor(self.trial),
                         "time_limit_authorization_not_configured")
        self.api.order_send.assert_not_called()

    def costs(self):
        return {"currency": "USD", "swap_currency": "USD", "swap_reserve_source": "mock",
                "swap_reserve_as_of_utc": datetime.now(timezone.utc).isoformat(),
                "swap_horizon_hours": 12, "swap_rollovers_covered": 1, "swap_rollover_units_covered": 3,
                "swap_triple_rollover_included": True, "swap_rollover_timezone": "America/New_York",
                "swap_rollover_hour": 17, "swap_rollover_minute": 0,
                "swap_rollover_weekdays": (0, 1, 2, 3, 4), "swap_triple_rollover_weekday": 2,
                "swap_reserve_by_direction": {"BUY": 12, "SELL": 15},
                "swap_worst_case_debit_per_rollover_by_direction": {"BUY": 4, "SELL": 5}}

    def test_pre_entry_wednesday_triple_requires_funded_reserve_in_both_directions(self):
        costs = self.costs()
        self.controller.validate_entry("GBPUSD", self.info, self.tick, costs)
        costs["swap_rollover_units_covered"] = 2
        with self.assertRaisesRegex(ValueError, "triple_rollover_coverage_insufficient"):
            self.controller.validate_entry("GBPUSD", self.info, self.tick, costs)
        costs["swap_rollover_units_covered"] = 3
        costs["swap_reserve_by_direction"]["SELL"] = 14
        with self.assertRaisesRegex(ValueError, "amount_below_declared"):
            self.controller.validate_entry("GBPUSD", self.info, self.tick, costs)
        self.api.order_send.assert_not_called()

    def test_pre_entry_blocks_expiry_at_market_close_and_changed_rate(self):
        self.info.swap_long = -5
        with self.assertRaisesRegex(Blocked, "directional_swap_rate_changed"):
            self.controller.validate_entry("GBPUSD", self.info, self.tick, self.costs())
        self.evidence["market"]["sessions_utc"][0][1] = (self.fill + HORIZON).isoformat()
        with self.assertRaisesRegex(Blocked, "outside_market_session"):
            self.controller.validate_entry("GBPUSD", self.info, self.tick, self.costs())
        self.api.order_send.assert_not_called()

    def test_pre_entry_fails_closed_when_calendar_exceptions_are_unverified(self):
        self.evidence["swap"]["regular_schedule_without_exceptions_verified"] = False
        with self.assertRaisesRegex(Blocked, "calendar_exceptions_not_verified"):
            self.controller.validate_entry("GBPUSD", self.info, self.tick, self.costs())
        self.assertFalse(self.path.exists())
        self.api.order_send.assert_not_called()

    def test_utc_requires_attested_deal_clock_and_a_fill_in_claim_window(self):
        self.at_expiry()
        del self.trial["time_limit_deal_clock"]
        self.assertEqual(self.monitor(), "deal_clock_offset_not_verified")
        self.trial["time_limit_deal_clock"] = dict(self.evidence["deal_clock"], offset_hours=0)
        self.assertEqual(self.monitor(), "fill_timestamp_outside_claim")
        self.api.order_send.assert_not_called()
