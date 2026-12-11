"""Reproducible, research-only OOS comparison of EURUSD exit management."""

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
from .engine import (
    BacktestConfig,
    SymbolSpec,
    _validate_bar_tick_consistency,
    export_result,
    run_backtest,
)
from .hypothetical_models import HypotheticalEURUSDModels
from .market_data import load_rates_csv, normalize_rates, normalize_ticks
from .run_eurusd_continuous_sep_oct import _stats, _write_json
from .run_eurusd_exit_management_comparison import (
    VARIANTS,
    _paired_comparison_by_ticket,
    _paired_replay,
    _paired_summary,
    _read_rows,
)
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
NOV_START = pd.Timestamp("2026-11-01T00:00:00Z")
NOV_END = pd.Timestamp("2026-11-14T00:00:00Z")
SOURCE_DATA = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-11-01"
PREVIOUS_RUN = ROOT / "backtesting" / "continuous_eurusd_sep_oct_2026_20261116T194223Z"
ASSUMPTIONS_PATH = PREVIOUS_RUN / "assumptions.json"
BASELINE_MANIFEST = ROOT / "backtesting" / "baseline_manifest.json"
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)
PAIR_ORDER = ("A_original", "B_sl_tp_only", "C_break_even_only", "D_trailing_only")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_collection(collection_root: Path) -> tuple[pd.DataFrame, pd.DataFrame, list[dict], dict]:
    """Load only Nov 1–14 ticks and append Nov rates to the frozen warmup set."""
    previous_rates = normalize_rates(load_rates_csv(SOURCE_DATA / "EURUSD_M15.csv"))
    rate_frames = [previous_rates]
    tick_parts = []
    daily: list[dict] = []
    raw_hashes: dict[str, str] = {}

    for day in pd.date_range(NOV_START, NOV_END, freq="D", inclusive="left", tz="UTC"):
        day_text = day.strftime("%Y-%m-%d")
        day_dir = collection_root / f"day_{day_text}"
        manifest_path = day_dir / "market_data_manifest.json"
        rates_path = day_dir / "EURUSD_M15.csv"
        ticks_path = day_dir / "EURUSD_ticks.csv"
        if not all(path.is_file() for path in (manifest_path, rates_path, ticks_path)):
            raise FileNotFoundError(f"Missing completed daily collector artifacts for {day_text}.")
        manifest = _read_json(manifest_path)
        if manifest.get("account_type") != "DEMO" or manifest.get("account_server") != config.EXPECTED_SERVER:
            raise RuntimeError(f"Daily provenance is not the authorized DEMO server for {day_text}.")
        symbol_manifest = manifest.get("symbols", {}).get("EURUSD", {})
        rate_expected = int(symbol_manifest.get("m15", {}).get("count", -1))
        tick_expected = int(symbol_manifest.get("ticks", {}).get("count", -1))
        m15_summary = symbol_manifest.get("m15", {})
        ticks_summary = symbol_manifest.get("ticks", {})
        if int(m15_summary.get("duplicate_source_timestamps", 0)) != 0 or int(m15_summary.get("out_of_order_source_steps", 0)) != 0:
            raise RuntimeError(f"M15 source order/duplicate validation failed for {day_text}.")
        if int(ticks_summary.get("out_of_order_source_steps", 0)) != 0 or int(ticks_summary.get("invalid_bid_ask_rows", 0)) != 0 or int(ticks_summary.get("crossed_bid_ask_rows", 0)) != 0:
            raise RuntimeError(f"Tick source integrity validation failed for {day_text}.")

        if rate_expected:
            day_rates = normalize_rates(load_rates_csv(rates_path))
            if len(day_rates) != rate_expected:
                raise RuntimeError(f"EURUSD M15 row count disagrees with the collector manifest for {day_text}.")
            rate_frames.append(day_rates)
        elif rate_path_has_rows(rates_path):
            raise RuntimeError(f"Unexpected M15 rows for a day marked empty: {day_text}.")

        raw = pd.read_csv(ticks_path)
        if len(raw) != tick_expected:
            raise RuntimeError(f"EURUSD tick row count disagrees with the collector manifest for {day_text}.")
        if tick_expected:
            required = {"time_utc", "time_msc", "source_sequence", "bid", "ask"}
            missing = required.difference(raw.columns)
            if missing:
                raise RuntimeError(f"Tick source lacks required provenance columns for {day_text}: {sorted(missing)}")
            epoch = pd.to_numeric(raw["time_msc"], errors="coerce")
            bid = pd.to_numeric(raw["bid"], errors="coerce")
            ask = pd.to_numeric(raw["ask"], errors="coerce")
            # MT5 CSV timestamps may omit fractional seconds for whole-second
            # ticks while retaining milliseconds on other rows. Parse the
            # ISO8601 values individually instead of inferring one exact
            # format from the first row of the file.
            source_time = pd.to_datetime(
                raw["time_utc"], utc=True, format="ISO8601", errors="coerce"
            )
            epoch_time = pd.to_datetime(epoch, unit="ms", utc=True, errors="coerce")
            sequence = pd.to_numeric(raw["source_sequence"], errors="coerce")
            if epoch.isna().any() or source_time.isna().any() or (source_time != epoch_time).any():
                raise RuntimeError(f"UTC timestamp does not match the original MT5 epoch for {day_text}.")
            if not source_time.is_monotonic_increasing or (sequence.diff().dropna() < 0).any():
                raise RuntimeError(f"Tick source order is invalid for {day_text}.")
            if bid.isna().any() or ask.isna().any() or (bid <= 0).any() or (ask < bid).any():
                raise RuntimeError(f"Invalid Bid/Ask quote in {day_text}.")
            duplicate_rows = int(raw.duplicated().sum())
            if duplicate_rows:
                raise RuntimeError(f"Exact duplicate source ticks were found for {day_text}: {duplicate_rows}.")
            first = source_time.iloc[0]
            last = source_time.iloc[-1]
            if first < NOV_START or last >= NOV_END:
                raise RuntimeError(f"Tick timestamp falls outside the requested half-open interval for {day_text}.")
            tick_parts.append(pd.DataFrame({
                "time_utc": source_time,
                "time_msc": epoch.astype("int64"),
                "bid": bid.astype("float64"),
                "ask": ask.astype("float64"),
            }))
            day_tick_first, day_tick_last = first.isoformat(), last.isoformat()
            zero_spreads = int(((ask - bid) == 0).sum())
            spread = ask - bid
            spread_stats = {
                "min_price": float(spread.min()),
                "median_price": float(spread.median()),
                "mean_price": float(spread.mean()),
                "p95_price": float(spread.quantile(0.95)),
                "max_price": float(spread.max()),
                "zero_spread_count": zero_spreads,
            }
        else:
            day_tick_first = day_tick_last = None
            spread_stats = {"min_price": None, "median_price": None, "mean_price": None, "p95_price": None, "max_price": None, "zero_spread_count": 0}

        daily.append({
            "date_utc": day_text,
            "m15_count": rate_expected,
            "m15_first_utc": symbol_manifest.get("m15", {}).get("first_utc"),
            "m15_last_utc": symbol_manifest.get("m15", {}).get("last_utc"),
            "ticks_count": tick_expected,
            "ticks_first_utc": day_tick_first,
            "ticks_last_utc": day_tick_last,
            "empty_m15_chunks": symbol_manifest.get("m15", {}).get("empty_chunks"),
            "empty_tick_chunks": symbol_manifest.get("ticks", {}).get("empty_chunks"),
            "spread": spread_stats,
        })
        for path in (manifest_path, rates_path, ticks_path):
            raw_hashes[path.relative_to(ROOT).as_posix()] = _sha256(path)
        raw_hashes[(day_dir / "market_data_validation.json").relative_to(ROOT).as_posix()] = (
            _sha256(day_dir / "market_data_validation.json")
            if (day_dir / "market_data_validation.json").is_file() else "not_written_by_collector"
        )

    rates = pd.concat(rate_frames).sort_index(kind="stable")
    if rates.index.has_duplicates:
        duplicated = rates.index[rates.index.duplicated()].unique()[:5]
        raise RuntimeError(f"Duplicate M15 timestamps found across warmup/new data: {list(duplicated)}")
    rates = normalize_rates(rates)
    if not tick_parts:
        raise RuntimeError("No Bid/Ask ticks were collected for the requested November interval.")
    ticks = pd.concat(tick_parts, ignore_index=True)
    if not ticks["time_utc"].is_monotonic_increasing:
        raise RuntimeError("Combined daily tick timestamps are not chronological; no automatic reorder applied.")
    ticks = normalize_ticks(ticks)
    return rates, ticks, daily, raw_hashes


