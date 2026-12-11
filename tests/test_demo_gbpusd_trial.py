import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock

import demo_gbpusd_trial as pilot
from demo_sessions import CalendarError, calendar_utc, dated_rollovers, load_dated_calendar, plan_position
from demo_time_limit import Blocked


def calendar_payload(now, periods, rollovers=()):
    return {
        "server": pilot.SERVER, "symbol": "GBPUSD", "source": "mock dated broker schedule",
        "verified_at_utc": now.isoformat(),
        "valid_from_utc": periods[0][0].isoformat(), "valid_until_utc": periods[-1][1].isoformat(),
        "periods_utc": [[start.isoformat(), end.isoformat(), kind] for start, end, kind in periods],
        "rollovers_utc": [[at.isoformat(), units] for at, units in rollovers],
    }


class SessionUtcTests(unittest.TestCase):
    def test_both_utc_formats_are_equivalent(self):
        expected = datetime(2026, 11, 23, 22, 1, tzinfo=timezone.utc)
        for suffix in ("Z", "+00:00"):
            with self.subTest(suffix=suffix):
                self.assertEqual(calendar_utc("2026-11-23T22:01:00" + suffix), expected)

    def test_invalid_input_is_rejected_for_either_endpoint(self):
        for invalid in ("2026-11-23T22:01:00", "2026-11-23T22:01:00+02:00",
                        "2026-11-23T22:01:00Z+00:00", "2026-02-30T22:01:00Z", ""):
            with self.subTest(value=invalid):
                with self.assertRaises(ValueError):
                    calendar_utc(invalid)

    def test_equal_or_reversed_session_is_rejected(self):
        begin = datetime(2026, 11, 23, 18, tzinfo=timezone.utc)
        for end in (begin, begin - timedelta(seconds=1)):
            with self.subTest(end=end):
                payload = calendar_payload(begin, [(begin, begin, "open"), (begin, begin + timedelta(hours=14), "open")])
                payload["periods_utc"][0][1] = end.isoformat()
                with self.assertRaisesRegex(CalendarError, "gap_overlap_or_invalid"):
                    load_dated_calendar(payload, begin, server=pilot.SERVER, symbol=pilot.SYMBOL)


class PilotPreflightTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 23, 8, tzinfo=timezone.utc)
        self.start, self.end = self.now - timedelta(hours=2), self.now + timedelta(hours=20)
        self.periods = [(self.start, self.end, "open")]
        self.api = Mock()
        self.api.ACCOUNT_TRADE_MODE_DEMO = 0
        self.api.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 2
        self.api.ACCOUNT_MARGIN_MODE_RETAIL_NETTING = 0
        self.api.ACCOUNT_MARGIN_MODE_EXCHANGE = 1
        self.api.SYMBOL_TRADE_MODE_FULL = 4
        self.api.ORDER_TYPE_BUY, self.api.ORDER_TYPE_SELL = 0, 1
        self.account = NS(server=pilot.SERVER, login=10, trade_mode=0, currency="USD", margin_mode=2,
                          trade_allowed=True, trade_expert=True, equity=1000.0, margin_free=1000.0)
        self.terminal = NS(connected=True, trade_allowed=True, tradeapi_disabled=False)
        self.api.account_info.return_value = self.account
        self.api.terminal_info.return_value = self.terminal
        self.api.positions_get.return_value = self.api.orders_get.return_value = ()
        self.cfg = NS(
            TRADING_MODE="signals", ALLOW_REAL_TRADING=False, ENABLE_CONSERVATIVE_RISK=False,
            ENABLE_DEMO_TIME_LIMIT=False, EXPECTED_SERVER=pilot.SERVER, EXPECTED_ACCOUNT_LOGIN=10,
            PREVIOUS_DEMO_ACCOUNT_LOGIN=9, ACCOUNT_STATE_NAMESPACE="expected-test-namespace",
            account_state_namespace=lambda server, login: "expected-test-namespace",
            DEMO_TIME_LIMIT_STATE_FILE="not-used.sqlite3", BOT_MAGIC=123, TIMEFRAME="15m",
            RISK_PER_TRADE_PCT=0.25, DEMO_TEST_MAX_OPEN_POSITIONS=1, MAX_DEVIATION_POINTS=20,
        )
        raw = int((self.now + timedelta(hours=2)).timestamp() * 1000)
        self.api.symbol_info_tick.return_value = NS(time_msc=raw, time=raw // 1000, bid=1.31, ask=1.3101)
        self.api.symbol_info.return_value = NS(name="GBPUSD", select=True, trade_mode=4, order_mode=49,
                                               filling_mode=3, currency_profit="USD", volume_min=0.01,
                                               volume_step=0.01, swap_mode=1, swap_rollover3days=3,
                                               swap_long=-3.872, swap_short=-4.136, point=0.00001)
        self.api.order_calc_profit.return_value = None
        self.api.order_calc_profit.side_effect = lambda action, symbol, volume, first, last: (
            (last - first) * (1 if action == 0 else -1) * volume * 100_000
        )
        self.api.order_calc_margin.return_value = 13.11
        self.addCleanup(self.api.order_check.assert_not_called)
        self.addCleanup(self.api.order_send.assert_not_called)

    def profile(self, **kwargs):
        payload = calendar_payload(self.now, self.periods)
        market = load_dated_calendar(payload, self.now, server=pilot.SERVER, symbol=pilot.SYMBOL)
        return pilot.detached_profile(self.api, self.cfg, lambda: self.now, market, **kwargs)

    def test_cost_allowance_is_positive_and_swap_uses_current_direction(self):
        evidence, costs, cutoff = self.profile()
        self.assertEqual(costs["fee_entry_per_lot"] + costs["fee_exit_per_lot"], 20)
        self.assertEqual(costs["swap_reserve_by_direction"], {"BUY": 24, "SELL": 25})
        self.assertEqual(evidence["pilot_volume"], 0.01)
        self.assertTrue(evidence["swap"]["dated_calendar_trial"])
        self.assertEqual(self.end - cutoff, timedelta(hours=12, minutes=17, seconds=6))
        self.assertEqual(self.cfg.TRADING_MODE, "signals")
        self.assertEqual(self.api.order_calc_margin.call_count, 2)

    def test_wrong_or_real_identity_rejected_before_symbol_reads(self):
        for login, mode in ((9, 0), (10, 2)):
            with self.subTest(login=login, mode=mode):
                self.account.login, self.account.trade_mode = login, mode
                with self.assertRaisesRegex(Blocked, "wrong_account"):
                    self.profile()
        self.api.symbol_info_tick.assert_not_called()

    def test_missing_sl_tp_or_margin_refuses_profile(self):
        self.api.symbol_info.return_value.order_mode = 17
        with self.assertRaisesRegex(Blocked, "SL/TP"):
            self.profile()
        self.api.symbol_info.return_value.order_mode = 49
        self.api.order_calc_margin.return_value = None
        with self.assertRaisesRegex(Blocked, "margen insuficiente"):
            self.profile()

    def test_disabled_api_and_prior_exposure_refused(self):
        self.terminal.tradeapi_disabled = True
        with self.assertRaisesRegex(Blocked, "not_permitted"):
            self.profile()
        self.terminal.tradeapi_disabled = False
        self.api.positions_get.return_value = (NS(ticket=99, symbol="GBPUSD"),)
        with self.assertRaisesRegex(Blocked, "sin posiciones"):
            self.profile()
        self.api.symbol_info_tick.assert_not_called()

    def test_recovery_keeps_original_swap_and_refuses_another_ticket(self):
        evidence, costs, _ = self.profile()
        self.api.reset_mock()
        self.api.positions_get.return_value = (NS(ticket=99, symbol="GBPUSD"),)
        state = dict(time_limit_namespace="expected-test-namespace", symbol="GBPUSD", position_ticket=99,
                     time_limit_deal_clock=evidence["deal_clock"], time_limit_swap_terms=evidence["swap"],
                     time_limit_costs=costs)
        _, recovered, _ = self.profile(recovery_state=state)
        self.assertEqual(recovered, costs)
        self.api.order_calc_profit.assert_not_called()
        self.api.positions_get.return_value = (NS(ticket=100, symbol="GBPUSD"),)
        with self.assertRaisesRegex(Blocked, "intento persistido"):
            self.profile(recovery_state=state)

    def test_short_or_stale_calendar_blocks_before_market_queries(self):
        self.periods = [(self.start, self.now + timedelta(hours=12), "open")]
        with self.assertRaisesRegex(CalendarError, "outside_coverage"):
            self.profile()
        payload = calendar_payload(self.now - timedelta(hours=24), [(self.start, self.end, "open")])
        with self.assertRaisesRegex(CalendarError, "calendar_stale"):
            load_dated_calendar(payload, self.now, server=pilot.SERVER, symbol=pilot.SYMBOL)
        self.api.symbol_info_tick.assert_not_called()

    def test_afternoon_entry_can_cross_an_ordinary_break(self):
        closing = self.now.replace(hour=21, minute=59)
        opening = closing + timedelta(minutes=2)
        self.now = self.now.replace(hour=18)
        self.end = self.now + timedelta(hours=16)
        self.periods = [(self.start, closing, "open"), (closing, opening, "daily_break"), (opening, self.end, "open")]
        raw = int((self.now + timedelta(hours=2)).timestamp() * 1000)
        self.api.symbol_info_tick.return_value.time_msc = raw
        self.api.symbol_info_tick.return_value.time = raw // 1000
        evidence, _, _ = self.profile()
        through, extra_unit = plan_position(evidence["market"], self.now, timedelta(hours=12),
                                           timedelta(minutes=2), timedelta(minutes=15))
        self.assertGreater(through, opening)
        self.assertEqual(extra_unit, 0)

    def test_weekend_exposure_is_rejected_and_holiday_reopening_is_covered(self):
        end_first = self.now + timedelta(hours=11)
        reopening = self.now + timedelta(hours=13)
        self.periods = [(self.start, end_first, "open"), (end_first, reopening, "weekend"), (reopening, self.end, "open")]
        with self.assertRaisesRegex(CalendarError, "weekend_exposure_not_covered"):
            self.profile()
        self.periods[1] = (end_first, reopening, "holiday")
        market, _, _ = self.profile()
        funded, extra = plan_position(market["market"], self.now, timedelta(hours=12),
                                      timedelta(minutes=2), timedelta(minutes=15))
        self.assertEqual(funded, reopening + timedelta(minutes=15))
        self.assertEqual(extra, 1)
        self.now = end_first
        with self.assertRaisesRegex(CalendarError, "entry_market_closed_holiday"):
            self.profile()

    def test_calendar_requires_no_gaps_and_explicit_swap_units(self):
        gapped = [(self.start, self.now, "open"), (self.now + timedelta(minutes=1), self.end, "open")]
        with self.assertRaisesRegex(CalendarError, "gap_overlap_or_invalid"):
            load_dated_calendar(calendar_payload(self.now, gapped), self.now, server=pilot.SERVER, symbol=pilot.SYMBOL)
        normal, triple = self.now + timedelta(hours=1), self.now + timedelta(hours=4)
        payload = calendar_payload(self.now, self.periods, [(normal, 1), (triple, 3)])
        market = load_dated_calendar(payload, self.now, server=pilot.SERVER, symbol=pilot.SYMBOL)
        self.assertEqual(dated_rollovers(market["rollovers_utc"], self.now, triple)["weighted_units"], 4)
        del payload["rollovers_utc"]
        with self.assertRaisesRegex(CalendarError, "rollovers_required"):
            load_dated_calendar(payload, self.now, server=pilot.SERVER, symbol=pilot.SYMBOL)

    def test_clock_jump_and_missing_authorization_block(self):
        wall, mono = Mock(return_value=1000.1), Mock(return_value=10)
        ref = dict(round_trip_seconds=0.1, estimated_epoch_at_receipt=1000, mono_at_receipt=10)
        clock = pilot.verified_utc(ref, wall=wall, monotonic=mono)
        self.assertAlmostEqual(clock().timestamp(), 1000.1)
        wall.return_value += 3600
        with self.assertRaisesRegex(Blocked, "diverge"):
            clock()
        with self.assertRaisesRegex(Blocked, "autorización"):
            pilot.run_local(NS(authorize_virtual_demo=False))
