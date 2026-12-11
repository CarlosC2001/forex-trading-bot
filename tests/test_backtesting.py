from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

from backtesting.engine import (
    BacktestError,
    BacktestConfig,
    ExecutionModels,
    MissingHistoricalModel,
    SymbolSpec,
    run_backtest as _engine_run_backtest,
    validate_stops,
)
from backtesting.market_data import MarketDataError, normalize_rates, normalize_ticks
from backtesting.signals import SignalCandidate, evaluate_closed_bar
from strategy import generate_signal


UTC = timezone.utc
T0 = datetime(2026, 8, 3, 12, 0, tzinfo=UTC)


def _features():
    rows = []
    for index in range(6):
        rows.append({
            "Open": 1.1000,
            "High": 1.1200,
            "Low": 1.0900,
            "Close": 1.1100,
            "adx": 30.0,
            "rsi": 65.0,
            "ema20": 1.1050,
            "ema50": 1.0950,
            "macd": 0.0020,
            "macd_signal": 0.0010,
            "atr": 0.0100,
        })
    rows[1]["macd"] = 0.0010
    index = pd.date_range(T0, periods=len(rows), freq="15min", tz="UTC")
    return pd.DataFrame(rows, index=index)


def _bars(symbols):
    result = {}
    for symbol in symbols:
        index = pd.date_range(T0 - timedelta(minutes=30), periods=4, freq="15min", tz="UTC")
        result[symbol] = pd.DataFrame({
            "Open": [1.1000] * 4,
            "High": [1.1200] * 4,
            "Low": [1.0900] * 4,
            "Close": [1.1100] * 4,
        }, index=index)
    return result


def _spec(symbol="BTCUSD", *, tick_size=0.01, point=0.01, slippage=0.0,
          commission=0.0, fee=0.0, volume_min=0.01, volume_max=10.0, volume_step=0.01):
    return SymbolSpec(
        symbol=symbol,
        point=point,
        tick_size=tick_size,
        digits=5 if tick_size < 0.001 else 2,
        volume_min=volume_min,
        volume_max=volume_max,
        volume_step=volume_step,
        stops_level_points=0,
        freeze_level_points=0,
        slippage_points=slippage,
        commission_per_lot_side=commission,
        fee_per_lot_side=fee,
    )


def _models(*, value_per_price=10.0, swap_value=0.0):
    def profit(symbol, direction, volume, entry, exit_price, at_utc):
        move = exit_price - entry if direction == "BUY" else entry - exit_price
        return move * volume * value_per_price

    def margin(symbol, direction, volume, entry, at_utc):
        return volume * 1000.0

    def swap(symbol, direction, volume, opened, closed):
        return swap_value

    return ExecutionModels(profit=profit, margin=margin, swap=swap)


def _candidate(symbol="BTCUSD", direction="BUY", *, signal_time=T0, sl=98.02, tp=110.02):
    return SignalCandidate(
        symbol=symbol,
        direction=direction,
        bar_open_utc=pd.Timestamp(signal_time - timedelta(minutes=15)),
        signal_time_utc=pd.Timestamp(signal_time),
        signal_entry=100.0,
        sl=sl,
        tp=tp,
        score=8,
        score_buy=8 if direction == "BUY" else 0,
        score_sell=8 if direction == "SELL" else 0,
        reasons=("test",),
    )


def _ticks(symbol, records):
    return {
        symbol: pd.DataFrame([
            {"time_utc": at.isoformat(), "bid": bid, "ask": ask}
            for at, bid, ask in records
        ])
    }


def run_backtest(bars_by_symbol, ticks_by_symbol, specs, *args, **kwargs):
    """Build explicit BID bars from synthetic test ticks, then call the engine."""
    bars = {symbol: frame.copy() for symbol, frame in bars_by_symbol.items()}
    ticks = {}
    for symbol, source in ticks_by_symbol.items():
        frame = source.copy()
        frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True)
        frame.sort_values("time_utc", kind="stable", inplace=True)
        last_quote = frame.iloc[-1]
        marker = frame["time_utc"].max().floor("15min") + pd.Timedelta(minutes=15)
        for at in (marker, marker + pd.Timedelta(minutes=15)):
            if not (frame["time_utc"] == at).any():
                frame.loc[len(frame)] = {"time_utc": at, "bid": last_quote["bid"], "ask": last_quote["ask"]}
        frame.sort_values("time_utc", kind="stable", inplace=True)
        frame.reset_index(drop=True, inplace=True)
        ticks[symbol] = frame

        target_bars = bars[symbol]
        target_bars.index = pd.DatetimeIndex(target_bars.index).tz_convert("UTC")
        first_tick = frame["time_utc"].min()
        last_tick = frame["time_utc"].max()
        first_full_bar = first_tick if first_tick == first_tick.floor("15min") else first_tick.ceil("15min")
        end_full_bars = last_tick.floor("15min")
        for bar_open in target_bars.index[(target_bars.index >= first_full_bar) & (target_bars.index < end_full_bars)]:
            prices = frame.loc[
                (frame["time_utc"] >= bar_open)
                & (frame["time_utc"] < bar_open + pd.Timedelta(minutes=15)),
                "bid",
            ]
            if prices.empty:
                continue
            target_bars.loc[bar_open, ["Open", "High", "Low", "Close"]] = [
                float(prices.iloc[0]), float(prices.max()), float(prices.min()), float(prices.iloc[-1])
            ]

    kwargs.setdefault("bar_price_source_by_symbol", {symbol: "BID" for symbol in specs})
    return _engine_run_backtest(bars, ticks, specs, *args, **kwargs)


