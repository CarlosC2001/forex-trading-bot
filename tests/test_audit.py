import csv
import json
import math
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

import break_even
import csv_storage
import indicators
import main
import mt5_data
import order_manager
import position_manager
import strategy
import trade_manager
import trailing_stop
from config import PAIRS, STRATEGY_CONFIG


def workspace_tempdir():
    return tempfile.TemporaryDirectory(
        prefix=".audit-test-",
        dir=Path(__file__).resolve().parents[1],
    )


def signal_frame(direction="BUY", count=8):
    frame = pd.DataFrame(
        {
            "Open": [101.0] * count,
            "Close": [102.5] * count,
            "adx": [35.0] * count,
            "rsi": [62.0] * count,
            "ema20": [102.0] * count,
            "ema50": [100.0] * count,
            "macd": [1.5] * count,
            "macd_signal": [1.0] * count,
            "atr": [2.0] * count,
        },
        index=pd.date_range("2026-01-01", periods=count, freq="15min", tz="UTC"),
    )
    if direction == "SELL":
        frame["Open"] = 99.0
        frame["Close"] = 97.5
        frame["ema20"] = 98.0
        frame["ema50"] = 100.0
        frame["rsi"] = 38.0
        frame["macd"] = -1.0
        frame["macd_signal"] = -0.5
        frame.loc[frame.index[-3], "macd"] = -0.8
    else:
        frame.loc[frame.index[-3], "macd"] = 1.2
    # The open candle must not affect the decision.
    frame.loc[frame.index[-1], ["Open", "Close", "adx", "rsi", "ema20", "ema50", "macd", "macd_signal", "atr"]] = [
        500, 1, 0, 99, 900, 1, -100, 100, 0,
    ]
    return frame


