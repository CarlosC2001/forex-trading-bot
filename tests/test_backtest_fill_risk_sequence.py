from __future__ import annotations

import unittest
from datetime import timedelta, timezone

import pandas as pd

from backtesting.engine import ExecutionModels, SymbolSpec, run_backtest
from backtesting.signals import SignalCandidate


UTC = timezone.utc
T0 = pd.Timestamp("2026-09-01T12:00:00Z")


def _candidate(direction: str, *, sl: float, tp: float) -> SignalCandidate:
    return SignalCandidate(
        symbol="EURUSD",
        direction=direction,
        bar_open_utc=T0 - pd.Timedelta(minutes=15),
        signal_time_utc=T0,
        signal_entry=100.0,
        sl=sl,
        tp=tp,
        score=8,
        score_buy=8 if direction == "BUY" else 0,
        score_sell=8 if direction == "SELL" else 0,
        reasons=("sequence test",),
    )


def _run(direction: str, *, slippage_points: float):
    if direction == "BUY":
        bid, ask, sl, tp = 100.00, 100.00, 99.50, 101.00
    else:
        bid, ask, sl, tp = 100.00, 100.00, 100.50, 99.00

    ticks = pd.DataFrame([
        {"time_utc": T0.isoformat(), "bid": bid, "ask": ask},
        {"time_utc": (T0 + pd.Timedelta(seconds=1)).isoformat(), "bid": bid, "ask": ask},
    ])
    # Add two boundary quotes so each overlapping M15 bar is fully covered.
    for marker in (T0 + pd.Timedelta(minutes=15), T0 + pd.Timedelta(minutes=30)):
        ticks.loc[len(ticks)] = {"time_utc": marker.isoformat(), "bid": bid, "ask": ask}
    bars = pd.DataFrame(
        {
            "Open": [100.0] * 4,
            "High": [100.0] * 4,
            "Low": [100.0] * 4,
            "Close": [100.0] * 4,
        },
        index=pd.date_range(T0 - pd.Timedelta(minutes=30), periods=4, freq="15min"),
    )

    spec = SymbolSpec(
        symbol="EURUSD",
        point=0.01,
        tick_size=0.01,
        digits=2,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        stops_level_points=0,
        freeze_level_points=0,
        slippage_points=slippage_points,
        commission_per_lot_side=0,
        fee_per_lot_side=0,
    )

    def profit(symbol, side, volume, entry, exit_price, at_utc):
        del symbol, at_utc
        move = exit_price - entry if side == "BUY" else entry - exit_price
        return move * volume * 1000.0

    def margin(symbol, side, volume, entry, at_utc):
        del symbol, side, entry, at_utc
        return volume * 1000.0

    def swap(symbol, side, volume, opened, closed):
        del symbol, side, volume, opened, closed
        return 0.0

    return run_backtest(
        {"EURUSD": bars},
        {"EURUSD": ticks},
        {"EURUSD": spec},
        starting_equity=10_000.0,
        models=ExecutionModels(profit=profit, margin=margin, swap=swap),
        candidates=[_candidate(direction, sl=sl, tp=tp)],
        required_symbols=("EURUSD",),
        bar_price_source_by_symbol={"EURUSD": "BID"},
    )


class BacktestFillRiskSequenceTests(unittest.TestCase):
    def test_buy_sizes_from_ask_then_applies_adverse_fill_slippage(self):
        result = _run("BUY", slippage_points=10)
        position = result.open_positions[0]
        self.assertAlmostEqual(position["entry_quote"], 100.00)
        self.assertAlmostEqual(position["entry_price"], 100.10)
        self.assertAlmostEqual(position["volume"], 0.05)
        self.assertAlmostEqual(position["risk_budget_money"], 25.0)
        self.assertAlmostEqual(position["pre_fill_risk_money"], 25.0)
        self.assertAlmostEqual(position["initial_risk_money"], 30.0)
        self.assertAlmostEqual(position["slippage_risk_increase_money"], 5.0)
        self.assertAlmostEqual(position["risk_overshoot_money"], 5.0)
        self.assertTrue(position["risk_overshoot"])

    def test_sell_sizes_from_bid_then_applies_adverse_fill_slippage(self):
        result = _run("SELL", slippage_points=10)
        position = result.open_positions[0]
        self.assertAlmostEqual(position["entry_quote"], 100.00)
        self.assertAlmostEqual(position["entry_price"], 99.90)
        self.assertAlmostEqual(position["volume"], 0.05)
        self.assertAlmostEqual(position["pre_fill_risk_money"], 25.0)
        self.assertAlmostEqual(position["initial_risk_money"], 30.0)
        self.assertAlmostEqual(position["slippage_risk_increase_money"], 5.0)
        self.assertTrue(position["risk_overshoot"])

    def test_zero_slippage_keeps_effective_risk_at_pre_fill_risk(self):
        for direction in ("BUY", "SELL"):
            with self.subTest(direction=direction):
                result = _run(direction, slippage_points=0)
                position = result.open_positions[0]
                self.assertAlmostEqual(position["entry_price"], position["entry_quote"])
                self.assertAlmostEqual(position["pre_fill_risk_money"], 25.0)
                self.assertAlmostEqual(position["initial_risk_money"], 25.0)
                self.assertAlmostEqual(position["risk_overshoot_money"], 0.0)
                self.assertFalse(position["risk_overshoot"])


if __name__ == "__main__":
    unittest.main()
