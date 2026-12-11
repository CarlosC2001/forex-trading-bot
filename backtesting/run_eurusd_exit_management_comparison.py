"""Compare BE/trailing exits on fixed entries and as complete systems."""

from __future__ import annotations

import csv
import hashlib
import json
import argparse
import shutil
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import config
from .engine import (
    BacktestConfig,
    SimulatedPosition,
    SymbolSpec,
    _manage_stop,
    export_result,
    run_backtest,
)
from .hypothetical_models import HypotheticalEURUSDModels
from .market_data import load_rates_csv
from .run_eurusd_continuous_sep_oct import (
    BASELINE_MANIFEST,
    DATA,
    END,
    EQUITY,
    SEPTEMBER_ASSUMPTIONS,
    SEPTEMBER_END,
    SLIPPAGE_SCENARIOS,
    SNAPSHOT,
    START,
    _scenario_summary,
    _sha256,
    _stats,
    _write_json,
)
from .signals import SignalCandidate, build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
ORIGINAL_RUN = ROOT / "backtesting" / "continuous_eurusd_sep_oct_2026_20261116T194223Z"
UTC = timezone.utc
POLL_SECONDS = 5
VARIANTS = {
    "A_original": {"enable_break_even": True, "enable_trailing": True},
    "B_sl_tp_only": {"enable_break_even": False, "enable_trailing": False},
    "C_break_even_only": {"enable_break_even": True, "enable_trailing": False},
    "D_trailing_only": {"enable_break_even": False, "enable_trailing": True},
}


def _read_rows(path: Path) -> list[dict]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _as_float(row: dict, key: str) -> float:
    value = row.get(key)
    if value in (None, ""):
        raise RuntimeError(f"Missing {key!r} in original operation record.")
    return float(value)


def _risk_risk_row(value) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes"}


def _swap_schedule(
    model: HypotheticalEURUSDModels,
    direction: str,
    volume: float,
    opened: datetime,
    final_time: datetime,
) -> tuple[np.ndarray, np.ndarray]:
    """Build exact stepwise swap increments for the declared hypothetical model."""
    opened_utc = opened.astimezone(UTC)
    final_utc = final_time.astimezone(UTC)
    rollover = datetime.combine(opened_utc.date(), time(model.rollover_hour_utc), tzinfo=UTC)
    if rollover <= opened_utc:
        rollover += timedelta(days=1)
    point_value = model.swap_long_points if direction == "BUY" else model.swap_short_points
    rollovers: list[int] = []
    cumulative: list[float] = []
    total = 0.0
    while rollover <= final_utc:
        if rollover.weekday() < 5:
            total += (
                point_value * model.point * model.contract_size * volume
                * (3 if rollover.weekday() == model.triple_rollover_weekday else 1)
            )
            rollovers.append(int(pd.Timestamp(rollover).value))
            cumulative.append(total)
        rollover += timedelta(days=1)
    return np.asarray(rollovers, dtype=np.int64), np.asarray(cumulative, dtype=np.float64)


def _swap_marks(times_ns: np.ndarray, rollovers_ns: np.ndarray, cumulative: np.ndarray) -> np.ndarray:
    if not len(rollovers_ns):
        return np.zeros(len(times_ns), dtype=np.float64)
    indexes = np.searchsorted(rollovers_ns, times_ns, side="right") - 1
    values = np.zeros(len(times_ns), dtype=np.float64)
    has_swap = indexes >= 0
    values[has_swap] = cumulative[indexes[has_swap]]
    return values


def _entry_index(
    row: dict,
    times_ns: np.ndarray,
    bids: np.ndarray,
    asks: np.ndarray,
) -> int:
    stamp = pd.Timestamp(row["entry_time_utc"]).tz_convert("UTC")
    target_ns = int(stamp.value)
    left = int(np.searchsorted(times_ns, target_ns, side="left"))
    right = int(np.searchsorted(times_ns, target_ns, side="right"))
    if left >= right:
        raise RuntimeError(f"No original entry quote found at {stamp.isoformat()}.")
    price = _as_float(row, "entry_quote")
    executable = asks if row["direction"] == "BUY" else bids
    matching = np.flatnonzero(np.abs(executable[left:right] - price) <= 1e-12)
    if not len(matching):
        raise RuntimeError(f"Original entry quote does not match Bid/Ask ticks at {stamp.isoformat()}.")
    return left + int(matching[0])


