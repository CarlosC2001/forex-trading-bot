"""Continuous, gap-aware EURUSD Sep-Oct 2026 offline execution replay."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import config
from .engine import BacktestConfig, SymbolSpec, export_result, run_backtest
from .hypothetical_models import HypotheticalEURUSDModels
from .market_data import load_rates_csv
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-11-01"
SNAPSHOT = ROOT / "backtesting" / "current_symbol_specs_demo_2026-11-15.json"
BASELINE_MANIFEST = ROOT / "backtesting" / "baseline_manifest.json"
SEPTEMBER_BASELINE = ROOT / "backtesting" / "hypothetical_eurusd_september_baseline_20261116T155652Z"
SEPTEMBER_RUN_MANIFEST = SEPTEMBER_BASELINE / "manifest.json"
SEPTEMBER_ASSUMPTIONS = SEPTEMBER_BASELINE / "assumptions.json"
SEPTEMBER_COMPARISON = SEPTEMBER_BASELINE / "scenario_comparison.json"
START = pd.Timestamp("2026-09-01T00:00:00Z")
SEPTEMBER_END = pd.Timestamp("2026-10-01T00:00:00Z")
END = pd.Timestamp("2026-11-01T00:00:00Z")
EQUITY = 10_000.0
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)
UTC = timezone.utc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, payload) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def _stats(rows: list[dict]) -> dict:
    values = [float(row["net_profit"]) for row in rows]
    winners = [value for value in values if value > 0]
    losers = [value for value in values if value < 0]
    price_pnl = [float(row.get("gross_profit") or 0.0) for row in rows]
    gross_profit = sum(value for value in price_pnl if value > 0)
    gross_loss = sum(value for value in price_pnl if value < 0)
    return {
        "closed_count": len(rows),
        "wins": len(winners),
        "losses": len(losers),
        "breakeven": len(rows) - len(winners) - len(losers),
        "win_rate_pct": len(winners) / len(rows) * 100 if rows else None,
        "gross_profit_usd_hypothetical": gross_profit,
        "gross_loss_usd_hypothetical": gross_loss,
        "net_profit_usd_hypothetical": sum(values),
        "net_winning_pnl_usd_hypothetical": sum(winners),
        "net_losing_pnl_usd_hypothetical": sum(losers),
        "profit_factor_hypothetical": sum(winners) / abs(sum(losers)) if losers else None,
        "expectancy_usd_per_closed_trade_hypothetical": sum(values) / len(rows) if rows else None,
        "average_win_usd_hypothetical": sum(winners) / len(winners) if winners else None,
        "average_loss_usd_hypothetical": abs(sum(losers) / len(losers)) if losers else None,
        "net_R_sum": sum(float(row.get("net_R") or 0.0) for row in rows),
        "net_R_average": (
            sum(float(row["net_R"]) for row in rows if row.get("net_R") is not None)
            / sum(row.get("net_R") is not None for row in rows)
            if any(row.get("net_R") is not None for row in rows) else None
        ),
        "gross_pnl_usd_hypothetical": sum(price_pnl),
        "commission_usd_hypothetical": sum(float(row.get("commission") or 0.0) for row in rows),
        "swap_usd_hypothetical": sum(float(row.get("swap") or 0.0) for row in rows),
        "fees_usd_hypothetical": sum(float(row.get("fee") or 0.0) for row in rows),
    }


def _week(row: dict) -> str:
    stamp = pd.Timestamp(row["exit_time_utc"]).tz_convert("UTC")
    iso = stamp.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _period_drawdown(rows: list[dict], value_key: str, start: pd.Timestamp, end: pd.Timestamp, anchor: float) -> float:
    values = [float(anchor)]
    for row in rows:
        at = pd.Timestamp(row["time_utc"]).tz_convert("UTC")
        if start <= at < end:
            values.append(float(row[value_key]))
    peak = values[0]
    maximum = 0.0
    for value in values[1:]:
        peak = max(peak, value)
        maximum = max(maximum, peak - value)
    return maximum


def _scenario_summary(result, candidates: list, slippage_points: float) -> dict:
    trades = list(result.trades)
    open_positions = list(result.open_positions)
    risk_entries = list(result.metrics["entry_risk_checks"])
    skipped = list(result.skipped_entries)
    valid_until = pd.Timestamp(result.metrics["valid_until_utc"])

    by_close_month = {}
    for month, month_start, month_end in (
        ("2026-09", START, SEPTEMBER_END),
        ("2026-10", SEPTEMBER_END, END),
    ):
        closed = [
            row for row in trades
            if month_start <= pd.Timestamp(row["exit_time_utc"]) < month_end
        ]
        if month == "2026-09":
            status = "complete_month" if valid_until >= month_end else "partial_to_last_verified_tick"
        elif result.metrics["status"] == "complete_to_last_available_tick":
            status = "complete_to_last_validated_market_tick"
        else:
            status = "partial_to_last_verified_tick"
        by_close_month[month] = {"period_status": status, **_stats(closed)}

    by_entry_month = {}
    for month, month_start, month_end in (
        ("2026-09", START, SEPTEMBER_END),
        ("2026-10", SEPTEMBER_END, END),
    ):
        entry_checks = [
            row for row in risk_entries
            if month_start <= pd.Timestamp(row["entry_time_utc"]) < month_end
        ]
        entered = [
            row for row in trades
            if month_start <= pd.Timestamp(row["entry_time_utc"]) < month_end
        ]
        by_entry_month[month] = {
            "accepted_entry_count": len(entry_checks),
            "closed_trades_from_entry_cohort": len(entered),
            **_stats(entered),
            "open_positions_from_entry_cohort": sum(
                month_start <= pd.Timestamp(position["entry_time_utc"]) < month_end
                for position in open_positions
            ),
        }

    by_week = {}
    for week in sorted({_week(row) for row in trades}):
        by_week[week] = _stats([row for row in trades if _week(row) == week])
    by_direction = {
        direction: _stats([row for row in trades if row["direction"] == direction])
        for direction in ("BUY", "SELL")
    }
    exits = Counter(row["exit_reason"] for row in trades)
    stop_types = Counter(row.get("stop_classification", "unknown") for row in trades)
    manager_counts = Counter(event.get("manager") for event in result.stop_events)
    manager_positions = {
        manager: len({event.get("ticket") for event in result.stop_events if event.get("manager") == manager})
        for manager in ("BREAK_EVEN", "TRAILING")
    }
    candidate_times = [pd.Timestamp(candidate.signal_time_utc).tz_convert("UTC") for candidate in candidates]
    cross_month_trades = [
        row for row in trades
        if pd.Timestamp(row["entry_time_utc"]) < SEPTEMBER_END
        and pd.Timestamp(row["exit_time_utc"]) >= SEPTEMBER_END
    ]
    consumed_cutoff = sum(stamp <= valid_until for stamp in candidate_times)
    by_signal_month = {
        month: {
            "count": sum(month_start <= stamp < month_end for stamp in candidate_times),
            "buy": sum(
                month_start <= stamp < month_end and candidate.direction == "BUY"
                for stamp, candidate in zip(candidate_times, candidates)
            ),
            "sell": sum(
                month_start <= stamp < month_end and candidate.direction == "SELL"
                for stamp, candidate in zip(candidate_times, candidates)
            ),
        }
        for month, month_start, month_end in (
            ("2026-09", START, SEPTEMBER_END),
            ("2026-10", SEPTEMBER_END, END),
        )
    }
    boundary_snapshot = result.state_snapshots[0] if result.state_snapshots else None
    sept_balance_dd = _period_drawdown(list(result.balance_curve), "balance", START, SEPTEMBER_END, EQUITY)
    oct_balance_anchor = float(boundary_snapshot["balance"]) if boundary_snapshot else EQUITY
    oct_balance_dd = _period_drawdown(
        list(result.balance_curve), "balance", SEPTEMBER_END, END, oct_balance_anchor
    )
    monthly_equity_dd = result.metrics["max_equity_drawdown_by_utc_month"]
    output = {
        "scenario": f"slippage_{int(slippage_points)}_points_per_side",
        "slippage_points_per_side": slippage_points,
        "execution_status": result.metrics["status"],
        "valid_until_utc": result.metrics["valid_until_utc"],
        "signal_candidates_total": len(candidates),
        "signal_candidates_buy": sum(candidate.direction == "BUY" for candidate in candidates),
        "signal_candidates_sell": sum(candidate.direction == "SELL" for candidate in candidates),
        "signal_candidates_with_time_at_or_before_valid_cutoff": consumed_cutoff,
        "signals_by_entry_month_utc": by_signal_month,
        "accepted_entries": len(risk_entries),
        "rejected_or_expired_signals": len(skipped),
        "signals_after_valid_cutoff_not_evaluated": max(0, len(candidates) - consumed_cutoff),
        "closed_trades_valid_through_cutoff": len(trades),
        "open_positions_at_last_verified_quote": len(open_positions),
        "wins": sum(float(row["net_profit"]) > 0 for row in trades),
        "losses": sum(float(row["net_profit"]) < 0 for row in trades),
        "win_rate_pct": _stats(trades)["win_rate_pct"],
        "realized_through_cutoff": _stats(trades),
        "balance_at_last_verified_tick_usd_hypothetical": result.final_balance,
        "equity_at_last_verified_tick_usd_hypothetical": result.final_equity,
        "floating_pnl_at_last_verified_tick_usd_hypothetical": result.final_equity - result.final_balance,
        "max_balance_drawdown_usd_hypothetical": result.max_balance_drawdown,
        "max_equity_drawdown_usd_hypothetical": result.max_equity_drawdown,
        "monthly_local_drawdown_usd_hypothetical": {
            "2026-09": {"balance": sept_balance_dd, "equity": monthly_equity_dd.get("2026-09", 0.0)},
            "2026-10": {"balance": oct_balance_dd, "equity": monthly_equity_dd.get("2026-10", 0.0)},
            "definition": "drawdown peaks reset at the month boundary; equity drawdown is tracked at every tick and cumulative drawdowns retain the full Sep-Oct peak",
        },
        "by_close_month_utc": by_close_month,
        "by_entry_month_cohort_utc": by_entry_month,
        "by_exit_iso_week_utc": by_week,
        "by_direction": by_direction,
        "positions_opened_in_september_closed_in_october": [
            {
                key: row.get(key) for key in (
                    "simulated_ticket", "direction", "entry_time_utc", "exit_time_utc",
                    "volume", "entry_price", "exit_price", "initial_sl", "final_sl", "tp",
                    "initial_risk_money", "net_profit", "exit_reason", "stop_classification",
                    "break_even_moved", "trailing_moved",
                )
            }
            for row in cross_month_trades
        ],
        "exit_reason_counts": dict(exits),
        "stop_classification_counts": dict(stop_types),
        "break_even_activation_events": manager_counts.get("BREAK_EVEN", 0),
        "break_even_positions": manager_positions["BREAK_EVEN"],
        "trailing_activation_events": manager_counts.get("TRAILING", 0),
        "trailing_positions": manager_positions["TRAILING"],
        "risk_entry_count": len(risk_entries),
        "risk_target_overshoot_entry_count": result.metrics["risk_overshoot_entry_count"],
        "risk_target_overshoot_total_usd_hypothetical": result.metrics["risk_overshoot_total_money"],
        "max_single_risk_target_overshoot_usd_hypothetical": result.metrics["max_risk_overshoot_money"],
        "entry_risk_checks": risk_entries,
        "open_positions": open_positions,
        "critical_data_gap_count": result.metrics["critical_data_gap_count"],
        "data_gap_events": list(result.data_gap_events),
        "reason_counts_for_skipped_signals": dict(Counter(row["reason"] for row in skipped)),
        "open_positions_at_september_october_boundary": (
            boundary_snapshot["open_positions"] if boundary_snapshot else None
        ),
        "equity_at_september_october_boundary_usd_hypothetical": (
            boundary_snapshot["equity"] if boundary_snapshot else None
        ),
        "boundary_last_verified_tick_utc": (
            result.state_snapshots[0]["last_verified_tick_utc"] if result.state_snapshots else None
        ),
        "state_snapshots": list(result.state_snapshots),
    }
    return output


def _gap_and_data_validation(ticks: pd.DataFrame, bars: pd.DataFrame, data_validation: dict) -> dict:
    times_ns = ticks["time_utc"].array.asi8
    deltas = np.diff(times_ns)
    threshold_ns = 900 * 1_000_000_000
    spreads = (ticks["ask"] - ticks["bid"]).to_numpy(copy=False)
    gaps = []
    for index in np.flatnonzero(deltas > threshold_ns):
        before_ns, after_ns = int(times_ns[index]), int(times_ns[index + 1])
        before = pd.Timestamp(before_ns, tz="UTC")
        after = pd.Timestamp(after_ns, tz="UTC")
        left = int(np.searchsorted(bars.index.asi8, before_ns, side="right"))
        right = int(np.searchsorted(bars.index.asi8, after_ns, side="right"))
        opens = bars.index[left:right]
        affected_open = before.floor("15min")
        affected_end = after.floor("15min")
        affected_times = bars.index[(bars.index >= affected_open) & (bars.index <= affected_end)]
        affected_ohlc = [
            {
                "bar_open_utc": value.isoformat(),
                "open": float(bars.loc[value, "Open"]),
                "high": float(bars.loc[value, "High"]),
                "low": float(bars.loc[value, "Low"]),
                "close": float(bars.loc[value, "Close"]),
            }
            for value in affected_times
        ]
        gaps.append({
            "from_utc": before.isoformat(),
            "to_utc": after.isoformat(),
            "duration_seconds": (after_ns - before_ns) / 1_000_000_000,
            "last_tick_before_gap": {
                "bid": float(ticks.iloc[index]["bid"]),
                "ask": float(ticks.iloc[index]["ask"]),
            },
            "first_tick_after_gap": {
                "bid": float(ticks.iloc[index + 1]["bid"]),
                "ask": float(ticks.iloc[index + 1]["ask"]),
            },
            "m15_bar_opens_inside_interval": [value.isoformat() for value in opens[:8]],
            "m15_bar_open_count_inside_interval": len(opens),
            "affected_m15_ohlc": affected_ohlc,
            "crosses_weekend": (after.date() - before.date()).days >= 2,
        })
    return {
        "m15_rows_loaded": int(len(bars)),
        "tick_rows_loaded_for_simulation": int(len(ticks)),
        "simulation_tick_coverage_utc": {
            "first": ticks["time_utc"].iloc[0].isoformat(),
            "last": ticks["time_utc"].iloc[-1].isoformat(),
            "requested_start_inclusive": START.isoformat(),
            "requested_end_exclusive": END.isoformat(),
        },
        "timestamps_monotonic": bool(ticks["time_utc"].is_monotonic_increasing),
        "duplicate_timestamp_count_preserved": int(ticks["time_utc"].duplicated().sum()),
        "invalid_bid_ask_count": int(
            (ticks["bid"].isna() | ticks["ask"].isna() | (ticks["bid"] <= 0)
             | (ticks["ask"] <= 0) | (ticks["ask"] < ticks["bid"])).sum()
        ),
        "spread_points": {
            "point_size_price": 0.00001,
            "zero_percent": float((spreads == 0).mean() * 100),
            "minimum_price": float(spreads.min()),
            "median_price": float(np.median(spreads)),
            "maximum_price": float(spreads.max()),
            "minimum_points": float(spreads.min() / 0.00001),
            "median_points": float(np.median(spreads) / 0.00001),
            "maximum_points": float(spreads.max() / 0.00001),
        },
        "gaps_over_900_seconds": gaps,
        "historical_manifest_ohlc_comparison": "4,222 bars checked, 0 OHLC mismatches; preserved source validation is referenced and the engine revalidates complete bars against Bid ticks",
        "local_processing_evidence": {
            "source_out_of_order_ticks": data_validation.get("out_of_order_ticks"),
            "complete_adjacent_duplicate_rows": data_validation.get("complete_duplicate_adjacent_tick_rows"),
            "m15_bid_ohlc_mismatches": data_validation.get("m15_bid_tick_consistency", {}).get("mismatch_count"),
            "source_sequence_policy": "original segment and source-sequence identifiers are preserved in the source dataset; the replay reads only epoch, Bid and Ask columns",
        },
        "october_28_gap_cause": "unresolved; local processing loss is not evidenced by the validated source sequence/order, duplicate checks, or full M15 OHLC match",
    }


def run() -> Path:
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration must remain TRADING_MODE='signals', ALLOW_REAL_TRADING=False.")

    data_manifest_path = DATA / "market_data_manifest.json"
    validation_path = DATA / "market_data_validation.json"
    rates_path = DATA / "EURUSD_M15.csv"
    ticks_path = DATA / "EURUSD_ticks.csv"
    required_paths = (
        data_manifest_path, validation_path, rates_path, ticks_path, SNAPSHOT,
        BASELINE_MANIFEST, SEPTEMBER_RUN_MANIFEST, SEPTEMBER_ASSUMPTIONS, SEPTEMBER_COMPARISON,
    )
    missing = [str(path) for path in required_paths if not path.is_file()]
    for scenario_name in (
        "slippage_0_points_per_side", "slippage_1_points_per_side",
        "slippage_2_points_per_side", "slippage_5_points_per_side",
    ):
        scenario_folder = SEPTEMBER_BASELINE / scenario_name
        missing.extend(str(path) for path in (
            scenario_folder / "metrics.json", scenario_folder / "open_positions_at_end.csv",
        ) if not path.is_file())
    if missing:
        raise FileNotFoundError(f"Required continuous replay inputs are missing: {missing}")

    data_manifest = json.loads(data_manifest_path.read_text(encoding="utf-8"))
    data_validation = json.loads(validation_path.read_text(encoding="utf-8"))
    symbol_snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    production_baseline = json.loads(BASELINE_MANIFEST.read_text(encoding="utf-8"))
    if data_manifest.get("account_type") != "DEMO" or data_manifest.get("account_server") != "ICMarketsSC-Demo":
        raise RuntimeError("Historical source manifest does not identify the authorized DEMO data source.")
    if not data_validation.get("no_synthetic_bars_or_ticks"):
        raise RuntimeError("Dataset validation does not certify non-synthetic source data.")
    if data_validation.get("invalid_bid_ask_rows") or data_validation.get("out_of_order_ticks"):
        raise RuntimeError("Historical source validation reports invalid or disordered ticks.")
    if data_validation.get("m15_bid_tick_consistency", {}).get("mismatch_count") != 0:
        raise RuntimeError("M15/Bid tick source validation has OHLC mismatches.")
    if data_validation.get("m15_bid_tick_consistency", {}).get("missing_tick_bar_count") != 0:
        raise RuntimeError("M15 source validation reports bars without ticks.")
    if not data_validation.get("indicator_warmup", {}).get("all_required_indicators_valid_before_2026_09_01"):
        # The merged dataset uses the historical validation schema's alternate
        # warmup key when available; fail closed if neither is present.
        warmup_count = data_validation.get("indicator_warmup", {}).get("valid_original_indicator_bars_before_2026_09_01", 0)
        if warmup_count < 1:
            raise RuntimeError("There is no verified indicator warmup before September 1.")

    frozen_hashes = production_baseline.get("files_sha256", {})
    production_matches = {name: _sha256(ROOT / name) == expected for name, expected in frozen_hashes.items()}
    if not all(production_matches.values()):
        raise RuntimeError(f"Frozen production strategy/configuration differs: {production_matches}")

    snapshot_spec = symbol_snapshot.get("symbols", {}).get("EURUSD", {})
    if snapshot_spec.get("status") != "captured":
        raise RuntimeError("The saved EURUSD specification snapshot is unavailable.")
    point = float(snapshot_spec["point"])
    if point != 0.00001:
        raise RuntimeError(f"Unexpected EURUSD point in saved September assumptions: {point}.")

    print(json.dumps({
        "status": "loading_validated_inputs",
        "data": str(DATA.relative_to(ROOT)),
        "tick_file_bytes": ticks_path.stat().st_size,
        "requested_range_utc": [START.isoformat(), END.isoformat()],
    }), flush=True)
    bars = load_rates_csv(rates_path)
    # Read only the three numeric columns needed by the replay. time_msc is the
    # original MT5 epoch; conversion is direct to UTC with no server offset.
    ticks = pd.read_csv(
        ticks_path,
        usecols=["time_msc", "bid", "ask"],
        dtype={"time_msc": "int64", "bid": "float64", "ask": "float64"},
    )
    ticks["time_utc"] = pd.to_datetime(ticks.pop("time_msc"), unit="ms", utc=True)
    ticks = ticks.loc[(ticks["time_utc"] >= START) & (ticks["time_utc"] < END)].reset_index(drop=True)
    if ticks.empty or not ticks["time_utc"].is_monotonic_increasing:
        raise RuntimeError("Simulation tick subset is empty or out of chronological order.")
    if len(ticks) != int(data_validation["ticks_count"]):
        raise RuntimeError(
            f"Tick subset count {len(ticks)} does not match validated count {data_validation['ticks_count']}."
        )
    period_m15_count = int(((bars.index >= START) & (bars.index < END)).sum())
    if period_m15_count < 4000:
        raise RuntimeError(f"Insufficient Sep-Oct M15 coverage: {period_m15_count} bars.")

    input_validation = _gap_and_data_validation(ticks, bars, data_validation)
    input_validation["m15_rows_in_simulation_period"] = period_m15_count
    if input_validation["invalid_bid_ask_count"] or not input_validation["timestamps_monotonic"]:
        raise RuntimeError("Loaded tick subset failed structural validation.")
    print(json.dumps({
        "status": "inputs_loaded",
        "m15": len(bars),
        "ticks": len(ticks),
        "intraday_gap_count": sum(
            1 for row in input_validation["gaps_over_900_seconds"]
            if not row["crosses_weekend"] and row["m15_bar_open_count_inside_interval"]
        ),
    }), flush=True)

    candidates = build_signal_candidates(
        {"EURUSD": bars},
        start_times_by_symbol={"EURUSD": START},
        end_times_by_symbol={"EURUSD": ticks["time_utc"].iloc[-1]},
    )
    candidates = [candidate for candidate in candidates if START <= candidate.signal_time_utc < END]

    assumptions = json.loads(SEPTEMBER_ASSUMPTIONS.read_text(encoding="utf-8"))
    current_specs = assumptions["current_symbol_snapshot"]
    commission_per_lot_side = float(assumptions["commission_per_lot_per_side_usd"])
    fee_per_lot_side = float(assumptions["fee_per_lot_per_side_usd"])
    margin_rate = float(assumptions["margin_model"]["margin_rate"])
    rollover_hour = int(assumptions["swap_model"]["rollover_time_utc_assumption"][:2])
    model = HypotheticalEURUSDModels(
        contract_size=float(current_specs["contract_size"]),
        point=float(current_specs["point"]),
        margin_rate=margin_rate,
        swap_long_points=float(assumptions["swap_model"]["long_points_from_current_snapshot"]),
        swap_short_points=float(assumptions["swap_model"]["short_points_from_current_snapshot"]),
        rollover_hour_utc=rollover_hour,
        triple_rollover_weekday=2,
    )
    run_config = BacktestConfig()
    spec_template = {
        "symbol": "EURUSD",
        "point": float(current_specs["point"]),
        "tick_size": float(current_specs["tick_size"]),
        "digits": int(current_specs["digits"]),
        "volume_min": float(current_specs["volume_min"]),
        "volume_max": float(current_specs["volume_max"]),
        "volume_step": float(current_specs["volume_step"]),
        "stops_level_points": float(current_specs["stops_level_points"]),
        "freeze_level_points": float(current_specs["freeze_level_points"]),
        "commission_per_lot_side": commission_per_lot_side,
        "fee_per_lot_side": fee_per_lot_side,
    }

    created = datetime.now(UTC)
    output = ROOT / "backtesting" / f"continuous_eurusd_sep_oct_2026_{created.strftime('%Y%m%dT%H%M%SZ')}"
    partial = output.with_name(output.name + ".partial")
    partial.mkdir(parents=False, exist_ok=False)
    assumptions = {
        **assumptions,
        "simulation_range_utc_half_open": [START.isoformat(), END.isoformat()],
        "starting_equity_usd": EQUITY,
        "equity_continuity": "one continuous replay from Sep 1; no balance, position, cooldown, or manager-state reset at Oct 1",
        "tick_gap_policy": {
            "critical_threshold_seconds": run_config.critical_tick_gap_seconds,
            "critical_intraday_gap_with_open_position": "mark scenario indeterminate at last verified tick and stop processing",
            "critical_intraday_gap_without_open_position": "expire signals timestamped before the first post-gap quote; continue from fresh signals",
            "expected_closure": "M15 opens absent in the gap, or a weekend reopen with no full threshold-length bar missing, is not critical",
            "unresolved_2026_10_28_gap": "never fill by carrying prices forward; scenario outcome becomes indeterminate only if a position is open",
        },
        "historical_cost_verification": "all cash conversion, margin, swap, commission, fee, and slippage outputs remain hypothetical, copied from the September baseline assumptions",
    }
    _write_json(partial / "assumptions.json", assumptions)
    _write_json(partial / "data_gap_assessment.json", input_validation)

    signal_path = partial / "signals.csv"
    with signal_path.open("w", newline="", encoding="utf-8-sig") as handle:
        fields = [
            "signal_time_utc", "bar_open_utc", "direction", "strategy_reference_price_not_fill",
            "sl", "tp", "score", "score_buy", "score_sell", "reasons",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for candidate in candidates:
            writer.writerow({
                "signal_time_utc": candidate.signal_time_utc.isoformat(),
                "bar_open_utc": candidate.bar_open_utc.isoformat(),
                "direction": candidate.direction,
                "strategy_reference_price_not_fill": candidate.signal_entry,
                "sl": candidate.sl,
                "tp": candidate.tp,
                "score": candidate.score,
                "score_buy": candidate.score_buy,
                "score_sell": candidate.score_sell,
                "reasons": "; ".join(candidate.reasons),
            })

    scenario_summaries = []
    boundary = SEPTEMBER_END.to_pydatetime()
    for slippage_points in SLIPPAGE_SCENARIOS:
        scenario_name = f"slippage_{int(slippage_points)}_points_per_side"
        print(json.dumps({
            "status": "scenario_started",
            "scenario": scenario_name,
            "ticks": len(ticks),
            "signals": len(candidates),
        }), flush=True)
        spec = SymbolSpec(slippage_points=slippage_points, **spec_template)
        result = run_backtest(
            {"EURUSD": bars},
            {"EURUSD": ticks},
            {"EURUSD": spec},
            starting_equity=EQUITY,
            models=model.execution_models(),
            candidates=candidates,
            config=run_config,
            required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"},
            snapshot_times_utc=(boundary,),
        )
        scenario_dir = partial / scenario_name
        export_result(result, scenario_dir)
        summary = _scenario_summary(result, candidates, slippage_points)
        _write_json(scenario_dir / "scenario_summary.json", summary)
        scenario_summaries.append(summary)
        print(json.dumps({
            "status": "scenario_finished",
            "scenario": scenario_name,
            "execution_status": summary["execution_status"],
            "valid_until_utc": summary["valid_until_utc"],
            "signals": summary["signal_candidates_total"],
            "entries": summary["accepted_entries"],
            "closed": summary["closed_trades_valid_through_cutoff"],
            "critical_gaps": summary["critical_data_gap_count"],
        }), flush=True)
        del result

    prior_summaries = json.loads(SEPTEMBER_COMPARISON.read_text(encoding="utf-8"))["scenarios"]
    prior_by_slippage = {float(row["slippage_points_per_side"]): row for row in prior_summaries}
    continuity_comparison = []
    for summary in scenario_summaries:
        slippage_points = float(summary["slippage_points_per_side"])
        prior_summary = prior_by_slippage[slippage_points]
        prior_name = f"slippage_{int(slippage_points)}_points_per_side"
        prior_folder = SEPTEMBER_BASELINE / prior_name
        prior_metrics = json.loads((prior_folder / "metrics.json").read_text(encoding="utf-8"))
        with (prior_folder / "open_positions_at_end.csv").open("r", newline="", encoding="utf-8-sig") as handle:
            prior_open_positions = list(csv.DictReader(handle))
        september_current = summary["by_close_month_utc"]["2026-09"]
        continuity_comparison.append({
            "scenario": prior_name,
            "prior_september_closed_trade_count": prior_summary["closed_trades"],
            "continuous_run_september_closed_trade_count": september_current["closed_count"],
            "closed_trade_count_delta": september_current["closed_count"] - prior_summary["closed_trades"],
            "prior_september_realized_net_usd_hypothetical": prior_summary["net_profit_usd_hypothetical"],
            "continuous_run_september_realized_net_usd_hypothetical": september_current["net_profit_usd_hypothetical"],
            "realized_net_delta_usd_hypothetical": (
                september_current["net_profit_usd_hypothetical"] - prior_summary["net_profit_usd_hypothetical"]
            ),
            "prior_september_final_balance_usd_hypothetical": prior_metrics["final_balance"],
            "prior_september_final_equity_usd_hypothetical": prior_metrics["final_equity"],
            "prior_open_positions_at_boundary": len(prior_open_positions),
            "continuous_open_positions_at_boundary": len(summary["open_positions_at_september_october_boundary"] or []),
            "continuous_boundary_last_verified_tick_utc": summary["boundary_last_verified_tick_utc"],
            "continuous_boundary_equity_usd_hypothetical": summary["equity_at_september_october_boundary_usd_hypothetical"],
            "note": "Descriptive comparison; one replay starts on Sep 1 and keeps balance and positions continuously through October.",
        })
    _write_json(partial / "september_continuity_comparison.json", {"scenarios": continuity_comparison})

    validation = {
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
        "production_strategy_and_risk_hashes_match_frozen_baseline": production_matches,
        "same_production_signal_candidates_reused_for_all_scenarios": True,
        "bar_price_source": "BID, checked against historical OHLC",
        "execution_sides": "BUY entry Ask; SELL entry Bid; BUY exit Bid; SELL exit Ask",
        "slippage": "adverse scenario slippage per side, 0/1/2/5 points; spread is already represented by Bid/Ask",
        "signals_use_closed_M15_bars": True,
        "no_future_ticks": True,
        "critical_gap_threshold_seconds": run_config.critical_tick_gap_seconds,
        "position_open_at_critical_gap": "scenario is marked indeterminate and stopped at last verified quote",
        "no_position_at_critical_gap": "gap signals expire; replay continues with fresh signals only",
        "weekend_market_closures": "not marked critical when M15 history has no missing full bar through reopen",
        "boundary_snapshot": "captured immediately before the first tick at/after 2026-10-01T00:00:00Z",
        "positions_forced_closed": False,
        "main_py_executed": False,
        "mt5_accessed": False,
        "orders_sent": False,
    }
    _write_json(partial / "validation.json", validation)
    _write_json(partial / "scenario_comparison.json", {"scenarios": scenario_summaries})

    input_paths = [
        rates_path, ticks_path, data_manifest_path, validation_path, SNAPSHOT,
        BASELINE_MANIFEST, SEPTEMBER_RUN_MANIFEST, SEPTEMBER_ASSUMPTIONS, SEPTEMBER_COMPARISON,
        ROOT / "config.py", ROOT / "indicators.py", ROOT / "strategy.py",
        ROOT / "backtesting" / "engine.py", ROOT / "backtesting" / "market_data.py",
        ROOT / "backtesting" / "signals.py", ROOT / "backtesting" / "hypothetical_models.py",
        Path(__file__).resolve(),
    ]
    for scenario_name in (
        "slippage_0_points_per_side", "slippage_1_points_per_side",
        "slippage_2_points_per_side", "slippage_5_points_per_side",
    ):
        scenario_folder = SEPTEMBER_BASELINE / scenario_name
        input_paths.extend((scenario_folder / "metrics.json", scenario_folder / "open_positions_at_end.csv"))
    hashes = {str(path.relative_to(ROOT)).replace("\\", "/"): _sha256(path) for path in input_paths}
    manifest = {
        "run_id": output.name,
        "run_kind": "continuous_gap_aware_hypothetical_execution_backtest",
        "created_at_utc": created.isoformat(),
        "symbol": "EURUSD",
        "timeframe": "M15",
        "simulation_start_utc_inclusive": START.isoformat(),
        "simulation_end_utc_exclusive": END.isoformat(),
        "warmup_start_utc": bars.index[0].isoformat(),
        "source_server": data_manifest.get("account_server"),
        "source_account_type": data_manifest.get("account_type"),
        "source_ticks": input_validation["tick_rows_loaded_for_simulation"],
        "source_m15": input_validation["m15_rows_loaded"],
        "data_gaps_over_15_minutes": input_validation["gaps_over_900_seconds"],
        "initial_synthetic_equity_usd": EQUITY,
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "sep_oct_continuous": True,
        "input_hashes_sha256": hashes,
        "scenario_count": len(scenario_summaries),
        "scenario_statuses": {row["scenario"]: row["execution_status"] for row in scenario_summaries},
    }
    _write_json(partial / "manifest.json", manifest)

    for path in input_paths:
        relative = str(path.relative_to(ROOT)).replace("\\", "/")
        if _sha256(path) != hashes[relative]:
            raise RuntimeError(f"An input changed during continuous replay: {relative}")
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration changed during replay.")
    partial.replace(output)
    print(json.dumps({
        "status": "continuous_replay_complete",
        "output_directory": str(output.relative_to(ROOT)).replace("\\", "/"),
        "scenarios": [
            {key: row[key] for key in (
                "scenario", "execution_status", "valid_until_utc", "accepted_entries",
                "closed_trades_valid_through_cutoff", "realized_through_cutoff",
                "equity_at_last_verified_tick_usd_hypothetical", "critical_data_gap_count",
            )}
            for row in scenario_summaries
        ],
    }, indent=2, ensure_ascii=False, default=str), flush=True)
    return output


if __name__ == "__main__":
    run()
