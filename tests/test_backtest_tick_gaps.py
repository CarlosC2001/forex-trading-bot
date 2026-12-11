from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

from backtesting.engine import BacktestConfig, ExecutionModels, SymbolSpec, run_backtest
from backtesting.signals import SignalCandidate


UTC = timezone.utc


def _candidate(at: pd.Timestamp, *, direction: str = "BUY", sl: float = 1.0981, tp: float = 1.12) -> SignalCandidate:
    return SignalCandidate(
        symbol="EURUSD",
        direction=direction,
        bar_open_utc=at - pd.Timedelta(minutes=15),
        signal_time_utc=at,
        signal_entry=1.1,
        sl=sl,
        tp=tp,
        score=8,
        score_buy=8 if direction == "BUY" else 0,
        score_sell=8 if direction == "SELL" else 0,
        reasons=("gap test",),
    )


def _history(records):
    ticks = pd.DataFrame([
        {"time_utc": at, "bid": bid, "ask": ask}
        for at, bid, ask in records
    ])
    times = pd.DatetimeIndex(ticks["time_utc"])
    starts = pd.date_range(times[0].floor("15min"), times[-1].floor("15min"), freq="15min", inclusive="left")
    bars = []
    for opened in starts:
        prices = ticks.loc[
            (ticks["time_utc"] >= opened) & (ticks["time_utc"] < opened + pd.Timedelta(minutes=15)), "bid"
        ].astype(float)
        if prices.empty:
            continue
        bars.append({
            "time_utc": opened,
            "Open": float(prices.iloc[0]),
            "High": float(prices.max()),
            "Low": float(prices.min()),
            "Close": float(prices.iloc[-1]),
        })
    rates = pd.DataFrame(bars).set_index("time_utc")
    return rates, ticks


def _spec() -> SymbolSpec:
    return SymbolSpec(
        symbol="EURUSD", point=0.00001, tick_size=0.00001, digits=5,
        volume_min=0.01, volume_max=100.0, volume_step=0.01,
        stops_level_points=0, freeze_level_points=0, slippage_points=0,
        commission_per_lot_side=0, fee_per_lot_side=0,
    )


def _models() -> ExecutionModels:
    def profit(symbol, direction, volume, entry, exit_price, at_utc):
        del symbol, at_utc
        signed = exit_price - entry if direction == "BUY" else entry - exit_price
        return signed * volume * 100_000

    def margin(symbol, direction, volume, entry, at_utc):
        del symbol, direction, entry, at_utc
        return volume * 1_000

    def swap(symbol, direction, volume, opened, closed):
        del symbol, direction, volume, opened, closed
        return 0.0

    return ExecutionModels(profit=profit, margin=margin, swap=swap)


def _run(records, candidates, *, snapshots=()):
    bars, ticks = _history(records)
    return run_backtest(
        {"EURUSD": bars}, {"EURUSD": ticks}, {"EURUSD": _spec()},
        starting_equity=10_000.0, models=_models(), candidates=candidates,
        config=BacktestConfig(), required_symbols=("EURUSD",),
        bar_price_source_by_symbol={"EURUSD": "BID"}, snapshot_times_utc=snapshots,
    )


