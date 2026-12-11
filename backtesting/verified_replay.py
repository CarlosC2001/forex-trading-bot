"""Offline batch for documented UTC, Standard quotes and explicit USD costs."""

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .engine import BacktestConfig, BacktestError, ExecutionModels, SymbolSpec, export_result, run_backtest
from .historical_time_normalization import replay_utc_axis
from .multi_symbol_readiness import PROFILE, SERVER, SYMBOLS, _sha256, _utc, _verified


SCOPE = (*SYMBOLS, "EURUSD")
EVIDENCE_PATH = Path(__file__).with_name("verified_replay_evidence.json")


@dataclass(frozen=True)
class ReplayJob:
    bars: Path
    ticks: Path
    spec: SymbolSpec
    models: ExecutionModels
    model_id: str
    starting_equity: float
    start_utc: str
    end_utc: str


def load_evidence(path=EVIDENCE_PATH):
    evidence = json.loads(Path(path).read_text(encoding="utf-8"))
    if evidence.get("server") != SERVER or evidence.get("profile") != PROFILE:
        raise ValueError("Evidence belongs to a different server or pricing account profile.")
    if set(evidence.get("symbols", {})) != set(SCOPE):
        raise ValueError("Invalid historical research symbol scope.")
    return evidence


def _context(record, *, symbol, start, end, label):
    _verified(record, label)
    if (
        (record.get("symbol"), record.get("server"), record.get("profile")) != (symbol, SERVER, PROFILE)
        or not _utc(record.get("effective_from_utc", "")) <= start < end <= _utc(record.get("effective_to_utc", ""))
    ):
        raise ValueError(f"{label}: evidence scope or effective interval does not cover the job")


def _amount(value, label):
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{label}: explicit amount required") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{label}: finite non-negative amount required")
    return parsed


def _grid_units(amount, tick_size):
    units = amount / tick_size
    if units != units.to_integral_value():
        raise ValueError("Price adjustment or slippage is not on the specified tick grid.")
    return int(units)


def standard_price_view(ticks, *, symbol, tick_size, evidence, start, end):
    """Expose executable quotes separately from original Raw chart references."""
    _context(evidence, symbol=symbol, start=start, end=end, label="Standard price basis")
    if (
        evidence.get("spread_model") != "embedded_in_bid_ask"
        or _amount(evidence.get("additional_spread_charge"), "additional spread charge") != 0
    ):
        raise ValueError("Standard spread must be charged through Bid/Ask exactly once.")
    if ticks.attrs.get("standard_price_view") or {"reference_raw_bid", "reference_raw_ask"}.intersection(ticks.columns):
        raise ValueError("Standard price view already derived.")
    if ticks.empty:
        raise ValueError("No quotes in the replay interval.")
    times = ticks["time_utc"]
    if str(times.dt.tz) != "UTC" or times.isna().any() or times.min() < start or times.max() >= end:
        raise ValueError("Quotes must use verified UTC within the effective interval.")
    tick = _amount(tick_size, "tick size")
    if not tick:
        raise ValueError("Positive tick size required.")
    bid, ask = (pd.to_numeric(ticks[key], errors="coerce").to_numpy() for key in ("bid", "ask"))
    if not np.isfinite(bid).all() or not np.isfinite(ask).all() or (bid <= 0).any() or (ask < bid).any():
        raise ValueError("Non-finite, crossed or non-positive source quote.")
    for prices in (bid, ask):
        units = prices / float(tick)
        if not np.isfinite(units).all() or (np.abs(units - np.rint(units)) > 1e-6).any():
            raise ValueError("Source quote outside the verified tick grid.")

    basis = evidence.get("input_quote_basis")
    if basis == "standard":
        if any(evidence.get(key) is not None for key in ("bid_decrement", "ask_increment", "markup_total")):
            raise ValueError("Native Standard prices cannot receive a markup.")
        view = ticks.assign(bid=bid, ask=ask)
    elif basis == "raw":
        if evidence.get("allocation_verified") is not True or not str(evidence.get("allocation_source") or "").strip():
            raise ValueError("Raw data require a verified historical Bid/Ask markup allocation.")
        left = _amount(evidence.get("bid_decrement"), "Bid decrement")
        right = _amount(evidence.get("ask_increment"), "Ask increment")
        if left + right != _amount(evidence.get("markup_total"), "total markup"):
            raise ValueError("Markup legs do not sum to the verified total.")
        executable_bid = (np.rint(bid / float(tick)) - _grid_units(left, tick)) * float(tick)
        executable_ask = (np.rint(ask / float(tick)) + _grid_units(right, tick)) * float(tick)
        if (executable_bid <= 0).any() or not np.isfinite(executable_ask).all():
            raise ValueError("Markup produces an invalid executable quote.")
        view = ticks.assign(reference_raw_bid=bid, reference_raw_ask=ask, bid=executable_bid, ask=executable_ask)
    else:
        raise ValueError("Historical Raw versus Standard basis is unknown.")
    view.attrs["standard_price_view"] = dict(evidence)
    return view