def _paired_replay(
    original: dict,
    *,
    config_name: str,
    manager_flags: dict[str, bool],
    slippage: float,
    ticks: pd.DataFrame,
    times_ns: np.ndarray,
    bids: np.ndarray,
    asks: np.ndarray,
    original_trades: list[dict],
    spec_template: dict,
    model: HypotheticalEURUSDModels,
    critical_gap: dict | None,
) -> dict:
    opened = pd.Timestamp(original["entry_time_utc"]).tz_convert("UTC").to_pydatetime()
    direction = str(original["direction"])
    symbol = str(original["symbol"])
    volume = _as_float(original, "volume")
    entry_quote = _as_float(original, "entry_quote")
    entry_price = _as_float(original, "entry_price")
    initial_sl = _as_float(original, "initial_sl")
    tp = _as_float(original, "tp")
    initial_risk_price = abs(entry_price - initial_sl)
    if initial_risk_price <= 0:
        raise RuntimeError(f"Position {original.get('simulated_ticket')} has no initial risk distance.")
    start_index = _entry_index(original, times_ns, bids, asks)
    entry_cost = (
        float(spec_template["commission_per_lot_side"])
        + float(spec_template["fee_per_lot_side"])
    ) * volume
    rollovers_ns, cumulative_swap = _swap_schedule(
        model, direction, volume, opened,
        pd.Timestamp(int(times_ns[-1]), tz="UTC").to_pydatetime(),
    )
    spec = SymbolSpec(slippage_points=slippage, **spec_template)
    signal_time = pd.Timestamp(opened)
    candidate = SignalCandidate(
        symbol=symbol,
        direction=direction,
        bar_open_utc=signal_time - pd.Timedelta(minutes=15),
        signal_time_utc=signal_time,
        signal_entry=entry_price,
        sl=initial_sl,
        tp=tp,
        score=0,
        score_buy=0,
        score_sell=0,
        reasons=("fixed original entry",),
    )
    position = SimulatedPosition(
        ticket=int(original["simulated_ticket"]),
        candidate=candidate,
        entry_time_utc=opened,
        entry_quote=entry_quote,
        entry_price=entry_price,
        volume=volume,
        sl=initial_sl,
        tp=tp,
        initial_sl=initial_sl,
        initial_risk_price=initial_risk_price,
        initial_risk_money=_as_float(original, "initial_risk_money"),
        risk_budget_money=_as_float(original, "risk_budget_money"),
        pre_fill_risk_money=_as_float(original, "pre_fill_risk_money"),
        slippage_risk_increase_money=_as_float(original, "slippage_risk_increase_money"),
        risk_overshoot_money=_as_float(original, "risk_overshoot_money"),
        risk_overshoot=_risk_risk_row(original.get("risk_overshoot")),
        margin=_as_float(original, "margin_requirement_hypothetical"),
        entry_commission=float(spec_template["commission_per_lot_side"]) * volume,
        entry_fee=float(spec_template["fee_per_lot_side"]) * volume,
        entry_spread=_as_float(original, "entry_spread"),
        entry_slippage_points=_as_float(original, "entry_slippage_points"),
        last_manager_poll=opened,
    )

    final_index = len(times_ns) - 1
    critical_last_index = None
    if critical_gap is not None:
        gap_end_ns = int(pd.Timestamp(critical_gap["to_utc"]).value)
        first_after = int(np.searchsorted(times_ns, gap_end_ns, side="left"))
        if first_after > 0 and first_after < len(times_ns):
            critical_last_index = first_after - 1
    cutoff_index = final_index
    if critical_last_index is not None and start_index <= critical_last_index:
        cutoff_index = critical_last_index

    max_floating_net = float("-inf")
    max_floating_time_ns = times_ns[start_index]
    max_move = 0.0
    min_move = 0.0
    max_move_time_ns = times_ns[start_index]
    stop_events: list[dict] = []
    status = "OPEN_AT_END"
    exit_index = None
    exit_reason = None
    index = start_index

    while index <= cutoff_index:
        if manager_flags["enable_break_even"] or manager_flags["enable_trailing"]:
            next_poll_ns = int(pd.Timestamp(position.last_manager_poll).value) + POLL_SECONDS * 1_000_000_000
            poll_index = int(np.searchsorted(times_ns, next_poll_ns, side="left"))
            chunk_end = min(max(index, poll_index), cutoff_index)
        else:
            chunk_end = cutoff_index
        segment = slice(index, chunk_end + 1)
        segment_bid = bids[segment]
        segment_ask = asks[segment]
        executable = segment_bid if direction == "BUY" else segment_ask
        if direction == "BUY":
            crossed = (executable <= position.sl) | (executable >= position.tp)
        else:
            crossed = (executable >= position.sl) | (executable <= position.tp)
        local_exit = np.flatnonzero(crossed)
        consumed_end = index + int(local_exit[0]) if len(local_exit) else chunk_end

        observed_slice = slice(index, consumed_end + 1)
        observed_bid = bids[observed_slice]
        observed_ask = asks[observed_slice]
        observed_times = times_ns[observed_slice]
        marks = observed_bid if direction == "BUY" else observed_ask
        sign = 1.0 if direction == "BUY" else -1.0
        moves = (marks - entry_price) * sign
        gross_float = moves * volume * model.contract_size
        observed_swap = _swap_marks(observed_times, rollovers_ns, cumulative_swap)
        net_float = gross_float + observed_swap - entry_cost
        peak_local = int(np.argmax(net_float))
        if float(net_float[peak_local]) > max_floating_net:
            max_floating_net = float(net_float[peak_local])
            max_floating_time_ns = int(observed_times[peak_local])
        move_max_local = int(np.argmax(moves))
        if float(moves[move_max_local]) > max_move:
            max_move = float(moves[move_max_local])
            max_move_time_ns = int(observed_times[move_max_local])
        min_move = min(min_move, float(moves.min()))

        if len(local_exit):
            exit_index = consumed_end
            exit_bid = float(bids[exit_index])
            exit_ask = float(asks[exit_index])
            exit_executable = exit_bid if direction == "BUY" else exit_ask
            if direction == "BUY":
                exit_reason = "SL" if exit_executable <= position.sl else "TP"
                exit_price = exit_executable - spec.slippage_points * spec.point
            else:
                exit_reason = "SL" if exit_executable >= position.sl else "TP"
                exit_price = exit_executable + spec.slippage_points * spec.point
            exit_time = pd.Timestamp(int(times_ns[exit_index]), tz="UTC").to_pydatetime()
            gross = float(model.profit(symbol, direction, volume, entry_price, exit_price, exit_time))
            swap = float(model.swap(symbol, direction, volume, opened, exit_time))
            exit_commission = float(spec_template["commission_per_lot_side"]) * volume
            exit_fee = float(spec_template["fee_per_lot_side"]) * volume
            net = gross + swap - position.entry_commission - exit_commission - position.entry_fee - exit_fee
            status = "CLOSED"
            break

        if chunk_end == cutoff_index:
            if critical_last_index is not None and cutoff_index == critical_last_index:
                status = "INDETERMINATE_AT_GAP"
            else:
                status = "OPEN_AT_END"
            break

        manager_time = pd.Timestamp(int(times_ns[chunk_end]), tz="UTC").to_pydatetime()
        event = _manage_stop(
            position,
            float(bids[chunk_end]),
            float(asks[chunk_end]),
            spec,
            manager_time,
            enable_break_even=manager_flags["enable_break_even"],
            enable_trailing=manager_flags["enable_trailing"],
        )
        position.last_manager_poll = manager_time
        if event is not None:
            event["simulated_ticket"] = position.ticket
            stop_events.append(event)
            position.stop_events.append(event)
        index = chunk_end + 1

    mark_index = exit_index if exit_index is not None else cutoff_index
    mark_time = pd.Timestamp(int(times_ns[mark_index]), tz="UTC").to_pydatetime()
    if max_floating_net == float("-inf"):
        max_floating_net = 0.0
    mark = float(bids[mark_index] if direction == "BUY" else asks[mark_index])
    current_gross = float(model.profit(symbol, direction, volume, entry_price, mark, mark_time))
    current_swap = float(model.swap(symbol, direction, volume, opened, mark_time))
    current_float_net = current_gross + current_swap - position.entry_commission - position.entry_fee
    risk_cash = position.initial_risk_money
    mfe_usd = max(0.0, max_move * volume * model.contract_size)
    mae_usd = max(0.0, -min_move * volume * model.contract_size)
    final_net = net if status == "CLOSED" else None
    mark_net = None if status == "CLOSED" else current_float_net
    comparison_pnl = final_net if final_net is not None else mark_net
    returned = (
        max(0.0, max_floating_net - comparison_pnl)
        if comparison_pnl is not None and max_floating_net > 0 else 0.0
    )
    output = {
        "configuration": config_name,
        "slippage_points_per_side": slippage,
        "simulated_ticket": position.ticket,
        "symbol": symbol,
        "direction": direction,
        "entry_time_utc": opened.isoformat(),
        "entry_quote": entry_quote,
        "entry_price": entry_price,
        "volume": volume,
        "risk_budget_money": position.risk_budget_money,
        "effective_initial_risk_money": position.initial_risk_money,
        "risk_overshoot_money": position.risk_overshoot_money,
        "initial_sl": initial_sl,
        "final_sl": position.sl,
        "tp": tp,
        "status": status,
        "exit_time_utc": mark_time.isoformat() if status == "CLOSED" else None,
        "last_verified_time_utc": mark_time.isoformat(),
        "duration_seconds": (mark_time - opened).total_seconds(),
        "exit_price": exit_price if status == "CLOSED" else None,
        "exit_reason": exit_reason,
        "stop_classification": (
            "DYNAMIC_SL" if status == "CLOSED" and exit_reason == "SL" and position.sl != initial_sl
            else "INITIAL_SL" if status == "CLOSED" and exit_reason == "SL"
            else "TP" if status == "CLOSED" else None
        ),
        "gross_profit": gross if status == "CLOSED" else None,
        "swap": swap if status == "CLOSED" else None,
        "commission": -(position.entry_commission + exit_commission) if status == "CLOSED" else None,
        "fee": -(position.entry_fee + exit_fee) if status == "CLOSED" else None,
        "net_profit": final_net,
        "floating_net_at_cutoff": mark_net,
        "net_R": final_net / risk_cash if final_net is not None and risk_cash > 0 else None,
        "mfe_price": max_move,
        "mae_price": -min_move,
        "mfe_pips": max_move / 0.0001,
        "mae_pips": -min_move / 0.0001,
        "mfe_usd_gross_hypothetical": mfe_usd,
        "mae_usd_gross_hypothetical": -mae_usd,
        "mfe_R": max_move / initial_risk_price,
        "mae_R": -min_move / initial_risk_price,
        "mfe_time_utc": pd.Timestamp(max_move_time_ns, tz="UTC").isoformat(),
        "max_floating_net_profit_usd_hypothetical": max_floating_net,
        "max_floating_time_utc": pd.Timestamp(max_floating_time_ns, tz="UTC").isoformat(),
        "floating_profit_returned_usd_hypothetical": returned,
        "closed_red_after_positive_float": bool(
            status == "CLOSED" and max_floating_net > 0.01 and final_net < -0.01
        ),
        "break_even_moved": position.break_even_moved,
        "trailing_moved": position.trailing_moved,
        "break_even_activation_count": sum(event["manager"] == "BREAK_EVEN" for event in stop_events),
        "trailing_activation_count": sum(event["manager"] == "TRAILING" for event in stop_events),
        "stop_events": stop_events,
        "critical_gap_cutoff": status == "INDETERMINATE_AT_GAP",
        "paired_original_entry": True,
    }
    return output