def rate_path_has_rows(path: Path) -> bool:
    with path.open("r", encoding="utf-8") as handle:
        return len(handle.readlines()) > 1


def _gap_events(times: pd.DatetimeIndex, bars: pd.DatetimeIndex, threshold_seconds: int) -> list[dict]:
    """Mirror the engine's gap classification without needing an open position."""
    gaps = []
    bar_ns = bars.asi8
    time_ns = times.asi8
    threshold_ns = threshold_seconds * 1_000_000_000
    for left_ns, right_ns in zip(time_ns[:-1], time_ns[1:]):
        duration = (right_ns - left_ns) / 1_000_000_000
        if duration <= threshold_seconds:
            continue
        left = pd.Timestamp(left_ns, tz="UTC")
        right = pd.Timestamp(right_ns, tz="UTC")
        bar_left = int(np.searchsorted(bar_ns, left_ns, side="right"))
        bar_right = int(np.searchsorted(bar_ns, right_ns, side="right"))
        inside_ns = bar_ns[bar_left:bar_right]
        inside = [pd.Timestamp(value, tz="UTC").isoformat() for value in inside_ns[:8]]
        spans_weekend = (right.date() - left.date()).days >= 2 or (
            left.weekday() >= 5 and right.date() != left.date()
        )
        if not len(inside_ns):
            critical, classification = False, "no_m15_bar_open_in_interval"
        elif spans_weekend and not bool(((right_ns - inside_ns) >= threshold_ns).any()):
            critical, classification = False, "expected_weekend_reopen"
        else:
            critical, classification = True, "critical_m15_interval_without_quotes"
        gaps.append({
            "from_utc": left.isoformat(),
            "to_utc": right.isoformat(),
            "duration_seconds": round(float(duration), 3),
            "m15_bar_open_count_inside_interval": len(inside_ns),
            "m15_bar_opens_first_8": inside,
            "crosses_weekend": spans_weekend,
            "critical": critical,
            "classification": classification,
        })
    return gaps


