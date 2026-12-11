"""Research-only backtesting helpers.

This package is deliberately separate from the production bot. Importing it
does not initialize MetaTrader 5 or change trading configuration.
"""

from .engine import BacktestConfig, BacktestResult, ExecutionModels, SymbolSpec, run_backtest
from .signals import SignalCandidate, build_signal_candidates, evaluate_closed_bar

__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "ExecutionModels",
    "SignalCandidate",
    "SymbolSpec",
    "build_signal_candidates",
    "evaluate_closed_bar",
    "run_backtest",
]