def _paired_summary(rows: list[dict]) -> dict:
    closed = [row for row in rows if row["status"] == "CLOSED"]
    open_rows = [row for row in rows if row["status"] == "OPEN_AT_END"]
    indeterminate = [row for row in rows if row["status"] == "INDETERMINATE_AT_GAP"]
    by_month = {}
    for month in ("2026-09", "2026-10"):
        group = [
            row for row in closed
            if str(row["exit_time_utc"]).startswith(month)
        ]
        by_month[month] = _stats(group)
    by_direction = {
        direction: _stats([row for row in closed if row["direction"] == direction])
        for direction in ("BUY", "SELL")
    }
    return {
        "fixed_original_entries": len(rows),
        "closed": len(closed),
        "open_at_history_end": len(open_rows),
        "indeterminate_at_critical_gap": len(indeterminate),
        "wins": sum(float(row["net_profit"]) > 0 for row in closed),
        "losses": sum(float(row["net_profit"]) < 0 for row in closed),
        "realized_closed_positions": _stats(closed),
        "by_close_month_utc": by_month,
        "by_direction": by_direction,
        "result_in_R_distribution": {
            "mean_closed_net_R": float(np.mean([row["net_R"] for row in closed])) if closed else None,
            "median_closed_net_R": float(np.median([row["net_R"] for row in closed])) if closed else None,
            "min_closed_net_R": min((row["net_R"] for row in closed), default=None),
            "max_closed_net_R": max((row["net_R"] for row in closed), default=None),
        },
        "mfe_mae": {
            "mean_mfe_R": float(np.mean([row["mfe_R"] for row in rows])) if rows else None,
            "median_mfe_R": float(np.median([row["mfe_R"] for row in rows])) if rows else None,
            "mean_mae_R_magnitude": float(np.mean([row["mae_R"] for row in rows])) if rows else None,
            "median_mae_R_magnitude": float(np.median([row["mae_R"] for row in rows])) if rows else None,
            "mean_mfe_usd_gross": float(np.mean([row["mfe_usd_gross_hypothetical"] for row in rows])) if rows else None,
            "mean_mae_usd_gross_magnitude": float(np.mean([-row["mae_usd_gross_hypothetical"] for row in rows])) if rows else None,
        },
        "floating_profit_returned_usd_hypothetical": sum(
            float(row["floating_profit_returned_usd_hypothetical"] or 0.0) for row in rows
        ),
        "closed_red_after_positive_float_count": sum(bool(row["closed_red_after_positive_float"]) for row in closed),
        "exit_reason_counts": dict(Counter(row["exit_reason"] for row in closed)),
        "stop_classification_counts": dict(Counter(row["stop_classification"] for row in closed)),
        "break_even_activation_count": sum(row["break_even_activation_count"] for row in rows),
        "trailing_activation_count": sum(row["trailing_activation_count"] for row in rows),
        "open_position_marks": [
            {key: row.get(key) for key in (
                "simulated_ticket", "direction", "entry_time_utc", "last_verified_time_utc",
                "volume", "final_sl", "tp", "floating_net_at_cutoff", "status",
                "break_even_moved", "trailing_moved",
            )}
            for row in open_rows + indeterminate
        ],
    }


