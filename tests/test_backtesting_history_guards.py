from __future__ import annotations

import unittest
from datetime import timedelta

import pandas as pd

from backtesting.engine import (
    BacktestError,
    ExecutionModels,
    MissingHistoricalModel,
    SymbolSpec,
    _validate_bar_tick_consistency,
    run_backtest,
)
from backtesting.signals import build_signal_candidates


T0 = pd.Timestamp("2026-09-08T00:00:00Z")


def _history():
    bars = pd.DataFrame(
        {
            "Open": [1.10000, 1.09900],
            "High": [1.10100, 1.10200],
            "Low": [1.09900, 1.09800],
            "Close": [1.09900, 1.09800],
        },
        index=pd.DatetimeIndex([T0, T0 + pd.Timedelta(minutes=15)], name="time_utc"),
    )
    records = [
        (T0, 1.10000),
        (T0 + pd.Timedelta(minutes=5), 1.10100),
        (T0 + pd.Timedelta(minutes=14, seconds=59), 1.09900),
        (T0 + pd.Timedelta(minutes=15), 1.09900),
        (T0 + pd.Timedelta(minutes=20), 1.10200),
        (T0 + pd.Timedelta(minutes=29, seconds=59), 1.09800),
        (T0 + pd.Timedelta(minutes=30), 1.09800),
    ]
    ticks = pd.DataFrame(
        [
            {
                "time_utc": at,
                "bid": bid,
                "ask": bid + 0.00001,
                "last": 0.0,
                "source_sequence": index,
            }
            for index, (at, bid) in enumerate(records)
        ]
    )
    spec = SymbolSpec(
        symbol="EURUSD",
        point=0.00001,
        tick_size=0.00001,
        digits=5,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=0,
        freeze_level_points=0,
        slippage_points=0.0,
        commission_per_lot_side=0.0,
        fee_per_lot_side=0.0,
    )
    return bars, ticks, spec


class HistoricalSourceGuardTests(unittest.TestCase):
    def test_bid_reconstructs_all_fully_covered_bars(self):
        bars, ticks, spec = _history()
        _validate_bar_tick_consistency("EURUSD", bars, ticks, spec, "BID")

    def test_mismatched_ohlc_fails_closed(self):
        bars, ticks, spec = _history()
        bars.loc[T0 + pd.Timedelta(minutes=15), "Close"] += 0.001
        with self.assertRaises(BacktestError):
            _validate_bar_tick_consistency("EURUSD", bars, ticks, spec, "BID")

    def test_missing_ticks_inside_a_fully_covered_bar_fail_closed(self):
        bars, ticks, spec = _history()
        second_bar = T0 + pd.Timedelta(minutes=15)
        boundary = T0 + pd.Timedelta(minutes=30)
        ticks = ticks.loc[(ticks.time_utc < second_bar) | (ticks.time_utc >= boundary)].copy()
        with self.assertRaises(MissingHistoricalModel):
            _validate_bar_tick_consistency("EURUSD", bars, ticks, spec, "BID")

    def test_last_source_with_no_last_prices_fails_closed(self):
        bars, ticks, spec = _history()
        with self.assertRaises(MissingHistoricalModel):
            _validate_bar_tick_consistency("EURUSD", bars, ticks, spec, "LAST")

    def test_source_sequence_out_of_time_order_fails_closed(self):
        bars, ticks, spec = _history()
        ticks.loc[1, "time_utc"], ticks.loc[2, "time_utc"] = (
            ticks.loc[2, "time_utc"],
            ticks.loc[1, "time_utc"],
        )
        with self.assertRaises(BacktestError):
            _validate_bar_tick_consistency("EURUSD", bars, ticks, spec, "BID")

    def test_execution_replay_requires_explicit_bar_price_source(self):
        bars, ticks, spec = _history()
        models = ExecutionModels(
            profit=lambda *args: 0.0,
            margin=lambda *args: 0.0,
            swap=lambda *args: 0.0,
        )
        with self.assertRaises(MissingHistoricalModel):
            run_backtest(
                {"EURUSD": bars},
                {"EURUSD": ticks},
                {"EURUSD": spec},
                starting_equity=10_000,
                models=models,
                required_symbols=("EURUSD",),
            )

    def test_signal_candidates_are_limited_to_requested_time_coverage(self):
        index = pd.date_range(T0, periods=5, freq="15min", tz="UTC")
        bars = pd.DataFrame(
            {"Open": [1.1] * 5, "High": [1.2] * 5, "Low": [1.0] * 5, "Close": [1.1] * 5},
            index=index,
        )

        def indicators(frame):
            result = frame.copy()
            for column, value in {
                "adx": 30.0,
                "rsi": 60.0,
                "ema20": 1.1,
                "ema50": 1.0,
                "macd": 0.2,
                "macd_signal": 0.1,
                "atr": 0.01,
            }.items():
                result[column] = value
            return result

        def signal(_frame, _symbol):
            return {
                "signal": "BUY",
                "entry": 1.1,
                "sl": 1.09,
                "tp": 1.12,
            }

        candidates = build_signal_candidates(
            {"EURUSD": bars},
            indicator_fn=indicators,
            signal_fn=signal,
            start_times_by_symbol={"EURUSD": T0 + pd.Timedelta(minutes=46)},
            end_times_by_symbol={"EURUSD": T0 + pd.Timedelta(minutes=74)},
        )
        self.assertEqual([item.signal_time_utc for item in candidates], [T0 + pd.Timedelta(minutes=60)])


if __name__ == "__main__":
    unittest.main()
