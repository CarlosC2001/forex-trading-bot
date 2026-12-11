from __future__ import annotations

import unittest

import pandas as pd

from backtesting.engine import BacktestConfig, ExecutionModels, SymbolSpec, run_backtest
from backtesting.signals import SignalCandidate


def _fixture(config: BacktestConfig):
    start = pd.Timestamp("2026-09-01T09:45:00Z")
    records = [
        (start, 1.1000, 1.1001),
        (start + pd.Timedelta(minutes=15), 1.1000, 1.1001),  # BUY entry at 10:00
        (start + pd.Timedelta(minutes=20), 1.1022, 1.1023),  # BE trigger
        (start + pd.Timedelta(minutes=25), 1.1035, 1.1036),  # trailing trigger
        (start + pd.Timedelta(minutes=30), 1.1036, 1.1037),
        (start + pd.Timedelta(minutes=35), 1.1019, 1.1020),  # dynamic stop
        (start + pd.Timedelta(minutes=40), 1.1002, 1.1003),  # BE stop
        (start + pd.Timedelta(minutes=45), 1.1002, 1.1003),
    ]
    ticks = pd.DataFrame([
        {"time_utc": at, "bid": bid, "ask": ask}
        for at, bid, ask in records
    ])
    bars = []
    for opened in pd.date_range(start, records[-1][0].floor("15min"), freq="15min", inclusive="left"):
        values = ticks.loc[
            (ticks["time_utc"] >= opened) & (ticks["time_utc"] < opened + pd.Timedelta(minutes=15)),
            "bid",
        ]
        if values.empty:
            continue
        bars.append({
            "time_utc": opened,
            "Open": float(values.iloc[0]),
            "High": float(values.max()),
            "Low": float(values.min()),
            "Close": float(values.iloc[-1]),
        })
    rates = pd.DataFrame(bars).set_index("time_utc")
    signal_time = start + pd.Timedelta(minutes=15)
    candidate = SignalCandidate(
        symbol="EURUSD", direction="BUY",
        bar_open_utc=signal_time - pd.Timedelta(minutes=15),
        signal_time_utc=signal_time,
        signal_entry=1.1000, sl=1.0981, tp=1.1200,
        score=8, score_buy=8, score_sell=0, reasons=("test",),
    )
    spec = SymbolSpec(
        symbol="EURUSD", point=0.00001, tick_size=0.00001, digits=5,
        volume_min=0.01, volume_max=100, volume_step=0.01,
        stops_level_points=0, freeze_level_points=0, slippage_points=0,
        commission_per_lot_side=0, fee_per_lot_side=0,
    )

    def profit(symbol, direction, volume, entry, exit_price, at_utc):
        del symbol, at_utc
        return (exit_price - entry) * volume * 100_000

    def margin(symbol, direction, volume, entry, at_utc):
        del symbol, direction, entry, at_utc
        return volume * 100

    def swap(symbol, direction, volume, opened, closed):
        del symbol, direction, volume, opened, closed
        return 0.0

    result = run_backtest(
        {"EURUSD": rates}, {"EURUSD": ticks}, {"EURUSD": spec},
        starting_equity=10_000, models=ExecutionModels(profit, margin, swap),
        candidates=[candidate], config=config, required_symbols=("EURUSD",),
        bar_price_source_by_symbol={"EURUSD": "BID"},
    )
    return result


class ExitManagementVariantTests(unittest.TestCase):
    def test_defaults_preserve_original_break_even_and_trailing(self):
        result = _fixture(BacktestConfig())
        self.assertEqual([event["manager"] for event in result.stop_events], ["BREAK_EVEN", "TRAILING"])
        self.assertEqual(result.trades[0]["exit_reason"], "SL")
        self.assertEqual(result.trades[0]["stop_classification"], "DYNAMIC_SL")

    def test_sl_tp_only_disables_both_managers_without_changing_stops(self):
        result = _fixture(BacktestConfig(enable_break_even=False, enable_trailing=False))
        self.assertEqual(result.stop_events, ())
        self.assertEqual(result.trades, ())
        position = result.open_positions[0]
        self.assertFalse(position["break_even_moved"])
        self.assertFalse(position["trailing_moved"])
        self.assertEqual(position["sl"], position["initial_sl"])
        self.assertEqual(position["tp"], 1.12)

    def test_break_even_only_never_activates_trailing(self):
        result = _fixture(BacktestConfig(enable_break_even=True, enable_trailing=False))
        self.assertEqual([event["manager"] for event in result.stop_events], ["BREAK_EVEN"])
        self.assertEqual(result.trades[0]["stop_classification"], "DYNAMIC_SL")
        self.assertTrue(result.trades[0]["break_even_moved"])
        self.assertFalse(result.trades[0]["trailing_moved"])

    def test_trailing_only_never_activates_break_even(self):
        result = _fixture(BacktestConfig(enable_break_even=False, enable_trailing=True))
        self.assertEqual([event["manager"] for event in result.stop_events], ["TRAILING"])
        self.assertEqual(result.trades[0]["stop_classification"], "DYNAMIC_SL")
        self.assertFalse(result.trades[0]["break_even_moved"])
        self.assertTrue(result.trades[0]["trailing_moved"])


if __name__ == "__main__":
    unittest.main()
