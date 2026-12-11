import json
import csv
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import MetaTrader5 as mt5
import pandas as pd
import config
import csv_storage
import multi_demo
import order_manager as om
import position_manager

with patch.object(csv_storage, "ensure_csv_schema"):
    import main
    import trade_manager


class MultiDemoTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix=".offline-test-", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = datetime.now(timezone.utc)
        self.candle = multi_demo.latest_closed_m15(self.now)
        self.opened = []
        self.entry_deals = {}
        self.day_deals = ()
        self.orders = ()
        namespace = config.account_state_namespace(multi_demo.SERVER, 333)
        self.account = SimpleNamespace(
            login=333, server=multi_demo.SERVER, trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO,
            currency="USD", trade_allowed=True, trade_expert=True, equity=1000.0,
            margin_free=1000.0, margin_mode=mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING,
        )
        self.terminal = SimpleNamespace(connected=True, trade_allowed=True, tradeapi_disabled=False)
        self.profiles = {
            sym: dict(analyze=True, entries=True, duration_hours=None, calendar=self.calendar(sym),
                      swap_snapshot={"source": "mock", "as_of_utc": self.now - timedelta(minutes=1),
                                     "valid_until_utc": self.now + timedelta(hours=23),
                                     "mode": mt5.SYMBOL_SWAP_MODE_POINTS,
                                     "triple_day": 3, "BUY": -1.0, "SELL": 1.0})
            for sym in config.PAIRS
        }
        self.change(config, ENABLE_MULTI_DEMO=True, TRADING_MODE="demo", ALLOW_REAL_TRADING=False,
                    ENABLE_CONSERVATIVE_RISK=True, ENABLE_DEMO_TIME_LIMIT=False, EXPECTED_ACCOUNT_LOGIN=333,
                    PREVIOUS_DEMO_ACCOUNT_LOGIN=222, ACCOUNT_STATE_NAMESPACE=namespace,
                    MULTI_DEMO_AUTHORIZED_NAMESPACE=namespace, MULTI_DEMO_CLOCK=lambda: self.now,
                    MULTI_DEMO_ENTRY_GATE=lambda **kwargs: None,
                    MULTI_DEMO_DEAL_CLOCK=self.deal_clock_evidence(),
                    MULTI_DEMO_SYMBOLS=self.profiles, MULTI_DEMO_JOURNAL=self.root / "entry.sqlite3")
        self.paths = {
            key: str(self.root / (key + ".json")) for key in (
                "CONSERVATIVE_RISK_STATE_FILE", "DEMO_TEST_STATE_FILE", "PENDING_ORDERS_FILE",
                "POSITION_RISK_STATE_FILE", "RISK_STATE_FILE")
        }
        self.costs = {sym: self.cost_data() for sym in config.PAIRS}
        self.change(om, ENABLE_MULTI_DEMO=True, TRADING_MODE="demo", ENABLE_CONSERVATIVE_RISK=True,
                    ENABLE_DEMO_TIME_LIMIT=False, ALLOW_REAL_TRADING=False,
                    ACCOUNT_STATE_NAMESPACE=namespace, EXPECTED_ACCOUNT_LOGIN=333,
                    EXPECTED_SERVER=multi_demo.SERVER, BOT_MAGIC=123467,
                    CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS=dict.fromkeys(config.PAIRS, 5.0),
                    CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS=dict.fromkeys(config.PAIRS, 5.0),
                    CONSERVATIVE_RISK_EXECUTION_COSTS=self.costs, _conservative_last_tick_msc={},
                    **self.paths)
        self.change(trade_manager, ENABLE_MULTI_DEMO=True, ENABLE_CONSERVATIVE_RISK=True,
                    BOT_MAGIC=om.BOT_MAGIC, RISK_FILE=self.paths["POSITION_RISK_STATE_FILE"],
                    TRADES_FILE=self.root / "trades.csv", open_trades=[])
        self.change(position_manager, ENABLE_MULTI_DEMO=True)
        self.prices = {
            "EURUSD": (1.1, 0.00001, 5, 100000, 1.0, "USD"),
            "GBPUSD": (1.31, 0.00001, 5, 100000, 1.0, "USD"),
            "USDJPY": (157.0, 0.001, 3, 100000, 1 / 157, "JPY"),
            "XAUUSD": (3600.0, 0.01, 2, 100, 1.0, "USD"),
            "BTCUSD": (90000.0, 0.01, 2, 1, 1.0, "USD"),
        }
        self.infos = {sym: self.make_info(sym) for sym in config.PAIRS}
        raw = self.raw(self.now)
        self.ticks = {
            sym: SimpleNamespace(bid=vals[0], ask=vals[0] + vals[1],
                                 time=raw // 1000, time_msc=raw)
            for sym, vals in self.prices.items()
        }
        self.calc_profit = self.mock_mt5("order_calc_profit", side_effect=self.profit)
        self.margin = self.mock_mt5("order_calc_margin", side_effect=lambda _, s, v, p: v * 100)
        self.mock_mt5("terminal_info", return_value=self.terminal)
        self.mock_mt5("account_info", return_value=self.account)
        self.mock_mt5("positions_get", side_effect=self.positions)
        self.mock_mt5("orders_get", side_effect=lambda: self.orders)
        self.mock_mt5("symbol_info", side_effect=self.infos.get)
        self.tick = self.mock_mt5("symbol_info_tick", side_effect=self.ticks.get)
        self.history = self.mock_mt5("history_deals_get", side_effect=self.history_deals)
        self.check = self.mock_mt5("order_check", return_value=SimpleNamespace(retcode=0))
        self.send = self.mock_mt5("order_send", side_effect=self.fill)
        self.select = self.mock_mt5("symbol_select", side_effect=AssertionError("symbol_select"))
        self.mock_mt5("initialize", side_effect=AssertionError("initialize"))
        self.mock_mt5("login", side_effect=AssertionError("login"))
        self.mock_mt5("shutdown", side_effect=AssertionError("shutdown"))
        self.mock_mt5("last_error", return_value=(0, "mock"))
        self.guard = multi_demo.run_guard()
        self.guard.__enter__()
        self.addCleanup(self.guard.__exit__, None, None, None)

    def change(self, module, **values):
        patcher = patch.multiple(module, **values)
        patcher.start()
        self.addCleanup(patcher.stop)

    def deal_clock_evidence(self):
        """Complete mock proof, separate from the production profile."""
        start = self.now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        end = start + timedelta(days=3)
        return {
            "version": 1, "server": multi_demo.SERVER,
            "authorized_namespace": config.account_state_namespace(multi_demo.SERVER, 333),
            "verified_at_utc": (self.now - timedelta(minutes=1)).isoformat(),
            "expires_at_utc": (self.now + timedelta(hours=23)).isoformat(),
            "utc_reference": {"source": "NTP:mock", "observed_at_utc":
                              (self.now - timedelta(minutes=1)).isoformat(), "round_trip_seconds": 0.1},
            "segments": [{"valid_from_utc": start.isoformat(), "valid_until_utc": end.isoformat(),
                          "query_offset_hours": 2, "deal_offset_hours": 2,
                          "query_source": "mock bounded historical query",
                          "deal_source": "mock UTC-bound opening deal"}],
        }

    def mock_mt5(self, name, **options):
        patcher = patch.object(mt5, name, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def calendar(self, symbol):
        begin, end = self.now - timedelta(days=1), self.now + timedelta(hours=24)
        return dict(server=multi_demo.SERVER, symbol=symbol, source="mock dated market evidence",
                    verified_at_utc=self.now - timedelta(minutes=1), valid_from_utc=begin,
                    valid_until_utc=end, periods_utc=[[begin, end, "open"]], rollovers_utc=[])

    def cost_data(self):
        return dict(currency="USD", commission_entry_per_lot=0.0, commission_exit_per_lot=0.0,
                    fee_entry_per_lot=0.0, fee_exit_per_lot=0.0,
                    execution_cost_source="mock", execution_cost_as_of_utc=self.now.isoformat(),
                    swap_currency="USD", swap_reserve_by_direction={"BUY": 6.0, "SELL": 6.0},
                    swap_worst_case_debit_per_rollover_by_direction={"BUY": 2.0, "SELL": 2.0},
                    swap_rollovers_covered=1, swap_rollover_units_covered=3, swap_horizon_hours=6,
                    swap_triple_rollover_included=True, swap_rollover_timezone="America/New_York",
                    swap_rollover_hour=17, swap_rollover_minute=0, swap_rollover_weekdays=(0, 1, 2, 3, 4),
                    swap_triple_rollover_weekday=2, swap_reserve_source="mock",
                    swap_reserve_as_of_utc=self.now.isoformat())

    def make_info(self, symbol):
        _, point, digits, contract, convert, profit = self.prices[symbol]
        return SimpleNamespace(
            name=symbol, visible=True, select=True, order_mode=49, trade_mode=mt5.SYMBOL_TRADE_MODE_FULL,
            trade_exemode=mt5.SYMBOL_TRADE_EXECUTION_MARKET, filling_mode=1,
            point=point, digits=digits, trade_tick_size=point,
            trade_tick_value_loss=point * contract * convert, trade_tick_value_profit=point * contract * convert,
            trade_contract_size=contract, currency_base=symbol[:3], currency_profit=profit,
            currency_margin=symbol[:3] if symbol != "BTCUSD" else "USD",
            trade_stops_level=2, trade_freeze_level=0, volume_min=0.01, volume_step=0.01,
            volume_max=100.0, volume_limit=0.0, swap_mode=mt5.SYMBOL_SWAP_MODE_POINTS,
            swap_rollover3days=3, swap_long=-1.0, swap_short=1.0,
        )

    def raw(self, utc):
        return int((utc + timedelta(hours=2)).timestamp() * 1000)

    def profit(self, action, symbol, volume, opened, closed):
        _, _, _, contract, convert, _ = self.prices[symbol]
        return (closed - opened) * (1 if action == mt5.ORDER_TYPE_BUY else -1) * volume * contract * convert

    def history_deals(self, *windows, position=None):
        if position is not None:
            return self.entry_deals.get(position, ())
        if not windows:
            return self.day_deals
        left, right = windows
        return tuple(deal for deal in self.day_deals
                     if left <= datetime.fromtimestamp(deal.time_msc / 1000, timezone.utc) <= right)

    def positions(self, *, symbol=None, ticket=None):
        return tuple(p for p in self.opened if (symbol is None or p.symbol == symbol)
                     and (ticket is None or p.ticket == ticket))

    def fill(self, request, *, partial=False):
        if request["action"] == mt5.TRADE_ACTION_SLTP:
            for position in self.opened:
                if position.ticket == request["position"]:
                    position.sl = request["sl"]
                    position.tp = request["tp"]
            return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE)
        order, position = 500 + self.send.call_count, 700 + self.send.call_count
        volume = request["volume"] / 2 if partial else request["volume"]
        item = SimpleNamespace(ticket=position, identifier=position, symbol=request["symbol"],
                               price_open=request["price"], volume=volume, type=request["type"],
                               magic=request["magic"], sl=request["sl"], tp=request["tp"],
                               swap=0.0, profit=0.0, time=self.raw(self.now) // 1000)
        self.opened.append(item)
        self.entry_deals[position] = (SimpleNamespace(
            ticket=position + 200, order=order, position_id=position, entry=mt5.DEAL_ENTRY_IN,
            type=item.type, symbol=item.symbol, magic=item.magic, volume=volume,
            time=self.raw(self.now) // 1000, time_msc=self.raw(self.now),
        ),)
        return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE_PARTIAL if partial else mt5.TRADE_RETCODE_DONE,
                               order=order, position=position, deal=position + 200,
                               price=item.price_open, volume=volume)

    def submit(self, symbol="GBPUSD", direction="BUY", points=100):
        bid, point, digits, *_ = self.prices[symbol]
        sign = 1 if direction == "BUY" else -1
        return om.send_order(symbol, direction, round(bid - sign * points * point, digits),
                             round(bid + sign * points * point * 2, digits), candle_utc=self.candle)

    def register(self, result):
        p = result.position
        self.assertIsNotNone(p)
        trade_manager.open_trades.append({
            "position_ticket": p.ticket, "pair": p.symbol, "initial_risk": result.initial_risk,
            "signal": "BUY" if p.type == mt5.POSITION_TYPE_BUY else "SELL", "entry": p.price_open,
            "sl_initial": p.sl, "tp_initial": p.tp, "conservative_risk": result.conservative_risk,
        })
        self.assertTrue(trade_manager.save_initial_risks())
        om.finalize_order(p.symbol, p.ticket)

    def test_three_fills_one_portfolio_and_fourth_rejected(self):
        for sym, side in (("GBPUSD", "BUY"), ("USDJPY", "SELL"), ("XAUUSD", "BUY")):
            with self.subTest(symbol=sym):
                result = self.submit(sym, side)
                self.assertEqual(result.status, "filled", result.message)
                self.assertLessEqual(result.conservative_risk["post_fill"]["risk_estimate_money"], 2.50)
                self.register(result)
        self.assertIn("MAX_OPEN_POSITIONS", self.submit("BTCUSD").message)
        self.assertEqual(self.send.call_count, 3)
        self.assertFalse(Path(self.paths["DEMO_TEST_STATE_FILE"]).exists())

    def test_eurusd_and_btc_follow_common_manager_with_mock_terms(self):
        for sym in ("EURUSD", "BTCUSD"):
            result = self.submit(sym, "SELL")
            self.assertEqual(result.status, "filled", result.message)
            self.register(result)
        self.select.assert_not_called()
        self.assertEqual(self.send.call_count, 2)

    def test_minimum_lot_rejected_without_rounding_up(self):
        self.account.equity = 100.0
        outcome = self.submit()
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("minimum", outcome.message)
        self.send.assert_not_called()

    def test_native_margin_and_side_dependent_conversion(self):
        self.margin.side_effect = None
        self.margin.return_value = 5000.0
        outcome = self.submit("USDJPY", "SELL")
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("margin", outcome.message)
        self.assertTrue(any(call.args[0:2] == (mt5.ORDER_TYPE_SELL, "USDJPY")
                            for call in self.calc_profit.call_args_list))
        self.send.assert_not_called()

    def test_spread_and_stops_precede_any_submission(self):
        self.ticks["GBPUSD"].ask += 1
        self.assertIn("Spread", self.submit().message)
        self.ticks["GBPUSD"].ask = 1.31001
        self.assertIn("SL", self.submit(points=0).message)
        self.send.assert_not_called()

    def test_missing_symbol_cost_does_not_stop_other_symbol(self):
        self.costs["GBPUSD"].pop("fee_entry_per_lot")
        self.assertIn("fee", self.submit().message)
        self.assertFalse(om.conservative_risk_locked())
        self.assertEqual(self.submit("USDJPY").status, "filled")

    def test_unselected_btc_never_alters_market_watch(self):
        self.infos["BTCUSD"].visible = False
        self.assertEqual(self.submit("BTCUSD").status, "rejected")
        self.select.assert_not_called()
        self.send.assert_not_called()

    def test_unattested_btc_currency_swap_and_old_swap(self):
        self.infos["BTCUSD"].swap_mode = 5
        self.profiles["BTCUSD"]["swap_snapshot"]["mode"] = 5
        self.assertIn("divisa", self.submit("BTCUSD").message)
        self.profiles["GBPUSD"]["swap_snapshot"]["as_of_utc"] = self.now - timedelta(days=2)
        self.assertIn("vigencia", self.submit().message)
        self.send.assert_not_called()

    def test_triple_rollover_and_partial_close_buffer_coverage(self):
        cal = self.profiles["GBPUSD"]["calendar"]
        begin, end = cal["valid_from_utc"], cal["valid_until_utc"]
        cal["rollovers_utc"] = [[self.now + timedelta(hours=1), 3]]
        then = self.now + timedelta(hours=6)
        cal["periods_utc"] = [[begin, then, "open"], [then, then + timedelta(minutes=10), "daily_break"],
                              [then + timedelta(minutes=10), end, "open"]]
        self.assertIn("rollovers", self.submit().message)
        self.send.assert_not_called()

    def test_own_calendar_and_weekend(self):
        self.profiles["GBPUSD"]["calendar"] = self.calendar("EURUSD")
        self.assertIn("identity", self.submit().message)
        self.profiles["USDJPY"]["calendar"]["periods_utc"][0][2] = "weekend"
        self.assertIn("weekend", self.submit("USDJPY").message)
        self.send.assert_not_called()

    def test_symbol_settings_and_new_timed_exit_never_inherit_trial(self):
        self.profiles["GBPUSD"]["entries"] = False
        self.profiles["USDJPY"]["duration_hours"] = 12
        self.assertEqual(self.submit().status, "blocked")
        self.assertEqual(self.submit("USDJPY").status, "blocked")
        self.send.assert_not_called()

    def test_wrong_account_real_old_and_api_disabled(self):
        for bad in (mt5.ACCOUNT_TRADE_MODE_REAL, mt5.ACCOUNT_TRADE_MODE_DEMO):
            self.account.login = 222
            self.account.trade_mode = bad
            self.assertIn("identidad", self.submit().message)
        self.account.login = 333
        self.terminal.tradeapi_disabled = True
        self.assertIn("API", self.submit().message)
        self.send.assert_not_called()

    def test_signals_and_missing_separate_authorization(self):
        for values in ({"TRADING_MODE": "signals"},
                       {"MULTI_DEMO_AUTHORIZED_NAMESPACE": None}, {"ALLOW_REAL_TRADING": True}):
            with patch.multiple(config, **values):
                self.assertEqual(self.submit().status, "blocked")
        self.send.assert_not_called()
        self.check.assert_not_called()

    def test_stale_price_and_m15(self):
        self.candle -= timedelta(minutes=15)
        self.assertEqual(self.submit().status, "blocked")
        self.candle += timedelta(minutes=15)
        tick = self.ticks["GBPUSD"]
        tick.time_msc -= 120000
        tick.time = tick.time_msc // 1000
        self.assertEqual(self.submit().status, "rejected")
        self.send.assert_not_called()

    def test_unknown_deal_clock_blocks_daily_limit(self):
        with patch.object(config, "MULTI_DEMO_DEAL_CLOCK", None):
            self.assertIn("P/L diario", self.submit().message)
        self.send.assert_not_called()

    def test_daily_fee_and_utc_reset_without_deposits(self):
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        def deal(ticket, stamp, kind, profit, fee):
            return SimpleNamespace(ticket=ticket, time=self.raw(stamp) // 1000,
                                   time_msc=self.raw(stamp), type=kind,
                                   profit=profit, fee=fee, swap=0.0, commission=0.0)
        self.day_deals = (deal(1, midnight - timedelta(seconds=10), mt5.DEAL_TYPE_SELL, -90, 0),
                          deal(2, self.now, mt5.DEAL_TYPE_BALANCE, 200, 0),
                          deal(3, self.now, mt5.DEAL_TYPE_SELL, -9, -1.01))
        self.assertIn("pérdida diaria", self.submit().message)
        self.assertEqual(self.history.call_args.args[0], midnight + timedelta(hours=2))
        self.assertEqual(json.loads(Path(self.paths["RISK_STATE_FILE"]).read_text())["daily_loss_lock_date"],
                         midnight.date().isoformat())
        self.send.assert_not_called()

    def test_portfolio_cap_and_unknown_position(self):
        result = self.submit()
        self.register(result)
        p = self.opened[0]
        with patch.object(om, "_portfolio_risk", return_value=10.0):
            self.assertIn("MAX_TOTAL_RISK_PCT", self.submit("USDJPY").message)
        p.magic = 999
        self.assertIn("exposición ajena", self.submit("EURUSD").message)
        self.assertEqual(self.send.call_count, 1)

    def test_confirmed_partial_and_mixed_netting(self):
        self.account.margin_mode = mt5.ACCOUNT_MARGIN_MODE_RETAIL_NETTING
        self.send.side_effect = lambda request: self.fill(request, partial=True)
        result = self.submit()
        self.assertEqual(result.status, "partial", result.message)
        self.register(result)
        pos = self.opened[0]
        original = self.entry_deals[pos.identifier][0]
        self.entry_deals[pos.identifier] += (SimpleNamespace(**{**vars(original), "order": 888}),)
        self.assertFalse(om.verified_multi_position(pos))
        self.assertFalse(position_manager.move_position_stop(pos, 1.3095, self.ticks["GBPUSD"]))
        self.assertEqual(self.send.call_count, 1)

    def test_duplicate_survives_restart_and_does_not_restrict_other_candle_symbols(self):
        result = self.submit()
        self.register(result)
        self.opened.clear()
        # Simulate the prior position's verified close and removal from active-risk state.
        trade_manager.open_trades.clear()
        self.assertTrue(trade_manager.save_initial_risks())
        result2 = self.submit()
        self.assertEqual(result2.status, "blocked")
        self.guard.__exit__(None, None, None)
        with multi_demo.run_guard():
            self.assertEqual(self.submit().status, "blocked")
            self.assertEqual(self.submit("USDJPY").status, "filled")

    def test_ambiguous_attempt_persists_and_blocks_another_symbol(self):
        self.send.side_effect = TimeoutError("mock timeout")
        self.assertEqual(self.submit().status, "uncertain")
        self.assertTrue(multi_demo.unresolved_attempt())
        self.assertTrue(om.conservative_risk_locked())
        self.assertFalse(om.verify_demo_startup_state())
        self.assertEqual(self.submit("USDJPY").status, "blocked")
        self.assertEqual(self.send.call_count, 1)

    def test_definitive_rejection_does_not_allow_repeat_of_same_candle(self):
        self.send.side_effect = None
        self.send.return_value = SimpleNamespace(retcode=mt5.TRADE_RETCODE_INVALID)
        self.assertEqual(self.submit().status, "rejected")
        self.assertFalse(multi_demo.unresolved_attempt())
        self.assertEqual(self.submit().status, "blocked")
        self.assertEqual(self.send.call_count, 1)

    def test_monitor_exhaustion_blocks_entries_but_preserves_owned_supervision(self):
        result = self.submit()
        self.register(result)
        pos = self.opened[0]
        horizon = datetime.fromisoformat(result.conservative_risk["multi_demo"]["funded_until_utc"])
        self.assertFalse(om.monitor_swap_reserve(self.opened, horizon))
        self.assertTrue(om.conservative_risk_locked())
        self.assertTrue(om.verified_multi_position(pos))
        self.assertTrue(position_manager.move_position_stop(pos, 1.3095, self.ticks["GBPUSD"]))
        self.assertEqual(self.send.call_args.args[0]["action"], mt5.TRADE_ACTION_SLTP)
        self.assertEqual(self.send.call_count, 2)

    def test_restart_recovers_verified_position_without_legacy_trial_state(self):
        result = self.submit()
        self.register(result)
        trade_manager.open_trades.clear()
        self.assertTrue(trade_manager.restore_open_positions())
        self.assertEqual(trade_manager.open_trades[0]["position_ticket"], result.position.ticket)
        self.assertFalse(Path(self.paths["DEMO_TEST_STATE_FILE"]).exists())

    def test_restart_reconciles_broker_sl_close_and_fee(self):
        result = self.submit()
        self.register(result)
        pos = self.opened.pop()
        trade_manager.open_trades.clear()
        self.assertTrue(om.multi_unreconciled_closes(()))
        self.exit_deal(pos, pos.volume)
        self.assertTrue(trade_manager.restore_open_positions())
        trade_manager.check_trades(positions_snapshot=())
        self.assertFalse(om.multi_unreconciled_closes(()))
        self.assertFalse(trade_manager.open_trades)
        with trade_manager.TRADES_FILE.open(encoding="utf-8") as file:
            row, = list(csv.reader(file))
        self.assertEqual(row[1], self.now.strftime("%Y-%m-%d %H:%M:%S %z"))
        self.assertEqual(float(row[13]), -1.02)
        self.assertEqual(self.send.call_count, 1)

    def exit_deal(self, pos, volume):
        entry = self.entry_deals[pos.identifier][0]
        entry.price, entry.time = pos.price_open, entry.time_msc // 1000
        exit_deal = SimpleNamespace(
            **{**vars(entry), "ticket": 1001, "order": 600, "entry": mt5.DEAL_ENTRY_OUT,
               "type": mt5.DEAL_TYPE_SELL, "reason": mt5.DEAL_REASON_SL,
               "price": pos.sl, "volume": volume, "profit": -1.01,
               "commission": 0.0, "swap": 0.0, "fee": -0.01},
        )
        self.entry_deals[pos.identifier] += (exit_deal,)

    def test_continues_on_later_m15_after_confirmed_close(self):
        result = self.submit()
        self.register(result)
        pos = self.opened.pop()
        self.exit_deal(pos, pos.volume)
        trade_manager.check_trades(positions_snapshot=())
        self.assertFalse(om.multi_unreconciled_closes(()))
        self.assertEqual(self.submit().status, "blocked")
        self.now += timedelta(minutes=15)
        self.candle += timedelta(minutes=15)
        self.ticks["GBPUSD"].time_msc = self.raw(self.now)
        self.ticks["GBPUSD"].time = self.raw(self.now) // 1000
        with patch.object(multi_demo, "now_utc", return_value=self.now):
            result = self.submit()
        self.assertEqual(result.status, "filled", result.message)
        self.assertEqual(self.send.call_count, 2)

    def test_recovers_partial_exit_with_unmixed_remaining_exposure(self):
        result = self.submit()
        self.register(result)
        pos = self.opened[0]
        self.exit_deal(pos, pos.volume / 2)
        pos.volume /= 2
        trade_manager.open_trades.clear()
        self.assertTrue(trade_manager.restore_open_positions())
        self.assertTrue(om.verified_multi_position(pos))
        self.assertEqual(self.send.call_count, 1)

    def test_uncertain_stop_never_resent_and_reconciles_by_snapshot(self):
        result = self.submit()
        self.register(result)
        pos = self.opened[0]
        self.send.side_effect = TimeoutError("mock disconnected")
        target = 1.3095
        self.assertFalse(position_manager.move_position_stop(pos, target, self.ticks["GBPUSD"]))
        self.assertTrue(multi_demo.unresolved_on_disk())
        self.assertEqual(self.submit("USDJPY").status, "blocked")
        self.assertFalse(position_manager.move_position_stop(pos, target, self.ticks["GBPUSD"]))
        self.assertEqual(self.send.call_count, 2)
        pos.sl = target
        multi_demo.reconcile_stops(self.opened)
        self.assertFalse(multi_demo.unresolved_on_disk())

    def test_transition_conflict_blocks_entry_before_any_send(self):
        with patch.object(config, "MULTI_DEMO_ENTRY_GATE", side_effect=RuntimeError("old supervisor")):
            self.assertIn("old supervisor", self.submit().message)
        self.send.assert_not_called()

    def test_late_gate_finishes_reserved_candle_without_sending(self):
        def gate(*, entry, refresh):
            if not refresh:
                raise RuntimeError("manifest changed before send")
        with patch.object(config, "MULTI_DEMO_ENTRY_GATE", side_effect=gate):
            self.assertEqual(self.submit().status, "blocked")
        self.send.assert_not_called()
        self.assertFalse(multi_demo.unresolved_on_disk())
        self.assertEqual(self.submit().status, "blocked")
        self.assertEqual(self.submit("USDJPY").status, "filled")

    def test_cooldown_survives_manager_restart(self):
        result = self.submit("BTCUSD")
        self.register(result)
        self.guard.__exit__(None, None, None)
        with multi_demo.run_guard(), patch.multiple(main, ENABLE_MULTI_DEMO=True, TRADING_MODE="demo",
                                                    last_executed_signal={}):
            self.assertTrue(main.cooldown_activo("BTCUSD", "BUY", now=self.now)[0])
            self.assertFalse(main.cooldown_activo("BTCUSD", "SELL", now=self.now)[0])

    def test_clock_semantics_unknown_after_fill_leave_attempt_reserved(self):
        self.send.side_effect = self.fill_with_wrong_clock
        self.assertEqual(self.submit().status, "uncertain")
        self.assertTrue(multi_demo.unresolved_attempt())
        self.assertFalse(om.verified_multi_position(self.opened[0]))
        self.assertEqual(self.send.call_count, 1)

    def fill_with_wrong_clock(self, request):
        result = self.fill(request)
        self.entry_deals[result.position][0].time_msc += 3600 * 1000
        return result

    def test_runtime_guard_blocks_second_process(self):
        with self.assertRaises(PermissionError), multi_demo.run_guard():
            self.fail("guard")
        self.guard.__exit__(None, None, None)
        external = config.MULTI_DEMO_JOURNAL.with_suffix(".lock.sqlite3")
        with closing(sqlite3.connect(external)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError), multi_demo.run_guard():
                self.fail("guard")

    def test_m15_cycle_dispatches_all_five_with_same_closed_candle(self):
        with patch.object(main, "analyze_pair", new_callable=AsyncMock) as analyze:
            with self.assertRaises(StopIteration):
                main.analyze_cycle(self.now).send(None)
            self.assertEqual([c.args[0] for c in analyze.await_args_list], config.PAIRS)
            self.assertTrue(all(c.kwargs["candle_expected"] == self.candle for c in analyze.await_args_list))
            self.profiles["BTCUSD"]["analyze"] = False
            self.assertNotIn("BTCUSD", multi_demo.analysis_symbols())

    def test_signal_dispatch_and_position_record_through_common_entry_point(self):
        market = pd.DataFrame(index=pd.date_range(end=self.candle + timedelta(minutes=15), periods=101, freq="15min"))
        signal = {"signal": "BUY", "entry": 1.31001, "sl": 1.309, "tp": 1.312, "score": 5}
        with patch.multiple(main, TRADING_MODE="demo", ENABLE_MULTI_DEMO=True, winsound=None,
                            last_signal_time={}, last_executed_signal={},
                            SIGNAL_STATE_FILE=self.root / "signal_state.json", SIGNALS_FILE=self.root / "signals.csv"):
            with patch.object(main, "get_mt5_dataframe", return_value=market), patch.object(
                main, "add_indicators", side_effect=lambda frame: frame
            ), patch.object(main, "generate_signal", return_value=signal):
                with self.assertRaises(StopIteration):
                    main.analyze_pair("GBPUSD", candle_expected=self.candle).send(None)
                with self.assertRaises(StopIteration):
                    main.analyze_pair("GBPUSD", candle_expected=self.candle).send(None)
        self.assertEqual(self.send.call_count, 1)
        self.assertTrue(om.verified_multi_position(self.opened[0]))
        self.assertFalse(multi_demo.unresolved_attempt())

    def test_widened_broker_stop_cannot_understate_portfolio_risk(self):
        result = self.submit()
        self.register(result)
        result.position.sl -= 0.001
        self.assertIn("Exposición abierta desconocida", self.submit("USDJPY").message)
        self.assertEqual(self.send.call_count, 1)


if __name__ == "__main__":
    unittest.main()