class StrategyAndDataTests(unittest.TestCase):
    def test_all_five_symbols_can_evaluate_buy_sell_and_no_signal(self):
        for symbol in PAIRS:
            with self.subTest(symbol=symbol, side="BUY"):
                signal = strategy.generate_signal(signal_frame("BUY"), symbol)
                self.assertEqual(signal["signal"], "BUY")
                self.assertLess(signal["sl"], signal["entry"])
                self.assertGreater(signal["tp"], signal["entry"])
            with self.subTest(symbol=symbol, side="SELL"):
                signal = strategy.generate_signal(signal_frame("SELL"), symbol)
                self.assertEqual(signal["signal"], "SELL")
                self.assertGreater(signal["sl"], signal["entry"])
                self.assertLess(signal["tp"], signal["entry"])
            with self.subTest(symbol=symbol, side="none"):
                frame = signal_frame("BUY")
                frame.loc[frame.index[-2], "adx"] = STRATEGY_CONFIG[symbol]["ADX_MIN"] - 1
                self.assertIsNone(strategy.generate_signal(frame, symbol))

    def test_insufficient_nan_infinite_and_invalid_indicators_reject_cleanly(self):
        self.assertIsNone(strategy.generate_signal(signal_frame(count=3), "EURUSD"))
        for invalid in (np.nan, np.inf, -np.inf):
            frame = signal_frame("BUY")
            frame.loc[frame.index[-2], "atr"] = invalid
            self.assertIsNone(strategy.generate_signal(frame, "EURUSD"))
        frame = signal_frame("BUY")
        frame.loc[frame.index[-2], "rsi"] = 101
        self.assertIsNone(strategy.generate_signal(frame, "EURUSD"))

    def test_indicators_validate_ohlc_and_generate_finite_latest_values(self):
        close = 1.1 + np.linspace(0, 0.02, 80) + np.sin(np.arange(80) / 4) * 0.001
        frame = pd.DataFrame({
            "Open": close - 0.0002,
            "High": close + 0.001,
            "Low": close - 0.001,
            "Close": close,
        })
        result = indicators.add_indicators(frame)
        self.assertTrue(np.isfinite(result.iloc[-2][["ema20", "ema50", "rsi", "adx", "macd", "macd_signal", "atr"]].to_numpy(dtype=float)).all())
        frame.loc[5, "High"] = np.nan
        with self.assertRaises(ValueError):
            indicators.add_indicators(frame)

    def test_mt5_timeframe_conversion_and_utc_ohlc_data(self):
        current_epoch = int(datetime.now(timezone.utc).timestamp()) // 900 * 900
        fixed_now = datetime.fromtimestamp(current_epoch + 450, timezone.utc)
        offset_seconds = 2 * 3600
        epoch = current_epoch - 900 + offset_seconds
        rates = np.array([
            (epoch, 1.0, 1.2, 0.9, 1.1, 10, 2, 0),
            (epoch + 900, 1.1, 1.3, 1.0, 1.2, 12, 2, 0),
        ], dtype=[
            ("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
            ("close", "f8"), ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8"),
        ])
        info = SimpleNamespace(visible=True)
        tick = SimpleNamespace(time_msc=int((fixed_now.timestamp() + offset_seconds) * 1000))

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now if tz is None else fixed_now.astimezone(tz)

        with patch.object(mt5_data.mt5, "symbol_info", return_value=info), patch.object(
            mt5_data.mt5, "symbol_info_tick", return_value=tick
        ), patch.object(
            mt5_data.mt5, "account_info", return_value=SimpleNamespace(server="ICMarketsSC-Demo")
        ), patch.object(
            mt5_data.mt5, "copy_rates_from_pos", return_value=rates
        ) as copy_rates, patch.object(mt5_data, "datetime", FixedDateTime):
            frame = mt5_data.get_mt5_dataframe("EURUSD", "15m", 2)
        self.assertEqual(list(frame.columns[:4]), ["Open", "High", "Low", "Close"])
        self.assertEqual(str(frame.index.tz), "UTC")
        self.assertEqual(frame.index[-2], pd.Timestamp(current_epoch - 900, unit="s", tz="UTC"))
        copy_rates.assert_called_once_with("EURUSD", mt5.TIMEFRAME_M15, 0, 2)


class OrderValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_tempdir()
        self.addCleanup(self.temp.cleanup)
        self.pending_file = str(Path(self.temp.name) / "pending.json")
        self.risk_state_file = str(Path(self.temp.name) / "risk_state.json")
        self.info = SimpleNamespace(
            visible=True,
            trade_mode=mt5.SYMBOL_TRADE_MODE_FULL,
            trade_exemode=mt5.SYMBOL_TRADE_EXECUTION_MARKET,
            filling_mode=1,
            digits=4,
            point=0.0001,
            trade_tick_size=0.0001,
            trade_stops_level=1,
            trade_freeze_level=0,
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
        )
        self.tick = SimpleNamespace(bid=1.1000, ask=1.1002, time_msc=0)
        self.account = SimpleNamespace(
            trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO,
            login=12345,
            server="Broker-Demo",
            trade_allowed=True,
            trade_expert=True,
            equity=10000.0,
            margin_free=10000.0,
        )
        self.terminal = SimpleNamespace(connected=True, trade_allowed=True)
        self.position = SimpleNamespace(
            ticket=700,
            identifier=700,
            symbol="EURUSD",
            magic=order_manager.BOT_MAGIC,
            type=mt5.POSITION_TYPE_BUY,
            price_open=1.1002,
            sl=1.0950,
            tp=1.1150,
            volume=0.25,
            time=int(datetime.now(timezone.utc).timestamp()),
            profit=0.0,
        )
        self.patcher = patch.multiple(
            order_manager,
            TRADING_MODE="demo",
            EXPECTED_ACCOUNT_LOGIN=12345,
            EXPECTED_SERVER="Broker-Demo",
            PENDING_ORDERS_FILE=self.pending_file,
            RISK_STATE_FILE=self.risk_state_file,
            MAX_OPEN_POSITIONS=3,
            MAX_TOTAL_RISK_PCT=1.0,
            RISK_PER_TRADE_PCT=0.25,
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def install_mt5_mocks(self, *, result=None, position=None, position_responses=None):
        position = self.position if position is None else position
        position_responses = [(), (), (position,)] if position_responses is None else position_responses
        self.mocks = {
            "terminal_info": patch.object(order_manager.mt5, "terminal_info", return_value=self.terminal),
            "account_info": patch.object(order_manager.mt5, "account_info", return_value=self.account),
            "symbol_info": patch.object(order_manager.mt5, "symbol_info", return_value=self.info),
            "symbol_info_tick": patch.object(order_manager.mt5, "symbol_info_tick", return_value=self.tick),
            "symbol_select": patch.object(order_manager.mt5, "symbol_select", return_value=True),
            "positions_get": patch.object(order_manager.mt5, "positions_get", side_effect=position_responses),
            "order_calc_profit": patch.object(order_manager.mt5, "order_calc_profit", side_effect=lambda action, symbol, volume, entry, sl: -100.0 * volume),
            "order_calc_margin": patch.object(order_manager.mt5, "order_calc_margin", return_value=100.0),
            "history_deals_get": patch.object(order_manager.mt5, "history_deals_get", return_value=()),
            "order_check": patch.object(order_manager.mt5, "order_check", return_value=SimpleNamespace(retcode=0, comment="Done")),
            "order_send": patch.object(order_manager.mt5, "order_send", return_value=result),
        }
        patchers = self.mocks
        self.mocks = {}
        for name, mocker in patchers.items():
            self.mocks[name] = mocker.start()
            self.addCleanup(mocker.stop)

    def done_result(self, code=None):
        return SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_DONE if code is None else code,
            order=700,
            deal=800,
            volume=0.25,
            comment="Done",
        )

    def test_volume_and_stop_rounding_follow_symbol_rules(self):
        with patch.object(order_manager.mt5, "order_calc_profit", side_effect=lambda action, symbol, volume, entry, sl: -100.0 * volume):
            volume, loss, budget = order_manager.calculate_volume("EURUSD", "BUY", 1.1002, 1.0950, 10000, info=self.info)
        self.assertEqual(volume, 0.25)
        self.assertAlmostEqual(loss, 25.0)
        self.assertEqual(budget, 25.0)
        buy_sl, buy_tp = order_manager.validate_stops("EURUSD", "BUY", self.tick, 1.09503, 1.11501, self.info)
        self.assertEqual(buy_sl, 1.0950)
        self.assertEqual(buy_tp, 1.1151)
        sell_sl, sell_tp = order_manager.validate_stops("EURUSD", "SELL", self.tick, 1.10501, 1.08503, self.info)
        self.assertEqual(sell_sl, 1.1051)
        self.assertEqual(sell_tp, 1.0850)
        with patch.object(order_manager.mt5, "order_calc_profit", side_effect=lambda action, symbol, volume, entry, sl: -100.0 * volume):
            with self.assertRaises(ValueError):
                order_manager.calculate_volume("EURUSD", "BUY", 1.1002, 1.0950, 10000, risk_percent=0.001, info=self.info)

    def test_filling_policy_uses_symbol_flags_and_execution_mode(self):
        self.assertEqual(order_manager.get_filling_mode("EURUSD", self.info), mt5.ORDER_FILLING_FOK)
        self.info.filling_mode = 2
        self.assertEqual(order_manager.get_filling_mode("EURUSD", self.info), mt5.ORDER_FILLING_IOC)
        self.info.filling_mode = 0
        with self.assertRaises(ValueError):
            order_manager.get_filling_mode("EURUSD", self.info)
        self.info.trade_exemode = mt5.SYMBOL_TRADE_EXECUTION_REQUEST
        self.assertEqual(order_manager.get_filling_mode("EURUSD", self.info), mt5.ORDER_FILLING_RETURN)

    def test_successful_fill_is_confirmed_and_recorded(self):
        self.install_mt5_mocks(result=self.done_result())
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "filled")
        self.assertEqual(outcome.position.ticket, 700)
        self.assertAlmostEqual(outcome.initial_risk, 0.0052)
        self.assertTrue(order_manager.has_pending_order("EURUSD"))
        order_manager.finalize_order("EURUSD", 700)
        self.assertFalse(order_manager.has_pending_order("EURUSD"))

    def test_partial_fill_is_not_treated_as_total_failure(self):
        partial_position = SimpleNamespace(**{**self.position.__dict__, "volume": 0.1})
        self.install_mt5_mocks(
            result=self.done_result(mt5.TRADE_RETCODE_DONE_PARTIAL),
            position=partial_position,
        )
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "partial")
        self.assertEqual(outcome.volume, 0.1)
        self.assertTrue(order_manager.has_pending_order("EURUSD"))

    def test_uncertain_result_is_locked_and_never_resent(self):
        self.install_mt5_mocks(result=None)
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertTrue(order_manager.has_pending_order("EURUSD"))
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.mocks["order_send"].assert_called_once()

    def test_definitive_trade_server_rejection_clears_pending_intent(self):
        rejected_result = SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_INVALID_STOPS,
            order=0,
            deal=0,
            comment="Invalid stops",
        )
        self.install_mt5_mocks(result=rejected_result, position_responses=[(), ()])
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "rejected")
        self.assertFalse(order_manager.has_pending_order("EURUSD"))

    def test_order_check_rejection_and_preexisting_position_prevent_send(self):
        self.install_mt5_mocks(result=self.done_result())
        self.mocks["order_check"].return_value = SimpleNamespace(retcode=10016, comment="Invalid stops")
        rejected = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(rejected.status, "rejected")
        self.mocks["order_send"].assert_not_called()

        self.mocks["order_send"].reset_mock()
        self.mocks["order_check"].return_value = SimpleNamespace(retcode=0, comment="Done")
        self.mocks["positions_get"].side_effect = None
        self.mocks["positions_get"].return_value = (self.position,)
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "rejected")
        self.mocks["order_send"].assert_not_called()

    def test_daily_loss_guard_persists_lock(self):
        account = SimpleNamespace(equity=10000.0)
        deal = SimpleNamespace(profit=-101.0, commission=0.0, swap=0.0)
        with patch.object(order_manager.mt5, "history_deals_get", return_value=(deal,)):
            allowed, reason = order_manager._daily_loss_allowed(account, ())
        self.assertFalse(allowed)
        self.assertIn("pérdida diaria", reason)
        self.assertTrue(Path(self.risk_state_file).exists())

    def test_real_mode_requires_separate_explicit_authorization(self):
        with patch.multiple(order_manager, TRADING_MODE="real", ALLOW_REAL_TRADING=False):
            with self.assertRaises(PermissionError):
                order_manager.trading_authorized()
        with patch.multiple(order_manager, TRADING_MODE="signals"):
            self.install_mt5_mocks(result=self.done_result())
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
            self.assertEqual(outcome.status, "rejected")
            self.mocks["order_send"].assert_not_called()