def _reconstruct_ohlc(bars: pd.DataFrame, ticks: pd.DataFrame, spec: SymbolSpec) -> dict:
    times_ns = ticks["time_utc"].array.asi8
    first_tick = ticks["time_utc"].min()
    last_tick = ticks["time_utc"].max()
    first_full = first_tick if first_tick == first_tick.floor("15min") else first_tick.ceil("15min")
    end_full = last_tick.floor("15min")
    selected = bars.loc[(bars.index >= first_full) & (bars.index < end_full)]
    bids = ticks["bid"].to_numpy(copy=False)
    tolerance = max(spec.point, spec.tick_size) * 0.5 + 1e-12
    cursor = int(np.searchsorted(times_ns, first_full.value, side="left"))
    compared = 0
    missing = []
    mismatches = []
    for bar_open, bar in selected.iterrows():
        bar_ns = int(bar_open.value)
        end_ns = bar_ns + 15 * 60 * 1_000_000_000
        while cursor < len(times_ns) and times_ns[cursor] < bar_ns:
            cursor += 1
        right = cursor
        while right < len(times_ns) and times_ns[right] < end_ns:
            right += 1
        values = bids[cursor:right]
        if not len(values):
            missing.append(bar_open.isoformat())
            continue
        actual = (float(values[0]), float(values.max()), float(values.min()), float(values[-1]))
        expected = tuple(float(bar[key]) for key in ("Open", "High", "Low", "Close"))
        error = max(abs(a - b) for a, b in zip(actual, expected))
        compared += 1
        if error > tolerance:
            mismatches.append({"bar_open_utc": bar_open.isoformat(), "max_difference_price": error})
        cursor = right
    return {
        "bar_price_source": "BID",
        "bars_compared": compared,
        "missing_tick_bars": missing,
        "mismatch_count": len(mismatches),
        "mismatches_first_20": mismatches[:20],
        "tolerance_price": tolerance,
        "first_full_bar_utc": first_full.isoformat(),
        "end_full_bar_exclusive_utc": end_full.isoformat(),
    }


def _stats_by_direction(trades: list[dict]) -> dict:
    return {direction: _stats([row for row in trades if row["direction"] == direction]) for direction in ("BUY", "SELL")}


def _system_summary(result, candidates: list, slippage: float, baseline_entries: set | None) -> dict:
    trades = list(result.trades)
    open_positions = list(result.open_positions)
    risk_entries = list(result.metrics["entry_risk_checks"])
    skipped = list(result.skipped_entries)
    gap_events = list(result.data_gap_events)
    stop_classes = Counter(row.get("stop_classification", "unknown") for row in trades)
    exit_reasons = Counter(row.get("exit_reason", "unknown") for row in trades)
    managers = Counter(event.get("manager") for event in result.stop_events)
    manager_positions = {
        name: len({event.get("ticket") for event in result.stop_events if event.get("manager") == name})
        for name in ("BREAK_EVEN", "TRAILING")
    }
    accepted_keys = {(row["entry_time_utc"], row["direction"]) for row in risk_entries}
    candidate_counts = {
        "total": len(candidates),
        "BUY": sum(row.direction == "BUY" for row in candidates),
        "SELL": sum(row.direction == "SELL" for row in candidates),
    }
    all_closed = _stats(trades)
    return {
        "slippage_points_per_side": slippage,
        "execution_status": result.metrics["status"],
        "valid_until_utc": result.metrics["valid_until_utc"],
        "signal_candidates": candidate_counts,
        "accepted_entries": len(risk_entries),
        "rejected_or_expired_signals": len(skipped),
        "closed_trades": len(trades),
        "open_positions": len(open_positions),
        "indeterminate_positions": sum(row.get("status") == "INDETERMINATE_AT_GAP" for row in open_positions),
        "open_position_records": open_positions,
        "wins": all_closed["wins"],
        "losses": all_closed["losses"],
        "win_rate_pct": all_closed["win_rate_pct"],
        "realized_closed_trade_metrics": all_closed,
        "by_direction": _stats_by_direction(trades),
        "exit_reason_counts": dict(exit_reasons),
        "stop_classification_counts": dict(stop_classes),
        "break_even_activation_events": managers["BREAK_EVEN"],
        "trailing_activation_events": managers["TRAILING"],
        "break_even_positions": manager_positions["BREAK_EVEN"],
        "trailing_positions": manager_positions["TRAILING"],
        "max_balance_drawdown_usd_hypothetical": result.max_balance_drawdown,
        "max_equity_drawdown_usd_hypothetical": result.max_equity_drawdown,
        "initial_balance_usd_hypothetical": result.initial_balance,
        "final_balance_usd_hypothetical": result.final_balance,
        "final_equity_usd_hypothetical": result.final_equity,
        "floating_pnl_at_last_verified_tick_usd_hypothetical": result.final_equity - result.final_balance,
        "risk_overshoot_entry_count": sum(bool(row["risk_overshoot"]) for row in risk_entries),
        "risk_overshoot_total_usd_hypothetical": sum(float(row["risk_overshoot_money"]) for row in risk_entries),
        "max_single_risk_target_overshoot_usd_hypothetical": max(
            (float(row["risk_overshoot_money"]) for row in risk_entries), default=0.0
        ),
        "entry_risk_checks": risk_entries,
        "data_gap_events": gap_events,
        "entry_opportunity_comparison_to_A": None if baseline_entries is None else {
            "added_entries": sorted(accepted_keys - baseline_entries),
            "missing_A_entries": sorted(baseline_entries - accepted_keys),
            "added_count": len(accepted_keys - baseline_entries),
            "missing_count": len(baseline_entries - accepted_keys),
            "identity_rule": "UTC entry timestamp and direction",
        },
        "trade_records": trades,
        "skipped_entry_records": skipped,
        "stop_event_records": list(result.stop_events),
        "balance_curve": list(result.balance_curve),
        "equity_curve": list(result.equity_curve),
    }


