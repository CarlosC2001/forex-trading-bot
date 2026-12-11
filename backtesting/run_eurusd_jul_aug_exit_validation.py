"""Continuous July-August EURUSD validation for frozen exit variants A-D."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import config
from . import run_eurusd_nov2026_oos_exit_comparison as oos
from .engine import BacktestConfig, SymbolSpec, export_result, run_backtest
from .market_data import load_rates_csv, normalize_rates, normalize_ticks
from .run_eurusd_continuous_sep_oct import _period_drawdown, _stats, _write_json
from .run_eurusd_exit_management_comparison import (
    _paired_comparison_by_ticket,
    _paired_replay,
    _paired_summary,
    VARIANTS,
)
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
JUL_START = pd.Timestamp("2026-07-01T00:00:00Z")
AUG_START = pd.Timestamp("2026-08-01T00:00:00Z")
SEP_START = pd.Timestamp("2026-09-01T00:00:00Z")
WARMUP_START = pd.Timestamp("2026-06-24T00:00:00Z")
SOURCE_DATA = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-11-01"
SOURCE_M15 = SOURCE_DATA / "EURUSD_M15.csv"
SOURCE_MANIFEST = SOURCE_DATA / "market_data_manifest.json"
SOURCE_VALIDATION = SOURCE_DATA / "market_data_validation.json"
PREVIOUS_RUN = ROOT / "backtesting" / "continuous_eurusd_sep_oct_2026_20261116T194223Z"
ASSUMPTIONS_PATH = PREVIOUS_RUN / "assumptions.json"
BASELINE_MANIFEST = ROOT / "backtesting" / "baseline_manifest.json"
VARIANT_ORDER = ("A_original", "B_sl_tp_only", "C_break_even_only", "D_trailing_only")
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)
WARMUP_DATES = pd.date_range(WARMUP_START, JUL_START, freq="D", inclusive="left", tz="UTC")
PERIOD_DATES = pd.date_range(JUL_START, SEP_START, freq="D", inclusive="left", tz="UTC")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _module_files() -> list[str]:
    return [
        "backtesting/collect_mt5_history.py",
        "backtesting/collection_runs/run_bounded_collection_month.ps1",
        "backtesting/engine.py",
        "backtesting/hypothetical_models.py",
        "backtesting/market_data.py",
        "backtesting/run_eurusd_continuous_sep_oct.py",
        "backtesting/run_eurusd_exit_management_comparison.py",
        "backtesting/run_eurusd_nov2026_oos_exit_comparison.py",
        "backtesting/run_eurusd_jul_aug_exit_validation.py",
        "backtesting/signals.py",
        "config.py",
        "indicators.py",
        "strategy.py",
    ]


def create_freeze(output_dir: Path) -> Path:
    output_dir = output_dir.resolve()
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Freeze requires TRADING_MODE=signals and ALLOW_REAL_TRADING=False.")
    output_dir.mkdir(parents=True, exist_ok=False)
    baseline = _read_json(BASELINE_MANIFEST)
    production_ok = {
        rel: _sha256(ROOT / rel) == expected
        for rel, expected in baseline["files_sha256"].items()
    }
    if not all(production_ok.values()):
        raise RuntimeError(f"Production files differ from the frozen baseline: {production_ok}")

    frozen_inputs = [
        BASELINE_MANIFEST,
        SOURCE_M15,
        SOURCE_MANIFEST,
        SOURCE_VALIDATION,
        ASSUMPTIONS_PATH,
        PREVIOUS_RUN / "scenario_comparison.json",
        ROOT / "backtesting" / "eurusd_exit_management_comparison_sep_oct_2026_20261116T202352Z" / "REPORT.md",
        ROOT / "backtesting" / "oos_eurusd_exit_nov2026_20261116T214639Z" / "REPORT.md",
        ROOT / "backtesting" / "oos_eurusd_exit_nov2026_20261116T214639Z" / "manifest.json",
    ]
    for path in frozen_inputs:
        if not path.is_file():
            raise FileNotFoundError(f"Required frozen reference is missing: {path.relative_to(ROOT)}")

    now = datetime.now(UTC)
    freeze = {
        "freeze_id": output_dir.name,
        "frozen_at_utc": now.isoformat(),
        "symbol": "EURUSD",
        "timeframe": "M15",
        "evaluation_period_utc_half_open": [JUL_START.isoformat(), SEP_START.isoformat()],
        "warmup_period_utc_half_open": [WARMUP_START.isoformat(), JUL_START.isoformat()],
        "daily_warmup_dates_utc": [d.strftime("%Y-%m-%d") for d in WARMUP_DATES],
        "daily_tick_collection_dates_utc": [d.strftime("%Y-%m-%d") for d in PERIOD_DATES],
        "existing_m15_reuse": {
            "source": SOURCE_M15.relative_to(ROOT).as_posix(),
            "reused_range_utc_half_open": ["2026-08-25T00:00:00+00:00", "2026-09-01T00:00:00+00:00"],
            "new_collector_bars_in_that_week": "consistency check only; existing validated bars are used in the replay",
        },
        "variant_flags": VARIANTS,
        "variant_order": list(VARIANT_ORDER),
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "risk_limits": {
            "risk_per_trade_pct": 0.25,
            "max_total_risk_pct": 1.0,
            "max_open_positions": 3,
            "daily_loss_limit_pct": 1.0,
        },
        "primary_metrics_predeclared": {
            "net_profit_and_expectancy": "closed simulated positions only, grouped by UTC exit month",
            "profit_factor": "gross positive net P/L divided by absolute gross negative net P/L for closed positions",
            "net_R": "sum of closed net profit divided by each trade's initial risk money; open floating P/L separate",
            "equity_drawdown": "maximum peak-to-trough from engine equity; cumulative and month-local values both reported",
            "open_and_indeterminate": "reported separately; no forced close; indeterminate after critical tick gaps is excluded from realized totals",
        },
        "portfolio_continuity": {
            "initial_state": "flat positions, synthetic $10,000 on July 1",
            "month_boundary": "single continuous replay through July and August; no reset at Aug 1; snapshot only",
            "comparison_samples": "independent capital states; do not combine with September-October or November",
        },
        "comparison_design": {
            "paired": "A entries/fills/volumes/initial SL/TP/risk fixed; replay only the four exit managers",
            "full_system": "same frozen M15 candidates, separate complete replay per variant; report entry differences",
            "selection_policy": "no variant selected or tuned on July-August",
        },
        "cost_assumptions_source": ASSUMPTIONS_PATH.relative_to(ROOT).as_posix(),
        "costs_status": "same declared hypothetical costs and specifications as September baseline; not verified historical tariffs",
        "frozen_module_hashes_sha256": {rel: _sha256(ROOT / rel) for rel in _module_files()},
        "frozen_input_hashes_sha256": {p.relative_to(ROOT).as_posix(): _sha256(p) for p in frozen_inputs},
        "production_hashes_match_frozen_baseline": production_ok,
        "safety": {
            "trading_mode": config.TRADING_MODE,
            "allow_real_trading": config.ALLOW_REAL_TRADING,
            "main_py_executed": False,
            "orders_sent": False,
            "mt5_access_by_simulator": False,
        },
    }
    freeze_path = output_dir / "freeze.json"
    temp = freeze_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(freeze, indent=2, sort_keys=True), encoding="utf-8")
    temp.replace(freeze_path)
    return freeze_path


def _validate_daily_provenance(manifest: dict, day_text: str, kind: str) -> None:
    if manifest.get("account_type") != "DEMO" or manifest.get("account_server") != config.EXPECTED_SERVER:
        raise RuntimeError(f"{kind} provenance is not the authorized DEMO server for {day_text}.")


def _rates_for_day(path: Path, expected: int, day: pd.Timestamp, kind: str) -> pd.DataFrame:
    if expected == 0:
        if oos.rate_path_has_rows(path):
            raise RuntimeError(f"Unexpected bars for an empty {kind} date {day.date()}.")
        empty_index = pd.DatetimeIndex([], tz="UTC", name="time_utc")
        return pd.DataFrame(columns=["Open", "High", "Low", "Close"], index=empty_index)
    frame = normalize_rates(load_rates_csv(path))
    day_end = day + pd.Timedelta(days=1)
    if len(frame) != expected or frame.index.has_duplicates:
        raise RuntimeError(f"M15 count or timestamp uniqueness failed for {kind} {day.date()}.")
    if (frame.index < day).any() or (frame.index >= day_end).any():
        raise RuntimeError(f"M15 timestamp outside its requested UTC date {day.date()}.")
    return frame


def _load_collection(collection_root: Path, warmup_root: Path) -> tuple[pd.DataFrame, pd.DataFrame, list[dict], dict]:
    source_m15 = normalize_rates(load_rates_csv(SOURCE_M15))
    reused_august_m15 = source_m15.loc[(source_m15.index >= pd.Timestamp("2026-08-25T00:00:00Z")) & (source_m15.index < SEP_START)].copy()
    if len(reused_august_m15) != 480:
        raise RuntimeError(f"Existing validated Aug 25-31 M15 coverage is incomplete: {len(reused_august_m15)} bars.")

    rate_frames: list[pd.DataFrame] = []
    tick_frames: list[pd.DataFrame] = []
    daily: list[dict] = []
    hashes: dict[str, str] = {}

    # Warmup candles only; no warmup ticks are requested or used.
    for day in WARMUP_DATES:
        day_text = day.strftime("%Y-%m-%d")
        folder = warmup_root / f"day_{day_text}"
        manifest_path = folder / "market_data_manifest.json"
        rates_path = folder / "EURUSD_M15.csv"
        if not manifest_path.is_file() or not rates_path.is_file():
            raise FileNotFoundError(f"Missing warmup artifacts for {day_text}.")
        manifest = _read_json(manifest_path)
        _validate_daily_provenance(manifest, day_text, "warmup")
        symbol = manifest.get("symbols", {}).get("EURUSD", {})
        rate_info = symbol.get("m15", {})
        expected = int(rate_info.get("count", -1))
        if expected < 0 or int(rate_info.get("duplicate_source_timestamps", 0)) or int(rate_info.get("out_of_order_source_steps", 0)):
            raise RuntimeError(f"Warmup M15 manifest validation failed for {day_text}.")
        rates = _rates_for_day(rates_path, expected, day, "warmup")
        if not rates.empty:
            rate_frames.append(rates)
        daily.append({"date_utc": day_text, "kind": "indicator_warmup_rates_only", "m15_count": expected})
        for path in (manifest_path, rates_path):
            hashes[path.relative_to(ROOT).as_posix()] = _sha256(path)

    if not rate_frames:
        raise RuntimeError("No pre-July M15 warmup candles were collected.")
    warmup_rates = pd.concat(rate_frames).sort_index(kind="stable")
    if warmup_rates.index.has_duplicates or warmup_rates.index.max() >= JUL_START:
        raise RuntimeError("Warmup M15 timestamps are duplicated or enter the evaluation period.")

    # Daily main period: newly fetched July 1-Aug 31 ticks. Reuse the prior
    # validated M15 values for Aug 25-31 after exact value/index comparison.
    for day in PERIOD_DATES:
        day_text = day.strftime("%Y-%m-%d")
        folder = collection_root / f"day_{day_text}"
        manifest_path = folder / "market_data_manifest.json"
        rates_path = folder / "EURUSD_M15.csv"
        ticks_path = folder / "EURUSD_ticks.csv"
        if not all(p.is_file() for p in (manifest_path, rates_path, ticks_path)):
            raise FileNotFoundError(f"Missing completed daily market data artifacts for {day_text}.")
        manifest = _read_json(manifest_path)
        _validate_daily_provenance(manifest, day_text, "market")
        symbol = manifest.get("symbols", {}).get("EURUSD", {})
        rate_info, tick_info = symbol.get("m15", {}), symbol.get("ticks", {})
        expected_rates = int(rate_info.get("count", -1))
        expected_ticks = int(tick_info.get("count", -1))
        if expected_rates < 0 or expected_ticks < 0:
            raise RuntimeError(f"Missing daily rates/ticks counts for {day_text}.")
        if int(rate_info.get("duplicate_source_timestamps", 0)) or int(rate_info.get("out_of_order_source_steps", 0)):
            raise RuntimeError(f"M15 source ordering/uniqueness failed for {day_text}.")
        if int(tick_info.get("out_of_order_source_steps", 0)) or int(tick_info.get("invalid_bid_ask_rows", 0)) or int(tick_info.get("crossed_bid_ask_rows", 0)):
            raise RuntimeError(f"Tick manifest integrity failed for {day_text}.")

        new_rates = _rates_for_day(rates_path, expected_rates, day, "main collection")
        if day < pd.Timestamp("2026-08-25T00:00:00Z"):
            if not new_rates.empty:
                rate_frames.append(new_rates)
            rates_source = "daily_collection"
        else:
            old_day = reused_august_m15.loc[(reused_august_m15.index >= day) & (reused_august_m15.index < day + pd.Timedelta(days=1))]
            ohlc_columns = ["Open", "High", "Low", "Close"]
            if not old_day.index.equals(new_rates.index) or not np.allclose(old_day[ohlc_columns].to_numpy(dtype="float64"), new_rates[ohlc_columns].to_numpy(dtype="float64"), rtol=0.0, atol=1e-12):
                raise RuntimeError(f"New M15 bars do not match reusable validated bars for {day_text}.")
            rates_source = "previously_validated_source_exact_match"

        raw = pd.read_csv(ticks_path)
        if len(raw) != expected_ticks:
            raise RuntimeError(f"Tick row count disagrees with the daily manifest for {day_text}.")
        if expected_ticks:
            required = {"time_utc", "time_msc", "source_sequence", "bid", "ask"}
            if required.difference(raw.columns):
                raise RuntimeError(f"Tick provenance fields missing for {day_text}.")
            epoch = pd.to_numeric(raw["time_msc"], errors="coerce")
            source_time = pd.to_datetime(raw["time_utc"], utc=True, format="ISO8601", errors="coerce")
            epoch_time = pd.to_datetime(epoch, unit="ms", utc=True, errors="coerce")
            sequence = pd.to_numeric(raw["source_sequence"], errors="coerce")
            bid, ask = pd.to_numeric(raw["bid"], errors="coerce"), pd.to_numeric(raw["ask"], errors="coerce")
            if epoch.isna().any() or source_time.isna().any() or (source_time != epoch_time).any():
                raise RuntimeError(f"UTC timestamps do not match original MT5 epochs for {day_text}.")
            if not source_time.is_monotonic_increasing or sequence.isna().any() or (sequence.diff().dropna() < 0).any():
                raise RuntimeError(f"Tick ordering is invalid for {day_text}.")
            if bid.isna().any() or ask.isna().any() or (bid <= 0).any() or (ask < bid).any():
                raise RuntimeError(f"Invalid Bid/Ask quote in {day_text}.")
            if raw.duplicated().any():
                raise RuntimeError(f"Exact duplicate raw tick records found for {day_text}.")
            if source_time.iloc[0] < JUL_START or source_time.iloc[-1] >= SEP_START:
                raise RuntimeError(f"Tick timestamp falls outside requested half-open period on {day_text}.")
            tick_frames.append(pd.DataFrame({
                "time_utc": source_time,
                "time_msc": epoch.astype("int64"),
                "bid": bid.astype("float64"),
                "ask": ask.astype("float64"),
            }))
            first_tick, last_tick = source_time.iloc[0].isoformat(), source_time.iloc[-1].isoformat()
            spread = ask - bid
            spread_stats = {
                "min_price": float(spread.min()),
                "median_price": float(spread.median()),
                "mean_price": float(spread.mean()),
                "p95_price": float(spread.quantile(0.95)),
                "max_price": float(spread.max()),
                "zero_count": int((spread == 0).sum()),
            }
        else:
            first_tick = last_tick = None
            spread_stats = {"min_price": None, "median_price": None, "mean_price": None, "p95_price": None, "max_price": None, "zero_count": 0}

        daily.append({
            "date_utc": day_text,
            "kind": "execution_period_rates_and_ticks",
            "m15_count": expected_rates,
            "m15_source_used": rates_source,
            "tick_count": expected_ticks,
            "first_tick_utc": first_tick,
            "last_tick_utc": last_tick,
            "spread": spread_stats,
        })
        for path in (manifest_path, rates_path, ticks_path):
            hashes[path.relative_to(ROOT).as_posix()] = _sha256(path)
        validation_path = folder / "market_data_validation.json"
        hashes[validation_path.relative_to(ROOT).as_posix()] = _sha256(validation_path) if validation_path.is_file() else "not_written_by_collector"

    reused_hashes = [SOURCE_M15, SOURCE_MANIFEST, SOURCE_VALIDATION]
    for path in reused_hashes:
        hashes[path.relative_to(ROOT).as_posix()] = _sha256(path)
    rate_frames.append(reused_august_m15)
    rates = pd.concat(rate_frames).sort_index(kind="stable")
    if rates.index.has_duplicates:
        raise RuntimeError("Combined warmup and execution M15 rates contain duplicate timestamps.")
    rates = normalize_rates(rates)
    ticks = pd.concat(tick_frames, ignore_index=True) if tick_frames else pd.DataFrame()
    if ticks.empty:
        raise RuntimeError("No Bid/Ask tick records were collected for July-August.")
    if not ticks["time_utc"].is_monotonic_increasing:
        raise RuntimeError("Combined tick source is not chronological; no reordering was applied.")
    ticks = normalize_ticks(ticks)
    return rates, ticks, daily, hashes


def _month_windows() -> tuple[tuple[str, pd.Timestamp, pd.Timestamp], ...]:
    return (("2026-07", JUL_START, AUG_START), ("2026-08", AUG_START, SEP_START))


def _risk_month(rows: list[dict]) -> dict:
    overs = [row for row in rows if row.get("risk_overshoot")]
    return {
        "entry_count": len(rows),
        "overshoot_count": len(overs),
        "overshoot_pct": 100.0 * len(overs) / len(rows) if rows else None,
        "mean_overshoot_usd_hypothetical": statistics.mean([float(r["risk_overshoot_money"]) for r in overs]) if overs else 0.0,
        "max_overshoot_usd_hypothetical": max((float(r["risk_overshoot_money"]) for r in overs), default=0.0),
        "mean_risk_budget_usd_hypothetical": statistics.mean([float(r["risk_budget_money"]) for r in rows]) if rows else None,
        "mean_post_fill_risk_usd_hypothetical": statistics.mean([float(r["post_fill_risk_money"]) for r in rows]) if rows else None,
    }


def _monthly_system_summaries(result, candidates: list, full_summary: dict) -> dict:
    trades = list(result.trades)
    risk_rows = list(result.metrics["entry_risk_checks"])
    skipped = list(result.skipped_entries)
    snapshots = {pd.Timestamp(row["boundary_utc"]): row for row in result.state_snapshots}
    valid_until = pd.Timestamp(result.metrics["valid_until_utc"])
    candidate_stamps = [(pd.Timestamp(c.signal_time_utc).tz_convert("UTC"), c) for c in candidates]
    month_map = {}
    for month, start, end in _month_windows():
        closed_by_exit = [r for r in trades if start <= pd.Timestamp(r["exit_time_utc"]) < end]
        entries = [r for r in risk_rows if start <= pd.Timestamp(r["entry_time_utc"]) < end]
        skipped_rows = [r for r in skipped if r.get("signal_time_utc") and start <= pd.Timestamp(r["signal_time_utc"]) < end]
        signals = [c for stamp, c in candidate_stamps if start <= stamp < end]
        cohort_trades = [r for r in trades if start <= pd.Timestamp(r["entry_time_utc"]) < end]
        if month == "2026-07":
            end_state = snapshots.get(AUG_START)
            if end_state is None:
                # If a critical gap stopped the engine before Aug 1, preserve
                # only its last verified state rather than inventing a boundary.
                boundary_open = list(result.open_positions)
                end_balance, end_equity = float(result.final_balance), float(result.final_equity)
            else:
                boundary_open = list(end_state.get("open_positions", []))
                end_balance, end_equity = float(end_state["balance"]), float(end_state["equity"])
            state_reference = AUG_START.isoformat() if end_state is not None else valid_until.isoformat()
        else:
            end_state = None
            boundary_open = list(result.open_positions)
            end_balance, end_equity = float(result.final_balance), float(result.final_equity)
            state_reference = valid_until.isoformat()
        closed_stats = _stats(closed_by_exit)
        month_complete = valid_until >= end
        month_map[month] = {
            "period_status": "complete_to_month_boundary" if month_complete else ("partial_or_indeterminate_to_cutoff" if valid_until >= start else "not_evaluated_after_critical_gap"),
            "signal_candidates_by_signal_time": len(signals),
            "signal_candidates_buy": sum(c.direction == "BUY" for c in signals),
            "signal_candidates_sell": sum(c.direction == "SELL" for c in signals),
            "accepted_entries_by_entry_time": len(entries),
            "rejected_or_expired_signals_by_signal_time": len(skipped_rows),
            "signals_not_accounted_in_entries_or_skips": max(0, len(signals) - len(entries) - len(skipped_rows)),
            "closed_positions_by_exit_time": len(closed_by_exit),
            "realized_by_exit_month": closed_stats,
            "closed_positions_from_entry_month_cohort": len(cohort_trades),
            "entry_cohort_realized": _stats(cohort_trades),
            "wins_by_exit_month": closed_stats["wins"],
            "losses_by_exit_month": closed_stats["losses"],
            "net_R_sum_closed_by_exit_month": sum(float(r.get("net_R", 0.0)) for r in closed_by_exit),
            "by_direction_of_closed_positions": oos._stats_by_direction(closed_by_exit),
            "stop_classification_counts": dict(Counter(r.get("stop_classification", "unknown") for r in closed_by_exit)),
            "break_even_activation_events": sum(start <= pd.Timestamp(r["time_utc"]) < end for r in result.stop_events if r.get("manager") == "BREAK_EVEN"),
            "trailing_activation_events": sum(start <= pd.Timestamp(r["time_utc"]) < end for r in result.stop_events if r.get("manager") == "TRAILING"),
            "open_positions_at_month_end": len(boundary_open) if month_complete else None,
            "indeterminate_positions_at_month_end": sum(r.get("status") == "INDETERMINATE_AT_GAP" for r in boundary_open) if month_complete else None,
            "positions_at_last_verified_state": len(boundary_open),
            "position_state_reference_utc": state_reference,
            "open_position_marks_at_month_end": boundary_open if month_complete else None,
            "end_balance_usd_hypothetical": end_balance,
            "end_equity_usd_hypothetical": end_equity,
            "end_floating_pnl_usd_hypothetical": end_equity - end_balance,
            "monthly_equity_drawdown_usd_hypothetical": result.metrics["max_equity_drawdown_by_utc_month"].get(month, 0.0),
            "monthly_balance_drawdown_usd_hypothetical": _period_drawdown(list(result.balance_curve), "balance", start, min(end, valid_until), float(result.initial_balance if month == "2026-07" else snapshots[AUG_START]["balance"])) if (month == "2026-07" or AUG_START in snapshots) and valid_until >= start else None,
            "post_fill_risk": _risk_month(entries),
        }
    return month_map


def _paired_monthly_summary(rows: list[dict], fixed_entries: list[dict]) -> dict:
    output = {}
    for month, start, end in _month_windows():
        closed = [r for r in rows if r.get("status") == "CLOSED" and start <= pd.Timestamp(r["exit_time_utc"]) < end]
        entries = [r for r in fixed_entries if start <= pd.Timestamp(r["entry_time_utc"]) < end]
        if month == "2026-07":
            boundary = AUG_START
            open_at_boundary = []
            indeterminate_at_boundary = []
            for row in rows:
                entry = pd.Timestamp(row["entry_time_utc"])
                if entry >= boundary:
                    continue
                status = row.get("status")
                exit_time = pd.Timestamp(row["exit_time_utc"]) if row.get("exit_time_utc") else None
                last_verified = pd.Timestamp(row["last_verified_time_utc"]) if row.get("last_verified_time_utc") else None
                if status == "CLOSED" and exit_time is not None and exit_time < boundary:
                    continue
                if status == "INDETERMINATE_AT_GAP" and last_verified is not None and last_verified < boundary:
                    indeterminate_at_boundary.append(row)
                else:
                    open_at_boundary.append(row)
        else:
            open_at_boundary = [r for r in rows if r.get("status") == "OPEN_AT_END"]
            indeterminate_at_boundary = [r for r in rows if r.get("status") == "INDETERMINATE_AT_GAP"]
        output[month] = {
            "break_even_activation_events": sum(
                start <= pd.Timestamp(event["time_utc"]) < end
                for row in rows for event in row.get("stop_events", [])
                if event.get("manager") == "BREAK_EVEN"
            ),
            "trailing_activation_events": sum(
                start <= pd.Timestamp(event["time_utc"]) < end
                for row in rows for event in row.get("stop_events", [])
                if event.get("manager") == "TRAILING"
            ),
            "fixed_entries_by_entry_month": len(entries),
            "closed_by_exit_month": len(closed),
            "realized_by_exit_month": _stats(closed),
            "by_direction_of_closed_positions": oos._stats_by_direction(closed),
            "net_R_sum_closed_by_exit_month": sum(float(r.get("net_R", 0.0)) for r in closed),
            "wins": sum(float(r.get("net_profit", 0.0)) > 0 for r in closed),
            "losses": sum(float(r.get("net_profit", 0.0)) < 0 for r in closed),
            "stop_classification_counts": dict(Counter(r.get("stop_classification", "unknown") for r in closed)),
            "open_positions_at_month_end": len(open_at_boundary),
            "indeterminate_positions_at_month_end": len(indeterminate_at_boundary),
        }
    return output


def _monthly_rows(collection: list[dict], systems: list[dict], paired: list[dict], risk: list[dict]) -> tuple[list[dict], list[dict]]:
    full_rows = []
    for item in systems:
        for month, values in item["summary"]["by_month_utc"].items():
            realized = values["realized_by_exit_month"]
            full_rows.append({
                "month_utc": month,
                "configuration": item["configuration"],
                "slippage_points_per_side": item["slippage_points_per_side"],
                "signals": values["signal_candidates_by_signal_time"],
                "entries": values["accepted_entries_by_entry_time"],
                "blocked_or_expired": values["rejected_or_expired_signals_by_signal_time"],
                "unaccounted_signals": values["signals_not_accounted_in_entries_or_skips"],
                "closed_by_exit_month": values["closed_positions_by_exit_time"],
                "open_at_month_end": values["open_positions_at_month_end"],
                "indeterminate_at_month_end": values["indeterminate_positions_at_month_end"],
                "wins": values["wins_by_exit_month"],
                "losses": values["losses_by_exit_month"],
                "net_usd_hypothetical": realized["net_profit_usd_hypothetical"],
                "profit_factor": realized["profit_factor_hypothetical"],
                "expectancy_usd": realized["expectancy_usd_per_closed_trade_hypothetical"],
                "net_R_sum": values["net_R_sum_closed_by_exit_month"],
                "max_equity_drawdown_usd": values["monthly_equity_drawdown_usd_hypothetical"],
                "BE_activations": values["break_even_activation_events"],
                "Trailing_activations": values["trailing_activation_events"],
                "risk_excess_count": values["post_fill_risk"]["overshoot_count"],
                "risk_excess_mean_usd": values["post_fill_risk"]["mean_overshoot_usd_hypothetical"],
                "risk_excess_max_usd": values["post_fill_risk"]["max_overshoot_usd_hypothetical"],
                "mean_pre_fill_risk_budget_usd": values["post_fill_risk"]["mean_risk_budget_usd_hypothetical"],
                "mean_post_fill_risk_usd": values["post_fill_risk"]["mean_post_fill_risk_usd_hypothetical"],
                "SL_initial": values["stop_classification_counts"].get("INITIAL_SL", 0),
                "SL_dynamic": values["stop_classification_counts"].get("DYNAMIC_SL", 0),
                "TP": values["stop_classification_counts"].get("TP", 0),
                "BUY_closed": values["by_direction_of_closed_positions"]["BUY"]["closed_count"],
                "BUY_net_usd": values["by_direction_of_closed_positions"]["BUY"]["net_profit_usd_hypothetical"],
                "SELL_closed": values["by_direction_of_closed_positions"]["SELL"]["closed_count"],
                "SELL_net_usd": values["by_direction_of_closed_positions"]["SELL"]["net_profit_usd_hypothetical"],
            })
    paired_rows = []
    for item in paired:
        for month, values in item["summary"]["by_month_utc"].items():
            stats = values["realized_by_exit_month"]
            paired_rows.append({
                "month_utc": month,
                "configuration": item["configuration"],
                "slippage_points_per_side": item["slippage_points_per_side"],
                "fixed_entries_by_entry_month": values["fixed_entries_by_entry_month"],
                "closed_by_exit_month": values["closed_by_exit_month"],
                "open_at_month_end": values["open_positions_at_month_end"],
                "indeterminate_at_month_end": values["indeterminate_positions_at_month_end"],
                "wins": values["wins"],
                "losses": values["losses"],
                "net_usd_hypothetical": stats["net_profit_usd_hypothetical"],
                "profit_factor": stats["profit_factor_hypothetical"],
                "expectancy_usd": stats["expectancy_usd_per_closed_trade_hypothetical"],
                "net_R_sum": values["net_R_sum_closed_by_exit_month"],
                "BE_activations": values["break_even_activation_events"],
                "Trailing_activations": values["trailing_activation_events"],
                "SL_initial": values["stop_classification_counts"].get("INITIAL_SL", 0),
                "SL_dynamic": values["stop_classification_counts"].get("DYNAMIC_SL", 0),
                "TP": values["stop_classification_counts"].get("TP", 0),
                "BUY_closed": values["by_direction_of_closed_positions"]["BUY"]["closed_count"],
                "BUY_net_usd": values["by_direction_of_closed_positions"]["BUY"]["net_profit_usd_hypothetical"],
                "SELL_closed": values["by_direction_of_closed_positions"]["SELL"]["closed_count"],
                "SELL_net_usd": values["by_direction_of_closed_positions"]["SELL"]["net_profit_usd_hypothetical"],
            })
    return full_rows, paired_rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        if not fields:
            handle.write("")
            return
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def run(collection_root: Path, warmup_root: Path, output_dir: Path, freeze_path: Path) -> Path:
    collection_root, warmup_root = collection_root.resolve(), warmup_root.resolve()
    output_dir, freeze_path = output_dir.resolve(), freeze_path.resolve()
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration must remain signals with real trading disabled.")
    if not freeze_path.is_file() or not output_dir.is_dir():
        raise FileNotFoundError("Pre-run freeze and output directory are required.")
    if any((output_dir / name).exists() for name in ("manifest.json", "paired_fixed_entries", "full_system")):
        raise FileExistsError(f"Refusing to overwrite existing July-August results in {output_dir}.")
    freeze = _read_json(freeze_path)
    if freeze["variant_flags"] != VARIANTS or freeze["slippage_scenarios_points_per_side"] != list(SLIPPAGE_SCENARIOS):
        raise RuntimeError("Frozen variants or slippage scenarios differ from the runner.")
    for rel, expected in freeze["frozen_module_hashes_sha256"].items():
        if _sha256(ROOT / rel) != expected:
            raise RuntimeError(f"Frozen research module changed before simulation: {rel}.")
    for rel, expected in freeze["frozen_input_hashes_sha256"].items():
        if _sha256(ROOT / rel) != expected:
            raise RuntimeError(f"Frozen reference input changed before simulation: {rel}.")

    baseline = _read_json(BASELINE_MANIFEST)["files_sha256"]
    production_ok = {rel: _sha256(ROOT / rel) == value for rel, value in baseline.items()}
    if not all(production_ok.values()):
        raise RuntimeError(f"Production code differs from baseline: {production_ok}")

    rates, ticks, daily, collection_hashes = _load_collection(collection_root, warmup_root)
    ticks = ticks.loc[(ticks["time_utc"] >= JUL_START) & (ticks["time_utc"] < SEP_START)].reset_index(drop=True)
    if ticks.empty:
        raise RuntimeError("No Bid/Ask ticks remain in the July-August evaluation period.")
    warmup_count = int((rates.index < JUL_START).sum())
    if warmup_count < 200:
        raise RuntimeError(f"Only {warmup_count} pre-July M15 bars are available; minimum 200 required.")
    period_bars = rates.loc[(rates.index >= JUL_START) & (rates.index < SEP_START)]
    if period_bars.empty:
        raise RuntimeError("No July-August M15 bars are available.")

    model, spec_template, assumptions = oos._load_models_and_specs()
    spec_zero = SymbolSpec(slippage_points=0.0, **spec_template)
    gaps = oos._gap_events(pd.DatetimeIndex(ticks["time_utc"]), rates.index, BacktestConfig().critical_tick_gap_seconds)
    critical_gaps = [row for row in gaps if row["critical"]]
    ohlc = oos._reconstruct_ohlc(rates, ticks, spec_zero)
    if ohlc["mismatch_count"] or ohlc["missing_tick_bars"]:
        raise RuntimeError("July-August M15 OHLC failed Bid-tick reconstruction; simulation blocked.")
    from .engine import _validate_bar_tick_consistency
    _validate_bar_tick_consistency("EURUSD", rates, ticks, spec_zero, "BID")

    candidates = build_signal_candidates(
        {"EURUSD": rates},
        start_times_by_symbol={"EURUSD": JUL_START},
        end_times_by_symbol={"EURUSD": ticks["time_utc"].iloc[-1]},
    )
    candidates = [candidate for candidate in candidates if JUL_START <= candidate.signal_time_utc < SEP_START]

    tick_csv_duplicates = int(ticks.duplicated(subset=["time_msc", "bid", "ask"]).sum())
    repeated_timestamps = int(ticks["time_msc"].duplicated().sum())
    validation = {
        "requested_period_utc_half_open": [JUL_START.isoformat(), SEP_START.isoformat()],
        "warmup_period_utc_half_open": [WARMUP_START.isoformat(), JUL_START.isoformat()],
        "symbol": "EURUSD",
        "account_server": config.EXPECTED_SERVER,
        "account_type": "DEMO",
        "ticks_count": len(ticks),
        "ticks_first_utc": ticks["time_utc"].iloc[0].isoformat(),
        "ticks_last_utc": ticks["time_utc"].iloc[-1].isoformat(),
        "m15_count_with_warmup": len(rates),
        "m15_warmup_count_before_july": warmup_count,
        "m15_period_count_july_august": len(period_bars),
        "m15_july_count": int(((rates.index >= JUL_START) & (rates.index < AUG_START)).sum()),
        "m15_august_count": int(((rates.index >= AUG_START) & (rates.index < SEP_START)).sum()),
        "invalid_bid_ask_rows": int(((ticks["bid"] <= 0) | (ticks["ask"] <= 0) | (ticks["ask"] < ticks["bid"])).sum()),
        "exact_duplicate_time_bid_ask_rows_preserved": tick_csv_duplicates,
        "duplicate_millisecond_timestamp_rows_preserved": repeated_timestamps,
        "chronological": bool(ticks["time_utc"].is_monotonic_increasing),
        "time_utc_matches_mt5_epoch": True,
        "spread_price": {
            "min": float((ticks["ask"] - ticks["bid"]).min()),
            "median": float((ticks["ask"] - ticks["bid"]).median()),
            "mean": float((ticks["ask"] - ticks["bid"]).mean()),
            "p95": float((ticks["ask"] - ticks["bid"]).quantile(.95)),
            "max": float((ticks["ask"] - ticks["bid"]).max()),
            "zero_percent": float(((ticks["ask"] - ticks["bid"]) == 0).mean() * 100),
            "point": spec_template["point"],
        },
        "m15_bid_tick_consistency": ohlc,
        "tick_gaps_over_critical_threshold": gaps,
        "critical_gap_count": len(critical_gaps),
        "candidate_signal_count": len(candidates),
        "future_information_used": False,
        "synthetic_ticks_or_bars_added": False,
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
    }

    # Freeze inputs and local provenance in the output; source data remains unchanged.
    input_dir = output_dir / "input_data"
    input_dir.mkdir()
    rates.to_csv(input_dir / "EURUSD_M15_with_warmup.csv", index_label="time_utc")
    ticks.to_csv(input_dir / "EURUSD_ticks_july_august.csv", index=False)
    _write_json(output_dir / "data_validation.json", validation)
    _write_json(output_dir / "daily_collection_manifest.json", {
        "symbol": "EURUSD",
        "account_server": config.EXPECTED_SERVER,
        "account_type": "DEMO",
        "warmup_period_utc_half_open": [WARMUP_START.isoformat(), JUL_START.isoformat()],
        "evaluation_period_utc_half_open": [JUL_START.isoformat(), SEP_START.isoformat()],
        "daily_collection": daily,
        "daily_source_hashes_sha256": collection_hashes,
        "source_timestamp_policy": "UTC strings cross-checked against MT5 time_msc; no GMT offset applied",
        "existing_validated_m15_reused": SOURCE_M15.relative_to(ROOT).as_posix(),
    })

    # Continuous equity/position/manager state; capture Aug 1 only as a snapshot.
    snapshot = (AUG_START.to_pydatetime(),)
    paired_root = output_dir / "paired_fixed_entries"
    paired_root.mkdir()
    system_root = output_dir / "full_system"
    system_root.mkdir()
    system_rows, paired_rows, effects, risk_rows = [], [], [], []
    original_rows_by_slip, original_open_by_slip, original_summary_by_slip = {}, {}, {}
    bars_by_symbol = {"EURUSD": rates}
    ticks_by_symbol = {"EURUSD": ticks[["time_utc", "bid", "ask"]]}

    # Full A is the fixed-entry source for each paired slippage replay.
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        variant_dir = system_root / "A_original" / slip_name
        variant_dir.mkdir(parents=True)
        result = run_backtest(
            bars_by_symbol, ticks_by_symbol,
            {"EURUSD": SymbolSpec(slippage_points=slippage, **spec_template)},
            starting_equity=float(assumptions["starting_equity_usd"]),
            models=model.execution_models(), candidates=candidates,
            config=BacktestConfig(**VARIANTS["A_original"]), required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"}, snapshot_times_utc=snapshot,
        )
        export_result(result, variant_dir)
        summary = oos._system_summary(result, candidates, slippage, None)
        summary["by_month_utc"] = _monthly_system_summaries(result, candidates, summary)
        summary["state_snapshots"] = list(result.state_snapshots)
        summary["cumulative_equity_drawdown_usd_hypothetical"] = result.max_equity_drawdown
        _write_json(variant_dir / "scenario_summary.json", summary)
        _write_json(variant_dir / "system_comparison.json", summary)
        original_rows_by_slip[slippage] = list(result.trades)
        original_open_by_slip[slippage] = list(result.open_positions)
        original_summary_by_slip[slippage] = summary
        keys = {(r["entry_time_utc"], r["direction"]) for r in summary["entry_risk_checks"]}
        summary["entry_opportunity_comparison_to_A"] = {
            "added_entries": [], "missing_A_entries": [], "added_count": 0, "missing_count": 0,
            "identity_rule": "UTC entry timestamp and direction; A is the reference system",
        }
        _write_json(variant_dir / "scenario_summary.json", summary)
        _write_json(variant_dir / "system_comparison.json", summary)
        system_rows.append({"configuration": "A_original", "slippage_points_per_side": slippage, "summary": summary})
        risk_rows.append(oos._risk_summary("A_original", slippage, summary["entry_risk_checks"]))

        fixed_entries = list(result.trades) + list(result.open_positions)
        paired_for_slip = {}
        for name in VARIANT_ORDER:
            pdir = paired_root / name / slip_name
            pdir.mkdir(parents=True)
            outputs = []
            for original in fixed_entries:
                entry = pd.Timestamp(original["entry_time_utc"]).tz_convert("UTC")
                critical = next((g for g in critical_gaps if pd.Timestamp(g["to_utc"]).tz_convert("UTC") > entry), None)
                outputs.append(_paired_replay(
                    original, config_name=name, manager_flags=VARIANTS[name], slippage=slippage,
                    ticks=ticks, times_ns=ticks["time_utc"].array.asi8,
                    bids=ticks["bid"].to_numpy(copy=False), asks=ticks["ask"].to_numpy(copy=False),
                    original_trades=list(result.trades), spec_template=spec_template,
                    model=model, critical_gap=critical,
                ))
            paired_summary = _paired_summary(outputs)
            paired_summary["by_month_utc"] = _paired_monthly_summary(outputs, fixed_entries)
            if name == "A_original":
                closed_ref = {int(r["simulated_ticket"]): r for r in result.trades}
                mismatches = []
                for row in outputs:
                    ticket = int(row["simulated_ticket"])
                    if ticket not in closed_ref:
                        continue
                    ref = closed_ref[ticket]
                    if any(str(row[field]) != str(ref[field]) for field in ("exit_time_utc", "exit_reason")):
                        mismatches.append(ticket)
                    if abs(float(row["net_profit"]) - float(ref["net_profit"])) > 1e-7:
                        mismatches.append(ticket)
                if mismatches:
                    raise RuntimeError(f"Paired A failed full-system reconciliation for slippage {slippage}: {mismatches[:5]}")
                paired_summary["A_closed_trade_reconciliation"] = {"status": "exact_exit_and_net_pnl_reconciliation", "mismatches": 0}
            _write_csv(pdir / "fixed_entry_operations.csv", [{k: v for k, v in row.items() if k != "stop_events"} for row in outputs])
            _write_json(pdir / "stop_events.json", [
                {"simulated_ticket": row["simulated_ticket"], "events": row["stop_events"]}
                for row in outputs if row.get("stop_events")
            ])
            _write_json(pdir / "summary.json", paired_summary)
            paired_for_slip[name] = outputs
            paired_rows.append({"configuration": name, "slippage_points_per_side": slippage, "summary": paired_summary})
        for name in ("B_sl_tp_only", "C_break_even_only", "D_trailing_only"):
            effects.append({
                "configuration": name,
                "slippage_points_per_side": slippage,
                "same_A_entries_and_fills": True,
                "comparison_to_A": _paired_comparison_by_ticket(paired_for_slip["A_original"], paired_for_slip[name]),
            })
        del result

    baseline_entry_keys = {
        slippage: {(r["entry_time_utc"], r["direction"]) for r in original_summary_by_slip[slippage]["entry_risk_checks"]}
        for slippage in SLIPPAGE_SCENARIOS
    }
    # Complete systems B/C/D each start with a fresh $10,000 on July 1, but
    # run continuously across the Aug 1 boundary with no internal reset.
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        for name in ("B_sl_tp_only", "C_break_even_only", "D_trailing_only"):
            variant_dir = system_root / name / slip_name
            variant_dir.mkdir(parents=True)
            result = run_backtest(
                bars_by_symbol, ticks_by_symbol,
                {"EURUSD": SymbolSpec(slippage_points=slippage, **spec_template)},
                starting_equity=float(assumptions["starting_equity_usd"]),
                models=model.execution_models(), candidates=candidates,
                config=BacktestConfig(**VARIANTS[name]), required_symbols=("EURUSD",),
                bar_price_source_by_symbol={"EURUSD": "BID"}, snapshot_times_utc=snapshot,
            )
            export_result(result, variant_dir)
            summary = oos._system_summary(result, candidates, slippage, baseline_entry_keys[slippage])
            summary["by_month_utc"] = _monthly_system_summaries(result, candidates, summary)
            summary["state_snapshots"] = list(result.state_snapshots)
            summary["cumulative_equity_drawdown_usd_hypothetical"] = result.max_equity_drawdown
            _write_json(variant_dir / "scenario_summary.json", summary)
            _write_json(variant_dir / "system_comparison.json", summary)
            system_rows.append({"configuration": name, "slippage_points_per_side": slippage, "summary": summary})
            risk_rows.append(oos._risk_summary(name, slippage, summary["entry_risk_checks"]))
            del result

    full_monthly, paired_monthly = _monthly_rows(daily, system_rows, paired_rows, risk_rows)
    _write_csv(output_dir / "monthly_full_system.csv", full_monthly)
    _write_csv(output_dir / "monthly_paired_exits.csv", paired_monthly)
    _write_json(output_dir / "paired_effects.json", {"comparisons": effects})
    _write_json(output_dir / "paired_fixed_entry_comparison.json", {"scenarios": paired_rows})
    _write_json(output_dir / "full_system_comparison.json", {"scenarios": system_rows})
    _write_json(output_dir / "effective_risk_analysis.json", {"scenarios": risk_rows})
    assumptions_out = {
        "classification": "additional retrospective historical validation; hypothetical, not independent future OOS",
        "evaluation_range_utc_half_open": [JUL_START.isoformat(), SEP_START.isoformat()],
        "monthly_reporting": "trades grouped by exit month; entry cohorts reported separately; equity and managers run continuously through Aug 1",
        "starting_equity_usd_hypothetical": assumptions["starting_equity_usd"],
        "variants": VARIANTS,
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "cost_models": assumptions,
        "paired_method": "same A entries/fills/volumes/initial SL/TP/risk; exits vary only",
        "full_system_method": "same frozen M15 candidates; each variant has independent portfolio state and a continuous two-month replay",
        "gap_policy": "no synthetic quotes or forced liquidation; position open at critical gap becomes indeterminate at last verified tick",
        "monthly_equity_continuity": "no reset of equity, position, cooldown or management state on Aug 1; snapshot only",
        "production_strategy_indicators_risk_modified": False,
        "main_py_executed": False,
        "mt5_accessed_by_simulator": False,
        "orders_sent": False,
    }
    _write_json(output_dir / "assumptions.json", assumptions_out)
    _write_json(output_dir / "result_daily_source_hashes.json", collection_hashes)

    current_modules = {rel: _sha256(ROOT / rel) for rel in freeze["frozen_module_hashes_sha256"]}
    manifest = {
        "run_id": output_dir.name,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "source_server": config.EXPECTED_SERVER,
        "source_account_type": "DEMO",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "range_start_utc_inclusive": JUL_START.isoformat(),
        "range_end_utc_exclusive": SEP_START.isoformat(),
        "ticks_count": len(ticks),
        "m15_count_with_warmup": len(rates),
        "candidate_signal_count": len(candidates),
        "critical_gap_count": len(critical_gaps),
        "variant_flags": VARIANTS,
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "freeze_file": freeze_path.relative_to(ROOT).as_posix(),
        "freeze_file_sha256": _sha256(freeze_path),
        "frozen_module_hashes_sha256": current_modules,
        "frozen_input_hashes_sha256": freeze["frozen_input_hashes_sha256"],
        "daily_collection_hashes_sha256": collection_hashes,
        "production_hashes_match_original_baseline": production_ok,
        "safety": {"trading_mode": config.TRADING_MODE, "allow_real_trading": config.ALLOW_REAL_TRADING, "main_py_executed": False, "orders_sent": False},
    }
    _write_json(output_dir / "manifest.json", manifest)
    report = _make_report(output_dir, system_rows, paired_rows, effects, risk_rows, validation, freeze)
    (output_dir / "REPORT.md").write_text(report, encoding="utf-8")
    print(json.dumps({
        "status": "jul_aug_continuous_validation_complete",
        "output_directory": output_dir.relative_to(ROOT).as_posix(),
        "signals": len(candidates),
        "full_system_scenarios": len(system_rows),
        "paired_scenarios": len(paired_rows),
        "critical_gaps": len(critical_gaps),
    }, indent=2), flush=True)
    return output_dir


def _make_report(output_dir: Path, systems: list[dict], paired: list[dict], effects: list[dict], risk: list[dict], validation: dict, freeze: dict) -> str:
    def money(value):
        return "—" if value is None or not np.isfinite(float(value)) else f"{float(value):+.2f}"

    def number(value, decimals=3):
        if value is None:
            return "—"
        numeric = float(value)
        if not np.isfinite(numeric):
            return "∞" if numeric > 0 else "—"
        return f"{numeric:.{decimals}f}"

    def table(headers, rows):
        lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
        lines.extend("| " + " | ".join(str(v) for v in row) + " |" for row in rows)
        return "\n".join(lines)

    agg_rows = []
    month_rows = []
    direction_rows = []
    exit_rows = []
    for item in systems:
        s = item["summary"]
        m = s["realized_closed_trade_metrics"]
        agg_rows.append([
            item["configuration"], int(item["slippage_points_per_side"]), s["execution_status"],
            s["signal_candidates"]["total"], s["accepted_entries"], s["rejected_or_expired_signals"],
            f"{s['closed_trades']}/{s['open_positions']}/{s['indeterminate_positions']}",
            f"{s['wins']}/{s['losses']}", money(m["net_profit_usd_hypothetical"]), number(m["profit_factor_hypothetical"]),
            money(m["expectancy_usd_per_closed_trade_hypothetical"]), number(m["net_R_average"]),
            money(s["max_equity_drawdown_usd_hypothetical"]),
        ])
        for month, v in s["by_month_utc"].items():
            x = v["realized_by_exit_month"]
            month_rows.append([
                month, item["configuration"], int(item["slippage_points_per_side"]),
                v["signal_candidates_by_signal_time"], v["accepted_entries_by_entry_time"],
                v["rejected_or_expired_signals_by_signal_time"], v["signals_not_accounted_in_entries_or_skips"],
                f"{v['closed_positions_by_exit_time']}/{v['open_positions_at_month_end']}/{v['indeterminate_positions_at_month_end']}",
                f"{v['wins_by_exit_month']}/{v['losses_by_exit_month']}", money(x["net_profit_usd_hypothetical"]),
                number(x["profit_factor_hypothetical"]), money(x["expectancy_usd_per_closed_trade_hypothetical"]),
                f"{v['net_R_sum_closed_by_exit_month']:+.3f}", money(v["monthly_equity_drawdown_usd_hypothetical"]),
                v["break_even_activation_events"], v["trailing_activation_events"],
                f"{v['stop_classification_counts'].get('INITIAL_SL', 0)}/{v['stop_classification_counts'].get('DYNAMIC_SL', 0)}/{v['stop_classification_counts'].get('TP', 0)}",
                f"{v['by_direction_of_closed_positions']['BUY']['closed_count']}/{money(v['by_direction_of_closed_positions']['BUY']['net_profit_usd_hypothetical'])}",
                f"{v['by_direction_of_closed_positions']['SELL']['closed_count']}/{money(v['by_direction_of_closed_positions']['SELL']['net_profit_usd_hypothetical'])}",
                v["post_fill_risk"]["overshoot_count"], money(v["post_fill_risk"]["max_overshoot_usd_hypothetical"]),
            ])
        for direction in ("BUY", "SELL"):
            d = s["by_direction"][direction]
            direction_rows.append([item["configuration"], int(item["slippage_points_per_side"]), direction, d["closed_count"], d["wins"], d["losses"], money(d["net_profit_usd_hypothetical"]), number(d["profit_factor_hypothetical"])])
        exits = s["stop_classification_counts"]
        exit_rows.append([item["configuration"], int(item["slippage_points_per_side"]), exits.get("INITIAL_SL", 0), exits.get("DYNAMIC_SL", 0), exits.get("TP", 0)])

    paired_rows = []
    for item in paired:
        s = item["summary"]
        p = s["realized_closed_positions"]
        paired_rows.append([
            item["configuration"], int(item["slippage_points_per_side"]),
            f"{s['closed']}/{s['open_at_history_end']}/{s['indeterminate_at_critical_gap']}",
            f"{s['wins']}/{s['losses']}", money(p["net_profit_usd_hypothetical"]), number(p["profit_factor_hypothetical"]),
            money(p["expectancy_usd_per_closed_trade_hypothetical"]), number(s["result_in_R_distribution"]["mean_closed_net_R"]),
        ])
    risk_rows = [[r["configuration"], int(r["slippage_points_per_side"]), r["entry_count"], r["overshoot_count"],
        f"{100*r['overshoot_fraction']:.1f}%" if r["overshoot_fraction"] is not None else "—",
        money(r["mean_overshoot_only_usd_hypothetical"]), money(r["max_overshoot_usd_hypothetical"])] for r in risk]
    effects_rows = [[e["configuration"], int(e["slippage_points_per_side"]), e["comparison_to_A"]["closed_in_both"], money(e["comparison_to_A"]["sum_net_delta_when_both_closed_usd_hypothetical"])] for e in effects]

    return "\n".join([
        "# Validación retrospectiva adicional — EURUSD, julio-agosto de 2026", "",
        "**Periodo:** 2026-07-01 00:00 UTC–2026-09-01 00:00 UTC, final exclusivo. Simulación hipotética; no implica rentabilidad real ni futura.", "",
        "## Diseño congelado", "",
        "A: SL/TP + Break Even + Trailing; B: SL/TP; C: SL/TP + Break Even; D: SL/TP + Trailing. Slippage adverso 0/1/2/5 puntos por lado. Capital sintético de $10.000 al 1 de julio por escenario.", "",
        "La simulación julio–agosto es continua: equity, posiciones y estados de gestores cruzan el 1 de agosto sin reinicio. No se mezcló su capital con septiembre–octubre ni noviembre. Los datos anteriores a julio se usaron solo para warmup.", "",
        "Riesgo por operación 0,25%, agregado 1%, máximo 3 posiciones y pérdida diaria 1%. Los costes y especificaciones monetarias son los mismos supuestos hipotéticos del baseline de septiembre; no son tarifas históricas verificadas.", "",
        "## Integridad de datos", "",
        f"Ticks Bid/Ask: {validation['ticks_count']:,}; M15 en el periodo: {validation['m15_period_count_july_august']:,}; warmup previo: {validation['m15_warmup_count_before_july']:,}; OHLC reconstruido: {validation['m15_bid_tick_consistency']['bars_compared']:,} velas, discrepancias {validation['m15_bid_tick_consistency']['mismatch_count']}; brechas críticas {validation['critical_gap_count']}; entradas con bid/ask inválidos {validation['invalid_bid_ask_rows']}; timestamps repetidos preservados {validation['duplicate_millisecond_timestamp_rows_preserved']}.", "",
        "Las cotizaciones originales se conservaron sin completar huecos. El tramo M15 del 25–31 de agosto reutilizó el archivo ya validado; la descarga duplicada de barras se usó solo para comprobar coincidencia exacta.", "",
        "## Sistema completo — muestra total continua", "",
        table(["Variante","Slip","Estado","Señales","Entradas","Bloqueadas","Cerradas/abiertas/indet.","Gan./perd.","Neto USD","PF","Expectativa","R media","DD equity USD"],agg_rows), "",
        "### Sistema completo por mes UTC (P/L por mes de cierre)", "",
        table(["Mes","Variante","Slip","Señales","Entradas","Bloq./exp.","No evaluadas","Cerr./ab./indet.","Gan./perd.","Neto USD","PF","Expect.","R suma","DD equity","BE","Trail","SL ini/din./TP","BUY n/neto","SELL n/neto","Excesos","Exceso máx."],month_rows), "",
        "El P/L mensual se asigna al mes UTC de cierre; la cohorte por mes de entrada queda en los JSON. El DD mensual se calcula con la equity continua y ancla del mes, sin reiniciar el balance.", "",
        "### Dirección y salidas (sistema completo)", "",
        table(["Variante","Slip","Dirección","n","Ganadoras","Perdedoras","Neto USD","PF"],direction_rows), "",
        table(["Variante","Slip","SL inicial","SL dinámico","TP"],exit_rows), "",
        "## Salidas emparejadas — mismas entradas y fills de A", "",
        table(["Variante","Slip","Cerr./ab./indet.","Gan./perd.","Neto USD","PF","Expectativa","R media"],paired_rows), "",
        "Los resultados emparejados por mes, dirección, salidas y activaciones de gestores están en `monthly_paired_exits.csv`.", "",
        "### Diferencia neta emparejada frente a A", "",
        table(["Variante","Slip","Cierres comunes","Delta neto USD"],effects_rows), "",
        "El resultado emparejado aísla gestores de salida. El sistema completo permite que una salida temprana cambie la disponibilidad para señales posteriores. No deben interpretarse como el mismo experimento.", "",
        "## Riesgo posterior al fill", "",
        table(["Variante","Slip","Entradas","Excesos","%","Exceso medio USD","Máximo USD"],risk_rows), "",
        "Medidas a estudiar, sin aplicarlas a producción: calcular el lote usando un precio de fill adverso acotado; limitar desviación/slippage admisible antes del envío; comprobar el riesgo efectivo con el fill real y, si supera el límite, ejecutar el procedimiento seguro de reducción/cierre previsto. El exceso post-fill observado debe seguir reportándose, no ocultarse ajustando las estadísticas.", "",
        "## Comparación histórica e interpretación", "",
        "Julio–agosto es una validación retrospectiva adicional; septiembre–octubre sigue siendo exploratorio y noviembre fue la primera evaluación cronológica posterior. Las ventanas son experimentos de capital separados y no se combinaron.", "",
        "La comparación de julio–agosto con las observaciones previas debe leerse descriptivamente. La duración de dos meses, el número de cierres por variante, la brecha de ticks del 28 de octubre y los costes históricos incompletos limitan la inferencia. No se seleccionó variante ni se ajustaron parámetros.", "",
        "Para evaluar hipótesis con mayor rigor hace falta ampliar la muestra cronológica en varios regímenes de mercado, conservar datos Bid/Ask completos y verificar costes históricos; definir previamente un bloque de prueba futuro que no se use para escoger reglas.", "",
        "## Reproducibilidad y seguridad", "",
        f"Freeze: `{(output_dir / 'freeze.json').relative_to(ROOT).as_posix()}`; hashes de módulos, baseline, fuentes y manifests en `freeze.json`/`manifest.json`. Estado: `TRADING_MODE={config.TRADING_MODE}`, `ALLOW_REAL_TRADING={config.ALLOW_REAL_TRADING}`; no se ejecutó `main.py`, el simulador no consultó MT5 ni se enviaron órdenes.", "",
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--freeze-only", action="store_true")
    parser.add_argument("--collection-root", type=Path)
    parser.add_argument("--warmup-root", type=Path)
    parser.add_argument("--freeze-file", type=Path)
    args = parser.parse_args()
    if args.freeze_only:
        path = create_freeze(args.output_dir)
        print(json.dumps({"status": "freeze_created", "freeze_file": str(path.relative_to(ROOT)).replace("\\", "/")}, indent=2))
        return
    if args.collection_root is None or args.warmup_root is None or args.freeze_file is None:
        parser.error("--collection-root, --warmup-root, and --freeze-file are required unless --freeze-only is set.")
    run(args.collection_root, args.warmup_root, args.output_dir, args.freeze_file)


if __name__ == "__main__":
    main()
