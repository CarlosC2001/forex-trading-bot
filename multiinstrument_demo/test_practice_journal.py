import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from practice_journal import PracticeJournal


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    DEAL_TYPE_BUY = 0
    DEAL_TYPE_SELL = 1
    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1
    def __init__(self):
        self.account = SimpleNamespace(login=123, server="ICMarketsSC-Demo", currency="USD", trade_mode=0)
        self.positions = ()
        self.deals = ()
    def account_info(self): return self.account
    def terminal_info(self): return SimpleNamespace(connected=True)
    def positions_get(self, **kwargs): return self.positions
    def history_deals_get(self, **kwargs): return self.deals


class PracticeJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.api = FakeMT5()
        self.journal = PracticeJournal(self.temp.name, login=123)
        self.candle = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)

    def reserve(self):
        return self.journal.reserve(self.api, symbol="GBPUSD", candle=self.candle,
                                    direction="BUY", volume=.01, sl=1.29, tp=1.32)

    def fill(self, volume=.01):
        self.api.positions = (SimpleNamespace(ticket=20, identifier=21, symbol="GBPUSD", type=0,
                                               volume=volume, price_open=1.30, sl=1.29, tp=1.32),)
        self.api.deals = (SimpleNamespace(ticket=30, order=40, position_id=21, symbol="GBPUSD",
                                           entry=0, type=0, volume=volume, price=1.30),)

    def test_restart_fill_and_manual_close(self):
        key = self.reserve()
        self.journal.transition(self.api, key, "submission_started")
        self.fill()
        self.journal.confirm(self.api, key, order_ticket=40, deal_ticket=30, position=self.api.positions[0])
        restarted = PracticeJournal(self.temp.name, login=123)
        record = restarted.get(key)
        self.assertEqual(record["phase"], "confirmed")
        self.assertEqual(record["position_id"], 21)
        self.assertAlmostEqual(record["initial_risk"], .01)
        self.assertEqual(restarted.recover_position(self.api, key)["position_ticket"], 20)
        self.api.deals = ()
        with self.assertRaises(ValueError): restarted.recover_position(self.api, key)
        self.fill()
        self.api.positions = ()
        self.api.deals += (SimpleNamespace(ticket=31, order=41, position_id=21, symbol="GBPUSD",
                                          entry=1, type=1, volume=.01, price=1.31),)
        restarted.reconcile_close(self.api, key)
        self.assertEqual(restarted.get(key)["phase"], "closed_reconciled")

    def test_partial_and_protection(self):
        key = self.reserve(); self.journal.transition(self.api, key, "submission_started"); self.fill(.005)
        self.api.positions[0].sl = 0
        with self.assertRaises(ValueError):
            self.journal.confirm(self.api, key, order_ticket=40, deal_ticket=30, position=self.api.positions[0])
        self.api.positions[0].sl = 1.29
        self.assertTrue(self.journal.confirm(self.api, key, order_ticket=40, deal_ticket=30, position=self.api.positions[0])["partial"])

    def test_uncertain_is_not_released_by_empty_history_or_restart(self):
        key = self.reserve(); self.journal.transition(self.api, key, "submission_started")
        self.journal.transition(self.api, key, "uncertain")
        restarted = PracticeJournal(self.temp.name, login=123)
        with self.assertRaises(ValueError): restarted.reconcile_close(self.api, key)
        with self.assertRaises(ValueError): restarted.transition(self.api, key, "submission_started")
        with self.assertRaises(ValueError): self.reserve()
        self.assertEqual(restarted.get(key)["phase"], "uncertain")

    def test_duplicate_candle_and_account_isolation(self):
        key = self.reserve(); self.journal.reject_before_submission(self.api, key, "no submission")
        with self.assertRaises(sqlite3.IntegrityError): self.reserve()
        other = PracticeJournal(self.temp.name, login=456)
        self.assertNotEqual(other.path, self.journal.path)
        with self.assertRaises(PermissionError): other.reserve(self.api, symbol="GBPUSD", candle=self.candle, direction="BUY", volume=.01, sl=1.29, tp=1.32)

    def test_real_account_rejected(self):
        self.api.account.trade_mode = 2
        with self.assertRaises(PermissionError): self.reserve()


if __name__ == "__main__": unittest.main()