class BacktestingDataTests(unittest.TestCase):
    def test_rate_epoch_is_converted_directly_to_utc(self):
        frame = pd.DataFrame({
            "time": [int(T0.timestamp()), int((T0 + timedelta(minutes=15)).timestamp())],
            "open": [1.1, 1.1],
            "high": [1.2, 1.2],
            "low": [1.0, 1.0],
            "close": [1.15, 1.15],
        })
        normalized = normalize_rates(frame)
        self.assertEqual(str(normalized.index.tz), "UTC")
        self.assertEqual(normalized.index[0].to_pydatetime(), T0)

    def test_naive_rate_and_tick_times_are_rejected(self):
        rate = pd.DataFrame({
            "time_utc": ["2026-08-03 12:00:00"],
            "Open": [1.1], "High": [1.2], "Low": [1.0], "Close": [1.15],
        })
        tick = pd.DataFrame({
            "time_utc": ["2026-08-03 12:00:00"], "bid": [1.1], "ask": [1.2],
        })
        with self.assertRaises(MarketDataError):
            normalize_rates(rate)
        with self.assertRaises(MarketDataError):
            normalize_ticks(tick)

    def test_bad_quotes_and_duplicate_bars_fail_closed(self):
        tick = pd.DataFrame({
            "time_utc": [T0.isoformat()], "bid": [1.2], "ask": [1.1],
        })
        with self.assertRaises(MarketDataError):
            normalize_ticks(tick)
        rates = pd.DataFrame({
            "time_utc": [T0.isoformat(), T0.isoformat()],
            "Open": [1.1, 1.1], "High": [1.2, 1.2],
            "Low": [1.0, 1.0], "Close": [1.15, 1.15],
        })
        with self.assertRaises(MarketDataError):
            normalize_rates(rates)


class BacktestingSignalTests(unittest.TestCase):
    def test_actual_strategy_uses_closed_bar_and_ignores_future_rows(self):
        features = _features()
        candidate = evaluate_closed_bar(features, "EURUSD", 2, signal_fn=generate_signal)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.direction, "BUY")
        self.assertEqual(candidate.bar_open_utc, features.index[2])
        self.assertEqual(candidate.signal_time_utc, features.index[2] + pd.Timedelta(minutes=15))

        changed_future = features.copy()
        changed_future.loc[features.index[3]:, ["Open", "High", "Low", "Close"]] = [
            [5.0, 6.0, 4.0, 5.5]
        ] * len(changed_future.loc[features.index[3]:])
        changed = evaluate_closed_bar(changed_future, "EURUSD", 2, signal_fn=generate_signal)
        self.assertEqual(candidate, changed)

    def test_aware_non_utc_input_is_normalized_before_strategy_call(self):
        features = _features()
        features.index = features.index.tz_convert("America/Bogota")
        candidate = evaluate_closed_bar(features, "EURUSD", 2, signal_fn=generate_signal)
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.bar_open_utc, pd.Timestamp(T0 + timedelta(minutes=30)))
        self.assertEqual(str(candidate.bar_open_utc.tz), "UTC")

    def test_incomplete_last_bar_is_not_evaluated(self):
        features = _features()
        candidate = evaluate_closed_bar(
            features,
            "EURUSD",
            2,
            signal_fn=generate_signal,
            as_of_utc=features.index[2] + pd.Timedelta(minutes=14, seconds=59),
        )
        self.assertIsNone(candidate)