def _load_models_and_specs() -> tuple[HypotheticalEURUSDModels, dict, dict]:
    assumptions = _read_json(ASSUMPTIONS_PATH)
    snapshot = assumptions["current_symbol_snapshot"]
    model = HypotheticalEURUSDModels(
        contract_size=float(snapshot["contract_size"]),
        point=float(snapshot["point"]),
        margin_rate=float(assumptions["margin_model"]["margin_rate"]),
        swap_long_points=float(assumptions["swap_model"]["long_points_from_current_snapshot"]),
        swap_short_points=float(assumptions["swap_model"]["short_points_from_current_snapshot"]),
        rollover_hour_utc=int(assumptions["swap_model"]["rollover_time_utc_assumption"][:2]),
        triple_rollover_weekday=2,
    )
    spec_template = {
        "symbol": "EURUSD",
        "point": float(snapshot["point"]),
        "tick_size": float(snapshot["tick_size"]),
        "digits": int(snapshot["digits"]),
        "volume_min": float(snapshot["volume_min"]),
        "volume_max": float(snapshot["volume_max"]),
        "volume_step": float(snapshot["volume_step"]),
        "stops_level_points": float(snapshot["stops_level_points"]),
        "freeze_level_points": float(snapshot["freeze_level_points"]),
        "commission_per_lot_side": float(assumptions["commission_per_lot_per_side_usd"]),
        "fee_per_lot_side": float(assumptions["fee_per_lot_per_side_usd"]),
    }
    return model, spec_template, assumptions