def _paired_comparison_by_ticket(original_rows: list[dict], variant_rows: list[dict]) -> dict:
    original_by_id = {int(row["simulated_ticket"]): row for row in original_rows}
    variant_by_id = {int(row["simulated_ticket"]): row for row in variant_rows}
    common = sorted(set(original_by_id) & set(variant_by_id))
    both_closed = [
        ticket for ticket in common
        if original_by_id[ticket]["status"] == "CLOSED" and variant_by_id[ticket]["status"] == "CLOSED"
    ]
    return {
        "paired_positions": len(common),
        "closed_in_both": len(both_closed),
        "original_closed_variant_not_closed": sum(
            original_by_id[ticket]["status"] == "CLOSED" and variant_by_id[ticket]["status"] != "CLOSED"
            for ticket in common
        ),
        "variant_closed_original_not_closed": sum(
            original_by_id[ticket]["status"] != "CLOSED" and variant_by_id[ticket]["status"] == "CLOSED"
            for ticket in common
        ),
        "both_not_closed": sum(
            original_by_id[ticket]["status"] != "CLOSED" and variant_by_id[ticket]["status"] != "CLOSED"
            for ticket in common
        ),
        "mean_net_delta_when_both_closed_usd_hypothetical": (
            float(np.mean([
                float(variant_by_id[ticket]["net_profit"]) - float(original_by_id[ticket]["net_profit"])
                for ticket in both_closed
            ])) if both_closed else None
        ),
        "sum_net_delta_when_both_closed_usd_hypothetical": sum(
            float(variant_by_id[ticket]["net_profit"]) - float(original_by_id[ticket]["net_profit"])
            for ticket in both_closed
        ),
        "individual_matching_rule": "simulated_ticket from the original entry set; no matching by outcome or later system opportunity",
    }


def _entry_keys(trade_rows: list[dict], open_rows: list[dict]) -> set[tuple[str, str]]:
    return {
        (str(row["entry_time_utc"]), str(row["direction"]))
        for row in trade_rows + open_rows
    }


