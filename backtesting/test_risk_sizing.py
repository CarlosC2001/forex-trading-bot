"""Focused synthetic tests for the research-only adverse-risk sizing model."""

from __future__ import annotations

import unittest
from datetime import timezone

import numpy as np
import pandas as pd

from config import DAILY_LOSS_LIMIT_PCT, MAX_OPEN_POSITIONS, MAX_TOTAL_RISK_PCT, RISK_PER_TRADE_PCT
from .engine import BacktestConfig, ExecutionModels, SymbolSpec, run_backtest
from .risk_sizing import SizingRejected, estimate_conservative_volume, stop_loss_exposure
from .signals import SignalCandidate


def _profit(direction: str, volume: float, entry: float, exit_price: float) -> float:
    signed_move = exit_price - entry if direction == "BUY" else entry - exit_price
    return signed_move * volume * 100_000.0


def _estimate(**overrides):
    args = {
        "direction": "BUY",
        "quote_price": 1.1000,
        "stop_price": 1.0990,
        "equity": 10_000.0,
        "risk_budget_money": 25.0,
        "point": 0.0001,
        "entry_slippage_budget_points": 5.0,
        "stop_slippage_budget_points": 5.0,
        "volume_min": 0.01,
        "volume_max": 100.0,
        "volume_step": 0.01,
        "commission_per_lot_side": 0.0,
        "fee_per_lot_side": 0.0,
        "available_margin": 10_000.0,
        "profit_per_lot": lambda entry, exit_price: _profit("BUY", 1.0, entry, exit_price),
        "margin_for_volume": lambda volume, price: volume * 100_000.0 * price * 0.01,
    }
    args.update(overrides)
    return estimate_conservative_volume(**args)


def _synthetic_market(symbol: str, *, until_minutes: int, stop_minutes: list[int] | None = None):
    start = pd.Timestamp("2026-07-01T00:00:00Z")
    times = pd.date_range(start, periods=until_minutes + 1, freq="min")
    bid = np.full(len(times), 1.10000 if symbol == "EURUSD" else 1.30000, dtype=float)
    base = float(bid[0])
    for minute in stop_minutes or []:
        # Step through the stop level so binary-float equality cannot hide a hit.
        bid[minute] = base - 0.00110
    ticks = pd.DataFrame({"time_utc": times, "bid": bid, "ask": bid + 0.00002})
    indexed = ticks.set_index("time_utc")
    bars = indexed["bid"].resample("15min", label="left", closed="left").ohlc()
    bars = bars.loc[bars.index < start + pd.Timedelta(minutes=until_minutes)]
    bars.columns = ["Open", "High", "Low", "Close"]
    return bars, ticks


def _candidate(symbol: str, direction: str, signal_time: pd.Timestamp, base: float) -> SignalCandidate:
    is_buy = direction == "BUY"
    return SignalCandidate(
        symbol=symbol,
        direction=direction,
        bar_open_utc=signal_time - pd.Timedelta(minutes=15),
        signal_time_utc=signal_time,
        signal_entry=base + (0.00002 if is_buy else 0.0),
        sl=base - 0.00100 if is_buy else base + 0.00100,
        tp=base + 0.01000 if is_buy else base - 0.01000,
        score=1,
        score_buy=1 if is_buy else 0,
        score_sell=0 if is_buy else 1,
        reasons=("synthetic-test",),
    )


def _spec(symbol: str, slip: float = 0.0, commission: float = 0.0, fee: float = 0.0) -> SymbolSpec:
    return SymbolSpec(
        symbol=symbol,
        point=0.00001,
        tick_size=0.00001,
        digits=5,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=0.0,
        freeze_level_points=0.0,
        slippage_points=slip,
        commission_per_lot_side=commission,
        fee_per_lot_side=fee,
    )


