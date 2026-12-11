"""Event-driven, research-only MT5 backtester.

The engine consumes UTC M15 bars and real bid/ask ticks. It reuses the
production strategy function through backtesting.signals and requires explicit
historical valuation/cost models; missing costs never silently become zero.
"""

from __future__ import annotations

import csv
import heapq
import json
import math
import os
from itertools import chain
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path
from typing import Callable, Mapping

import numpy as np
import pandas as pd

from config import (
    DAILY_LOSS_LIMIT_PCT,
    MAX_OPEN_POSITIONS,
    MAX_SPREAD,
    MAX_TOTAL_RISK_PCT,
    PAIRS,
    RISK_PER_TRADE_PCT,
    STRATEGY_CONFIG,
)
from .market_data import MarketDataError, normalize_rates, normalize_ticks
from .risk_sizing import SizingRejected, estimate_conservative_volume, stop_loss_exposure
from .signals import SignalCandidate, build_signal_candidates


class BacktestError(RuntimeError):
    """Raised when the supplied historical data cannot support a valid run."""


class MissingHistoricalModel(BacktestError):
    """Raised when historical valuation or cost inputs are incomplete."""


@dataclass(frozen=True)
class BacktestConfig:
    risk_per_trade_pct: float = RISK_PER_TRADE_PCT
    max_total_risk_pct: float = MAX_TOTAL_RISK_PCT
    max_open_positions: int = MAX_OPEN_POSITIONS
    daily_loss_limit_pct: float = DAILY_LOSS_LIMIT_PCT
    position_poll_seconds: int = 5
    equity_curve_sample_seconds: int = 60
    critical_tick_gap_seconds: int = 900
    enable_break_even: bool = True
    enable_trailing: bool = True
    # Research-only option. The default exactly preserves the former sizing.
    risk_sizing_mode: str = "current_quote"
    adverse_entry_slippage_budget_points: float = 0.0
    adverse_stop_slippage_budget_points: float = 0.0
    max_spread: Mapping[str, float] = field(default_factory=lambda: dict(MAX_SPREAD))
    strict_execution_risk: bool = False


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    point: float
    tick_size: float
    digits: int
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level_points: float
    freeze_level_points: float
    # None means the historical value is unknown; the run must fail closed.
    slippage_points: float | None
    commission_per_lot_side: float | None
    fee_per_lot_side: float | None = None
    allowed_directions: frozenset[str] = frozenset({"BUY", "SELL"})

    def validate(self) -> None:
        positive = (
            self.point,
            self.tick_size,
            self.volume_min,
            self.volume_max,
            self.volume_step,
        )
        if not all(math.isfinite(float(value)) and float(value) > 0 for value in positive):
            raise MissingHistoricalModel(f"{self.symbol}: missing or invalid tick/volume specification.")
        if self.volume_max < self.volume_min:
            raise MissingHistoricalModel(f"{self.symbol}: volume maximum is below minimum.")
        if self.digits < 0 or self.digits > 12:
            raise MissingHistoricalModel(f"{self.symbol}: invalid digits.")
        non_negative = (
            self.stops_level_points,
            self.freeze_level_points,
            self.slippage_points,
            self.commission_per_lot_side,
            self.fee_per_lot_side,
        )
        if any(value is None or not math.isfinite(float(value)) or float(value) < 0 for value in non_negative):
            raise MissingHistoricalModel(f"{self.symbol}: stop levels or execution costs are missing/invalid.")
        if not self.allowed_directions.issubset({"BUY", "SELL"}):
            raise MissingHistoricalModel(f"{self.symbol}: invalid allowed direction set.")


@dataclass(frozen=True)
class ExecutionModels:
    """Historical cash-value models, expressed in the account currency.

    profit returns signed P/L for the given side and price change.
    margin returns required margin for the candidate volume.
    swap returns signed cumulative swap from open time through end time.
    """

    profit: Callable[[str, str, float, float, float, datetime], float]
    margin: Callable[[str, str, float, float, datetime], float]
    swap: Callable[[str, str, float, datetime, datetime], float]
    carry_reserve_per_lot: Callable[[str, str, datetime], float] | None = None

    def validate(self) -> None:
        if not all(callable(value) for value in (self.profit, self.margin, self.swap)):
            raise MissingHistoricalModel("Historical profit, margin and swap models are all required.")


@dataclass
class SimulatedPosition:
    ticket: int
    candidate: SignalCandidate
    entry_time_utc: datetime
    entry_quote: float
    entry_price: float
    volume: float
    sl: float
    tp: float
    initial_sl: float
    initial_risk_price: float
    initial_risk_money: float
    risk_commitment_money: float
    risk_budget_money: float
    pre_fill_risk_money: float
    risk_sizing_mode: str
    adverse_entry_slippage_budget_points: float
    adverse_stop_slippage_budget_points: float
    adverse_entry_reference_price: float
    adverse_stop_fill_reference_price: float
    reserved_stop_risk_money: float
    stop_loss_risk_money: float
    stop_loss_risk_overshoot_money: float
    beyond_entry_slippage_budget_points: float
    beyond_stop_slippage_budget_points: float
    slippage_risk_increase_money: float
    risk_overshoot_money: float
    risk_overshoot: bool
    margin: float
    reserved_margin_money: float
    entry_commission: float
    entry_fee: float
    entry_spread: float
    entry_slippage_points: float
    last_manager_poll: datetime
    break_even_moved: bool = False
    trailing_moved: bool = False
    stop_events: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class BacktestResult:
    trades: tuple[dict, ...]
    skipped_entries: tuple[dict, ...]
    stop_events: tuple[dict, ...]
    open_positions: tuple[dict, ...]
    balance_curve: tuple[dict, ...]
    equity_curve: tuple[dict, ...]
    metrics: dict
    initial_balance: float
    final_balance: float
    final_equity: float
    max_balance_drawdown: float
    max_equity_drawdown: float
    data_gap_events: tuple[dict, ...] = ()
    state_snapshots: tuple[dict, ...] = ()


def _finite(value: float) -> bool:
    return math.isfinite(float(value))