def _write_csv(path: Path, rows: list[dict]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        if not fields:
            handle.write("")
            return
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def run(collection_root: Path, output_dir: Path, freeze_path: Path) -> Path:
    collection_root = collection_root.resolve()
    output_dir = output_dir.resolve()
    freeze_path = freeze_path.resolve()
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration must remain signals with real trading disabled.")
    if not freeze_path.is_file() or not output_dir.is_dir():
        raise FileNotFoundError("A pre-run freeze file and its new output directory are required.")
    if any((output_dir / name).exists() for name in ("manifest.json", "paired_fixed_entries", "full_system")):
        raise FileExistsError(f"Refusing to overwrite existing OOS results in {output_dir}.")
    freeze = _read_json(freeze_path)
    if freeze.get("variant_flags") != VARIANTS or freeze.get("slippage_scenarios_points_per_side") != list(SLIPPAGE_SCENARIOS):
        raise RuntimeError("The executed variants/slippage do not match the frozen pre-run specification.")
    for relative, expected in freeze["frozen_module_hashes_sha256"].items():
        if _sha256(ROOT / relative) != expected:
            raise RuntimeError(f"A frozen module changed after pre-registration: {relative}.")
    for relative, expected in freeze["frozen_input_hashes_sha256"].items():
        if _sha256(ROOT / relative) != expected:
            raise RuntimeError(f"A frozen warmup/reference input changed after pre-registration: {relative}.")

    rates, ticks, daily, collection_hashes = _load_collection(collection_root)
    ticks = ticks.loc[(ticks["time_utc"] >= NOV_START) & (ticks["time_utc"] < NOV_END)].reset_index(drop=True)
    if ticks.empty:
        raise RuntimeError("No ticks remain inside the November test interval.")
    model, spec_template, assumptions = _load_models_and_specs()
    gap_threshold = BacktestConfig().critical_tick_gap_seconds
    gaps = _gap_events(pd.DatetimeIndex(ticks["time_utc"]), rates.index, gap_threshold)
    critical_gaps = [row for row in gaps if row["critical"]]

    specs = {"EURUSD": SymbolSpec(slippage_points=0.0, **spec_template)}
    ohlc_check = _reconstruct_ohlc(rates, ticks, specs["EURUSD"])
    if ohlc_check["mismatch_count"] or ohlc_check["missing_tick_bars"]:
        raise RuntimeError("Nov M15 OHLC failed Bid-tick reconstruction; simulation is blocked.")
    _validate_bar_tick_consistency("EURUSD", rates, ticks, specs["EURUSD"], "BID")

    tick_manifest = _read_json(collection_root / "day_2026-11-01" / "market_data_manifest.json")
    candidates = build_signal_candidates(
        {"EURUSD": rates},
        start_times_by_symbol={"EURUSD": NOV_START},
        end_times_by_symbol={"EURUSD": ticks["time_utc"].iloc[-1]},
    )
    candidates = [row for row in candidates if NOV_START <= row.signal_time_utc < NOV_END]
    if len(rates.loc[rates.index < NOV_START]) < 200:
        raise RuntimeError("Insufficient pre-November M15 indicator warmup bars.")

    data_dir = output_dir / "input_data"
    data_dir.mkdir()
    rates.to_csv(data_dir / "EURUSD_M15_with_warmup.csv", index_label="time_utc")
    ticks.to_csv(data_dir / "EURUSD_ticks_november.csv", index=False)
    _write_json(output_dir / "daily_collection_manifest.json", {
        "symbol": "EURUSD",
        "account_server": tick_manifest.get("account_server"),
        "account_type": tick_manifest.get("account_type"),
        "requested_period_utc_half_open": [NOV_START.isoformat(), NOV_END.isoformat()],
        "daily_collection": daily,
        "daily_source_hashes_sha256": collection_hashes,
        "source_timestamp_policy": "time_utc cross-checked against original time_msc; no server offset applied",
    })
    validation = {
        "requested_period_utc_half_open": [NOV_START.isoformat(), NOV_END.isoformat()],
        "ticks_count": len(ticks),
        "ticks_first_utc": ticks["time_utc"].iloc[0].isoformat(),
        "ticks_last_utc": ticks["time_utc"].iloc[-1].isoformat(),
        "m15_count_with_warmup": len(rates),
        "m15_warmup_count_before_november": int((rates.index < NOV_START).sum()),
        "m15_november_count": int(((rates.index >= NOV_START) & (rates.index < NOV_END)).sum()),
        "invalid_bid_ask_rows": int(((ticks["bid"] <= 0) | (ticks["ask"] <= 0) | (ticks["ask"] < ticks["bid"])).sum()),
        "exact_duplicate_tick_rows": int(ticks.duplicated(subset=["time_msc", "bid", "ask"]).sum()),
        "duplicate_tick_timestamps_preserved": int(ticks["time_msc"].duplicated().sum()),
        "chronological": bool(ticks["time_utc"].is_monotonic_increasing),
        "time_utc_matches_mt5_epoch": True,
        "spread_price": {
            "min": float((ticks["ask"] - ticks["bid"]).min()),
            "median": float((ticks["ask"] - ticks["bid"]).median()),
            "mean": float((ticks["ask"] - ticks["bid"]).mean()),
            "p95": float((ticks["ask"] - ticks["bid"]).quantile(0.95)),
            "max": float((ticks["ask"] - ticks["bid"]).max()),
            "zero_percent": float(((ticks["ask"] - ticks["bid"]) == 0).mean() * 100),
            "point": spec_template["point"],
        },
        "m15_bid_tick_consistency": ohlc_check,
        "tick_gaps_over_critical_threshold": gaps,
        "critical_gap_count": len(critical_gaps),
        "no_synthetic_data": True,
        "future_information_used": False,
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
    }
    _write_json(output_dir / "data_validation.json", validation)

    baseline_hashes = _read_json(BASELINE_MANIFEST)["files_sha256"]
    production_hash_ok = {
        relative: _sha256(ROOT / relative) == expected
        for relative, expected in baseline_hashes.items()
    }
    if not all(production_hash_ok.values()):
        raise RuntimeError(f"Production strategy/configuration differs from frozen baseline: {production_hash_ok}")

    bars_by_symbol = {"EURUSD": rates}
    ticks_by_symbol = {"EURUSD": ticks[["time_utc", "bid", "ask"]]}
    paired_root = output_dir / "paired_fixed_entries"
    paired_root.mkdir()
    system_root = output_dir / "full_system"
    system_root.mkdir()
    all_paired_summaries = []
    all_system_summaries = []
    all_effects = []
    all_risk = []

    # Freeze and execute A first for each slippage, then pair its exact fills/lots.
    original_rows_by_slippage: dict[float, list[dict]] = {}
    original_open_by_slippage: dict[float, list[dict]] = {}
    original_summary_by_slippage: dict[float, dict] = {}
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        variant_dir = system_root / "A_original" / slip_name
        variant_dir.mkdir(parents=True)
        result = run_backtest(
            bars_by_symbol, ticks_by_symbol,
            {"EURUSD": SymbolSpec(slippage_points=slippage, **spec_template)},
            starting_equity=float(assumptions["starting_equity_usd"]),
            models=model.execution_models(),
            candidates=candidates,
            config=BacktestConfig(**VARIANTS["A_original"]),
            required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"},
        )
        export_result(result, variant_dir)
        summary = _system_summary(result, candidates, slippage, None)
        _write_json(variant_dir / "scenario_summary.json", summary)
        original_rows = list(result.trades)
        original_open = list(result.open_positions)
        original_rows_by_slippage[slippage] = original_rows
        original_open_by_slippage[slippage] = original_open
        original_summary_by_slippage[slippage] = summary
        keys = {(row["entry_time_utc"], row["direction"]) for row in summary["entry_risk_checks"]}
        summary["entry_opportunity_comparison_to_A"] = {
            "added_entries": [], "missing_A_entries": [], "added_count": 0, "missing_count": 0,
            "identity_rule": "UTC entry timestamp and direction; A is the OOS reference system",
        }
        _write_json(variant_dir / "scenario_summary.json", summary)
        all_system_summaries.append({"configuration": "A_original", "slippage_points_per_side": slippage, "summary": summary})
        all_risk.append(_risk_summary("A_original", slippage, summary["entry_risk_checks"]))
        _write_json(variant_dir / "system_comparison.json", summary)

        paired_for_slippage = {}
        fixed_entries = original_rows + original_open
        for config_name in PAIR_ORDER:
            flags = VARIANTS[config_name]
            output_dir_variant = paired_root / config_name / slip_name
            output_dir_variant.mkdir(parents=True)
            outputs = []
            for original in fixed_entries:
                entry_at = pd.Timestamp(original["entry_time_utc"]).tz_convert("UTC")
                next_critical_gap = next((
                    gap for gap in critical_gaps
                    if pd.Timestamp(gap["to_utc"]).tz_convert("UTC") > entry_at
                ), None)
                outputs.append(_paired_replay(
                    original,
                    config_name=config_name,
                    manager_flags=flags,
                    slippage=slippage,
                    ticks=ticks,
                    times_ns=ticks["time_utc"].array.asi8,
                    bids=ticks["bid"].to_numpy(copy=False),
                    asks=ticks["ask"].to_numpy(copy=False),
                    original_trades=original_rows,
                    spec_template=spec_template,
                    model=model,
                    critical_gap=next_critical_gap,
                ))
            paired_summary = _paired_summary(outputs)
            if config_name == "A_original":
                original_closed = {int(row["simulated_ticket"]): row for row in original_rows}
                mismatch = []
                for row in outputs:
                    ticket = int(row["simulated_ticket"])
                    if ticket not in original_closed:
                        continue
                    ref = original_closed[ticket]
                    for field in ("exit_time_utc", "exit_reason"):
                        if str(row[field]) != str(ref[field]):
                            mismatch.append((ticket, field, row[field], ref[field]))
                    if abs(float(row["net_profit"]) - float(ref["net_profit"])) > 1e-7:
                        mismatch.append((ticket, "net_profit", row["net_profit"], ref["net_profit"]))
                if mismatch:
                    raise RuntimeError(f"Paired A did not reproduce its system trades for {slippage} points: {mismatch[:5]}")
                paired_summary["A_closed_trade_reconciliation"] = {
                    "status": "exact_exit_and_net_pnl_reconciliation",
                    "closed_trade_count": len(original_closed),
                    "mismatches": 0,
                }
            operations_path = output_dir_variant / "fixed_entry_operations.csv"
            _write_csv(operations_path, [{k: v for k, v in row.items() if k != "stop_events"} for row in outputs])
            _write_json(output_dir_variant / "stop_events.json", [
                {"simulated_ticket": row["simulated_ticket"], "events": row["stop_events"]}
                for row in outputs if row["stop_events"]
            ])
            _write_json(output_dir_variant / "summary.json", paired_summary)
            paired_for_slippage[config_name] = outputs
            all_paired_summaries.append({
                "configuration": config_name,
                "slippage_points_per_side": slippage,
                "summary": paired_summary,
            })
        for config_name in ("B_sl_tp_only", "C_break_even_only", "D_trailing_only"):
            all_effects.append({
                "configuration": config_name,
                "slippage_points_per_side": slippage,
                "same_A_entries_and_fills": True,
                "comparison_to_A": _paired_comparison_by_ticket(
                    paired_for_slippage["A_original"], paired_for_slippage[config_name]
                ),
            })

    # Run B/C/D as full systems after all paired exit replays have been written.
    baseline_entry_keys = {
        slippage: {
            (row["entry_time_utc"], row["direction"])
            for row in original_summary_by_slippage[slippage]["entry_risk_checks"]
        }
        for slippage in SLIPPAGE_SCENARIOS
    }
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        for config_name in ("B_sl_tp_only", "C_break_even_only", "D_trailing_only"):
            variant_dir = system_root / config_name / slip_name
            variant_dir.mkdir(parents=True)
            result = run_backtest(
                bars_by_symbol, ticks_by_symbol,
                {"EURUSD": SymbolSpec(slippage_points=slippage, **spec_template)},
                starting_equity=float(assumptions["starting_equity_usd"]),
                models=model.execution_models(),
                candidates=candidates,
                config=BacktestConfig(**VARIANTS[config_name]),
                required_symbols=("EURUSD",),
                bar_price_source_by_symbol={"EURUSD": "BID"},
            )
            export_result(result, variant_dir)
            summary = _system_summary(result, candidates, slippage, baseline_entry_keys[slippage])
            _write_json(variant_dir / "scenario_summary.json", summary)
            _write_json(variant_dir / "system_comparison.json", summary)
            all_system_summaries.append({"configuration": config_name, "slippage_points_per_side": slippage, "summary": summary})
            all_risk.append(_risk_summary(config_name, slippage, summary["entry_risk_checks"]))
            del result

    _write_json(output_dir / "paired_effects.json", {"comparisons": all_effects})
    _write_json(output_dir / "paired_fixed_entry_comparison.json", {"scenarios": all_paired_summaries})
    _write_json(output_dir / "full_system_comparison.json", {"scenarios": all_system_summaries})
    _write_json(output_dir / "effective_risk_analysis.json", {"scenarios": all_risk})
    _write_json(output_dir / "assumptions.json", {
        "classification": "first chronological OOS sample; hypothetical simulation only",
        "oos_range_utc_half_open": [NOV_START.isoformat(), NOV_END.isoformat()],
        "prior_data_use": "M15 indicator warmup only; independent flat position state and synthetic starting equity at OOS boundary",
        "starting_equity_usd_hypothetical": assumptions["starting_equity_usd"],
        "variants": VARIANTS,
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "cost_models": assumptions,
        "paired_method": "same A entries, quote, fill, volume, initial SL/TP and risk; exits vary only",
        "full_system_method": "same frozen M15 candidates; separate portfolio simulation per variant; entries may differ",
        "gap_policy": "no synthetic quotes or forced liquidation; open position at critical gap is indeterminate at last verified quote",
        "indicators_strategy_and_risk_parameters_modified": False,
        "main_py_executed": False,
        "mt5_accessed_by_simulator": False,
        "orders_sent": False,
    })

    current_hashes = {
        relative: _sha256(ROOT / relative)
        for relative in freeze["frozen_module_hashes_sha256"]
    }
    manifest = {
        "run_id": output_dir.name,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "source_server": tick_manifest.get("account_server"),
        "source_account_type": tick_manifest.get("account_type"),
        "symbol": "EURUSD",
        "timeframe": "M15",
        "range_start_utc_inclusive": NOV_START.isoformat(),
        "range_end_utc_exclusive": NOV_END.isoformat(),
        "ticks_count": len(ticks),
        "m15_count_with_warmup": len(rates),
        "signal_candidate_count": len(candidates),
        "critical_gap_count": len(critical_gaps),
        "variant_flags": VARIANTS,
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "freeze_file": str(freeze_path.relative_to(ROOT)).replace("\\", "/"),
        "freeze_file_sha256": _sha256(freeze_path),
        "frozen_module_hashes_sha256": current_hashes,
        "frozen_input_hashes_sha256": freeze["frozen_input_hashes_sha256"],
        "daily_collection_hashes_sha256": collection_hashes,
    }
    _write_json(output_dir / "manifest.json", manifest)
    validation = _read_json(output_dir / "data_validation.json")
    validation.update({
        "frozen_configuration_hashes_match": True,
        "production_files_match_original_baseline": production_hash_ok,
        "TRADING_MODE": config.TRADING_MODE,
        "ALLOW_REAL_TRADING": config.ALLOW_REAL_TRADING,
        "main_py_executed": False,
        "orders_sent": False,
    })
    _write_json(output_dir / "data_validation.json", validation)
    report = _make_report(output_dir, all_system_summaries, all_paired_summaries, all_effects, all_risk, validation)
    (output_dir / "REPORT.md").write_text(report, encoding="utf-8")

    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration changed during the OOS replay.")
    print(json.dumps({
        "status": "oos_comparison_complete",
        "output_directory": str(output_dir.relative_to(ROOT)).replace("\\", "/"),
        "signals": len(candidates),
        "critical_gaps": len(critical_gaps),
        "full_system_scenarios": len(all_system_summaries),
        "paired_scenarios": len(all_paired_summaries),
    }, indent=2), flush=True)
    return output_dir


def _risk_summary(configuration: str, slippage: float, entries: list[dict]) -> dict:
    overshoots = [row for row in entries if row["risk_overshoot"]]
    return {
        "configuration": configuration,
        "slippage_points_per_side": slippage,
        "entry_count": len(entries),
        "overshoot_count": len(overshoots),
        "overshoot_fraction": len(overshoots) / len(entries) if entries else None,
        "mean_overshoot_only_usd_hypothetical": statistics.mean([float(row["risk_overshoot_money"]) for row in overshoots]) if overshoots else 0.0,
        "max_overshoot_usd_hypothetical": max((float(row["risk_overshoot_money"]) for row in overshoots), default=0.0),
        "mean_risk_budget_usd_hypothetical": statistics.mean([float(row["risk_budget_money"]) for row in entries]) if entries else None,
        "mean_post_fill_risk_usd_hypothetical": statistics.mean([float(row["post_fill_risk_money"]) for row in entries]) if entries else None,
    }


def _make_report(output_dir: Path, systems: list[dict], paired: list[dict], effects: list[dict], risk: list[dict], validation: dict) -> str:
    def fmt_money(value):
        return "—" if value is None else f"{float(value):+.2f}"

    def fmt_num(value, decimals=3):
        return "—" if value is None else f"{float(value):.{decimals}f}"

    def md_table(headers, rows):
        out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
        out.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
        return "\n".join(out)

    system_rows = []
    for item in systems:
        s = item["summary"]
        p = s["realized_closed_trade_metrics"]
        delta = s["entry_opportunity_comparison_to_A"]
        diff = "—" if delta is None else f"+{delta['added_count']} / -{delta['missing_count']}"
        system_rows.append([
            item["configuration"], int(item["slippage_points_per_side"]), s["execution_status"],
            s["accepted_entries"], f"{s['closed_trades']} / {s['open_positions']} / {s['indeterminate_positions']}",
            f"{s['wins']}/{s['losses']}", fmt_money(p["net_profit_usd_hypothetical"]),
            fmt_num(p["profit_factor_hypothetical"]), fmt_money(p["expectancy_usd_per_closed_trade_hypothetical"]),
            f"{fmt_num(p['net_R_sum'], 2)} / {fmt_num(p['net_R_average'], 3)}",
            fmt_money(s["max_equity_drawdown_usd_hypothetical"]), diff,
        ])
    paired_rows = []
    for item in paired:
        s = item["summary"]
        p = s["realized_closed_positions"]
        paired_rows.append([
            item["configuration"], int(item["slippage_points_per_side"]),
            f"{s['closed']} / {s['open_at_history_end']} / {s['indeterminate_at_critical_gap']}",
            fmt_money(p["net_profit_usd_hypothetical"]), fmt_num(p["profit_factor_hypothetical"]),
            f"{s['wins']}/{s['losses']}",
            f"{fmt_num(s['result_in_R_distribution']['mean_closed_net_R'], 3)}/{fmt_num(s['result_in_R_distribution']['median_closed_net_R'], 3)}",
            f"{fmt_num(s['mfe_mae']['mean_mfe_R'], 2)}/{fmt_num(s['mfe_mae']['mean_mae_R_magnitude'], 2)}",
            fmt_money(s["floating_profit_returned_usd_hypothetical"]),
            f"{s['break_even_activation_count']}/{s['trailing_activation_count']}",
            f"{s['stop_classification_counts'].get('INITIAL_SL', 0)}/{s['stop_classification_counts'].get('DYNAMIC_SL', 0)}/{s['stop_classification_counts'].get('TP', 0)}",
        ])
    risk_rows = [[
        r["configuration"], int(r["slippage_points_per_side"]), r["entry_count"],
        f"{r['overshoot_count']} ({100*r['overshoot_fraction']:.1f}%)" if r["overshoot_fraction"] is not None else "—",
        fmt_money(r["mean_overshoot_only_usd_hypothetical"]), fmt_money(r["max_overshoot_usd_hypothetical"]),
    ] for r in risk]
    effects_rows = [[
        e["configuration"], int(e["slippage_points_per_side"]),
        e["comparison_to_A"]["closed_in_both"],
        fmt_money(e["comparison_to_A"]["sum_net_delta_when_both_closed_usd_hypothetical"]),
    ] for e in effects]
    direction_rows = []
    for item in systems:
        s = item["summary"]
        buy, sell = s["by_direction"]["BUY"], s["by_direction"]["SELL"]
        direction_rows.append([
            item["configuration"], int(item["slippage_points_per_side"]),
            f"{buy['closed_count']} / {fmt_money(buy['net_profit_usd_hypothetical'])}",
            f"{sell['closed_count']} / {fmt_money(sell['net_profit_usd_hypothetical'])}",
            f"{s['stop_classification_counts'].get('INITIAL_SL', 0)}/{s['stop_classification_counts'].get('DYNAMIC_SL', 0)}/{s['stop_classification_counts'].get('TP', 0)}",
            f"{s['break_even_activation_events']}/{s['trailing_activation_events']}",
        ])
    exploratory = _read_json(PREVIOUS_RUN / "scenario_comparison.json")["scenarios"]
    exploratory_rows = []
    for row in exploratory:
        months = row["by_close_month_utc"]
        net = row.get("realized_closed_trade_metrics") or row.get("realized_through_cutoff")
        exploratory_rows.append([
            "A original", int(row["slippage_points_per_side"]),
            f"{fmt_money(months['2026-09']['net_profit_usd_hypothetical'])} / {fmt_num(months['2026-09']['profit_factor_hypothetical'])}",
            f"{fmt_money(months['2026-10']['net_profit_usd_hypothetical'])} / {fmt_num(months['2026-10']['profit_factor_hypothetical'])}",
            f"{fmt_money(net['net_profit_usd_hypothetical'])} / {fmt_num(net['profit_factor_hypothetical'])}",
        ])
    out = [
        "# Validación fuera de muestra — EURUSD, noviembre de 2026", "",
        "**Periodo:** 2026-11-01 00:00 UTC–2026-11-14 00:00 UTC, final exclusivo. "
        "Simulación hipotética; no representa rentabilidad real ni predice resultados futuros.", "",
        "## Diseño congelado", "",
        "A = SL/TP + BE + Trailing; B = SL/TP; C = SL/TP + BE; D = SL/TP + Trailing. "
        "Slippage adverso: 0/1/2/5 puntos por lado. Capital sintético: $10.000 por variante al inicio del periodo, sin posiciones previas. "
        "Los datos anteriores se usaron solo para warmup M15; la evaluación de septiembre–octubre queda fuera de las métricas de noviembre.", "",
        "Riesgo por entrada 0,25%; agregado 1%; máximo 3 posiciones; pérdida diaria 1%. "
        "Costes, spread, swaps, comisión/fee y margen conservan los supuestos del baseline precedente; las condiciones históricas no están todas verificadas.", "",
        "## Integridad de datos", "",
        f"Ticks: {validation['ticks_count']:,}; M15 total con warmup: {validation['m15_count_with_warmup']:,}; "
        f"warmup previo a noviembre: {validation['m15_warmup_count_before_november']:,}; "
        f"velas Bid reconstruidas: {validation['m15_bid_tick_consistency']['bars_compared']:,}; "
        f"discrepancias OHLC: {validation['m15_bid_tick_consistency']['mismatch_count']}; "
        f"brechas críticas: {validation['critical_gap_count']}.", "",
        "## Sistema completo", "",
        "Neto/PF/expectativa se calculan solo con operaciones cerradas. La columna Cerradas/abiertas/indeterminadas preserva operaciones no cerradas; no hay liquidaciones artificiales.", "",
        md_table(["Variante","Slip","Estado","Entradas","Cerradas/abiertas/indet.","Gan./perd.","Neto USD","PF","Expect./op. USD","R suma/media","DD equity USD","Entradas nuevas/omitidas vs A"],system_rows), "",
        "### Dirección, cierres y gestores en el sistema completo", "",
        md_table(["Variante","Slip","BUY n/neto","SELL n/neto","SL inicial/dinámico/TP","Activ. BE/Trail"],direction_rows), "",
        "## Salidas emparejadas", "",
        "Usan los fills y lotes de A para cada slippage; por ello aíslan las reglas de salida. Una posición indeterminada no se suma al neto realizado. MFE/MAE son medias en R hasta cierre o último tick verificable.", "",
        md_table(["Variante","Slip","Cerradas/abiertas/indet.","Neto USD","PF","Gan./perd.","R media/mediana","MFE/MAE R","Flotante devuelto USD","Activ. BE/Trail","SL ini/din./TP"],paired_rows), "",
        "### Diferencias emparejadas frente a A", "",
        "La diferencia se calcula solo en operaciones cerradas en ambas variantes; positiva favorece a la variante comparada.", "",
        md_table(["Variante","Slip","Cierres comunes","Delta neto USD"],effects_rows), "",
        "## Referencia exploratoria septiembre–octubre", "",
        "Esta línea base A pertenece al estudio exploratorio anterior; no se combina con noviembre.", "",
        md_table(["Variante","Slip","Septiembre neto/PF","Octubre neto/PF","Acumulado neto/PF"],exploratory_rows), "",
        "## Riesgo efectivo después del fill", "",
        md_table(["Variante","Slip","Entradas","Excesos","Exceso medio USD","Máximo USD"],risk_rows), "",
        "## Interpretación y límites", "",
        "- Esta es la primera evaluación con datos de noviembre no usados en la comparación de septiembre–octubre. La muestra cubre solo dos semanas y puede contener muy pocas operaciones para inferir estabilidad.",
        "- No se eligió variante ni se optimizaron parámetros. Las diferencias entre salidas emparejadas y sistemas completos se mantienen separadas.",
        "- Si una variante quedó indeterminada en una brecha crítica, sus métricas son válidas solo hasta el último tick verificado; no se reportan como resultado completo del periodo.",
        "- El equity inicial se reinicia a $10.000 y sin exposición previa para definir una prueba OOS independiente. Esto evita arrastrar la posición indeterminada de B/C desde octubre.",
        "- Los swaps, contratos, comisión/fee y slippage históricos siguen siendo supuestos o aproximaciones. Para confiar en resultados monetarios hacen falta costes históricos y más semanas/meses no examinados.",
        "- Estado de seguridad: `TRADING_MODE=signals`, `ALLOW_REAL_TRADING=False`; no se ejecutó `main.py` ni se enviaron órdenes.",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--freeze-file", type=Path, required=True)
    args = parser.parse_args()
    run(args.collection_root, args.output_dir, args.freeze_file)


if __name__ == "__main__":
    main()
