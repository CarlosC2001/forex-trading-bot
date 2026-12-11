"""Research gates for Task 54. Production does not import this module."""

import hashlib
import json
import math
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from conservative_risk import estimate_costs_per_lot, size_order_conservatively


SYMBOLS = ("GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")
SERVER = "ICMarketsSC-Demo"
PROFILE = "Standard/USD"
REGISTRY_PATH = Path(__file__).with_name("multi_symbol_readiness.json")


def load_registry(path=REGISTRY_PATH):
    registry = json.loads(Path(path).read_text(encoding="utf-8"))
    if (registry["server"] != SERVER or registry["profile"] != PROFILE
            or set(registry["symbols"]) != set(SYMBOLS)):
        raise ValueError("unexpected research scope")
    return registry["symbols"]


def _utc(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("UTC evidence requires an explicit offset")
    return dt.astimezone(timezone.utc)


def _verified(record, label, *, now=None):
    if (not isinstance(record, dict) or record.get("verified") is not True
            or not str(record.get("source") or "").strip()):
        raise ValueError(f"{label}: missing verified provenance")
    try:
        observed = _utc(record["as_of_utc"])
        if now is not None and not observed <= now <= _utc(record["valid_until_utc"]):
            raise ValueError("outside evidence interval")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"{label}: invalid or expired evidence") from exc


def live_sizing_inputs(registry, symbol, account_currency, direction, *, now):
    """Return explicit inputs for conservative_risk.size_order_conservatively."""
    if symbol not in SYMBOLS or account_currency != "USD":
        raise ValueError("symbol/account profile outside research scope")
    live = registry[symbol]["live"]
    for category in ("execution_costs", "slippage", "swap", "cash_valuation", "bid_ask"):
        _verified(live.get(category), category, now=now)
    if live["bid_ask"].get("spread_model") != "embedded_in_executable_bid_ask":
        raise ValueError("executable Bid/Ask required")
    if live["cash_valuation"].get("method") != "mt5_account_currency":
        raise ValueError("verified MT5 account-currency valuation required")
    slippage = live["slippage"]
    buffers = [slippage.get(key) for key in ("entry_points", "stop_points")]
    if any(type(item) not in (float, int) or not math.isfinite(item) or item < 0 for item in buffers):
        raise ValueError("invalid explicit slippage buffers")
    fees = live["execution_costs"]
    carry = live["swap"]
    if fees.get("currency") != account_currency:
        raise ValueError("execution costs require amounts in account currency")
    costs = {"currency": account_currency}
    costs.update({key: fees.get(key) for key in (
        "commission_entry_per_lot", "commission_exit_per_lot",
        "fee_entry_per_lot", "fee_exit_per_lot",
    )})
    costs.update({key: value for key, value in carry.items() if key.startswith("swap_")})
    costs.update(execution_cost_source=fees["source"], execution_cost_as_of_utc=fees["as_of_utc"],
                 swap_reserve_source=carry["source"], swap_reserve_as_of_utc=carry["as_of_utc"])
    estimate_costs_per_lot(costs, account_currency, direction)
    return dict(entry_slippage_points=buffers[0], stop_slippage_points=buffers[1], costs=costs)


def preview_sizing(registry, api, *, symbol, direction, now, **quote_and_exposure):
    """Calculate a candidate with the existing contract. This does not authorize it."""
    decision = size_order_conservatively(
        api, symbol=symbol, direction=direction, risk_percent=0.25, **quote_and_exposure,
        **live_sizing_inputs(registry, symbol, "USD", direction, now=now),
    )
    if decision.accepted and decision.adverse_risk_money > decision.risk_budget_money:
        return replace(decision, accepted=False, reason="adverse_risk_above_strict_budget")
    if decision.accepted and decision.margin_required_money > decision.margin_free_money:
        return replace(decision, accepted=False, reason="margin_above_strict_budget")
    return decision


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def historical_inputs(registry, symbol, *, root=None):
    """Validate evidence before handing a symbol to the existing backtester."""
    if symbol not in SYMBOLS:
        raise ValueError("symbol outside research scope")
    entry = registry[symbol]["historical"]
    for category in ("timeline", "price_basis", "coverage", "execution_models"):
        _verified(entry.get(category), category)
    if entry.get("bar_price_source") not in ("BID", "LAST"):
        raise ValueError("historical bar price basis is unresolved")
    if entry["price_basis"].get("spread_model") != "embedded_in_executable_bid_ask":
        raise ValueError("historical executable Bid/Ask required")
    folder = (root or REGISTRY_PATH.parent) / entry["folder"]
    bars, ticks = folder / f"{symbol}_M15.csv", folder / f"{symbol}_ticks.csv"
    for label, path in (("bars_sha256", bars), ("ticks_sha256", ticks)):
        if not path.is_file() or _sha256(path) != entry.get(label):
            raise ValueError(f"{symbol}: evidence does not match input files ({label})")
    return bars, ticks, entry["bar_price_source"]


def run_ready_backtests(registry, jobs, output_dir):
    """Run independent, preapproved jobs with explicit specs, models and equity."""
    from backtesting.engine import BacktestError, export_result, run_backtest
    from backtesting.market_data import load_rates_csv, load_ticks_csv

    if set(jobs).difference(SYMBOLS):
        raise ValueError("batch contains symbols outside research scope")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    results = {}
    for symbol, (spec, models, starting_equity) in jobs.items():
        try:
            bars, ticks, source = historical_inputs(registry, symbol)
            if spec.symbol != symbol:
                raise ValueError("mismatched symbol specification")
            result = run_backtest(
                {symbol: load_rates_csv(bars)}, {symbol: load_ticks_csv(ticks)}, {symbol: spec},
                starting_equity=starting_equity, models=models, required_symbols=(symbol,),
                bar_price_source_by_symbol={symbol: source},
            )
            export_result(result, output_dir / symbol)
            results[symbol] = {"status": "finished"}
        except (ValueError, BacktestError, OSError) as exc:
            results[symbol] = {"status": "blocked", "reason": str(exc)}
    (output_dir / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