def _validate_bar_tick_consistency(
    symbol: str,
    bars: pd.DataFrame,
    ticks: pd.DataFrame,
    spec: SymbolSpec,
    bar_price_source: str,
) -> None:
    """Fail closed unless complete overlapping M15 bars reconstruct from ticks."""
    source = str(bar_price_source).upper()
    price_sources = {"BID": "bid", "LAST": "last", "RAW_BID": "reference_raw_bid"}
    if source not in price_sources:
        raise MissingHistoricalModel(
            f"{symbol}: explicit M15 bar price source BID, RAW_BID or LAST is required."
        )
    price_column = price_sources[source]
    if price_column not in ticks.columns:
        raise MissingHistoricalModel(f"{symbol}: tick history lacks {price_column} prices.")

    if "source_sequence" in ticks.columns:
        sequence = pd.to_numeric(ticks["source_sequence"], errors="coerce")
        if sequence.isna().any() or sequence.duplicated().any():
            raise BacktestError(f"{symbol}: tick source sequence is invalid or duplicated.")
        source_order = ticks.assign(_sequence=sequence).sort_values("_sequence", kind="stable")
        if not source_order["time_utc"].is_monotonic_increasing:
            raise BacktestError(f"{symbol}: tick source sequence is out of chronological order.")

    times = ticks["time_utc"]
    first_tick, last_tick = times.min(), times.max()
    first_full_bar = first_tick if first_tick == first_tick.floor("15min") else first_tick.ceil("15min")
    end_full_bars = last_tick.floor("15min")
    if first_full_bar >= end_full_bars:
        raise MissingHistoricalModel(
            f"{symbol}: ticks do not cover a complete M15 interval for bar/tick validation."
        )

    complete_bars = bars.loc[(bars.index >= first_full_bar) & (bars.index < end_full_bars)]
    if complete_bars.empty:
        raise MissingHistoricalModel(f"{symbol}: no complete M15 bars overlap the supplied ticks.")
    time_ns = pd.DatetimeIndex(times).asi8
    bar_ns = complete_bars.index.asi8
    price_values = pd.to_numeric(ticks[price_column], errors="coerce").to_numpy(dtype=float)
    first_ns = first_full_bar.value
    end_ns = end_full_bars.value
    left_edge = int(np.searchsorted(time_ns, first_ns, side="left"))
    right_edge = int(np.searchsorted(time_ns, end_ns, side="left"))
    tolerance = max(float(spec.point), float(spec.tick_size)) * 0.5 + 1e-12
    cursor = left_edge
    for bar_open, open_ns in zip(complete_bars.index, bar_ns):
        while cursor < right_edge and time_ns[cursor] < open_ns:
            cursor += 1
        end = cursor
        bar_end_ns = open_ns + 15 * 60 * 1_000_000_000
        while end < right_edge and time_ns[end] < bar_end_ns:
            end += 1
        values = price_values[cursor:end]
        if not len(values):
            raise MissingHistoricalModel(
                f"{symbol}: no {source} ticks for M15 bar {bar_open.isoformat()} inside the supplied tick interval."
            )
        if not np.isfinite(values).all() or (values <= 0).any():
            raise MissingHistoricalModel(
                f"{symbol}: invalid {source} prices while reconstructing {bar_open.isoformat()}."
            )
        reconstructed = (float(values[0]), float(values.max()), float(values.min()), float(values[-1]))
        bar = complete_bars.iloc[int(np.searchsorted(bar_ns, open_ns))]
        expected = tuple(float(bar[column]) for column in ("Open", "High", "Low", "Close"))
        differences = [abs(actual - reference) for actual, reference in zip(reconstructed, expected)]
        if max(differences) > tolerance:
            raise BacktestError(
                f"{symbol}: M15 {source} OHLC does not reconstruct from ticks at {bar_open.isoformat()} "
                f"(max difference {max(differences):.12g}, tolerance {tolerance:.12g})."
            )
        cursor = end


def _round_tick(price: float, tick_size: float, digits: int, *, upward: bool) -> float:
    quotient = Decimal(str(price)) / Decimal(str(tick_size))
    units = quotient.to_integral_value(rounding=ROUND_CEILING if upward else ROUND_FLOOR)
    return round(float(units * Decimal(str(tick_size))), digits)


def normalize_volume(volume: float, spec: SymbolSpec) -> float:
    """Mirror order_manager.normalize_volume: round down to the broker step."""
    spec.validate()
    capped = min(float(volume), spec.volume_max)
    steps = math.floor((capped - spec.volume_min) / spec.volume_step + 1e-10)
    result = spec.volume_min + max(0, steps) * spec.volume_step
    decimals = max(0, min(8, len(str(spec.volume_step).split(".")[-1].rstrip("0"))))
    result = round(result, decimals)
    if result < spec.volume_min - 1e-10 or result > spec.volume_max + 1e-10:
        raise BacktestError(f"{spec.symbol}: normalized volume outside broker constraints.")
    return result


def validate_stops(
    direction: str,
    bid: float,
    ask: float,
    sl: float,
    tp: float,
    spec: SymbolSpec,
) -> tuple[float, float]:
    """Mirror the production stop rounding and stop/freeze distance checks."""
    min_distance = max(spec.stops_level_points, spec.freeze_level_points) * spec.point
    min_distance = max(min_distance, spec.tick_size)
    if direction == "BUY":
        sl = _round_tick(sl, spec.tick_size, spec.digits, upward=False)
        tp = _round_tick(tp, spec.tick_size, spec.digits, upward=True)
        if not sl < bid or bid - sl + 1e-12 < min_distance:
            raise BacktestError("BUY SL is on the wrong side or inside broker distance.")
        if not tp > ask or tp - bid + 1e-12 < min_distance:
            raise BacktestError("BUY TP is on the wrong side or inside broker distance.")
    elif direction == "SELL":
        sl = _round_tick(sl, spec.tick_size, spec.digits, upward=True)
        tp = _round_tick(tp, spec.tick_size, spec.digits, upward=False)
        if not sl > ask or sl - ask + 1e-12 < min_distance:
            raise BacktestError("SELL SL is on the wrong side or inside broker distance.")
        if not tp < bid or ask - tp + 1e-12 < min_distance:
            raise BacktestError("SELL TP is on the wrong side or inside broker distance.")
    else:
        raise BacktestError(f"Unknown direction: {direction!r}")
    return sl, tp


def _net_stats(trades: list[dict]) -> dict:
    values = [float(row["net_profit"]) for row in trades]
    winners = [value for value in values if value > 0]
    losers = [value for value in values if value < 0]
    gross_profit = sum(winners)
    gross_loss = sum(losers)
    count = len(values)
    return {
        "count": count,
        "wins": len(winners),
        "losses": len(losers),
        "breakeven": count - len(winners) - len(losers),
        "win_rate_pct": (len(winners) / count * 100.0) if count else None,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "net_profit": sum(values),
        "profit_factor": gross_profit / abs(gross_loss) if gross_loss else None,
        "expectancy": sum(values) / count if count else None,
        "average_win": sum(winners) / len(winners) if winners else None,
        "average_loss": abs(sum(losers) / len(losers)) if losers else None,
        "gross_pnl": sum(float(row["gross_profit"]) for row in trades),
        "commission": sum(float(row["commission"]) for row in trades),
        "swap": sum(float(row["swap"]) for row in trades),
        "fee": sum(float(row["fee"]) for row in trades),
        "average_net_R": (
            sum(float(row["net_R"]) for row in trades if row.get("net_R") is not None)
            / sum(row.get("net_R") is not None for row in trades)
            if any(row.get("net_R") is not None for row in trades) else None
        ),
    }


def _grouped_stats(trades: list[dict], key_function: Callable) -> dict:
    groups: dict[str, list[dict]] = {}
    for row in trades:
        key = str(key_function(row))
        groups.setdefault(key, []).append(row)
    return {key: _net_stats(values) for key, values in sorted(groups.items())}


def _drawdown(points: list[dict], key: str) -> float:
    peak = -math.inf
    maximum = 0.0
    for point in points:
        value = float(point[key])
        peak = max(peak, value)
        maximum = max(maximum, peak - value)
    return maximum


def _as_utc(value) -> datetime:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise BacktestError("All simulator times must include a timezone.")
    return stamp.tz_convert("UTC").to_pydatetime()


def utc_risk_day(at: datetime) -> str:
    if at.utcoffset() is None:
        raise BacktestError("Daily risk requires an aware execution timestamp.")
    return at.astimezone(timezone.utc).date().isoformat()


def _stop_improves(direction: str, current_sl: float, desired_sl: float) -> bool:
    return (current_sl <= 0 or desired_sl > current_sl) if direction == "BUY" else (
        current_sl <= 0 or desired_sl < current_sl
    )


def _try_move_stop(position: SimulatedPosition, desired: float, bid: float, ask: float, spec: SymbolSpec) -> float | None:
    direction = position.candidate.direction
    desired = _round_tick(desired, spec.tick_size, spec.digits, upward=(direction == "SELL"))
    minimum = max(spec.stops_level_points, spec.freeze_level_points) * spec.point
    minimum = max(minimum, spec.tick_size)
    current_price = bid if direction == "BUY" else ask
    if direction == "BUY":
        if desired >= current_price or current_price - desired + 1e-12 < minimum:
            return None
    elif desired <= current_price or desired - current_price + 1e-12 < minimum:
        return None
    if not _stop_improves(direction, position.sl, desired):
        return None
    return desired


