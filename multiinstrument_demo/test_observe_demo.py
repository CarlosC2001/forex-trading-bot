import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from observe_demo import SYMBOLS, append_observation, collect


class ObserveTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
        self.identity = {"EXPECTED_ACCOUNT_LOGIN": 123, "BOT_MAGIC": 55}
        self.account = SimpleNamespace(login=123, server="ICMarketsSC-Demo", currency="USD", trade_mode=0,
                                       balance=1000, equity=999, margin=0, margin_free=999)
        self.api = SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0, TIMEFRAME_M15=15,
            account_info=lambda: self.account, terminal_info=lambda: SimpleNamespace(connected=True),
            positions_get=lambda: (), orders_get=lambda: (), history_deals_get=lambda a, b: (),
            symbol_info_tick=lambda s: None, copy_rates_from_pos=lambda *args: None)

    def test_snapshot_is_read_only_and_never_certifies_daily_pl(self):
        snapshot = collect(self.api, self.identity, self.now)
        self.assertEqual(set(snapshot["symbols"]), set(SYMBOLS))
        self.assertEqual(snapshot["daily_pl"]["status"], "blocked_unverified_history_coverage")
        self.assertFalse(snapshot["entries_authorized"])

    def test_wrong_account_and_missing_history_fail(self):
        self.account.login = 999
        with self.assertRaisesRegex(ValueError, "account_changed"):
            collect(self.api, self.identity, self.now)
        self.account.login = 123
        self.api.history_deals_get = lambda a, b: None
        with self.assertRaisesRegex(ValueError, "history_unavailable"):
            collect(self.api, self.identity, self.now)

    def test_external_position_and_interruption_are_visible(self):
        self.api.positions_get = lambda: (SimpleNamespace(magic=999),)
        snapshot = collect(self.api, self.identity, self.now)
        self.assertEqual(snapshot["external_positions"], 1)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "observation.jsonl"
            previous = {"observed_utc": (self.now - timedelta(minutes=5)).isoformat(), "deals": {"4": "old"}}
            append_observation(path, snapshot, previous, 60)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(saved["interruption"])
            self.assertEqual(saved["history_discontinuity"]["previously_seen_missing"], ["4"])


if __name__ == "__main__": unittest.main()
