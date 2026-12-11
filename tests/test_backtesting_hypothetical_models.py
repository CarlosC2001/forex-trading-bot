from __future__ import annotations

import unittest
from datetime import datetime, timezone

from backtesting.hypothetical_models import HypotheticalEURUSDModels


UTC = timezone.utc


class HypotheticalEURUSDModelTests(unittest.TestCase):
    def setUp(self):
        self.model = HypotheticalEURUSDModels()

    def test_profit_is_usd_quoted_and_directional(self):
        at = datetime(2026, 9, 8, 12, tzinfo=UTC)
        self.assertAlmostEqual(self.model.profit("EURUSD", "BUY", 0.1, 1.1000, 1.1010, at), 10.0)
        self.assertAlmostEqual(self.model.profit("EURUSD", "SELL", 0.1, 1.1010, 1.1000, at), 10.0)

    def test_margin_is_nonzero_one_percent_of_usd_notional(self):
        at = datetime(2026, 9, 8, 12, tzinfo=UTC)
        self.assertAlmostEqual(self.model.margin("EURUSD", "BUY", 0.1, 1.1000, at), 110.0)

    def test_swap_is_zero_before_the_declared_rollover(self):
        opened = datetime(2026, 9, 8, 20, 0, tzinfo=UTC)
        closed = datetime(2026, 9, 8, 20, 59, tzinfo=UTC)
        self.assertEqual(self.model.swap("EURUSD", "BUY", 0.01, opened, closed), 0.0)

    def test_one_weekday_rollover_charges_declared_long_and_short_rates(self):
        opened = datetime(2026, 9, 8, 20, 0, tzinfo=UTC)  # Tuesday
        closed = datetime(2026, 9, 8, 22, 0, tzinfo=UTC)
        self.assertAlmostEqual(self.model.swap("EURUSD", "BUY", 0.01, opened, closed), -0.08239)
        self.assertAlmostEqual(self.model.swap("EURUSD", "SELL", 0.01, opened, closed), 0.01521)

    def test_wednesday_rollover_uses_triple_multiplier(self):
        opened = datetime(2026, 9, 9, 20, 0, tzinfo=UTC)  # Wednesday
        closed = datetime(2026, 9, 9, 22, 0, tzinfo=UTC)
        self.assertAlmostEqual(self.model.swap("EURUSD", "BUY", 0.01, opened, closed), -0.24717)

    def test_rollovers_are_counted_only_when_position_crosses_them(self):
        opened = datetime(2026, 9, 8, 21, 0, tzinfo=UTC)
        closed = datetime(2026, 9, 9, 20, 59, tzinfo=UTC)
        self.assertEqual(self.model.swap("EURUSD", "BUY", 0.01, opened, closed), 0.0)


if __name__ == "__main__":
    unittest.main()