def _manage_stop(
    position: SimulatedPosition,
    bid: float,
    ask: float,
    spec: SymbolSpec,
    at_utc: datetime,
    *,
    enable_break_even: bool = True,
    enable_trailing: bool = True,
) -> dict | None:
    symbol = position.candidate.symbol
    settings = STRATEGY_CONFIG.get(symbol)
    if settings is None or position.initial_risk_price <= 0:
        return None
    is_buy = position.candidate.direction == "BUY"
    current_price = bid if is_buy else ask
    distance = current_price - position.entry_price if is_buy else position.entry_price - current_price
    profit_r = distance / position.initial_risk_price

    trigger = float(settings["BE_TRIGGER_R"])
    lock = float(settings["BE_LOCK_R"])
    if enable_break_even and not position.break_even_moved and profit_r >= trigger and lock >= 0:
        desired = (
            position.entry_price + position.initial_risk_price * lock
            if is_buy else position.entry_price - position.initial_risk_price * lock
        )
        stop = _try_move_stop(position, desired, bid, ask, spec)
        if stop is not None:
            position.sl = stop
            position.break_even_moved = True
            return {"time_utc": at_utc.isoformat(), "symbol": symbol, "ticket": position.ticket,
                    "manager": "BREAK_EVEN", "profit_r": profit_r, "new_sl": stop}

    trigger = float(settings["TRAILING_TRIGGER_R"])
    distance_r = float(settings["TRAILING_DISTANCE_R"])
    min_step_r = float(settings["TRAILING_MIN_STEP_R"])
    if enable_trailing and profit_r >= trigger and distance_r > 0 and min_step_r > 0:
        offset = position.initial_risk_price * distance_r
        desired = current_price - offset if is_buy else current_price + offset
        if position.sl:
            step = desired - position.sl if is_buy else position.sl - desired
            if step + 1e-12 < position.initial_risk_price * min_step_r:
                return None
        stop = _try_move_stop(position, desired, bid, ask, spec)
        if stop is not None:
            position.sl = stop
            position.trailing_moved = True
            return {"time_utc": at_utc.isoformat(), "symbol": symbol, "ticket": position.ticket,
                    "manager": "TRAILING", "profit_r": profit_r, "new_sl": stop}
    return None


