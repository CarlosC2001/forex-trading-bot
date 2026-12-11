import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import MetaTrader5 as mt5
import csv_storage

import order_manager
from config import account_state_namespace


def workspace_tempdir():
    return tempfile.TemporaryDirectory(
        prefix=".demo-trial-test-",
        dir=Path(__file__).resolve().parents[1],
    )


# Import the runtime modules without invoking their legacy CSV schema hook.
with patch.object(csv_storage, "ensure_csv_schema"):
    import trade_manager
    import main


class DemoTrialOrderTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_tempdir()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.state_file = str(base / "demo_test_state.json")
        self.pending_file = str(base / "pending.json")
        self.risk_state_file = str(base / "risk_state.json")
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
        self.patches = patch.multiple(
            order_manager,
            TRADING_MODE="demo",
            ALLOW_REAL_TRADING=False,
            EXPECTED_ACCOUNT_LOGIN=12345,
            EXPECTED_SERVER="Broker-Demo",
            ACCOUNT_STATE_NAMESPACE=account_state_namespace("Broker-Demo", 12345),
            DEMO_TEST_STATE_FILE=self.state_file,
            DEMO_TEST_MAX_OPEN_POSITIONS=1,
            PENDING_ORDERS_FILE=self.pending_file,
            RISK_STATE_FILE=self.risk_state_file,
            MAX_OPEN_POSITIONS=3,
            MAX_TOTAL_RISK_PCT=1.0,
            RISK_PER_TRADE_PCT=0.25,
        )
        self.patches.start()
        self.addCleanup(self.patches.stop)
        self.install_mt5_mocks()

    def install_mt5_mocks(self):
        self.mt5 = {
            "terminal_info": patch.object(order_manager.mt5, "terminal_info", return_value=self.terminal),
            "account_info": patch.object(order_manager.mt5, "account_info", return_value=self.account),
            "symbol_info": patch.object(order_manager.mt5, "symbol_info", return_value=self.info),
            "symbol_info_tick": patch.object(order_manager.mt5, "symbol_info_tick", return_value=self.tick),
            "symbol_select": patch.object(order_manager.mt5, "symbol_select", return_value=True),
            "positions_get": patch.object(order_manager.mt5, "positions_get", side_effect=[(), ()]),
            "orders_get": patch.object(order_manager.mt5, "orders_get", return_value=()),
            "last_error": patch.object(order_manager.mt5, "last_error", return_value=(0, "")),
            "order_calc_margin": patch.object(order_manager.mt5, "order_calc_margin", return_value=100.0),
            "order_check": patch.object(order_manager.mt5, "order_check", return_value=SimpleNamespace(retcode=0, comment="Done")),
            "order_send": patch.object(order_manager.mt5, "order_send", return_value=self.done_result()),
        }
        for name, patcher in self.mt5.items():
            self.mt5[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.helpers = [
            patch.object(order_manager, "_daily_loss_allowed", return_value=(True, "")),
            patch.object(order_manager, "_portfolio_risk", return_value=0.0),
            patch.object(order_manager, "calculate_volume", return_value=(0.25, 25.0, 25.0)),
            patch.object(order_manager, "get_filling_mode", return_value=mt5.ORDER_FILLING_FOK),
            patch.object(order_manager, "_find_position", return_value=(self.position, "")),
        ]
        for patcher in self.helpers:
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def done_result(code=None):
        return SimpleNamespace(
            retcode=mt5.TRADE_RETCODE_DONE if code is None else code,
            order=700,
            deal=800,
            volume=0.25,
            price=1.1002,
            comment="Done",
        )

    def test_first_entry_allowed_after_existing_positions_orders_checked_and_claimed_once(self):
        self.mt5["positions_get"].side_effect = [(self.position,)]
        position_blocked = order_manager.send_order("GBPUSD", "SELL", 1.1050, 1.0850)
        self.assertEqual(position_blocked.status, "rejected")
        self.assertFalse(order_manager.demo_test_entry_locked())
        self.mt5["order_send"].assert_not_called()

        self.mt5["positions_get"].side_effect = [(), ()]
        self.mt5["orders_get"].return_value = None
        query_blocked = order_manager.send_order("GBPUSD", "SELL", 1.1050, 1.0850)
        self.assertEqual(query_blocked.status, "rejected")
        self.assertFalse(order_manager.demo_test_entry_locked())

        self.mt5["positions_get"].side_effect = [(), ()]
        self.mt5["orders_get"].return_value = (
            SimpleNamespace(ticket=9, magic=0, symbol="GBPUSD"),
        )
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "rejected")
        self.mt5["order_send"].assert_not_called()
        self.assertFalse(order_manager.demo_test_entry_locked())

        self.mt5["orders_get"].return_value = ()
        self.mt5["positions_get"].side_effect = [(), ()]
        result = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(result.status, "filled")
        self.mt5["order_send"].assert_called_once()
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "filled_protected")
        self.assertEqual(state["attempt"], 1)
        self.assertEqual(state["order_ticket"], 700)
        self.assertEqual(state["deal_ticket"], 800)

    def test_second_entry_is_blocked_after_first_position_closes(self):
        self.mt5["positions_get"].side_effect = [(), ()]
        order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        order_manager.finalize_order("EURUSD", 700)
        blocked = order_manager.send_order("GBPUSD", "SELL", 1.1050, 1.0850)
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(self.mt5["order_send"].call_count, 1)

    def test_one_shot_lock_persists_across_module_reload(self):
        self.mt5["positions_get"].side_effect = [(), ()]
        order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        order_manager.finalize_order("EURUSD", 700)
        self.assertTrue(Path(f"{self.state_file}.claimed").exists())
        script = (
            "import sys, order_manager; "
            "order_manager.TRADING_MODE='demo'; "
            "order_manager.DEMO_TEST_STATE_FILE=sys.argv[1]; "
            "print(order_manager.send_order('EURUSD','BUY',1.095,1.115).status)"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script, self.state_file],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("blocked", completed.stdout)
        Path(self.state_file).write_text("{interrupted", encoding="utf-8")
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.mt5["order_send"].assert_called_once()

    def test_uncertain_entry_is_persisted_and_never_retried(self):
        self.mt5["positions_get"].side_effect = [(), ()]
        self.mt5["order_send"].return_value = None
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "uncertain")
        with patch.object(order_manager.mt5, "positions_get", return_value=()), patch.object(
            order_manager.mt5, "orders_get", return_value=()
        ), patch.object(order_manager.mt5, "history_deals_get", return_value=()), patch.object(
            order_manager.mt5, "history_orders_get", return_value=()
        ):
            reconciled = order_manager.reconcile_demo_test_state()
        self.assertEqual(reconciled["status"], "uncertain")
        blocked = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(blocked.status, "blocked")
        self.mt5["order_send"].assert_called_once()

    def test_fill_without_confirmed_stops_triggers_emergency_path(self):
        unprotected = SimpleNamespace(**{**self.position.__dict__, "sl": 0.0, "tp": 0.0})
        self.helpers[-1].stop()
        find_position = patch.object(order_manager, "_find_position", return_value=(unprotected, ""))
        repair = patch.object(order_manager, "_ensure_position_protection", return_value=unprotected)
        emergency = patch.object(
            order_manager, "_emergency_close_position",
            return_value=(SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE), "cierre confirmado"),
        )
        find_position.start()
        repair.start()
        emergency_mock = emergency.start()
        self.addCleanup(find_position.stop)
        self.addCleanup(repair.stop)
        self.addCleanup(emergency.stop)
        self.mt5["positions_get"].side_effect = [(), ()]
        outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertEqual(outcome.status, "uncertain")
        self.assertFalse(outcome.protection_confirmed)
        emergency_mock.assert_called_once_with(unprotected)

    def test_emergency_close_check_failure_is_recorded_without_retry(self):
        Path(f"{self.state_file}.claimed").write_text("claimed", encoding="utf-8")
        Path(self.state_file).write_text(json.dumps({
            "status": "filled_unprotected",
            "symbol": "EURUSD",
            "direction": "BUY",
            "position_ticket": 700,
            "emergency_close_attempted": False,
        }), encoding="utf-8")
        auth = patch.object(order_manager, "trading_authorized", return_value=True)
        positions = patch.object(order_manager.mt5, "positions_get", return_value=(self.position,))
        check = patch.object(order_manager.mt5, "order_check", return_value=SimpleNamespace(retcode=10016, comment="rejected"))
        send = patch.object(order_manager.mt5, "order_send")
        for patcher in (auth, positions, check):
            patcher.start()
            self.addCleanup(patcher.stop)
        send_mock = send.start()
        self.addCleanup(send.stop)
        result, message = order_manager._emergency_close_position(self.position)
        self.assertEqual(result.retcode, 10016)
        self.assertIn("rechazó", message)
        send_mock.assert_not_called()
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "emergency_close_check_rejected")
        self.assertTrue(state["emergency_close_attempted"])