class PositionManagementTests(unittest.TestCase):
    def setUp(self):
        self.info = SimpleNamespace(digits=4, point=0.0001, trade_tick_size=0.0001, trade_stops_level=2, trade_freeze_level=0)

    def position(self, side):
        return SimpleNamespace(
            ticket=91,
            symbol="EURUSD",
            type=mt5.POSITION_TYPE_BUY if side == "BUY" else mt5.POSITION_TYPE_SELL,
            price_open=1.1000,
            sl=1.0900 if side == "BUY" else 1.1100,
            tp=1.1300 if side == "BUY" else 1.0700,
        )

    def test_break_even_moves_buy_and_sell_stops_in_correct_direction(self):
        for side, tick, expected in (
            ("BUY", SimpleNamespace(bid=1.1200, ask=1.1202), 1.1010),
            ("SELL", SimpleNamespace(bid=1.0798, ask=1.0800), 1.0990),
        ):
            pos = self.position(side)
            trade = {"position_ticket": pos.ticket, "pair": pos.symbol, "initial_risk": 0.01}
            with self.subTest(side=side), patch.object(position_manager.mt5, "symbol_info", return_value=self.info), patch.object(
                position_manager.mt5, "order_send", return_value=SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE)
            ) as send:
                moved = break_even.check_break_even([trade], [pos], {"EURUSD": tick})
                self.assertEqual(moved, {pos.ticket})
                self.assertEqual(send.call_args.args[0]["sl"], expected)

    def test_trailing_moves_buy_and_sell_and_obeys_minimum_distance(self):
        for side, tick, expected in (
            ("BUY", SimpleNamespace(bid=1.1300, ask=1.1302), 1.1220),
            ("SELL", SimpleNamespace(bid=1.0698, ask=1.0700), 1.0780),
        ):
            pos = self.position(side)
            trade = {"position_ticket": pos.ticket, "pair": pos.symbol, "initial_risk": 0.01}
            with self.subTest(side=side), patch.object(position_manager.mt5, "symbol_info", return_value=self.info), patch.object(
                position_manager.mt5, "order_send", return_value=SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE)
            ) as send:
                moved = trailing_stop.check_trailing_stop([trade], [pos], {"EURUSD": tick})
                self.assertEqual(moved, {pos.ticket})
                self.assertEqual(send.call_args.args[0]["sl"], expected)

        pos = self.position("BUY")
        trade = {"position_ticket": pos.ticket, "pair": pos.symbol, "initial_risk": 0.01}
        too_close = SimpleNamespace(bid=1.1010, ask=1.1012)
        with patch.object(position_manager.mt5, "symbol_info", return_value=self.info), patch.object(
            position_manager.mt5, "order_send"
        ) as send:
            self.assertFalse(position_manager.move_position_stop(pos, 1.1009, too_close))
            send.assert_not_called()


