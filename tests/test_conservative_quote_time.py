import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import MetaTrader5 as mt5
import config
import order_manager


class ConservativeQuoteTimeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 17, 22, 0, 0, tzinfo=timezone.utc)
        self.account = SimpleNamespace(
            trade_mode=mt5.ACCOUNT_TRADE_MODE_DEMO,
            login=52998984,
            server="ICMarketsSC-Demo",
            trade_allowed=True,
            trade_expert=True,
        )
        self.terminal = SimpleNamespace(connected=True, trade_allowed=True)
        self.expected_config = patch.multiple(
            order_manager,
            EXPECTED_ACCOUNT_LOGIN=52998984,
            EXPECTED_SERVER="ICMarketsSC-Demo",
        )
        self.expected_config.start()
        self.addCleanup(self.expected_config.stop)
        order_manager._conservative_last_tick_msc.clear()
        self.addCleanup(order_manager._conservative_last_tick_msc.clear)

    def make_tick(self, *, offset_hours=2, age_seconds=1.0, bid=1.10000, ask=1.10008):
        timestamp = self.now.timestamp() + offset_hours * 3600 - age_seconds
        time_msc = round(timestamp * 1000)
        return SimpleNamespace(
            time_msc=time_msc,
            time=time_msc // 1000,
            bid=bid,
            ask=ask,
        )

    def validate(self, tick=None, *, account=None):
        return order_manager._validate_conservative_quote_freshness(
            "EURUSD",
            tick or self.make_tick(),
            self.account if account is None else account,
            self.terminal,
            now_utc=self.now,
        )

    def test_recent_tick_with_verified_two_hour_offset_is_accepted_raw_preserved(self):
        tick = self.make_tick(offset_hours=2, age_seconds=1.25)
        result = self.validate(tick)
        self.assertEqual(result["offset_hours"], 2)
        self.assertEqual(result["raw_time_msc"], tick.time_msc)
        self.assertAlmostEqual(result["age_seconds"], 1.25, places=3)
        self.assertAlmostEqual(
            result["effective_utc_epoch"], tick.time_msc / 1000.0 - 7200, places=3
        )

    def test_recent_zero_offset_tick_is_accepted_without_server_adjustment(self):
        tick = self.make_tick(offset_hours=0, age_seconds=2)
        result = self.validate(tick)
        self.assertEqual(result["offset_hours"], 0)
        self.assertEqual(result["raw_time_msc"], tick.time_msc)

    def test_old_tick_with_two_hour_offset_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "antigua o en el futuro"):
            self.validate(self.make_tick(offset_hours=2, age_seconds=61))

    def test_incompatible_future_timestamp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "calibrar"):
            self.validate(self.make_tick(offset_hours=2, age_seconds=-10))

    def test_unjustified_one_hour_offset_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "calibrar"):
            self.validate(self.make_tick(offset_hours=1, age_seconds=1))

    def test_non_icmarkets_server_keeps_zero_offset_but_rejects_nonzero_offset(self):
        account = SimpleNamespace(**{**self.account.__dict__, "server": "Other-Demo"})
        with patch.object(order_manager, "EXPECTED_SERVER", "Other-Demo"):
            order_manager._conservative_last_tick_msc.clear()
            accepted = self.validate(self.make_tick(offset_hours=0), account=account)
            self.assertEqual(accepted["offset_hours"], 0)
            order_manager._conservative_last_tick_msc.clear()
            with self.assertRaisesRegex(ValueError, "calibrar"):
                self.validate(self.make_tick(offset_hours=2), account=account)

    def test_server_not_matching_authorized_server_is_rejected(self):
        account = SimpleNamespace(**{**self.account.__dict__, "server": "Other-Demo"})
        with self.assertRaisesRegex(ValueError, "identidad DEMO"):
            self.validate(account=account)

    def test_login_not_matching_authorized_account_is_rejected(self):
        account = SimpleNamespace(**{**self.account.__dict__, "login": 11111111})
        with self.assertRaisesRegex(ValueError, "identidad DEMO"):
            self.validate(account=account)

    def test_non_demo_account_is_rejected(self):
        account = SimpleNamespace(**{
            **self.account.__dict__,
            "trade_mode": mt5.ACCOUNT_TRADE_MODE_REAL,
        })
        with self.assertRaisesRegex(ValueError, "cuenta DEMO"):
            self.validate(account=account)

    def test_repeated_timestamp_without_progress_is_rejected(self):
        tick = self.make_tick()
        self.validate(tick)
        with self.assertRaisesRegex(ValueError, "no avanzó"):
            self.validate(tick)

    def test_invalid_bid_ask_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "calibrar"):
            self.validate(self.make_tick(bid=1.10010, ask=1.10000))

    def test_tick_time_and_time_msc_disagreement_is_rejected(self):
        tick = self.make_tick()
        tick.time -= 10
        with self.assertRaisesRegex(ValueError, "calibrar"):
            self.validate(tick)

    def test_non_integer_source_timestamp_is_not_truncated(self):
        tick = self.make_tick()
        tick.time_msc += 0.5
        with self.assertRaisesRegex(ValueError, "calibrar"):
            self.validate(tick)

    def test_missing_or_failed_calibration_is_rejected(self):
        with patch.object(order_manager, "calibrate_live_tick_timestamp", return_value=None):
            with self.assertRaisesRegex(ValueError, "calibrar"):
                self.validate()

    def test_signals_mode_with_protection_disabled_never_sends_or_calibrates(self):
        with patch.object(order_manager, "TRADING_MODE", "signals"), patch.object(
            order_manager, "ENABLE_CONSERVATIVE_RISK", False
        ), patch.object(order_manager, "get_pending_orders", return_value={}), patch.object(
            order_manager.mt5, "order_send"
        ) as order_send, patch.object(order_manager, "calibrate_live_tick_timestamp") as calibrate:
            outcome = order_manager.send_order("EURUSD", "BUY", 1.0950, 1.1150)
        self.assertNotEqual(outcome.status, "filled")
        order_send.assert_not_called()
        calibrate.assert_not_called()

    def test_repository_safety_flags_remain_disabled(self):
        self.assertEqual(config.TRADING_MODE, "signals")
        self.assertFalse(config.ALLOW_REAL_TRADING)
        self.assertFalse(config.ENABLE_CONSERVATIVE_RISK)


if __name__ == "__main__":
    unittest.main()
