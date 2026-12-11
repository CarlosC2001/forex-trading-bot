"""Generate backtest candidates using the production strategy functions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Mapping

import pandas as pd

from indicators import add_indicators
from strategy import generate_signal


M15 = timedelta(minutes=15)


@dataclass(frozen=True)
class SignalCandidate:
    symbol: str
    direction: str
    bar_open_utc: pd.Timestamp
    signal_time_utc: pd.Timestamp
    signal_entry: float
    sl: float
    tp: float
    score: int
    score_buy: int
    score_sell: int
    reasons: tuple[str, ...]

    @property
    def key(self) -> tuple[str, pd.Timestamp]:
        return self.symbol, self.bar_open_utc


def evaluate_closed_bar(
    features: pd.DataFrame,
    symbol: str,
    bar_index: int,
    *,
    signal_fn: Callable = generate_signal,
    as_of_utc=None,
) -> SignalCandidate | None:
    """Evaluate one completed M15 bar without passing later rows to strategy.py.

    Production's generate_signal expects the last row to be forming and reads
    iloc[-2] / iloc[-3]. We give it the two required closed rows, the target
    closed row, and a synthetic next-row placeholder. The placeholder copies
    no future values and is never read by generate_signal.
    """
    if not isinstance(features.index, pd.DatetimeIndex) or features.index.tz is None:
        raise ValueError("Feature index must contain timezone-aware timestamps.")
    if bar_index < 2 or bar_index >= len(features):
        return None

    features = features.copy()
    features.index = features.index.tz_convert("UTC")
    index = features.index
    closed_open = index[bar_index]
    closed_at = closed_open + M15
    if as_of_utc is not None:
        as_of = pd.Timestamp(as_of_utc)
        if as_of.tzinfo is None:
            raise ValueError("as_of_utc must be timezone-aware.")
        if closed_at > as_of.tz_convert("UTC"):
            return None
    window = features.iloc[bar_index - 2 : bar_index + 1].copy()
    placeholder = features.iloc[[bar_index]].copy()
    placeholder.index = pd.DatetimeIndex([closed_at], tz="UTC", name=features.index.name)
    frame = pd.concat([window, placeholder])
    signal = signal_fn(frame, symbol)
    if signal is None:
        return None

    direction = str(signal.get("signal", "")).upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError(f"Strategy returned an invalid direction for {symbol}.")
    return SignalCandidate(
        symbol=symbol,
        direction=direction,
        bar_open_utc=closed_open,
        signal_time_utc=closed_at,
        signal_entry=float(signal["entry"]),
        sl=float(signal["sl"]),
        tp=float(signal["tp"]),
        score=int(signal.get("score", 0)),
        score_buy=int(signal.get("score_buy", 0)),
        score_sell=int(signal.get("score_sell", 0)),
        reasons=tuple(str(reason) for reason in signal.get("reasons", ())),
    )


def build_signal_candidates(
    bars_by_symbol: Mapping[str, pd.DataFrame],
    *,
    indicator_fn: Callable = add_indicators,
    signal_fn: Callable = generate_signal,
    start_times_by_symbol: Mapping[str, object] | None = None,
    end_times_by_symbol: Mapping[str, object] | None = None,
) -> list[SignalCandidate]:
    """Run the unchanged production indicators and strategy over UTC M15 bars."""
    candidates: list[SignalCandidate] = []
    for symbol, source in bars_by_symbol.items():
        if not isinstance(source.index, pd.DatetimeIndex) or source.index.tz is None:
            raise ValueError(f"{symbol}: bar index must be timezone-aware.")
        bars = source.copy()
        bars.index = bars.index.tz_convert("UTC")
        if bars.index.has_duplicates or not bars.index.is_monotonic_increasing:
            raise ValueError(f"{symbol}: bars must be unique and sorted.")
        features = indicator_fn(bars)
        indicator_columns = [
            "adx", "rsi", "ema20", "ema50", "macd", "macd_signal", "atr",
        ]
        missing = set(indicator_columns).difference(features.columns)
        if missing:
            raise ValueError(f"{symbol}: indicator function omitted {sorted(missing)}.")
        valid = features[indicator_columns].notna().all(axis=1)
        valid_indices = [i for i, is_valid in enumerate(valid.tolist()) if is_valid]
        if not valid_indices:
            continue
        first_index = max(2, valid_indices[0])
        start_value = (start_times_by_symbol or {}).get(symbol)
        start_time = None
        if start_value is not None:
            start_time = pd.Timestamp(start_value)
            if start_time.tzinfo is None:
                raise ValueError(f"{symbol}: start time must be timezone-aware.")
            start_time = start_time.tz_convert("UTC")
        for index in range(first_index, len(features)):
            candidate = evaluate_closed_bar(
                features,
                symbol,
                index,
                signal_fn=signal_fn,
                as_of_utc=(end_times_by_symbol or {}).get(symbol),
            )
            if candidate is not None and (start_time is None or candidate.signal_time_utc >= start_time):
                candidates.append(candidate)
    return sorted(candidates, key=lambda c: (c.signal_time_utc, c.symbol))