def run_backtest(
    bars_by_symbol: Mapping[str, pd.DataFrame],
    ticks_by_symbol: Mapping[str, pd.DataFrame],
    specs: Mapping[str, SymbolSpec],
    *,
    starting_equity: float,
    models: ExecutionModels,
    candidates: list[SignalCandidate] | None = None,
    config: BacktestConfig | None = None,
    required_symbols: tuple[str, ...] | None = None,
    bar_price_source_by_symbol: Mapping[str, str] | None = None,
    snapshot_times_utc: tuple[datetime | pd.Timestamp, ...] = (),
) -> BacktestResult:
    """Replay unchanged M15 signals against chronologically ordered bid/ask ticks.

    The function never opens a real position. Missing historical specs/cost
    models raise before simulation instead of returning deceptively precise
    results.
    """
    config = config or BacktestConfig()
    if not _finite(starting_equity) or starting_equity <= 0:
        raise BacktestError("starting_equity must be a positive, explicit value.")
    numeric_limits = (
        config.risk_per_trade_pct,
        config.max_total_risk_pct,
        config.daily_loss_limit_pct,
    )
    if any(not _finite(value) or value <= 0 for value in numeric_limits):
        raise BacktestError("Risk and daily-loss percentages must be finite and positive.")
    if config.max_open_positions < 1:
        raise BacktestError("max_open_positions must be at least one.")
    if config.position_poll_seconds < 1 or config.equity_curve_sample_seconds < 1:
        raise BacktestError("Polling and equity sampling intervals must be positive.")
    if config.critical_tick_gap_seconds < 1:
        raise BacktestError("critical_tick_gap_seconds must be positive.")
    if config.risk_sizing_mode not in {"current_quote", "adverse_execution_budget"}:
        raise BacktestError("risk_sizing_mode must be current_quote or adverse_execution_budget.")
    if any(
        not _finite(value) or float(value) < 0
        for value in (
            config.adverse_entry_slippage_budget_points,
            config.adverse_stop_slippage_budget_points,
        )
    ):
        raise BacktestError("Adverse execution budgets must be finite, non-negative point values.")
    if config.risk_sizing_mode == "current_quote" and (
        config.adverse_entry_slippage_budget_points or config.adverse_stop_slippage_budget_points
    ):
        raise BacktestError("Slippage budgets require risk_sizing_mode='adverse_execution_budget'.")
    models.validate()
    if config.strict_execution_risk and (
        config.risk_sizing_mode != "adverse_execution_budget" or not callable(models.carry_reserve_per_lot)
    ):
        raise MissingHistoricalModel("Strict replay requires adverse-execution sizing and an explicit carry reserve.")

    symbols = tuple(required_symbols or sorted(set(bars_by_symbol) | set(ticks_by_symbol)))
    if not symbols:
        raise BacktestError("No symbols supplied.")
    if bar_price_source_by_symbol is None:
        raise MissingHistoricalModel(
            "Explicit historical M15 bar price sources (BID, RAW_BID or LAST) are required for execution replay."
        )
    absent = set(symbols).difference(bars_by_symbol) | set(symbols).difference(ticks_by_symbol)
    absent_specs = set(symbols).difference(specs)
    absent_sources = set(symbols).difference(bar_price_source_by_symbol)
    if absent or absent_specs or absent_sources:
        raise MissingHistoricalModel(
            f"Missing bars/ticks/specs/bar price sources for symbols: "
            f"{sorted(absent | absent_specs | absent_sources)}"
        )
    for symbol in symbols:
        spread_limit = config.max_spread.get(symbol)
        if spread_limit is None or not _finite(spread_limit) or spread_limit < 0:
            raise MissingHistoricalModel(f"{symbol}: an explicit finite spread limit is required.")

    bars: dict[str, pd.DataFrame] = {}
    ticks: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        try:
            bars[symbol] = normalize_rates(bars_by_symbol[symbol])
            ticks[symbol] = normalize_ticks(ticks_by_symbol[symbol])
        except MarketDataError as exc:
            raise BacktestError(f"{symbol}: {exc}") from exc
        specs[symbol].validate()
        if config.strict_execution_risk and specs[symbol].slippage_points > min(
            config.adverse_entry_slippage_budget_points, config.adverse_stop_slippage_budget_points
        ):
            raise MissingHistoricalModel(f"{symbol}: modeled slippage exceeds the declared buffers.")
        if symbol not in STRATEGY_CONFIG:
            raise BacktestError(f"{symbol}: no unchanged production strategy configuration.")
        if not len(bars[symbol]) or not len(ticks[symbol]):
            raise BacktestError(f"{symbol}: insufficient bars or ticks.")
        _validate_bar_tick_consistency(
            symbol,
            bars[symbol],
            ticks[symbol],
            specs[symbol],
            bar_price_source_by_symbol[symbol],
        )

    tick_starts = {symbol: ticks[symbol]["time_utc"].min() for symbol in symbols}
    tick_ends = {symbol: ticks[symbol]["time_utc"].max() for symbol in symbols}
    bar_times_ns_by_symbol = {
        symbol: bars[symbol].index.asi8 for symbol in symbols
    }

    if candidates is None:
        candidates = build_signal_candidates(
            {symbol: bars[symbol] for symbol in symbols},
            start_times_by_symbol=tick_starts,
            end_times_by_symbol={
                symbol: tick_ends[symbol] for symbol in symbols
            },
        )
    else:
        for candidate in candidates:
            if candidate.symbol not in tick_starts:
                continue
            signal_time = _as_utc(candidate.signal_time_utc)
            if signal_time < tick_starts[candidate.symbol] or signal_time > tick_ends[candidate.symbol]:
                raise BacktestError(
                    f"{candidate.symbol}: candidate at {signal_time.isoformat()} is outside supplied tick coverage."
                )
    candidates = sorted(candidates, key=lambda c: (c.signal_time_utc, c.symbol))
    candidates_by_symbol: dict[str, list[SignalCandidate]] = {symbol: [] for symbol in symbols}
    for candidate in candidates:
        if candidate.symbol not in candidates_by_symbol:
            continue
        candidates_by_symbol[candidate.symbol].append(candidate)

    symbol_order = {symbol: index for index, symbol in enumerate(PAIRS)}
    def symbol_tick_events(symbol: str):
        frame = ticks[symbol]
        times = frame["time_utc"].array
        bids = frame["bid"].to_numpy(copy=False)
        asks = frame["ask"].to_numpy(copy=False)
        for at, bid, ask in zip(times, bids, asks):
            # normalize_ticks already guarantees aware, sorted UTC values;
            # retain pandas' UTC Timestamp for the hot path instead of
            # allocating a Python datetime for each of millions of ticks.
            yield (at, symbol, float(bid), float(ask))

    tick_events = heapq.merge(
        *(symbol_tick_events(symbol) for symbol in symbols),
        key=lambda event: (event[0], symbol_order.get(event[1], len(symbol_order)), event[1]),
    )
    try:
        first_tick = next(tick_events)
    except StopIteration:
        raise BacktestError("No executable ticks in supplied interval.")

    balance = float(starting_equity)
    initial_balance = balance
    open_positions: dict[str, SimulatedPosition] = {}
    last_quotes: dict[str, tuple[float, float, datetime]] = {}
    closed_trades: list[dict] = []
    skipped: list[dict] = []
    stop_events: list[dict] = []
    data_gap_events: list[dict] = []
    state_snapshots: list[dict] = []
    balance_curve = [{"time_utc": first_tick[0].isoformat(), "balance": balance}]
    equity_curve: list[dict] = []
    daily_closed_pnl: dict[str, float] = {}
    daily_entry_costs: dict[str, float] = {}
    locked_risk_days: set[str] = set()
    last_executed_signal: dict[tuple[str, str], datetime] = {}
    candidate_cursor = {symbol: 0 for symbol in symbols}
    seen_signal_keys: set[tuple[str, pd.Timestamp]] = set()
    next_ticket = 1
    entry_risk_checks: list[dict] = []
    max_eq_dd = 0.0
    peak_equity = float(starting_equity)
    last_curve_sample: datetime | None = None
    last_equity = float(starting_equity)
    monthly_equity_peaks: dict[str, float] = {}
    monthly_equity_drawdowns: dict[str, float] = {}
    monthly_equity_anchors: dict[str, float] = {}
    previous_tick_by_symbol: dict[str, tuple[datetime, float, float]] = {}
    last_processed_time: datetime | None = None
    stop_at_critical_gap = False
    snapshot_targets = sorted(_as_utc(value) for value in snapshot_times_utc)
    snapshot_cursor = 0

    def open_float(position: SimulatedPosition, now: datetime) -> float:
        quote = last_quotes.get(position.candidate.symbol)
        if quote is None:
            return 0.0
        bid, ask, _ = quote
        exit_mark = bid if position.candidate.direction == "BUY" else ask
        gross = models.profit(
            position.candidate.symbol, position.candidate.direction,
            position.volume, position.entry_price, exit_mark, now,
        )
        swap = models.swap(
            position.candidate.symbol, position.candidate.direction,
            position.volume, position.entry_time_utc, now,
        )
        gross, swap = float(gross), float(swap)
        if not _finite(gross) or not _finite(swap):
            raise BacktestError("Historical profit/swap model returned a non-finite mark.")
        return gross + swap

    def equity(now: datetime) -> float:
        return balance + sum(open_float(position, now) for position in open_positions.values())

    def record_curve(now: datetime, *, force: bool = False) -> None:
        nonlocal last_curve_sample, last_equity, max_eq_dd, peak_equity
        value = equity(now)
        peak_equity = max(peak_equity, value)
        max_eq_dd = max(max_eq_dd, peak_equity - value)
        month = now.strftime("%Y-%m")
        if month not in monthly_equity_peaks:
            anchor = monthly_equity_anchors.get(
                month,
                last_equity if last_curve_sample is not None else float(starting_equity),
            )
            monthly_equity_peaks[month] = anchor
            monthly_equity_drawdowns[month] = 0.0
        monthly_equity_peaks[month] = max(monthly_equity_peaks[month], value)
        monthly_equity_drawdowns[month] = max(
            monthly_equity_drawdowns[month], monthly_equity_peaks[month] - value
        )
        sample_due = (
            last_curve_sample is None
            or (now - last_curve_sample).total_seconds() >= config.equity_curve_sample_seconds
        )
        if force or sample_due:
            equity_curve.append({"time_utc": now.isoformat(), "equity": value})
            last_curve_sample = now
        last_equity = value

    def active_risk() -> float:
        return sum(position.risk_commitment_money for position in open_positions.values())

    def current_margin() -> float:
        return sum(position.reserved_margin_money for position in open_positions.values())

    def mark_daily_loss(now: datetime) -> bool:
        today = utc_risk_day(now)
        if today in locked_risk_days:
            return True
        floating = sum(open_float(position, now) for position in open_positions.values())
        daily_pnl = daily_closed_pnl.get(today, 0.0) + daily_entry_costs.get(today, 0.0) + floating
        current_equity = max(equity(now), 0.0)
        limited = daily_pnl <= -(current_equity * config.daily_loss_limit_pct / 100.0)
        if limited and config.strict_execution_risk:
            locked_risk_days.add(today)
        return limited

    def skip(candidate: SignalCandidate, now: datetime, reason: str) -> None:
        skipped.append({
            "time_utc": now.isoformat(),
            "symbol": candidate.symbol,
            "direction": candidate.direction,
            "signal_time_utc": candidate.signal_time_utc.isoformat(),
            "reason": reason,
        })

    def snapshot_position(position: SimulatedPosition, at: datetime, status: str) -> dict:
        quote = last_quotes.get(position.candidate.symbol)
        bid, ask = quote[0], quote[1]
        mark = bid if position.candidate.direction == "BUY" else ask
        return {
            "simulated_ticket": position.ticket,
            "symbol": position.candidate.symbol,
            "direction": position.candidate.direction,
            "signal_time_utc": position.candidate.signal_time_utc.isoformat(),
            "entry_time_utc": position.entry_time_utc.isoformat(),
            "entry_quote": position.entry_quote,
            "entry_price": position.entry_price,
            "last_mark_price": mark,
            "last_verified_time_utc": at.isoformat(),
            "entry_spread": position.entry_spread,
            "entry_slippage_points": position.entry_slippage_points,
            "volume": position.volume,
            "initial_risk_money": position.initial_risk_money,
            "risk_commitment_money": position.risk_commitment_money,
            "initial_risk_price": position.initial_risk_price,
            "risk_budget_money": position.risk_budget_money,
            "pre_fill_risk_money": position.pre_fill_risk_money,
            "risk_sizing_mode": position.risk_sizing_mode,
            "adverse_entry_slippage_budget_points": position.adverse_entry_slippage_budget_points,
            "adverse_stop_slippage_budget_points": position.adverse_stop_slippage_budget_points,
            "adverse_entry_reference_price": position.adverse_entry_reference_price,
            "adverse_stop_fill_reference_price": position.adverse_stop_fill_reference_price,
            "reserved_stop_risk_money": position.reserved_stop_risk_money,
            "stop_loss_risk_money": position.stop_loss_risk_money,
            "stop_loss_risk_overshoot_money": position.stop_loss_risk_overshoot_money,
            "beyond_entry_slippage_budget_points": position.beyond_entry_slippage_budget_points,
            "beyond_stop_slippage_budget_points": position.beyond_stop_slippage_budget_points,
            "slippage_risk_increase_money": position.slippage_risk_increase_money,
            "risk_overshoot_money": position.risk_overshoot_money,
            "risk_overshoot": position.risk_overshoot,
            "margin_requirement_hypothetical": position.margin,
            "reserved_margin_hypothetical": position.reserved_margin_money,
            "initial_sl": position.initial_sl,
            "sl": position.sl,
            "tp": position.tp,
            "floating_gross_and_swap": open_float(position, at),
            "break_even_moved": position.break_even_moved,
            "trailing_moved": position.trailing_moved,
            "last_manager_poll_utc": position.last_manager_poll.isoformat(),
            "stop_events": list(position.stop_events),
            "status": status,
        }

    def gap_classification(previous_at: datetime, now: datetime, symbol: str) -> tuple[bool, str, list[str]]:
        duration = (now - previous_at).total_seconds()
        if duration <= config.critical_tick_gap_seconds:
            return False, "below_critical_threshold", []
        bar_ns = bar_times_ns_by_symbol[symbol]
        left = int(np.searchsorted(bar_ns, pd.Timestamp(previous_at).value, side="right"))
        right = int(np.searchsorted(bar_ns, pd.Timestamp(now).value, side="right"))
        inside = bar_ns[left:right]
        bar_times = [pd.Timestamp(value, tz="UTC").isoformat() for value in inside[:8]]
        spans_weekend = (now.date() - previous_at.date()).days >= 2 or (
            previous_at.weekday() >= 5 and now.date() != previous_at.date()
        )
        if not len(inside):
            return False, "no_m15_bar_open_in_interval", bar_times
        if spans_weekend:
            threshold_ns = config.critical_tick_gap_seconds * 1_000_000_000
            elapsed_from_open = pd.Timestamp(now).value - inside
            if not bool((elapsed_from_open >= threshold_ns).any()):
                return False, "expected_weekend_reopen", bar_times
        return True, "critical_m15_interval_without_quotes", bar_times

    for now, symbol, bid, ask in chain((first_tick,), tick_events):
        if not all(_finite(value) and value > 0 for value in (bid, ask)) or ask < bid:
            raise BacktestError(f"{symbol}: invalid quote at {now.isoformat()}.")
        while snapshot_cursor < len(snapshot_targets) and snapshot_targets[snapshot_cursor] <= now:
            boundary = snapshot_targets[snapshot_cursor]
            if last_processed_time is not None:
                boundary_equity = equity(last_processed_time)
                monthly_equity_anchors[boundary.strftime("%Y-%m")] = boundary_equity
                state_snapshots.append({
                    "boundary_utc": boundary.isoformat(),
                    "last_verified_tick_utc": last_processed_time.isoformat(),
                    "balance": balance,
                    "equity": boundary_equity,
                    "risk_state": {
                        "risk_per_trade_pct": config.risk_per_trade_pct,
                        "max_total_risk_pct": config.max_total_risk_pct,
                        "max_open_positions": config.max_open_positions,
                        "daily_loss_limit_pct": config.daily_loss_limit_pct,
                        "active_initial_risk_money": active_risk(),
                        "active_margin_hypothetical": current_margin(),
                        "daily_closed_pnl_by_utc_date": dict(daily_closed_pnl),
                        "daily_entry_costs_by_utc_date": dict(daily_entry_costs),
                    },
                    "cooldown_last_execution_by_symbol_direction": {
                        f"{symbol}:{direction}": at.isoformat()
                        for (symbol, direction), at in last_executed_signal.items()
                    },
                    "open_positions": [
                        snapshot_position(position, last_processed_time, "OPEN_AT_BOUNDARY")
                        for position in open_positions.values()
                    ],
                })
            snapshot_cursor += 1

        previous = previous_tick_by_symbol.get(symbol)
        if previous is not None:
            previous_at, _, _ = previous
            is_critical, gap_reason, bar_times = gap_classification(previous_at, now, symbol)
            gap_seconds = (now - previous_at).total_seconds()
            if gap_seconds > config.critical_tick_gap_seconds:
                has_open_position = bool(open_positions)
                gap_event = {
                    "symbol": symbol,
                    "gap_start_utc": previous_at.isoformat(),
                    "gap_end_utc": now.isoformat(),
                    "duration_seconds": gap_seconds,
                    "critical": is_critical,
                    "classification": gap_reason,
                    "m15_bar_opens_in_interval_first_8": bar_times,
                    "m15_bar_open_count_in_interval": int(
                        np.searchsorted(bar_times_ns_by_symbol[symbol], pd.Timestamp(now).value, side="right")
                        - np.searchsorted(bar_times_ns_by_symbol[symbol], pd.Timestamp(previous_at).value, side="right")
                    ),
                    "open_position_count_at_gap": len(open_positions),
                }
                if is_critical and has_open_position:
                    verified_at = previous_at
                    gap_event["status"] = "indeterminate_position_open_at_gap"
                    gap_event["last_verified_time_utc"] = verified_at.isoformat()
                    gap_event["preserved_positions"] = [
                        snapshot_position(position, verified_at, "INDETERMINATE_AT_GAP")
                        for position in open_positions.values()
                    ]
                    data_gap_events.append(gap_event)
                    stop_at_critical_gap = True
                    break
                if is_critical:
                    gap_event["status"] = "excluded_no_open_position"
                else:
                    gap_event["status"] = "expected_market_closure_or_reopen"
                data_gap_events.append(gap_event)

                # A signal that became executable only during an unquoted
                # interval expires. The quote at exactly `now` may still serve
                # a signal timestamped at that same instant.
                candidate_list = candidates_by_symbol[symbol]
                cursor = candidate_cursor[symbol]
                while cursor < len(candidate_list):
                    candidate = candidate_list[cursor]
                    signal_at = _as_utc(candidate.signal_time_utc)
                    if signal_at >= now:
                        break
                    cursor += 1
                    if signal_at <= previous_at:
                        skip(candidate, now, "unprocessed_signal_before_data_gap")
                    else:
                        skip(candidate, now, "critical_tick_gap" if is_critical else "market_closure_gap")
                candidate_cursor[symbol] = cursor

        previous_tick_by_symbol[symbol] = (now, bid, ask)
        spec = specs[symbol]
        last_quotes[symbol] = (bid, ask, now)

        position = open_positions.get(symbol)
        if position is not None:
            direction = position.candidate.direction
            executable = bid if direction == "BUY" else ask
            exit_reason = None
            if direction == "BUY":
                if executable <= position.sl:
                    exit_reason = "SL"
                elif executable >= position.tp:
                    exit_reason = "TP"
            else:
                if executable >= position.sl:
                    exit_reason = "SL"
                elif executable <= position.tp:
                    exit_reason = "TP"

            if exit_reason:
                slip = spec.slippage_points * spec.point
                exit_price = executable - slip if direction == "BUY" else executable + slip
                gross = float(models.profit(symbol, direction, position.volume, position.entry_price, exit_price, now))
                swap = float(models.swap(symbol, direction, position.volume, position.entry_time_utc, now))
                if not _finite(gross) or not _finite(swap):
                    raise BacktestError("Historical profit/swap model returned a non-finite close result.")
                exit_commission = spec.commission_per_lot_side * position.volume
                exit_fee = spec.fee_per_lot_side * position.volume
                net = gross + swap - position.entry_commission - exit_commission - position.entry_fee - exit_fee
                realized_loss = max(0.0, -net)
                loss_beyond_modeled_stop = max(
                    0.0, realized_loss - position.stop_loss_risk_money
                )
                balance += gross + swap - exit_commission - exit_fee
                today = utc_risk_day(now)
                # Entry commission/fee were attributed to their actual entry
                # date above. Add only the exit-date cash flows here.
                daily_closed_pnl[today] = daily_closed_pnl.get(today, 0.0) + (
                    gross + swap - exit_commission - exit_fee
                )
                closed_trades.append({
                    "simulated_ticket": position.ticket,
                    "symbol": symbol,
                    "direction": direction,
                    "signal_time_utc": position.candidate.signal_time_utc.isoformat(),
                    "entry_time_utc": position.entry_time_utc.isoformat(),
                    "exit_time_utc": now.isoformat(),
                    "duration_seconds": (now - position.entry_time_utc).total_seconds(),
                    "volume": position.volume,
                    "entry_quote": position.entry_quote,
                    "entry_price": position.entry_price,
                    "exit_price": exit_price,
                    "entry_spread": position.entry_spread,
                    "entry_slippage_points": position.entry_slippage_points,
                    "exit_slippage_points": spec.slippage_points,
                    "initial_sl": position.initial_sl,
                    "final_sl": position.sl,
                    "tp": position.tp,
                    "exit_reason": exit_reason,
                    "stop_classification": (
                        "DYNAMIC_SL" if exit_reason == "SL" and position.sl != position.initial_sl
                        else "INITIAL_SL" if exit_reason == "SL" else exit_reason
                    ),
                    "gross_profit": gross,
                    "commission": -(position.entry_commission + exit_commission),
                    "fee": -(position.entry_fee + exit_fee),
                    "swap": swap,
                    "net_profit": net,
                    "realized_loss_money": realized_loss,
                    "realized_loss_beyond_modeled_stop_money": loss_beyond_modeled_stop,
                    "initial_risk_money": position.initial_risk_money,
                    "risk_commitment_money": position.risk_commitment_money,
                    "risk_budget_money": position.risk_budget_money,
                    "pre_fill_risk_money": position.pre_fill_risk_money,
                    "risk_sizing_mode": position.risk_sizing_mode,
                    "adverse_entry_slippage_budget_points": position.adverse_entry_slippage_budget_points,
                    "adverse_stop_slippage_budget_points": position.adverse_stop_slippage_budget_points,
                    "reserved_stop_risk_money": position.reserved_stop_risk_money,
                    "stop_loss_risk_money": position.stop_loss_risk_money,
                    "stop_loss_risk_overshoot_money": position.stop_loss_risk_overshoot_money,
                    "beyond_entry_slippage_budget_points": position.beyond_entry_slippage_budget_points,
                    "beyond_stop_slippage_budget_points": position.beyond_stop_slippage_budget_points,
                    "slippage_risk_increase_money": position.slippage_risk_increase_money,
                    "risk_overshoot_money": position.risk_overshoot_money,
                    "risk_overshoot": position.risk_overshoot,
                    "margin_requirement_hypothetical": position.margin,
                    "reserved_margin_hypothetical": position.reserved_margin_money,
                    "net_R": net / position.initial_risk_money if position.initial_risk_money > 0 else None,
                    "break_even_moved": position.break_even_moved,
                    "trailing_moved": position.trailing_moved,
                    "deal_comment": "simulated",
                })
                del open_positions[symbol]
                balance_curve.append({"time_utc": now.isoformat(), "balance": balance})
                record_curve(now, force=True)
                position = None

        # Production checks Break Even and then Trailing on a five-second
        # supervisor cadence, after checking whether the old stop/TP was hit.
        position = open_positions.get(symbol)
        if position is not None:
            if (now - position.last_manager_poll).total_seconds() >= config.position_poll_seconds:
                position.last_manager_poll = now
                event = _manage_stop(
                    position,
                    bid,
                    ask,
                    spec,
                    now,
                    enable_break_even=config.enable_break_even,
                    enable_trailing=config.enable_trailing,
                )
                if event is not None:
                    position.stop_events.append(event)
                    stop_events.append(event)

        candidate_list = candidates_by_symbol[symbol]
        cursor = candidate_cursor[symbol]
        while cursor < len(candidate_list) and _as_utc(candidate_list[cursor].signal_time_utc) <= now:
            candidate = candidate_list[cursor]
            cursor += 1
            if candidate.key in seen_signal_keys:
                skip(candidate, now, "duplicate_signal")
                continue
            seen_signal_keys.add(candidate.key)
            if candidate.direction not in spec.allowed_directions:
                skip(candidate, now, "broker_direction_restricted")
                continue
            if symbol in open_positions:
                skip(candidate, now, "position_already_open_for_symbol")
                continue
            if len(open_positions) >= config.max_open_positions:
                skip(candidate, now, "max_open_positions")
                continue
            if mark_daily_loss(now):
                skip(candidate, now, "daily_loss_limit")
                continue
            cooldown_minutes = float(STRATEGY_CONFIG[symbol].get("COOLDOWN_MINUTES", 0) or 0)
            if not _finite(cooldown_minutes) or cooldown_minutes < 0:
                raise BacktestError(f"{symbol}: invalid configured cooldown.")
            previous_execution = last_executed_signal.get((symbol, candidate.direction))
            if (
                cooldown_minutes > 0
                and previous_execution is not None
                and (now - previous_execution).total_seconds() < cooldown_minutes * 60
            ):
                skip(candidate, now, "direction_cooldown")
                continue
            spread = ask - bid
            maximum_spread = config.max_spread.get(symbol)
            if not _finite(spread) or spread < 0 or (maximum_spread is not None and spread > maximum_spread):
                skip(candidate, now, "spread_limit")
                continue
            try:
                sl, tp = validate_stops(candidate.direction, bid, ask, candidate.sl, candidate.tp, spec)
            except BacktestError as exc:
                skip(candidate, now, f"invalid_stops:{exc}")
                continue

            # The default mode matches production order_manager: size from the
            # executable quote, then apply slippage. The research-only mode
            # reserves for adverse entry and SL fills before sizing.
            entry_quote = ask if candidate.direction == "BUY" else bid
            per_lot_loss = abs(float(models.profit(symbol, candidate.direction, 1.0, entry_quote, sl, now)))
            if not _finite(per_lot_loss) or per_lot_loss <= 0:
                skip(candidate, now, "risk_model_invalid")
                continue
            current_equity = equity(now)
            per_trade_risk_ceiling = current_equity * config.risk_per_trade_pct / 100.0
            aggregate_risk_remaining = (
                current_equity * config.max_total_risk_pct / 100.0 - active_risk()
            )
            risk_budget = min(per_trade_risk_ceiling, aggregate_risk_remaining)
            if not _finite(risk_budget) or risk_budget <= 0:
                skip(candidate, now, "aggregate_risk_limit")
                continue
            risk_tolerance = 0.0 if config.strict_execution_risk else max(0.01, risk_budget * 1e-6)
            reserved_stop_risk = 0.0
            reserved_margin = 0.0
            carry_per_lot = 0.0
            if config.strict_execution_risk:
                reserve = models.carry_reserve_per_lot(symbol, candidate.direction, now)
                if reserve is None or not _finite(reserve) or float(reserve) < 0:
                    raise MissingHistoricalModel(f"{symbol}: invalid or unknown carry reserve at {now.isoformat()}.")
                carry_per_lot = float(reserve)
            if config.risk_sizing_mode == "adverse_execution_budget":
                try:
                    estimate = estimate_conservative_volume(
                        direction=candidate.direction,
                        quote_price=entry_quote,
                        stop_price=sl,
                        equity=current_equity,
                        risk_budget_money=risk_budget,
                        point=spec.point,
                        entry_slippage_budget_points=config.adverse_entry_slippage_budget_points,
                        stop_slippage_budget_points=config.adverse_stop_slippage_budget_points,
                        volume_min=spec.volume_min,
                        volume_max=spec.volume_max,
                        volume_step=spec.volume_step,
                        commission_per_lot_side=spec.commission_per_lot_side,
                        fee_per_lot_side=spec.fee_per_lot_side,
                        available_margin=max(0.0, current_equity - current_margin()),
                        profit_per_lot=lambda entry, exit: models.profit(
                            symbol, candidate.direction, 1.0, entry, exit, now
                        ),
                        margin_for_volume=lambda volume, price: models.margin(
                            symbol, candidate.direction, volume, price, now
                        ),
                        carry_reserve_per_lot=carry_per_lot,
                        strict=config.strict_execution_risk,
                    )
                except SizingRejected as exc:
                    skip(candidate, now, exc.reason)
                    continue
                volume = estimate.volume
                reserved_stop_risk = estimate.reserved_risk_money
                reserved_margin = estimate.margin_requirement
                if config.strict_execution_risk:
                    candidate_loss = models.profit(
                        symbol, candidate.direction, volume,
                        estimate.adverse_entry_price, estimate.adverse_stop_price, now,
                    )
                    if candidate_loss is None or not _finite(candidate_loss) or float(candidate_loss) >= 0:
                        skip(candidate, now, "risk_model_invalid")
                        continue
                    reserved_stop_risk = -float(candidate_loss) + volume * estimate.round_trip_cost_per_lot
                    if reserved_stop_risk > risk_budget:
                        skip(candidate, now, "valued_candidate_exceeds_risk_budget")
                        continue
            else:
                raw_volume = risk_budget / per_lot_loss
                volume = normalize_volume(raw_volume, spec)
                reserved_margin = float(models.margin(symbol, candidate.direction, volume, entry_quote, now))
                reserved_stop_risk = (
                    per_lot_loss + 2.0 * (spec.commission_per_lot_side + spec.fee_per_lot_side)
                ) * volume

            pre_fill_risk = abs(float(models.profit(symbol, candidate.direction, volume, entry_quote, sl, now)))
            if not _finite(pre_fill_risk) or pre_fill_risk <= 0:
                skip(candidate, now, "risk_model_invalid")
                continue
            if config.risk_sizing_mode == "current_quote" and pre_fill_risk > risk_budget + risk_tolerance:
                skip(candidate, now, "minimum_volume_exceeds_risk_budget")
                continue
            planned_risk_commitment = (
                pre_fill_risk if config.risk_sizing_mode == "current_quote" else reserved_stop_risk
            )
            if active_risk() + planned_risk_commitment > current_equity * config.max_total_risk_pct / 100.0 + risk_tolerance:
                skip(candidate, now, "aggregate_risk_limit")
                continue
            margin = float(models.margin(symbol, candidate.direction, volume, entry_quote, now))
            if not _finite(margin) or margin < 0 or not _finite(reserved_margin) or reserved_margin < 0:
                skip(candidate, now, "margin_model_invalid")
                continue
            if current_margin() + reserved_margin > current_equity:
                skip(candidate, now, "insufficient_free_margin")
                continue

            entry_slippage = spec.slippage_points * spec.point
            entry_price = entry_quote + entry_slippage if candidate.direction == "BUY" else entry_quote - entry_slippage
            actual_risk = abs(float(models.profit(symbol, candidate.direction, volume, entry_price, sl, now)))
            if not _finite(actual_risk) or actual_risk <= 0:
                raise BacktestError(
                    f"{symbol}: invalid post-fill risk after simulated slippage at {now.isoformat()}."
                )
            # Preserve the prior model's portfolio accounting: current_quote
            # commits the post-fill SL risk; the conservative model commits the
            # full pre-submission adverse-execution reserve.
            risk_commitment = (
                actual_risk if config.risk_sizing_mode == "current_quote" else reserved_stop_risk
            )
            slippage_risk_increase = actual_risk - pre_fill_risk
            risk_overshoot_money = max(0.0, actual_risk - risk_budget)
            risk_overshoot = risk_overshoot_money > risk_tolerance
            actual_stop_slippage = float(spec.slippage_points)
            exposure = stop_loss_exposure(
                direction=candidate.direction,
                quote_price=entry_quote,
                stop_price=sl,
                volume=volume,
                point=spec.point,
                actual_entry_slippage_points=spec.slippage_points,
                actual_stop_slippage_points=actual_stop_slippage,
                commission_per_lot_side=spec.commission_per_lot_side,
                fee_per_lot_side=spec.fee_per_lot_side,
                profit_per_lot=lambda entry, exit: models.profit(
                    symbol, candidate.direction, 1.0, entry, exit, now
                ),
            )
            if config.strict_execution_risk:
                cash = models.profit(
                    symbol, candidate.direction, volume, exposure["entry_fill_price"],
                    exposure["stop_fill_price"], now,
                )
                if cash is None or not _finite(cash) or float(cash) >= 0:
                    skip(candidate, now, "risk_model_invalid")
                    continue
                exposure["total_stop_loss_exposure_money"] = (
                    -float(cash) + exposure["round_trip_cost_money"] + carry_per_lot * volume
                )
                if exposure["total_stop_loss_exposure_money"] > risk_budget:
                    skip(candidate, now, "modeled_stop_exposure_exceeds_budget")
                    continue
            stop_risk_overshoot_money = max(
                0.0, exposure["total_stop_loss_exposure_money"] - risk_budget
            )
            entry_budget = float(config.adverse_entry_slippage_budget_points)
            stop_budget = float(config.adverse_stop_slippage_budget_points)
            sign = 1.0 if candidate.direction == "BUY" else -1.0
            adverse_entry_reference = entry_quote + sign * entry_budget * spec.point
            adverse_stop_reference = sl - sign * stop_budget * spec.point
            entry_risk_checks.append({
                "symbol": symbol,
                "direction": candidate.direction,
                "entry_time_utc": now.isoformat(),
                "risk_budget_money": risk_budget,
                "per_trade_risk_ceiling_money": per_trade_risk_ceiling,
                "pre_fill_risk_money": pre_fill_risk,
                "post_fill_risk_money": actual_risk,
                "risk_sizing_mode": config.risk_sizing_mode,
                "risk_commitment_money": risk_commitment,
                "reserved_stop_risk_money": reserved_stop_risk,
                "carry_reserve_money": carry_per_lot * volume,
                "reserved_stop_slippage_budget_money": (
                    reserved_stop_risk - pre_fill_risk
                ),
                "modeled_stop_loss_exposure_money": exposure["total_stop_loss_exposure_money"],
                "stop_loss_risk_overshoot_money": stop_risk_overshoot_money,
                "entry_slippage_budget_points": entry_budget,
                "actual_entry_slippage_points": float(spec.slippage_points),
                "entry_slippage_budget_excess_points": max(0.0, float(spec.slippage_points) - entry_budget),
                "stop_slippage_budget_points": stop_budget,
                "actual_stop_slippage_points": actual_stop_slippage,
                "stop_slippage_budget_excess_points": max(0.0, actual_stop_slippage - stop_budget),
                "slippage_risk_increase_money": slippage_risk_increase,
                "risk_overshoot_money": risk_overshoot_money,
                "risk_overshoot": risk_overshoot,
            })

            entry_commission = spec.commission_per_lot_side * volume
            entry_fee = spec.fee_per_lot_side * volume
            balance -= entry_commission + entry_fee
            today = utc_risk_day(now)
            daily_entry_costs[today] = (
                daily_entry_costs.get(today, 0.0) - entry_commission - entry_fee
            )
            risk_price = abs(entry_price - sl)
            new_position = SimulatedPosition(
                ticket=next_ticket,
                candidate=candidate,
                entry_time_utc=now,
                entry_quote=entry_quote,
                entry_price=entry_price,
                volume=volume,
                sl=sl,
                tp=tp,
                initial_sl=sl,
                initial_risk_price=risk_price,
                initial_risk_money=actual_risk,
                risk_commitment_money=risk_commitment,
                risk_budget_money=risk_budget,
                pre_fill_risk_money=pre_fill_risk,
                risk_sizing_mode=config.risk_sizing_mode,
                adverse_entry_slippage_budget_points=entry_budget,
                adverse_stop_slippage_budget_points=stop_budget,
                adverse_entry_reference_price=adverse_entry_reference,
                adverse_stop_fill_reference_price=adverse_stop_reference,
                reserved_stop_risk_money=reserved_stop_risk,
                stop_loss_risk_money=exposure["total_stop_loss_exposure_money"],
                stop_loss_risk_overshoot_money=stop_risk_overshoot_money,
                beyond_entry_slippage_budget_points=max(0.0, float(spec.slippage_points) - entry_budget),
                beyond_stop_slippage_budget_points=max(0.0, actual_stop_slippage - stop_budget),
                slippage_risk_increase_money=slippage_risk_increase,
                risk_overshoot_money=risk_overshoot_money,
                risk_overshoot=risk_overshoot,
                margin=margin,
                reserved_margin_money=reserved_margin,
                entry_commission=entry_commission,
                entry_fee=entry_fee,
                entry_spread=spread,
                entry_slippage_points=spec.slippage_points,
                last_manager_poll=now,
            )
            next_ticket += 1
            open_positions[symbol] = new_position
            last_executed_signal[(symbol, candidate.direction)] = now
            balance_curve.append({"time_utc": now.isoformat(), "balance": balance})
            record_curve(now, force=True)
            cursor = len(candidate_list) if cursor > len(candidate_list) else cursor
        candidate_cursor[symbol] = cursor
        record_curve(now)
        last_processed_time = now

    if stop_at_critical_gap:
        last_time = _as_utc(data_gap_events[-1]["last_verified_time_utc"])
    else:
        last_time = last_processed_time
    if last_time is None:
        raise BacktestError("No tick was processed before the backtest ended.")

    # Open positions are reported at the last quote. The engine deliberately
    # does not invent an end-of-test liquidation price.
    final_equity = equity(last_time)
    open_output = []
    for position in open_positions.values():
        status = "INDETERMINATE_AT_GAP" if stop_at_critical_gap else "OPEN_AT_END"
        open_output.append(snapshot_position(position, last_time, status))

    by_symbol = {}
    for symbol in symbols:
        by_symbol[symbol] = _net_stats([row for row in closed_trades if row["symbol"] == symbol])
    by_direction = {}
    for direction in ("BUY", "SELL"):
        by_direction[direction] = _net_stats([row for row in closed_trades if row["direction"] == direction])
    metrics = {
        "status": "indeterminate_critical_gap" if stop_at_critical_gap else "complete_to_last_available_tick",
        "risk_sizing_mode": config.risk_sizing_mode,
        "strict_execution_risk": config.strict_execution_risk,
        "adverse_entry_slippage_budget_points": config.adverse_entry_slippage_budget_points,
        "adverse_stop_slippage_budget_points": config.adverse_stop_slippage_budget_points,
        "valid_until_utc": last_time.isoformat(),
        "critical_data_gap_count": sum(bool(event["critical"]) for event in data_gap_events),
        "data_gap_event_count": len(data_gap_events),
        "closed_trades": _net_stats(closed_trades),
        "bar_price_source_by_symbol": {
            symbol: str(bar_price_source_by_symbol[symbol]).upper() for symbol in symbols
        },
        "execution_price_source": "BUY entry=Ask, SELL entry=Bid, BUY exit=Bid, SELL exit=Ask",
        "by_symbol": by_symbol,
        "by_direction": by_direction,
        "by_symbol_direction": {
            symbol: {
                direction: _net_stats([
                    row for row in closed_trades
                    if row["symbol"] == symbol and row["direction"] == direction
                ])
                for direction in ("BUY", "SELL")
            }
            for symbol in symbols
        },
        "by_close_month_utc": _grouped_stats(
            closed_trades, lambda row: datetime.fromisoformat(row["exit_time_utc"]).strftime("%Y-%m")
        ),
        "by_close_iso_week_utc": _grouped_stats(
            closed_trades,
            lambda row: (lambda iso: f"{iso.year}-W{iso.week:02d}")(
                datetime.fromisoformat(row["exit_time_utc"]).isocalendar()
            ),
        ),
        "by_entry_hour_utc": _grouped_stats(
            closed_trades, lambda row: datetime.fromisoformat(row["entry_time_utc"]).strftime("%H")
        ),
        "skipped_entry_count": len(skipped),
        "open_at_end_count": len(open_output),
        "entry_risk_checks": entry_risk_checks,
        "risk_overshoot_entry_count": sum(row["risk_overshoot"] for row in entry_risk_checks),
        "risk_overshoot_total_money": sum(row["risk_overshoot_money"] for row in entry_risk_checks),
        "closed_realized_loss_beyond_modeled_stop_total_money": sum(
            row["realized_loss_beyond_modeled_stop_money"] for row in closed_trades
        ),
        "stop_loss_risk_overshoot_entry_count": sum(
            row["stop_loss_risk_overshoot_money"] > 0.01 for row in entry_risk_checks
        ),
        "stop_loss_risk_overshoot_total_money": sum(
            row["stop_loss_risk_overshoot_money"] for row in entry_risk_checks
        ),
        "max_stop_loss_risk_overshoot_money": max(
            (row["stop_loss_risk_overshoot_money"] for row in entry_risk_checks), default=0.0
        ),
        "entry_slippage_budget_excess_count": sum(
            row["entry_slippage_budget_excess_points"] > 0 for row in entry_risk_checks
        ),
        "stop_slippage_budget_excess_count": sum(
            row["stop_slippage_budget_excess_points"] > 0 for row in entry_risk_checks
        ),
        "max_risk_overshoot_money": max(
            (row["risk_overshoot_money"] for row in entry_risk_checks), default=0.0
        ),
        "max_balance_drawdown": _drawdown(balance_curve, "balance"),
        "max_equity_drawdown": max_eq_dd,
        "max_equity_drawdown_by_utc_month": dict(monthly_equity_drawdowns),
    }
    return BacktestResult(
        trades=tuple(closed_trades),
        skipped_entries=tuple(skipped),
        stop_events=tuple(stop_events),
        open_positions=tuple(open_output),
        balance_curve=tuple(balance_curve),
        equity_curve=tuple(equity_curve),
        metrics=metrics,
        initial_balance=initial_balance,
        final_balance=balance,
        final_equity=final_equity,
        max_balance_drawdown=_drawdown(balance_curve, "balance"),
        max_equity_drawdown=max_eq_dd,
        data_gap_events=tuple(data_gap_events),
        state_snapshots=tuple(state_snapshots),
    )