class BacktestingExecutionTests(unittest.TestCase):
    def test_stops_round_and_validate_on_correct_side(self):
        spec = _spec("EURUSD", tick_size=0.1, point=0.1)
        buy = validate_stops("BUY", 100.0, 100.1, 99.04, 101.06, spec)
        sell = validate_stops("SELL", 100.0, 100.1, 101.06, 99.04, spec)
        self.assertEqual(buy, (99.0, 101.1))
        self.assertEqual(sell, (101.1, 99.0))
        with self.assertRaises(BacktestError):
            validate_stops("BUY", 100.0, 100.1, 100.05, 101.06, spec)

    def test_dynamic_volume_rounds_down_to_risk_budget(self):
        symbol = "BTCUSD"
        at = T0
        candidate = _candidate(symbol, sl=99.02, tp=110.02)
        ticks = _ticks(symbol, [(at, 100.00, 100.02)])
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(), candidates=[candidate],
            required_symbols=(symbol,),
        )
        position = result.open_positions[0]
        self.assertAlmostEqual(position["volume"], 2.5, places=2)
        self.assertLessEqual(
            abs((position["entry_price"] - position["sl"]) * position["volume"] * 10),
            25.0 + 1e-9,
        )

    def test_first_tick_after_signal_is_fill_and_duplicate_is_blocked(self):
        symbol = "BTCUSD"
        first = T0 + timedelta(seconds=2)
        second = T0 + timedelta(seconds=3)
        ticks = _ticks(symbol, [
            (T0, 99.99, 100.01),
            (first, 100.00, 100.02),
            (second, 100.01, 100.03),
        ])
        candidate = _candidate(symbol, signal_time=T0 + timedelta(seconds=1))
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(),
            candidates=[candidate, candidate], required_symbols=(symbol,),
        )
        self.assertEqual(len(result.open_positions), 1)
        self.assertEqual(result.open_positions[0]["entry_time_utc"], first.isoformat())
        self.assertEqual(len(result.skipped_entries), 1)
        self.assertEqual(result.skipped_entries[0]["reason"], "duplicate_signal")

    def test_sell_enters_at_bid_and_closes_at_ask(self):
        symbol = "BTCUSD"
        ticks = _ticks(symbol, [
            (T0, 100.00, 100.02),
            (T0 + timedelta(seconds=1), 99.00, 99.02),
        ])
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(),
            candidates=[_candidate(symbol, "SELL", sl=101.02, tp=99.50)],
            required_symbols=(symbol,),
        )
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0]["entry_price"], 100.00)
        self.assertEqual(result.trades[0]["exit_price"], 99.02)
        self.assertEqual(result.trades[0]["exit_reason"], "TP")

    def test_daily_loss_limit_blocks_a_later_entry_after_gap_loss(self):
        symbol = "BTCUSD"
        ticks = _ticks(symbol, [
            (T0, 100.00, 100.01),
            (T0 + timedelta(seconds=1), 90.00, 90.01),
            (T0 + timedelta(seconds=2), 90.00, 90.01),
        ])
        candidates = [
            _candidate(symbol, sl=99.99, tp=101.00),
            _candidate(symbol, signal_time=T0 + timedelta(seconds=2), sl=89.00, tp=101.00),
        ]
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(value_per_price=10000),
            candidates=candidates, required_symbols=(symbol,),
        )
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(len(result.skipped_entries), 1)
        self.assertEqual(result.skipped_entries[0]["reason"], "daily_loss_limit")

    def test_configured_direction_cooldown_is_applied_after_a_fill(self):
        symbol = "BTCUSD"
        candidates = [
            _candidate(symbol, signal_time=T0, sl=99.02, tp=110.02),
            _candidate(symbol, signal_time=T0 + timedelta(minutes=15)),
            _candidate(symbol, signal_time=T0 + timedelta(minutes=30)),
        ]
        ticks = _ticks(symbol, [
            (T0, 100.00, 100.02),
            (T0 + timedelta(seconds=5), 99.00, 99.02),
            (T0 + timedelta(minutes=15), 99.10, 99.12),
            (T0 + timedelta(minutes=30), 99.20, 99.22),
        ])
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(), candidates=candidates,
            required_symbols=(symbol,),
        )
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(len(result.open_positions), 1)
        self.assertEqual(
            [row["reason"] for row in result.skipped_entries], ["direction_cooldown"]
        )

    def test_spread_slippage_commission_fee_and_swap_are_in_net_result(self):
        symbol = "BTCUSD"
        spec = _spec(symbol, slippage=1.0, commission=0.5, fee=0.1)
        ticks = _ticks(symbol, [
            (T0, 100.00, 100.02),
            (T0 + timedelta(seconds=1), 100.60, 100.62),
        ])
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: spec},
            starting_equity=10000, models=_models(swap_value=-0.2),
            candidates=[_candidate(symbol, sl=99.02, tp=100.50)],
            required_symbols=(symbol,),
        )
        trade = result.trades[0]
        self.assertEqual(trade["exit_reason"], "TP")
        self.assertGreater(trade["entry_price"], 100.02)
        self.assertLess(trade["exit_price"], 100.60)
        self.assertLess(trade["commission"], 0)
        self.assertLess(trade["fee"], 0)
        self.assertEqual(trade["swap"], -0.2)
        self.assertAlmostEqual(
            trade["net_profit"],
            trade["gross_profit"] + trade["swap"] + trade["commission"] + trade["fee"],
        )

    def test_break_even_and_trailing_move_then_stop_closes_position(self):
        symbol = "BTCUSD"
        candidate = _candidate(symbol, sl=98.02, tp=110.02)
        ticks = _ticks(symbol, [
            (T0, 100.00, 100.02),
            (T0 + timedelta(seconds=5), 101.70, 101.72),
            (T0 + timedelta(seconds=10), 103.70, 103.72),
            (T0 + timedelta(seconds=15), 101.68, 101.70),
        ])
        result = run_backtest(
            _bars((symbol,)), ticks, {symbol: _spec(symbol)},
            starting_equity=10000, models=_models(),
            candidates=[candidate], required_symbols=(symbol,),
        )
        self.assertEqual([event["manager"] for event in result.stop_events], ["BREAK_EVEN", "TRAILING"])
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0]["exit_reason"], "SL")
        self.assertGreater(result.trades[0]["net_profit"], 0)

    def test_general_position_and_aggregate_risk_limits_apply(self):
        symbols = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
        specs = {symbol: _spec(symbol, tick_size=0.00001, point=0.00001) for symbol in symbols}
        candidates = []
        ticks = {}
        for index, symbol in enumerate(symbols):
            at = T0 + timedelta(seconds=index)
            candidates.append(_candidate(symbol, signal_time=at, sl=1.08, tp=1.20))
            ticks[symbol] = pd.DataFrame([{
                "time_utc": at.isoformat(), "bid": 1.1000, "ask": 1.1001,
            }])
        cfg = BacktestConfig()
        result = run_backtest(
            _bars(symbols), ticks, specs, starting_equity=10000, models=_models(value_per_price=1000),
            candidates=candidates, required_symbols=symbols, config=cfg,
        )
        self.assertEqual(len(result.open_positions), 3)
        self.assertIn("max_open_positions", {row["reason"] for row in result.skipped_entries})

        risk_cfg = BacktestConfig(max_total_risk_pct=0.5)
        risk_result = run_backtest(
            _bars(symbols[:3]),
            {symbol: ticks[symbol] for symbol in symbols[:3]},
            {symbol: specs[symbol] for symbol in symbols[:3]},
            starting_equity=10000,
            models=_models(value_per_price=1000),
            candidates=candidates[:3],
            required_symbols=symbols[:3],
            config=risk_cfg,
        )
        self.assertEqual(len(risk_result.open_positions), 2)
        # Depending on the remaining risk budget after step rounding, the
        # third entry is rejected either at the aggregate cap or because the
        # broker minimum lot would exceed the residual budget.
        self.assertTrue(
            {row["reason"] for row in risk_result.skipped_entries}
            & {"aggregate_risk_limit", "minimum_volume_exceeds_risk_budget"}
        )

    def test_missing_historical_cost_model_fails_closed(self):
        symbol = "BTCUSD"
        bad_spec = _spec(symbol, commission=None)
        with self.assertRaises(MissingHistoricalModel):
            run_backtest(
                _bars((symbol,)),
                _ticks(symbol, [(T0, 100.0, 100.02)]),
                {symbol: bad_spec},
                starting_equity=10000,
                models=_models(),
                candidates=[_candidate(symbol)],
                required_symbols=(symbol,),
            )

    def test_missing_fee_model_and_non_finite_risk_fail_closed(self):
        symbol = "BTCUSD"
        with self.assertRaises(MissingHistoricalModel):
            run_backtest(
                _bars((symbol,)),
                _ticks(symbol, [(T0, 100.0, 100.02)]),
                {symbol: _spec(symbol, fee=None)},
                starting_equity=10000,
                models=_models(),
                candidates=[_candidate(symbol)],
                required_symbols=(symbol,),
            )
        with self.assertRaises(BacktestError):
            run_backtest(
                _bars((symbol,)),
                _ticks(symbol, [(T0, 100.0, 100.02)]),
                {symbol: _spec(symbol)},
                starting_equity=10000,
                models=_models(),
                candidates=[_candidate(symbol)],
                required_symbols=(symbol,),
                config=BacktestConfig(risk_per_trade_pct=float("nan")),
            )


if __name__ == "__main__":
    unittest.main()