def _prepare_job(symbol, job, record, *, server, profile):
    if job.spec.symbol != symbol or server != SERVER or profile != PROFILE:
        raise ValueError("Job symbol or account pricing scope does not match.")
    start, end = _utc(job.start_utc), _utc(job.end_utc)
    for key in ("timeline", "completion", "prices", "execution_costs"):
        _context(record.get(key), symbol=symbol, start=start, end=end, label=key)
    timeline, complete, prices, costs = (record[k] for k in ("timeline", "completion", "prices", "execution_costs"))
    if not complete.get("synchronization_evidence") or not complete.get("gap_and_duplicate_review"):
        raise ValueError("Coverage requires independent synchronization and gap/duplicate evidence.")
    if not timeline.get("clock_for_rates") or not timeline.get("clock_for_ticks"):
        raise ValueError("Explicit verified clocks are required for both rates and ticks.")
    if costs.get("currency") != "USD" or not job.model_id or job.model_id != costs.get("model_id"):
        raise ValueError("The explicit historical monetary model must match the attested USD model.")
    if not all(costs.get(key) for key in ("profit_source", "margin_source", "swap_source", "carry_reserve_source")):
        raise ValueError("Missing provenance for one or more historical monetary models.")
    if not callable(job.models.carry_reserve_per_lot):
        raise ValueError("Carry reserve model is required.")
    job.models.validate()
    job.spec.validate()
    for key in ("commission_per_lot_side", "fee_per_lot_side", "slippage_points"):
        if _amount(costs.get(key), key) != _amount(getattr(job.spec, key), key):
            raise ValueError(f"{key} differs from the verified model.")
    for key, path in (("bars_sha256", job.bars), ("ticks_sha256", job.ticks)):
        if _sha256(path) != complete.get(key):
            raise ValueError(f"Coverage verification does not match the input checksum ({key}).")
    reference = prices.get("strategy_bar_reference")
    if reference not in ("BID", "RAW_BID", "LAST") or not prices.get("strategy_bar_reference_source"):
        raise ValueError("The pricing basis of M15 strategy bars is unverified.")
    if reference == "RAW_BID" and prices["input_quote_basis"] != "raw":
        raise ValueError("Raw Bid bars require explicit Raw tick reference prices.")
    entry = _amount(costs.get("entry_slippage_budget_points"), "entry slippage budget")
    stop = _amount(costs.get("stop_slippage_budget_points"), "stop slippage budget")
    slippage = _amount(job.spec.slippage_points, "modeled slippage")
    for amount in (entry, stop, slippage):
        _grid_units(amount * Decimal(str(job.spec.point)), Decimal(str(job.spec.tick_size)))
    if slippage > min(entry, stop):
        raise ValueError("Modeled slippage exceeds the verified buffers.")
    cfg = BacktestConfig(
        risk_sizing_mode="adverse_execution_budget", strict_execution_risk=True,
        adverse_entry_slippage_budget_points=float(entry), adverse_stop_slippage_budget_points=float(stop),
    )
    bars, ticks = (
        replay_utc_axis(
            pd.read_csv(path), kind=kind, server=server, symbol=symbol,
            clock=timeline[f"clock_for_{kind}"], wall_ranges=timeline.get(f"wall_ranges_for_{kind}"),
        )
        for path, kind in ((job.bars, "rates"), (job.ticks, "ticks"))
    )
    ticks = ticks.loc[(ticks.time_utc >= start) & (ticks.time_utc < end)]
    bars = bars.loc[(bars.time_utc + pd.Timedelta(minutes=15) <= end)]
    ticks = standard_price_view(ticks, symbol=symbol, tick_size=job.spec.tick_size, evidence=prices, start=start, end=end)
    return bars, ticks, cfg, reference


def run_verified_batch(jobs, output_dir, *, evidence_path=EVIDENCE_PATH):
    """Dispatch only independently approved historical jobs. Never accesses MT5."""
    evidence = load_evidence(evidence_path)
    if set(jobs).difference(SCOPE):
        raise ValueError("Batch contains an unsupported symbol.")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    summary = {}
    for symbol, job in jobs.items():
        try:
            record = evidence["symbols"][symbol]
            bars, ticks, cfg, basis = _prepare_job(symbol, job, record, server=evidence["server"], profile=evidence["profile"])
            result = run_backtest(
                {symbol: bars}, {symbol: ticks}, {symbol: job.spec}, starting_equity=job.starting_equity,
                models=job.models, config=cfg, required_symbols=(symbol,), bar_price_source_by_symbol={symbol: basis},
            )
            folder = export_result(result, output / symbol)
            (folder / "verified_inputs.json").write_text(json.dumps({
                "evidence": record, "starting_equity": job.starting_equity, "specification": asdict(job.spec),
                "config": asdict(cfg), "start_utc": job.start_utc, "end_utc": job.end_utc,
            }, default=lambda v: sorted(v), indent=2), encoding="utf-8")
            summary[symbol] = {"status": "finished"}
        except (BacktestError, ValueError, FileNotFoundError, KeyError, TypeError, AttributeError) as exc:
            summary[symbol] = {"status": "blocked", "reason": str(exc)}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