def export_result(result: BacktestResult, output_dir: str | Path) -> Path:
    """Write new research output files; never overwrite a prior result set."""
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    payloads = {
        "trades_simulated.csv": list(result.trades),
        "skipped_entries.csv": list(result.skipped_entries),
        "stop_events.csv": list(result.stop_events),
        "open_positions_at_end.csv": list(result.open_positions),
        "data_gap_events.csv": list(result.data_gap_events),
        "state_snapshots.json": list(result.state_snapshots),
        "balance_curve.csv": list(result.balance_curve),
        "equity_curve.csv": list(result.equity_curve),
    }
    paths = [target / name for name in payloads]
    paths.append(target / "metrics.json")
    if any(path.exists() for path in paths):
        raise FileExistsError(f"Refusing to overwrite an existing result in {target}.")

    for path, rows in zip(paths, payloads.values()):
        if path.suffix == ".json":
            with path.open("w", encoding="utf-8") as handle:
                json.dump(rows, handle, indent=2, sort_keys=True, default=str)
            continue
        columns = sorted({key for row in rows for key in row})
        with path.open("w", newline="", encoding="utf-8") as handle:
            if columns:
                writer = csv.DictWriter(handle, fieldnames=columns)
                writer.writeheader()
                writer.writerows(rows)
            else:
                handle.write("")
    with (target / "metrics.json").open("w", encoding="utf-8") as handle:
        json.dump({
            "metrics": result.metrics,
            "initial_balance": result.initial_balance,
            "final_balance": result.final_balance,
            "final_equity": result.final_equity,
            "max_balance_drawdown": result.max_balance_drawdown,
            "max_equity_drawdown": result.max_equity_drawdown,
        }, handle, indent=2, sort_keys=True, default=str)
    return target