class BacktestTickGapTests(unittest.TestCase):
    def test_gap_without_position_expires_stale_signal_then_accepts_fresh_signal(self):
        t = pd.Timestamp("2026-09-01T09:45:00Z")
        records = [
            (t, 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=15), 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=54), 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=60), 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=75), 1.1000, 1.1001),
        ]
        stale = _candidate(t + pd.Timedelta(minutes=45), sl=1.0980)
        fresh = _candidate(t + pd.Timedelta(minutes=60), sl=1.0980)
        result = _run(records, [stale, fresh])

        self.assertEqual(len(result.data_gap_events), 1)
        self.assertTrue(result.data_gap_events[0]["critical"])
        self.assertEqual(result.data_gap_events[0]["status"], "excluded_no_open_position")
        self.assertEqual([row["reason"] for row in result.skipped_entries], ["critical_tick_gap"])
        self.assertEqual(result.open_positions[0]["entry_time_utc"], fresh.signal_time_utc.isoformat())
        self.assertEqual(result.metrics["status"], "complete_to_last_available_tick")

    def test_gap_with_position_is_indeterminate_and_preserves_stop_management(self):
        t = pd.Timestamp("2026-09-01T09:45:00Z")
        records = [
            (t, 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=15), 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=20), 1.1022, 1.1023),
            (t + pd.Timedelta(minutes=25), 1.1035, 1.1036),
            (t + pd.Timedelta(minutes=30), 1.1036, 1.1037),
            # This would cross a trailing stop if the engine incorrectly
            # processed a post-gap quote instead of stopping at uncertainty.
            (t + pd.Timedelta(minutes=54), 1.0990, 1.0991),
            (t + pd.Timedelta(minutes=60), 1.0990, 1.0991),
            (t + pd.Timedelta(minutes=75), 1.0990, 1.0991),
        ]
        result = _run(records, [_candidate(t + pd.Timedelta(minutes=15))])

        self.assertEqual(result.metrics["status"], "indeterminate_critical_gap")
        self.assertEqual(result.metrics["valid_until_utc"], (t + pd.Timedelta(minutes=30)).isoformat())
        self.assertEqual(result.trades, ())
        self.assertEqual(result.open_positions[0]["status"], "INDETERMINATE_AT_GAP")
        self.assertTrue(result.open_positions[0]["break_even_moved"])
        self.assertTrue(result.open_positions[0]["trailing_moved"])
        self.assertNotEqual(result.open_positions[0]["sl"], result.open_positions[0]["initial_sl"])
        self.assertEqual(result.data_gap_events[0]["preserved_positions"][0]["tp"], 1.12)
        self.assertEqual(result.open_positions[0]["last_verified_time_utc"], result.metrics["valid_until_utc"])

    def test_open_position_and_equity_continue_across_september_october_boundary(self):
        friday = pd.Timestamp("2026-09-30T23:30:00Z")
        records = [
            (friday, 1.1000, 1.1001),
            (friday + pd.Timedelta(minutes=15), 1.1000, 1.1001),
            (friday + pd.Timedelta(minutes=20), 1.1022, 1.1023),
            (friday + pd.Timedelta(minutes=25), 1.1035, 1.1036),
            (pd.Timestamp("2026-10-01T00:01:00Z"), 1.1036, 1.1037),
            (pd.Timestamp("2026-10-01T00:15:00Z"), 1.1036, 1.1037),
        ]
        boundary = pd.Timestamp("2026-10-01T00:00:00Z")
        result = _run(
            records,
            [_candidate(friday + pd.Timedelta(minutes=15))],
            snapshots=(boundary,),
        )

        snapshot = result.state_snapshots[0]
        self.assertEqual(snapshot["boundary_utc"], boundary.isoformat())
        self.assertEqual(len(snapshot["open_positions"]), 1)
        carried = snapshot["open_positions"][0]
        self.assertTrue(carried["break_even_moved"])
        self.assertTrue(carried["trailing_moved"])
        self.assertEqual(result.trades, ())
        self.assertEqual(result.open_positions[0]["entry_time_utc"], carried["entry_time_utc"])
        self.assertEqual(result.open_positions[0]["sl"], carried["sl"])
        self.assertEqual(result.open_positions[0]["tp"], carried["tp"])
        self.assertEqual(result.open_positions[0]["status"], "OPEN_AT_END")

    def test_weekend_reopen_does_not_become_critical_without_a_full_missing_bar(self):
        friday = pd.Timestamp("2026-09-04T21:45:00Z")
        sunday = pd.Timestamp("2026-09-06T22:00:01Z")
        records = [
            (friday, 1.1000, 1.1001),
            (sunday, 1.1000, 1.1001),
            (sunday + pd.Timedelta(minutes=15), 1.1000, 1.1001),
        ]
        result = _run(records, [])

        self.assertEqual(result.metrics["status"], "complete_to_last_available_tick")
        self.assertEqual(result.data_gap_events[0]["classification"], "expected_weekend_reopen")
        self.assertFalse(result.data_gap_events[0]["critical"])

    def test_default_risk_caps_and_no_artificial_liquidation(self):
        config = BacktestConfig()
        self.assertEqual(config.risk_per_trade_pct, 0.25)
        self.assertEqual(config.max_total_risk_pct, 1.0)
        self.assertEqual(config.max_open_positions, 3)
        self.assertEqual(config.daily_loss_limit_pct, 1.0)

        t = pd.Timestamp("2026-09-01T09:45:00Z")
        records = [
            (t, 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=15), 1.1000, 1.1001),
            (t + pd.Timedelta(minutes=30), 1.1000, 1.1001),
        ]
        result = _run(records, [_candidate(t + pd.Timedelta(minutes=15))])
        self.assertEqual(result.trades, ())
        position = result.open_positions[0]
        self.assertEqual(position["status"], "OPEN_AT_END")
        self.assertLessEqual(position["pre_fill_risk_money"], position["risk_budget_money"] + 0.01)
        self.assertEqual(position["initial_sl"], position["sl"])
        self.assertEqual(position["tp"], 1.12)


if __name__ == "__main__":
    unittest.main()
