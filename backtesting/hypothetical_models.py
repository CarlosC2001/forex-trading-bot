"""Explicit hypothetical execution models for offline research scenarios.

These models do not claim to reproduce historical broker terms. They are
parameterized assumptions supplied by a research runner and never connect to
MetaTrader 5 or the live trading path.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from .engine import ExecutionModels


@dataclass(frozen=True)
class HypotheticalEURUSDModels:
    """Simplified USD-account EURUSD valuation, margin, and rollover model.

    ``contract_size`` and swap terms may be populated from a current symbol
    snapshot, but remain hypothetical for earlier history. Rollover timestamps
    are explicitly assumed in UTC because the historical broker-server
    rollover schedule is not available in the sample.
    """

    contract_size: float = 100_000.0
    point: float = 0.00001
    margin_rate: float = 0.01
    swap_long_points: float = -8.239
    swap_short_points: float = 1.521
    rollover_hour_utc: int = 21
    triple_rollover_weekday: int = 2  # Python weekday: Wednesday

    def profit(
        self,
        symbol: str,
        direction: str,
        volume: float,
        entry: float,
        exit_price: float,
        at_utc: datetime,
    ) -> float:
        del at_utc
        if symbol != "EURUSD":
            raise ValueError(f"Unsupported hypothetical symbol: {symbol}")
        if direction == "BUY":
            move = exit_price - entry
        elif direction == "SELL":
            move = entry - exit_price
        else:
            raise ValueError(f"Unsupported direction: {direction}")
        # EURUSD is quoted in USD: a 1.0 price move is contract_size USD/lot.
        return move * volume * self.contract_size

    def margin(
        self,
        symbol: str,
        direction: str,
        volume: float,
        entry: float,
        at_utc: datetime,
    ) -> float:
        del direction, at_utc
        if symbol != "EURUSD":
            raise ValueError(f"Unsupported hypothetical symbol: {symbol}")
        # Declared scenario: 1% of USD-converted EUR notional (100:1 leverage).
        return volume * self.contract_size * entry * self.margin_rate

    def swap(
        self,
        symbol: str,
        direction: str,
        volume: float,
        opened: datetime,
        closed: datetime,
    ) -> float:
        if symbol != "EURUSD":
            raise ValueError(f"Unsupported hypothetical symbol: {symbol}")
        if direction not in {"BUY", "SELL"}:
            raise ValueError(f"Unsupported direction: {direction}")
        if opened.tzinfo is None or closed.tzinfo is None:
            raise ValueError("Swap timestamps must be timezone-aware.")
        opened_utc = opened.astimezone(timezone.utc)
        closed_utc = closed.astimezone(timezone.utc)
        if closed_utc <= opened_utc:
            return 0.0

        rollover = datetime.combine(
            opened_utc.date(),
            time(self.rollover_hour_utc),
            tzinfo=timezone.utc,
        )
        if rollover <= opened_utc:
            rollover += timedelta(days=1)

        points = self.swap_long_points if direction == "BUY" else self.swap_short_points
        total = 0.0
        while rollover <= closed_utc:
            if rollover.weekday() < 5:
                multiplier = 3 if rollover.weekday() == self.triple_rollover_weekday else 1
                total += points * self.point * self.contract_size * volume * multiplier
            rollover += timedelta(days=1)
        return total

    def execution_models(self) -> ExecutionModels:
        return ExecutionModels(profit=self.profit, margin=self.margin, swap=self.swap)