class PersistenceAndCsvTests(unittest.TestCase):
    def test_restore_keeps_original_risk_and_ignores_manual_positions(self):
        with workspace_tempdir() as directory:
            risk_file = str(Path(directory) / "risk.json")
            pending_file = str(Path(directory) / "pending.json")
            position = SimpleNamespace(
                ticket=501, identifier=501, symbol="EURUSD", magic=order_manager.BOT_MAGIC,
                type=mt5.POSITION_TYPE_BUY, price_open=1.1000, sl=1.1050, tp=1.1200,
                volume=0.1, time=1000, profit=0.0,
            )
            manual = SimpleNamespace(**{**position.__dict__, "ticket": 502, "magic": 0})
            Path(risk_file).write_text(json.dumps({"501": {"initial_risk": 0.01, "sl_initial": 1.0900, "tp_initial": 1.1200}}), encoding="utf-8")
            Path(pending_file).write_text("{}", encoding="utf-8")
            old_trades = trade_manager.open_trades[:]
            trade_manager.open_trades.clear()
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), old_trades))
            with patch.object(trade_manager, "RISK_FILE", risk_file), patch.object(
                trade_manager.mt5, "positions_get", return_value=(position, manual)
            ), patch.object(order_manager, "PENDING_ORDERS_FILE", pending_file):
                trade_manager.restore_open_positions()
            self.assertEqual(len(trade_manager.open_trades), 1)
            self.assertEqual(trade_manager.open_trades[0]["position_ticket"], 501)
            self.assertEqual(trade_manager.open_trades[0]["initial_risk"], 0.01)
            self.assertEqual(trade_manager.open_trades[0]["sl_initial"], 1.09)

    def test_restore_reconciles_uncertain_submitted_order_and_original_risk(self):
        with workspace_tempdir() as directory:
            risk_file = str(Path(directory) / "risk.json")
            pending_file = str(Path(directory) / "pending.json")
            position_time = int(datetime.now(timezone.utc).timestamp())
            position = SimpleNamespace(
                ticket=601, identifier=601, symbol="EURUSD", magic=order_manager.BOT_MAGIC,
                type=mt5.POSITION_TYPE_BUY, price_open=1.1000, sl=1.1050, tp=1.1200,
                volume=0.1, time=position_time, profit=0.0,
            )
            created_at = datetime.fromtimestamp(position_time - 1, tz=timezone.utc)
            Path(risk_file).write_text("{}", encoding="utf-8")
            Path(pending_file).write_text(json.dumps({
                "EURUSD": {
                    "direction": "BUY", "sl": 1.0900, "tp": 1.1200,
                    "requested_volume": 0.1, "created_at_utc": created_at.isoformat(),
                    "status": "submitted",
                },
            }), encoding="utf-8")
            old_trades = trade_manager.open_trades[:]
            trade_manager.open_trades.clear()
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), old_trades))
            with patch.object(trade_manager, "RISK_FILE", risk_file), patch.object(
                trade_manager.mt5, "positions_get", return_value=(position,)
            ), patch.object(order_manager, "PENDING_ORDERS_FILE", pending_file):
                trade_manager.restore_open_positions()
            self.assertEqual(len(trade_manager.open_trades), 1)
            recovered = trade_manager.open_trades[0]
            self.assertEqual(recovered["position_ticket"], 601)
            self.assertAlmostEqual(recovered["initial_risk"], 0.01)
            self.assertEqual(recovered["sl_initial"], 1.09)
            self.assertEqual(json.loads(Path(risk_file).read_text(encoding="utf-8"))["601"]["sl_initial"], 1.09)
            self.assertEqual(json.loads(Path(pending_file).read_text(encoding="utf-8")), {})

    def test_risk_persistence_csv_width_and_signal_duplicate_state(self):
        with workspace_tempdir() as directory:
            risk_file = str(Path(directory) / "risk.json")
            trades_file = str(Path(directory) / "trades.csv")
            signals_file = str(Path(directory) / "signals.csv")
            state_file = str(Path(directory) / "signal_state.json")
            trade = {
                "position_ticket": 9001, "pair": "EURUSD", "signal": "BUY",
                "entry": 1.1, "sl_initial": 1.09, "tp_initial": 1.12,
                "initial_risk": 0.01,
            }
            old_trades = trade_manager.open_trades[:]
            trade_manager.open_trades.clear()
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), old_trades))
            with patch.object(trade_manager, "RISK_FILE", risk_file), patch.object(trade_manager, "TRADES_FILE", trades_file):
                self.assertTrue(trade_manager.add_trade(trade))
                self.assertEqual(json.loads(Path(risk_file).read_text(encoding="utf-8"))["9001"]["initial_risk"], 0.01)
            with patch.object(main, "SIGNALS_FILE", signals_file), patch.object(main, "SIGNAL_STATE_FILE", state_file):
                main._ensure_csv_header()
                main.save_signal_status({"signal": "BUY", "entry": 1.1, "sl": 1.09, "tp": 1.12}, "EURUSD", "TEST")
                candle = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
                main.last_signal_time.clear()
                self.assertTrue(main._record_analyzed_candle("EURUSD", candle))
                self.assertFalse(main._record_analyzed_candle("EURUSD", candle))
                with open(signals_file, newline="", encoding="utf-8") as file:
                    rows = list(csv.reader(file))
                self.assertEqual(len(rows), 2)
                self.assertEqual(len(rows[0]), 20)
                self.assertTrue(all(len(row) == len(rows[0]) for row in rows))
                self.assertEqual(json.loads(Path(state_file).read_text(encoding="utf-8"))["EURUSD_15m"], candle.isoformat())

    def test_legacy_csv_migration_preserves_mixed_width_rows(self):
        with workspace_tempdir() as directory:
            path = Path(directory) / "legacy_signals.csv"
            rows = [
                ["2026-01-01", "10:00:00", "EURUSD", "BUY", "1.1", "1.09", "1.12", "70", "30", "60", "8"],
                ["2026-01-01", "10:15:00", "EURUSD", "SELL", "1.1", "1.11", "1.08", "75", "31", "40", "8", "1.1000"],
                ["2026-01-01", "10:30:00", "EURUSD", "BUY", "1.1", "1.09", "1.12", "70", "30", "60", "8", "1.10", "1.09", "0.1", "0.05", "0.01", "0.001", "0.0002", "SEÑAL", "extra-a", "extra-b"],
            ]
            with path.open("w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerows(rows)
            csv_storage.ensure_csv_schema(str(path), csv_storage.SIGNAL_COLUMNS)
            backup = Path(f"{path}.pre_migration.bak")
            self.assertTrue(backup.exists())
            with path.open(encoding="utf-8", newline="") as file:
                migrated = list(csv.reader(file))
            self.assertEqual(migrated[0], csv_storage.SIGNAL_COLUMNS)
            self.assertEqual(len(migrated), 4)
            self.assertTrue(all(len(row) == len(csv_storage.SIGNAL_COLUMNS) for row in migrated))
            self.assertEqual(migrated[1][:11], rows[0])
            self.assertEqual(json.loads(migrated[3][-1]), ["extra-a", "extra-b"])

    def test_closed_trade_csv_row_uses_header_width(self):
        with workspace_tempdir() as directory:
            trades_file = str(Path(directory) / "trades.csv")
            risk_file = str(Path(directory) / "risk.json")
            header = [
                "fecha_apertura", "fecha_cierre", "activo", "senal", "ticket", "entrada",
                "sl_inicial", "tp_inicial", "sl_final", "tp_final", "precio_cierre", "resultado",
                "motivo_cierre", "beneficio", "riesgo_1R", "R_obtenido", "max_profit", "max_profit_R",
                "max_price", "min_price", "confianza", "adx", "rsi", "score", "legacy_extra",
            ]
            with open(trades_file, "w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerow(header)
            trade = {
                "position_ticket": 902, "pair": "EURUSD", "signal": "BUY", "entry": 1.1,
                "initial_risk": 0.01, "sl_initial": 1.09, "tp_initial": 1.13,
                "last_sl": 1.105, "last_tp": 1.13, "open_time": datetime.now(timezone.utc),
                "max_profit": 3.0, "max_profit_R": 1.0, "max_price": 1.12, "min_price": 1.09,
                "confidence": 80, "adx": 30, "rsi": 60, "score": 8,
            }
            deal = SimpleNamespace(
                entry=mt5.DEAL_ENTRY_OUT, time=1000, volume=0.1, price=1.115,
                profit=1.5, commission=-0.2, swap=0.0, reason=mt5.DEAL_REASON_SL,
            )
            old_trades = trade_manager.open_trades[:]
            trade_manager.open_trades.clear()
            trade_manager.open_trades.append(trade)
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), old_trades))
            with patch.object(trade_manager, "TRADES_FILE", trades_file), patch.object(
                trade_manager, "RISK_FILE", risk_file
            ), patch.object(trade_manager.mt5, "history_deals_get", return_value=(deal,)):
                trade_manager.check_trades(None, None, (), {})
            with open(trades_file, newline="", encoding="utf-8") as file:
                rows = list(csv.reader(file))
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(len(row) == len(header) for row in rows))
            self.assertEqual(rows[1][2:5], ["EURUSD", "BUY", "902"])


if __name__ == "__main__":
    unittest.main()