class DemoTrialRecoveryAndShutdownTests(unittest.TestCase):
    def test_incomplete_position_recovery_blocks_entry_readiness(self):
        with workspace_tempdir() as directory:
            position = SimpleNamespace(
                ticket=901,
                identifier=901,
                symbol="EURUSD",
                magic=order_manager.BOT_MAGIC,
                type=mt5.POSITION_TYPE_BUY,
                price_open=1.1000,
                sl=0.0,
                tp=0.0,
                volume=0.1,
                time=1000,
                profit=0.0,
            )
            original = trade_manager.open_trades[:]
            trade_manager.open_trades.clear()
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), original))
            with patch.object(order_manager, "TRADING_MODE", "demo"), patch.object(
                order_manager.mt5, "positions_get", return_value=None
            ), patch.object(order_manager.mt5, "orders_get", return_value=()):
                self.assertFalse(order_manager.verify_demo_startup_state())
            with patch.object(trade_manager, "RISK_FILE", str(Path(directory) / "risk.json")), patch.object(
                order_manager, "PENDING_ORDERS_FILE", str(Path(directory) / "pending.json")
            ), patch.object(trade_manager, "load_initial_risks", return_value={}), patch.object(
                trade_manager.mt5, "positions_get", side_effect=[None, (position,)]
            ):
                self.assertFalse(trade_manager.restore_open_positions())
                ready = trade_manager.restore_open_positions()
            self.assertFalse(ready)
            self.assertEqual(len(trade_manager.open_trades), 1)
            self.assertEqual(trade_manager.open_trades[0]["initial_risk"], 0.0)

    def test_controlled_stop_keeps_supervisor_alive_until_close_is_recorded(self):
        original = trade_manager.open_trades[:]
        trade_manager.open_trades[:] = [{"position_ticket": 777, "pair": "EURUSD"}]
        self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), original))
        live = {"position": True, "state": {"status": "filled_protected"}, "ticks": 0}
        position = SimpleNamespace(ticket=777, magic=order_manager.BOT_MAGIC)
        supervisor_state = {"ticks": 0, "cancelled": False}

        class OneCycleAsyncio:
            CancelledError = asyncio.CancelledError
            calls = 0

            @classmethod
            async def sleep(cls, _seconds):
                cls.calls += 1
                if cls.calls == 2:
                    raise asyncio.CancelledError()

        trade = {"position_ticket": 777, "pair": "EURUSD", "initial_risk": 0.01}
        supervisor_calls = {"check": 0, "be": 0, "trailing": 0}
        with patch.object(main, "TRADING_MODE", "demo"), patch.object(
            main, "_ensure_mt5_connection", return_value=True
        ), patch.object(main, "open_trades", [trade]), patch.object(
            main.mt5, "positions_get", return_value=(position,)
        ), patch.object(main.mt5, "symbol_info_tick", return_value=SimpleNamespace(bid=1.1, ask=1.1002)), patch.object(
            main, "reconcile_demo_test_state", return_value=live["state"]
        ), patch.object(main, "check_trades", side_effect=lambda *args, **kwargs: supervisor_calls.__setitem__("check", supervisor_calls["check"] + 1)), patch.object(
            main, "check_break_even", side_effect=lambda *args, **kwargs: supervisor_calls.__setitem__("be", supervisor_calls["be"] + 1) or set()
        ), patch.object(main, "check_trailing_stop", side_effect=lambda *args, **kwargs: supervisor_calls.__setitem__("trailing", supervisor_calls["trailing"] + 1)), patch.object(
            main, "asyncio", OneCycleAsyncio
        ):
            coroutine = main.position_supervision_loop()
            with self.assertRaises(asyncio.CancelledError):
                coroutine.send(None)
        self.assertGreaterEqual(supervisor_calls["be"], 1)
        self.assertGreaterEqual(supervisor_calls["trailing"], 1)

        class FakeAsyncio:
            CancelledError = asyncio.CancelledError

            @staticmethod
            async def sleep(_seconds):
                # A running supervisor gets another scheduled turn at each await.
                supervisor_state["ticks"] += 1
                live["ticks"] += 1
                if live["ticks"] >= 3:
                    live["position"] = False
                    trade_manager.open_trades.clear()
                    live["state"] = {"status": "closed"}

        with patch.object(main, "TRADING_MODE", "demo"), patch.object(
            main, "_ensure_mt5_connection", return_value=True
        ), patch.object(
            main.mt5, "positions_get", side_effect=lambda: (position,) if live["position"] else ()
        ), patch.object(main.mt5, "orders_get", return_value=()), patch.object(
            main, "reconcile_demo_test_state", side_effect=lambda: live["state"]
        ), patch.object(main, "POSITION_POLL_SECONDS", 0.01), patch.object(main, "asyncio", FakeAsyncio):
            coroutine = main._wait_for_supervised_positions_to_close()
            with self.assertRaises(StopIteration):
                coroutine.send(None)
        self.assertGreaterEqual(supervisor_state["ticks"], 3)
        self.assertGreaterEqual(live["ticks"], 3)
        self.assertEqual(live["state"]["status"], "closed")
        self.assertFalse(supervisor_state["cancelled"])

    def test_closed_trade_is_written_and_persisted_in_demo_state(self):
        with workspace_tempdir() as directory:
            state_file = Path(directory) / "demo_test_state.json"
            Path(f"{state_file}.claimed").write_text("claimed", encoding="utf-8")
            state_file.write_text(json.dumps({
                "status": "filled_protected",
                "position_ticket": 888,
            }), encoding="utf-8")
            open_time = datetime.now(timezone.utc)
            trade = {
                "pair": "EURUSD", "position_ticket": 888, "signal": "BUY",
                "entry": 1.1, "sl_initial": 1.095, "tp_initial": 1.115,
                "sl": 1.095, "tp": 1.115, "last_sl": 1.095, "last_tp": 1.115,
                "initial_risk": 0.005, "open_time": open_time, "max_profit": 0.0,
                "max_profit_R": 0.0, "max_price": 1.1, "min_price": 1.1,
            }
            original = trade_manager.open_trades[:]
            trade_manager.open_trades[:] = [trade]
            self.addCleanup(lambda: trade_manager.open_trades.__setitem__(slice(None), original))
            deal = SimpleNamespace(time=int(datetime.now(timezone.utc).timestamp()), price=1.11, profit=20.0)
            with patch.object(order_manager, "DEMO_TEST_STATE_FILE", str(state_file)), patch.object(
                trade_manager, "TRADES_FILE", str(Path(directory) / "trades.csv")
            ), patch.object(trade_manager, "RISK_FILE", str(Path(directory) / "risk.json")), patch.object(
                trade_manager.mt5, "history_deals_get", return_value=(deal,)
            ), patch.object(trade_manager, "get_closed_position", return_value=deal), patch.object(
                trade_manager, "get_average_exit_price", return_value=1.11
            ), patch.object(trade_manager, "get_total_deal_profit", return_value=20.0), patch.object(
                trade_manager, "get_close_reason", return_value="TP"
            ):
                trade_manager.check_trades(positions_snapshot=(), ticks={})
            state = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "closed")
            self.assertEqual(state["final_profit"], 20.0)
            self.assertTrue((Path(directory) / "trades.csv").exists())

    def test_real_account_is_absolutely_blocked(self):
        with patch.multiple(order_manager, TRADING_MODE="real", ALLOW_REAL_TRADING=False), patch.object(
            order_manager.mt5, "order_send"
        ) as send:
            result = order_manager.send_order("EURUSD", "BUY", 1.095, 1.115)
        self.assertEqual(result.status, "rejected")
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