class ConservativeSizingTests(unittest.TestCase):
    def test_buy_uses_adverse_entry_and_wider_stop(self):
        result = _estimate()
        self.assertAlmostEqual(result.adverse_entry_price, 1.1005)
        self.assertAlmostEqual(result.adverse_stop_price, 1.0985)
        self.assertLessEqual(result.reserved_risk_money, 25.0)

    def test_sell_uses_adverse_entry_and_wider_stop(self):
        result = _estimate(
            direction="SELL",
            quote_price=1.1000,
            stop_price=1.1010,
            profit_per_lot=lambda entry, exit_price: _profit("SELL", 1.0, entry, exit_price),
        )
        self.assertAlmostEqual(result.adverse_entry_price, 1.0995)
        self.assertAlmostEqual(result.adverse_stop_price, 1.1015)
        self.assertLessEqual(result.reserved_risk_money, 25.0)

    def test_zero_slippage_budget_sizes_from_nominal_stop(self):
        result = _estimate(entry_slippage_budget_points=0.0, stop_slippage_budget_points=0.0)
        self.assertAlmostEqual(result.adverse_entry_price, 1.1000)
        self.assertAlmostEqual(result.adverse_stop_price, 1.0990)
        self.assertAlmostEqual(result.volume, 0.25)

    def test_maximum_assumed_entry_and_stop_slippage_stays_inside_budget(self):
        result = _estimate()
        exposure = stop_loss_exposure(
            direction="BUY",
            quote_price=1.1000,
            stop_price=1.0990,
            volume=result.volume,
            point=0.0001,
            actual_entry_slippage_points=5.0,
            actual_stop_slippage_points=5.0,
            commission_per_lot_side=0.0,
            fee_per_lot_side=0.0,
            profit_per_lot=lambda entry, exit_price: _profit("BUY", 1.0, entry, exit_price),
        )
        self.assertAlmostEqual(exposure["total_stop_loss_exposure_money"], result.reserved_risk_money)
        self.assertLessEqual(exposure["total_stop_loss_exposure_money"], 25.0)

    def test_slippage_above_assumption_is_reported_as_uncovered_excess(self):
        result = _estimate()
        exposure = stop_loss_exposure(
            direction="BUY",
            quote_price=1.1000,
            stop_price=1.0990,
            volume=result.volume,
            point=0.0001,
            actual_entry_slippage_points=7.0,
            actual_stop_slippage_points=7.0,
            commission_per_lot_side=0.0,
            fee_per_lot_side=0.0,
            profit_per_lot=lambda entry, exit_price: _profit("BUY", 1.0, entry, exit_price),
        )
        self.assertGreater(exposure["total_stop_loss_exposure_money"], 25.0)
        self.assertAlmostEqual(max(0.0, 7.0 - 5.0), 2.0)

        models = ExecutionModels(
            profit=lambda symbol, direction, volume, entry, exit_price, at: _profit(direction, volume, entry, exit_price),
            margin=lambda symbol, direction, volume, entry, at: 0.0,
            swap=lambda symbol, direction, volume, opened, closed: 0.0,
        )
        bars, ticks = _synthetic_market("EURUSD", until_minutes=60)
        candidate = _candidate(
            "EURUSD", "BUY", pd.Timestamp("2026-07-01T00:15:00Z"), 1.1000
        )
        replay = run_backtest(
            {"EURUSD": bars},
            {"EURUSD": ticks},
            {"EURUSD": _spec("EURUSD", slip=7.0)},
            starting_equity=10_000.0,
            models=models,
            candidates=[candidate],
            config=BacktestConfig(
                risk_sizing_mode="adverse_execution_budget",
                adverse_entry_slippage_budget_points=5.0,
                adverse_stop_slippage_budget_points=5.0,
            ),
            required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"},
        )
        recorded = replay.metrics["entry_risk_checks"][0]
        self.assertEqual(recorded["entry_slippage_budget_excess_points"], 2.0)
        self.assertEqual(recorded["stop_slippage_budget_excess_points"], 2.0)
        self.assertGreater(recorded["stop_loss_risk_overshoot_money"], 0.0)

    def test_minimum_volume_over_budget_rejects_entry(self):
        with self.assertRaisesRegex(SizingRejected, "minimum_volume_exceeds_risk_budget"):
            _estimate(risk_budget_money=1.0)

    def test_volume_rounds_down_to_broker_step(self):
        result = _estimate(risk_budget_money=31.0)
        self.assertEqual(result.volume, 0.15)
        self.assertLessEqual(result.reserved_risk_money, 31.0)

    def test_insufficient_margin_rejects_volume(self):
        with self.assertRaisesRegex(SizingRejected, "insufficient_free_margin"):
            _estimate(available_margin=1.0)

    def test_round_trip_commissions_and_fees_are_reserved(self):
        result = _estimate(commission_per_lot_side=3.5, fee_per_lot_side=0.25)
        self.assertAlmostEqual(result.round_trip_cost_per_lot, 7.5)
        self.assertGreater(result.reserved_risk_money, result.volume * result.gross_loss_per_lot)
        self.assertLessEqual(result.reserved_risk_money, 25.0)

    def test_aggregate_and_daily_limits_remain_enforced(self):
        self.assertEqual(RISK_PER_TRADE_PCT, 0.25)
        self.assertEqual(MAX_TOTAL_RISK_PCT, 1.0)
        self.assertEqual(MAX_OPEN_POSITIONS, 3)
        self.assertEqual(DAILY_LOSS_LIMIT_PCT, 1.0)

        models = ExecutionModels(
            profit=lambda symbol, direction, volume, entry, exit_price, at: _profit(direction, volume, entry, exit_price),
            margin=lambda symbol, direction, volume, entry, at: 0.0,
            swap=lambda symbol, direction, volume, opened, closed: 0.0,
        )
        bars_eur, ticks_eur = _synthetic_market("EURUSD", until_minutes=60)
        bars_gbp, ticks_gbp = _synthetic_market("GBPUSD", until_minutes=60)
        simultaneous = [
            _candidate("EURUSD", "BUY", pd.Timestamp("2026-07-01T00:15:00Z"), 1.1000),
            _candidate("GBPUSD", "BUY", pd.Timestamp("2026-07-01T00:15:00Z"), 1.3000),
        ]
        aggregate = run_backtest(
            {"EURUSD": bars_eur, "GBPUSD": bars_gbp},
            {"EURUSD": ticks_eur, "GBPUSD": ticks_gbp},
            {"EURUSD": _spec("EURUSD"), "GBPUSD": _spec("GBPUSD")},
            starting_equity=10_000.0,
            models=models,
            candidates=simultaneous,
            config=BacktestConfig(max_total_risk_pct=0.25),
            required_symbols=("EURUSD", "GBPUSD"),
            bar_price_source_by_symbol={"EURUSD": "BID", "GBPUSD": "BID"},
        )
        self.assertEqual(len(aggregate.entry_risk_checks) if hasattr(aggregate, "entry_risk_checks") else len(aggregate.metrics["entry_risk_checks"]), 1)
        self.assertTrue(any(row["reason"] in {"minimum_volume_exceeds_risk_budget", "aggregate_risk_limit"} for row in aggregate.skipped_entries))

        stop_minutes = [16, 76, 136, 196]
        bars, ticks = _synthetic_market("EURUSD", until_minutes=360, stop_minutes=stop_minutes)
        candidates = [
            _candidate("EURUSD", "BUY", pd.Timestamp(f"2026-07-01T0{hour}:15:00Z"), 1.1000)
            for hour in range(6)
        ]
        daily = run_backtest(
            {"EURUSD": bars},
            {"EURUSD": ticks},
            {"EURUSD": _spec("EURUSD")},
            starting_equity=10_000.0,
            models=models,
            candidates=candidates,
            required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"},
        )
        self.assertEqual(len(daily.trades), 4)
        self.assertIn("daily_loss_limit", {row["reason"] for row in daily.skipped_entries})
        self.assertGreater(
            daily.trades[0]["realized_loss_beyond_modeled_stop_money"], 0.0,
            "A quote that gaps through SL must remain visible as loss beyond the modeled stop estimate.",
        )


if __name__ == "__main__":
    unittest.main()