def run(reuse_paired_dir: Path | None = None) -> Path:
    if reuse_paired_dir is not None:
        reuse_paired_dir = reuse_paired_dir.resolve()
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety mode must remain signals with real trading disabled.")
    required = (
        DATA / "EURUSD_M15.csv", DATA / "EURUSD_ticks.csv",
        DATA / "market_data_manifest.json", DATA / "market_data_validation.json",
        ORIGINAL_RUN / "manifest.json", ORIGINAL_RUN / "validation.json",
        ORIGINAL_RUN / "scenario_comparison.json", SEPTEMBER_ASSUMPTIONS,
        BASELINE_MANIFEST, SNAPSHOT,
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Required historical comparison inputs are missing: {missing}")

    source_manifest = json.loads((DATA / "market_data_manifest.json").read_text(encoding="utf-8"))
    source_validation = json.loads((DATA / "market_data_validation.json").read_text(encoding="utf-8"))
    original_manifest = json.loads((ORIGINAL_RUN / "manifest.json").read_text(encoding="utf-8"))
    original_validation = json.loads((ORIGINAL_RUN / "validation.json").read_text(encoding="utf-8"))
    if source_manifest.get("account_type") != "DEMO" or source_manifest.get("account_server") != "ICMarketsSC-Demo":
        raise RuntimeError("Historical dataset provenance is not the validated DEMO source.")
    if not source_validation.get("no_synthetic_bars_or_ticks"):
        raise RuntimeError("Original validation does not certify non-synthetic data.")
    if config.TRADING_MODE != "signals" or not original_validation.get("allow_real_trading") is False:
        raise RuntimeError("The preserved baseline safety state is invalid.")
    production_hashes = json.loads(BASELINE_MANIFEST.read_text(encoding="utf-8"))["files_sha256"]
    production_matches = {key: _sha256(ROOT / key) == value for key, value in production_hashes.items()}
    if not all(production_matches.values()):
        raise RuntimeError(f"Production configuration/strategy no longer matches frozen baseline: {production_matches}")

    bars = load_rates_csv(DATA / "EURUSD_M15.csv")
    ticks = pd.read_csv(
        DATA / "EURUSD_ticks.csv",
        usecols=["time_msc", "bid", "ask"],
        dtype={"time_msc": "int64", "bid": "float64", "ask": "float64"},
    )
    ticks["time_utc"] = pd.to_datetime(ticks.pop("time_msc"), unit="ms", utc=True)
    ticks = ticks.loc[(ticks["time_utc"] >= START) & (ticks["time_utc"] < END)].reset_index(drop=True)
    if not ticks["time_utc"].is_monotonic_increasing or len(ticks) != int(source_validation["ticks_count"]):
        raise RuntimeError("Loaded tick range failed the preserved source count/order checks.")
    times_ns = ticks["time_utc"].array.asi8
    bids = ticks["bid"].to_numpy(copy=False)
    asks = ticks["ask"].to_numpy(copy=False)

    candidates = build_signal_candidates(
        {"EURUSD": bars},
        start_times_by_symbol={"EURUSD": START},
        end_times_by_symbol={"EURUSD": ticks["time_utc"].iloc[-1]},
    )
    candidates = [row for row in candidates if START <= row.signal_time_utc < END]
    assumptions = json.loads(SEPTEMBER_ASSUMPTIONS.read_text(encoding="utf-8"))
    historical_spec = assumptions["current_symbol_snapshot"]
    model = HypotheticalEURUSDModels(
        contract_size=float(historical_spec["contract_size"]),
        point=float(historical_spec["point"]),
        margin_rate=float(assumptions["margin_model"]["margin_rate"]),
        swap_long_points=float(assumptions["swap_model"]["long_points_from_current_snapshot"]),
        swap_short_points=float(assumptions["swap_model"]["short_points_from_current_snapshot"]),
        rollover_hour_utc=int(assumptions["swap_model"]["rollover_time_utc_assumption"][:2]),
        triple_rollover_weekday=2,
    )
    spec_template = {
        "symbol": "EURUSD",
        "point": float(historical_spec["point"]),
        "tick_size": float(historical_spec["tick_size"]),
        "digits": int(historical_spec["digits"]),
        "volume_min": float(historical_spec["volume_min"]),
        "volume_max": float(historical_spec["volume_max"]),
        "volume_step": float(historical_spec["volume_step"]),
        "stops_level_points": float(historical_spec["stops_level_points"]),
        "freeze_level_points": float(historical_spec["freeze_level_points"]),
        "commission_per_lot_side": float(assumptions["commission_per_lot_per_side_usd"]),
        "fee_per_lot_side": float(assumptions["fee_per_lot_per_side_usd"]),
    }
    gap_assessment = json.loads((ORIGINAL_RUN / "data_gap_assessment.json").read_text(encoding="utf-8"))
    critical_gaps = [
        row for row in gap_assessment["gaps_over_900_seconds"]
        if not row["crosses_weekend"] and row["m15_bar_open_count_inside_interval"] > 0
    ]
    if len(critical_gaps) != 1:
        raise RuntimeError(f"Expected the single validated critical intraday gap; found {len(critical_gaps)}.")
    critical_gap = critical_gaps[0]

    created = datetime.now(UTC)
    output = ROOT / "backtesting" / f"eurusd_exit_management_comparison_sep_oct_2026_{created.strftime('%Y%m%dT%H%M%SZ')}"
    partial = output.with_name(output.name + ".partial")
    partial.mkdir(parents=False, exist_ok=False)
    original_comparison = json.loads((ORIGINAL_RUN / "scenario_comparison.json").read_text(encoding="utf-8"))["scenarios"]

    paired_summaries: dict[str, dict] = {}
    paired_rows_by_key: dict[tuple[str, float], list[dict]] = {}
    original_rows_by_slippage: dict[float, list[dict]] = {}
    paired_root = partial / "paired_fixed_entries"
    if reuse_paired_dir is not None:
        source_paired_root = reuse_paired_dir / "paired_fixed_entries"
        expected_files = [
            source_paired_root / variant / f"slippage_{int(slippage)}_points_per_side"
            / "fixed_entry_operations.csv"
            for slippage in SLIPPAGE_SCENARIOS for variant in VARIANTS
        ]
        missing_paired = [str(path) for path in expected_files if not path.is_file()]
        if missing_paired:
            raise FileNotFoundError(f"Cannot resume; paired-entry artifacts are missing: {missing_paired}")
        shutil.copytree(source_paired_root, paired_root)
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        original_rows = _read_rows(ORIGINAL_RUN / slip_name / "trades_simulated.csv")
        original_rows_by_slippage[slippage] = original_rows
        if reuse_paired_dir is not None:
            for config_name in VARIANTS:
                scenario_dir = paired_root / config_name / slip_name
                outputs = _read_rows(scenario_dir / "fixed_entry_operations.csv")
                summary = json.loads((scenario_dir / "summary.json").read_text(encoding="utf-8"))
                if len(outputs) != len(original_rows):
                    raise RuntimeError(
                        f"Reused paired output count mismatch for {config_name}, {slippage} points."
                    )
                if config_name == "A_original" and summary.get("original_A_reconciliation", {}).get("mismatches") != 0:
                    raise RuntimeError(f"Reused A paired replay was not reconciled for {slippage} points.")
                paired_rows_by_key[(config_name, slippage)] = outputs
                paired_summaries[f"{config_name}|{slip_name}"] = summary
            print(json.dumps({
                "status": "paired_exit_artifacts_reused",
                "source": str(reuse_paired_dir),
                "slippage_points": slippage,
                "original_fixed_entries": len(original_rows),
            }), flush=True)
            continue
        for config_name, flags in VARIANTS.items():
            scenario_dir = paired_root / config_name / slip_name
            scenario_dir.mkdir(parents=True, exist_ok=False)
            outputs = [
                _paired_replay(
                    row,
                    config_name=config_name,
                    manager_flags=flags,
                    slippage=slippage,
                    ticks=ticks,
                    times_ns=times_ns,
                    bids=bids,
                    asks=asks,
                    original_trades=original_rows,
                    spec_template=spec_template,
                    model=model,
                    critical_gap=critical_gap,
                )
                for row in original_rows
            ]
            summary = _paired_summary(outputs)
            if config_name == "A_original":
                baseline = {int(row["simulated_ticket"]): row for row in original_rows}
                mismatch = []
                for row in outputs:
                    ref = baseline[int(row["simulated_ticket"])]
                    for field in ("exit_time_utc", "exit_reason"):
                        if str(row[field]) != str(ref[field]):
                            mismatch.append((row["simulated_ticket"], field, row[field], ref[field]))
                    if abs(float(row["net_profit"]) - float(ref["net_profit"])) > 1e-7:
                        mismatch.append((row["simulated_ticket"], "net_profit", row["net_profit"], ref["net_profit"]))
                if mismatch:
                    raise RuntimeError(f"Paired A replay did not reproduce the preserved original trades: {mismatch[:8]}")
                summary["original_A_reconciliation"] = {
                    "status": "exact_exit_and_net_pnl_reconciliation",
                    "trade_count": len(outputs),
                    "mismatches": 0,
                }
            paired_rows_by_key[(config_name, slippage)] = outputs
            with (scenario_dir / "fixed_entry_operations.csv").open("w", newline="", encoding="utf-8-sig") as handle:
                fields = sorted({key for row in outputs for key in row if key != "stop_events"})
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for row in outputs:
                    writer.writerow({key: value for key, value in row.items() if key != "stop_events"})
            _write_json(scenario_dir / "stop_events.json", [
                {"simulated_ticket": row["simulated_ticket"], "events": row["stop_events"]}
                for row in outputs if row["stop_events"]
            ])
            _write_json(scenario_dir / "summary.json", summary)
            paired_summaries[f"{config_name}|{slip_name}"] = summary
            print(json.dumps({
                "status": "paired_exit_comparison_finished",
                "configuration": config_name,
                "slippage_points": slippage,
                "original_fixed_entries": len(outputs),
                "closed": summary["closed"],
                "open": summary["open_at_history_end"],
                "indeterminate": summary["indeterminate_at_critical_gap"],
            }), flush=True)

    paired_effects = []
    for slippage in SLIPPAGE_SCENARIOS:
        original_rows = paired_rows_by_key[("A_original", slippage)]
        for config_name in ("B_sl_tp_only", "C_break_even_only", "D_trailing_only"):
            variant_rows = paired_rows_by_key[(config_name, slippage)]
            paired_effects.append({
                "slippage_points_per_side": slippage,
                "configuration": config_name,
                "same_original_entries_and_lots": True,
                "comparison": _paired_comparison_by_ticket(original_rows, variant_rows),
                "fixed_entry_variant_summary": paired_summaries[f"{config_name}|slippage_{int(slippage)}_points_per_side"],
                "fixed_entry_original_summary": paired_summaries[f"A_original|slippage_{int(slippage)}_points_per_side"],
            })
    _write_json(partial / "paired_effects.json", {"comparisons": paired_effects})

    full_system_root = partial / "full_system"
    full_system_root.mkdir()
    original_summary_by_slippage = {
        float(row["slippage_points_per_side"]): row for row in original_comparison
    }
    full_summaries: list[dict] = []
    for slippage in SLIPPAGE_SCENARIOS:
        slip_name = f"slippage_{int(slippage)}_points_per_side"
        original_entries = original_rows_by_slippage[slippage]
        baseline_keys = _entry_keys(original_entries, [])
        for config_name, flags in VARIANTS.items():
            scenario_dir = full_system_root / config_name / slip_name
            scenario_dir.mkdir(parents=True, exist_ok=False)
            if config_name == "A_original":
                source_folder = ORIGINAL_RUN / slip_name
                summary = json.loads((source_folder / "scenario_summary.json").read_text(encoding="utf-8"))
                variant_trades = _read_rows(source_folder / "trades_simulated.csv")
                variant_open = _read_rows(source_folder / "open_positions_at_end.csv")
                _write_json(scenario_dir / "reference.json", {
                    "source_continuous_run": str(source_folder.relative_to(ROOT)).replace("\\", "/"),
                    "source_manifest_sha256": _sha256(ORIGINAL_RUN / "manifest.json"),
                    "replayed": False,
                    "reason": "A is the preserved continuous baseline; its existing scenario files are the reference.",
                })
            else:
                run_config = BacktestConfig(**flags)
                spec = SymbolSpec(slippage_points=slippage, **spec_template)
                result = run_backtest(
                    {"EURUSD": bars}, {"EURUSD": ticks}, {"EURUSD": spec},
                    starting_equity=EQUITY,
                    models=model.execution_models(),
                    candidates=candidates,
                    config=run_config,
                    required_symbols=("EURUSD",),
                    bar_price_source_by_symbol={"EURUSD": "BID"},
                    snapshot_times_utc=(SEPTEMBER_END.to_pydatetime(),),
                )
                export_result(result, scenario_dir)
                summary = _scenario_summary(result, candidates, slippage)
                variant_trades = list(result.trades)
                variant_open = list(result.open_positions)
                del result
                _write_json(scenario_dir / "scenario_summary.json", summary)
            variant_keys = _entry_keys(variant_trades, variant_open)
            summary["management_configuration"] = {**flags, "label": config_name}
            summary["entry_opportunity_comparison_to_A"] = {
                "baseline_entry_count": len(baseline_keys),
                "variant_entry_count": len(variant_keys),
                "added_entry_count": len(variant_keys - baseline_keys),
                "missing_original_entry_count": len(baseline_keys - variant_keys),
                "added_entries": [list(item) for item in sorted(variant_keys - baseline_keys)],
                "missing_original_entries": [list(item) for item in sorted(baseline_keys - variant_keys)],
                "identity_rule": "entry timestamp UTC and direction; system differences can reflect additional opportunities after earlier exits",
            }
            if config_name == "A_original":
                summary["reference_path"] = str((source_folder / "scenario_summary.json").relative_to(ROOT)).replace("\\", "/")
            else:
                _write_json(scenario_dir / "scenario_summary.json", summary)
            _write_json(scenario_dir / "system_comparison.json", summary)
            full_summaries.append({
                "configuration": config_name,
                "slippage_points_per_side": slippage,
                "summary": summary,
            })
            print(json.dumps({
                "status": "full_system_scenario_finished",
                "configuration": config_name,
                "slippage_points": slippage,
                "execution_status": summary["execution_status"],
                "entries": summary["accepted_entries"],
                "closed": summary["closed_trades_valid_through_cutoff"],
                "added_entries": summary["entry_opportunity_comparison_to_A"]["added_entry_count"],
                "missing_original_entries": summary["entry_opportunity_comparison_to_A"]["missing_original_entry_count"],
            }), flush=True)
    _write_json(partial / "full_system_comparison.json", {"scenarios": full_summaries})

    risk_comparison = []
    for slippage in SLIPPAGE_SCENARIOS:
        base = original_summary_by_slippage[slippage]
        checks = base["entry_risk_checks"]
        overshoots = [row for row in checks if row["risk_overshoot"]]
        risk_comparison.append({
            "slippage_points_per_side": slippage,
            "original_entries": len(checks),
            "risk_overshoot_entries": len(overshoots),
            "risk_overshoot_fraction": len(overshoots) / len(checks) if checks else None,
            "mean_risk_budget_usd_hypothetical": float(np.mean([row["risk_budget_money"] for row in checks])) if checks else None,
            "mean_pre_fill_risk_usd_hypothetical": float(np.mean([row["pre_fill_risk_money"] for row in checks])) if checks else None,
            "mean_post_fill_risk_usd_hypothetical": float(np.mean([row["post_fill_risk_money"] for row in checks])) if checks else None,
            "mean_overshoot_usd_hypothetical": float(np.mean([row["risk_overshoot_money"] for row in overshoots])) if overshoots else 0.0,
            "max_overshoot_usd_hypothetical": max((row["risk_overshoot_money"] for row in overshoots), default=0.0),
            "all_entries": checks,
        })
    full_system_risk = []
    for item in full_summaries:
        checks = item["summary"]["entry_risk_checks"]
        overshoots = [row for row in checks if row["risk_overshoot"]]
        full_system_risk.append({
            "configuration": item["configuration"],
            "slippage_points_per_side": item["slippage_points_per_side"],
            "entry_count": len(checks),
            "risk_overshoot_entries": len(overshoots),
            "risk_overshoot_fraction": len(overshoots) / len(checks) if checks else None,
            "mean_risk_budget_usd_hypothetical": float(np.mean([row["risk_budget_money"] for row in checks])) if checks else None,
            "mean_pre_fill_risk_usd_hypothetical": float(np.mean([row["pre_fill_risk_money"] for row in checks])) if checks else None,
            "mean_post_fill_risk_usd_hypothetical": float(np.mean([row["post_fill_risk_money"] for row in checks])) if checks else None,
            "mean_overshoot_usd_hypothetical": float(np.mean([row["risk_overshoot_money"] for row in overshoots])) if overshoots else 0.0,
            "max_overshoot_usd_hypothetical": max((row["risk_overshoot_money"] for row in overshoots), default=0.0),
            "all_entries": checks,
        })
    _write_json(partial / "effective_risk_analysis.json", {
        "original_A_reference": risk_comparison,
        "full_system_scenarios": full_system_risk,
    })

    input_paths = [
        DATA / "EURUSD_M15.csv", DATA / "EURUSD_ticks.csv",
        DATA / "market_data_manifest.json", DATA / "market_data_validation.json",
        ORIGINAL_RUN / "manifest.json", ORIGINAL_RUN / "validation.json",
        ORIGINAL_RUN / "scenario_comparison.json", ORIGINAL_RUN / "data_gap_assessment.json",
        SEPTEMBER_ASSUMPTIONS, BASELINE_MANIFEST, SNAPSHOT,
        ROOT / "config.py", ROOT / "indicators.py", ROOT / "strategy.py",
        ROOT / "backtesting" / "engine.py", ROOT / "backtesting" / "market_data.py",
        ROOT / "backtesting" / "signals.py", ROOT / "backtesting" / "hypothetical_models.py",
        Path(__file__).resolve(),
    ]
    for slippage in SLIPPAGE_SCENARIOS:
        folder = ORIGINAL_RUN / f"slippage_{int(slippage)}_points_per_side"
        input_paths.extend((folder / "scenario_summary.json", folder / "trades_simulated.csv", folder / "open_positions_at_end.csv"))
    if reuse_paired_dir is not None:
        input_paths.extend(
            path for path in sorted((reuse_paired_dir / "paired_fixed_entries").rglob("*"))
            if path.is_file()
        )
    hashes = {str(path.relative_to(ROOT)).replace("\\", "/"): _sha256(path) for path in input_paths}
    _write_json(partial / "assumptions.json", {
        "classification": "exploratory hypothetical exit-management comparison; not a profitability claim",
        "source_original_continuous_run": str(ORIGINAL_RUN.relative_to(ROOT)).replace("\\", "/"),
        "reused_paired_artifacts_from": str(reuse_paired_dir.relative_to(ROOT)).replace("\\", "/") if reuse_paired_dir else None,
        "simulation_range_utc_half_open": [START.isoformat(), END.isoformat()],
        "symbol": "EURUSD",
        "original_signals_reused_for_all_full_system_variants": len(candidates),
        "variants": VARIANTS,
        "fixed_entry_comparison": "reuses each original A trade's entry quote, fill, lot, initial SL, TP, and risk; each position is replayed independently and cannot create new entries",
        "full_system_comparison": "reuses original strategy candidates; each variant runs its own unchanged risk, cooldown, margin, and duplicate controls",
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "historical_models": assumptions,
        "critical_gap_policy": "same 2026-10-28 rule as original continuous run; a counterfactual position open at the critical gap is indeterminate at its last verified tick",
        "data_mutation": False,
        "production_strategy_or_risk_changed": False,
        "main_py_executed": False,
        "mt5_accessed": False,
        "orders_sent": False,
    })
    _write_json(partial / "validation.json", {
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
        "production_files_match_frozen_baseline": production_matches,
        "input_signals_recomputed_once_and_shared": True,
        "production_strategy_indicators_and_parameters_unchanged": True,
        "risk_caps_unchanged": {
            "per_trade_pct": BacktestConfig().risk_per_trade_pct,
            "aggregate_pct": BacktestConfig().max_total_risk_pct,
            "max_positions": BacktestConfig().max_open_positions,
            "daily_loss_pct": BacktestConfig().daily_loss_limit_pct,
        },
        "A_defaults_preserve_both_managers": True,
        "critical_gap_preserved": True,
        "historical_files_modified": False,
        "main_py_executed": False,
        "mt5_accessed": False,
        "orders_sent": False,
    })
    manifest = {
        "run_id": output.name,
        "run_kind": "paired_fixed_entry_and_full_system_exit_management_comparison",
        "created_at_utc": created.isoformat(),
        "source_server": source_manifest.get("account_server"),
        "source_account_type": source_manifest.get("account_type"),
        "symbol": "EURUSD",
        "timeframe": "M15",
        "range_start_utc_inclusive": START.isoformat(),
        "range_end_utc_exclusive": END.isoformat(),
        "source_ticks": len(ticks),
        "source_m15": len(bars),
        "signal_candidates": len(candidates),
        "variants": VARIANTS,
        "slippage_scenarios": list(SLIPPAGE_SCENARIOS),
        "full_system_A_reuses_preserved_baseline": True,
        "input_hashes_sha256": hashes,
    }
    _write_json(partial / "manifest.json", manifest)
    for path in input_paths:
        relative = str(path.relative_to(ROOT)).replace("\\", "/")
        if _sha256(path) != hashes[relative]:
            raise RuntimeError(f"An input changed during exit-management comparison: {relative}")
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety mode changed during research comparison.")
    partial.replace(output)
    print(json.dumps({
        "status": "exit_management_comparison_complete",
        "output_directory": str(output.relative_to(ROOT)).replace("\\", "/"),
        "paired_variant_counts": len(paired_summaries),
        "full_system_scenario_count": len(full_summaries),
    }, indent=2), flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-paired-dir", type=Path)
    arguments = parser.parse_args()
    run(arguments.reuse_paired_dir)
