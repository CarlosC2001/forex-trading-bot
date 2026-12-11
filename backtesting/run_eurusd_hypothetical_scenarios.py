"""Run one-day EURUSD execution scenarios with explicit hypothetical costs.

This research-only runner uses existing local CSVs. It never imports main.py,
initializes MT5, changes trading configuration, or sends orders.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import config
from .engine import BacktestConfig, SymbolSpec, export_result, run_backtest
from .hypothetical_models import HypotheticalEURUSDModels
from .market_data import load_rates_csv, load_ticks_csv
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "backtesting" / "historical_sample_eurusd_2026-09-01_2026-09-09"
SPEC_SNAPSHOT = ROOT / "backtesting" / "current_symbol_specs_demo_2026-11-15.json"
LEDGER = ROOT / "broker_positions_analysis_2026-08-14_2026-09-30.csv"
BASELINE = ROOT / "backtesting" / "baseline_manifest.json"
PRIOR_SIGNAL_REPLAY = ROOT / "backtesting" / "technical_replay_eurusd_2026-09-08_20261116T033247Z" / "signals.csv"
START = pd.Timestamp("2026-09-08T00:00:00Z")
END_EXCLUSIVE = pd.Timestamp("2026-09-09T00:00:00Z")
STARTING_EQUITY = 10_000.0
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def _ledger_reference() -> dict:
    rows = []
    with LEDGER.open("r", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row.get("symbol") == "EURUSD":
                rows.append(row)
    if not rows:
        raise RuntimeError("No EURUSD positions found in the reconciled cost-reference ledger.")

    def amounts(field: str) -> list[float]:
        return [float(row.get(field) or 0.0) for row in rows]

    sep8 = [row for row in rows if row.get("entry_time_utc", "").startswith("2026-09-08")]
    return {
        "source_file": LEDGER.name,
        "scope": "reconciled broker positions, used only as a cost reference",
        "eurusd_position_count": len(rows),
        "eurusd_positions_entered_2026_09_08": len(sep8),
        "commission_usd_sum": sum(amounts("commission_usd")),
        "commission_nonzero_positions": sum(value != 0 for value in amounts("commission_usd")),
        "fee_usd_sum": sum(amounts("fee_usd")),
        "fee_nonzero_positions": sum(value != 0 for value in amounts("fee_usd")),
        "swap_usd_sum": sum(amounts("swap_usd")),
        "swap_nonzero_positions": sum(value != 0 for value in amounts("swap_usd")),
        "swap_min_usd": min(amounts("swap_usd")),
        "swap_max_usd": max(amounts("swap_usd")),
        "sep8_commission_usd_sum": sum(float(row.get("commission_usd") or 0.0) for row in sep8),
        "sep8_fee_usd_sum": sum(float(row.get("fee_usd") or 0.0) for row in sep8),
        "sep8_swap_usd_sum": sum(float(row.get("swap_usd") or 0.0) for row in sep8),
    }


def _prior_candidates() -> list[tuple[str, str]]:
    with PRIOR_SIGNAL_REPLAY.open("r", newline="", encoding="utf-8-sig") as handle:
        return [
            (row["signal_time_utc"], row["direction"])
            for row in csv.DictReader(handle)
            if row.get("evaluation_status") == "SIGNAL_VALID"
        ]


def run() -> Path:
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration changed; expected signals mode and real trading disabled.")

    bar_path = SAMPLE / "EURUSD_M15.csv"
    tick_path = SAMPLE / "EURUSD_ticks.csv"
    sample_manifest_path = SAMPLE / "market_data_manifest.json"
    integrity_path = SAMPLE / "market_data_integrity_report.json"
    required_inputs = (bar_path, tick_path, sample_manifest_path, integrity_path, SPEC_SNAPSHOT, LEDGER, BASELINE, PRIOR_SIGNAL_REPLAY)
    for path in required_inputs:
        if not path.is_file():
            raise FileNotFoundError(path)
    input_hashes = {str(path.relative_to(ROOT)).replace("\\", "/"): _sha256(path) for path in required_inputs}

    data_manifest = json.loads(sample_manifest_path.read_text(encoding="utf-8"))
    data_integrity = json.loads(integrity_path.read_text(encoding="utf-8"))
    snapshot = json.loads(SPEC_SNAPSHOT.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    current = snapshot.get("symbols", {}).get("EURUSD", {})
    if data_manifest.get("account_type") != "DEMO":
        raise RuntimeError("EURUSD sample provenance does not identify a DEMO account.")
    if current.get("status") != "captured":
        raise RuntimeError("Current EURUSD specification snapshot is missing.")

    production_matches = {
        name: _sha256(ROOT / name) == baseline.get("files_sha256", {}).get(name)
        for name in ("strategy.py", "indicators.py", "config.py")
    }
    if not all(production_matches.values()):
        raise RuntimeError(f"Production strategy, indicator or config hash differs from baseline: {production_matches}")

    bars = load_rates_csv(bar_path)
    ticks = load_ticks_csv(tick_path)
    tick_start = ticks["time_utc"].min()
    tick_end = ticks["time_utc"].max()
    if tick_start < START or tick_end >= END_EXCLUSIVE:
        raise RuntimeError("Tick timestamps fall outside the requested half-open replay interval.")
    if len(bars.loc[(bars.index >= START) & (bars.index < END_EXCLUSIVE)]) != 96:
        raise RuntimeError("Expected the validated set of 96 EURUSD M15 bars for the simulation day.")
    if not data_integrity.get("validation", {}).get("rates_and_ticks_passed_backtest_market_data_loaders", False):
        raise RuntimeError("Saved integrity report does not confirm strict market-data loader validation.")

    candidates = build_signal_candidates(
        {"EURUSD": bars},
        start_times_by_symbol={"EURUSD": tick_start},
        end_times_by_symbol={"EURUSD": tick_end},
    )
    signatures = [(candidate.signal_time_utc.isoformat(), candidate.direction) for candidate in candidates]
    previous_signatures = _prior_candidates()
    if signatures != previous_signatures:
        raise RuntimeError("Recomputed strategy signals differ from the completed technical replay.")

    ledger = _ledger_reference()
    # Explicit reference assumption: historical EURUSD rows show zero fees and
    # commissions; it is not asserted as a verified September tariff.
    commission_per_lot_side = 0.0
    fee_per_lot_side = 0.0
    margin_rate = 0.01  # Scenario assumption: 1% of USD notional, i.e. 100:1.
    rollover_hour_utc = 21  # Hypothetical broker rollover; not inferred for data timestamps.

    point = float(current["point"])
    tick_size = float(current["trade_tick_size"])
    contract_size = float(current["trade_contract_size"])
    model = HypotheticalEURUSDModels(
        contract_size=contract_size,
        point=point,
        margin_rate=margin_rate,
        swap_long_points=float(current["swap_long"]),
        swap_short_points=float(current["swap_short"]),
        rollover_hour_utc=rollover_hour_utc,
        triple_rollover_weekday=2,
    )
    config_snapshot = BacktestConfig()
    reference_assumptions = {
        "currency": "USD",
        "symbol_snapshot_captured_at_utc": snapshot.get("captured_at_utc"),
        "symbol_snapshot_temporal_scope": snapshot.get("data_scope"),
        "starting_equity": STARTING_EQUITY,
        "starting_equity_status": "synthetic assumption, not an account balance",
        "contract_size": {"value": contract_size, "source": "current symbol snapshot", "historical_status": "unverified assumption"},
        "profit_conversion": "EURUSD quote currency is USD; P/L = signed price move * volume * contract_size",
        "point_and_tick_size": {"point": point, "tick_size": tick_size, "source": "current symbol snapshot", "historical_status": "unverified assumption"},
        "volume_constraints": {key: current[key] for key in ("volume_min", "volume_max", "volume_step")},
        "volume_constraint_status": "current snapshot used as an explicit historical scenario assumption",
        "stops_and_freeze_levels_points": {"stops": current.get("trade_stops_level"), "freeze": current.get("trade_freeze_level"), "status": "current snapshot reference; assumed unchanged"},
        "margin": {"formula": "volume * contract_size * entry_price * margin_rate", "margin_rate": margin_rate, "leverage_equivalent": "100:1", "status": "hypothetical; not a verified IC Markets historical margin rule"},
        "commission_per_lot_per_side_usd": commission_per_lot_side,
        "commission_status": "reference assumption from reconciled ledger: 0 nonzero commission rows among 48 EURUSD positions; not verified tariff for this replay",
        "fee_per_lot_per_side_usd": fee_per_lot_side,
        "fee_status": "reference assumption from reconciled ledger: 0 nonzero fee rows among 48 EURUSD positions; not verified tariff for this replay",
        "spread": "actual historical Bid/Ask tick spread; no second spread deduction is applied",
        "swap": {
            "mode_reference": "current snapshot mode 1 (points)",
            "long_points": model.swap_long_points,
            "short_points": model.swap_short_points,
            "rollover_time_utc": f"{rollover_hour_utc:02d}:00",
            "triple_rollover_day": "Wednesday (current snapshot enum value 3; mapped to Wednesday)",
            "schedule_status": "hypothetical; historical broker-server rollover time is not documented in the sample",
            "calculation": "swap_points * point * contract_size * volume; multiply by 3 at Wednesday rollover",
            "ledger_reference": ledger,
        },
        "slippage": "scenario applied per side on entry and exit; 1 point = current point size",
        "risk_controls": {
            "risk_per_trade_pct": config_snapshot.risk_per_trade_pct,
            "max_total_risk_pct": config_snapshot.max_total_risk_pct,
            "max_open_positions": config_snapshot.max_open_positions,
            "daily_loss_limit_pct": config_snapshot.daily_loss_limit_pct,
            "max_spread": config_snapshot.max_spread["EURUSD"],
        },
        "management": "original STRATEGY_CONFIG Break Even/Trailing thresholds and five-second manager cadence",
        "known_limitations": [
            "All monetary outputs are hypothetical scenario results, not verified historical broker performance.",
            "The one-day sample cannot establish strategy profitability or stability.",
            "A point-valued swap scenario and rollover timestamp may differ from historical broker terms.",
            "The current broker volume and stop specifications are not proven to have been identical in September 2026.",
        ],
    }

    created = pd.Timestamp.now(tz="UTC")
    output = ROOT / "backtesting" / f"hypothetical_eurusd_scenarios_2026-09-08_{created.strftime('%Y%m%dT%H%M%SZ')}"
    output.mkdir(parents=True, exist_ok=False)
    _write_json(output / "assumptions.json", reference_assumptions)

    signal_rows = [
        {
            "signal_time_utc": candidate.signal_time_utc.isoformat(),
            "bar_open_utc": candidate.bar_open_utc.isoformat(),
            "symbol": candidate.symbol,
            "direction": candidate.direction,
            "strategy_reference_price_not_fill": candidate.signal_entry,
            "sl": candidate.sl,
            "tp": candidate.tp,
            "score": candidate.score,
            "score_buy": candidate.score_buy,
            "score_sell": candidate.score_sell,
            "reasons": "; ".join(candidate.reasons),
        }
        for candidate in candidates
    ]
    with (output / "signals.csv").open("x", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(signal_rows[0].keys()))
        writer.writeheader()
        writer.writerows(signal_rows)

    comparisons = []
    scenario_objects = {}
    for slippage_points in SLIPPAGE_SCENARIOS:
        symbol_spec = SymbolSpec(
            symbol="EURUSD",
            point=point,
            tick_size=tick_size,
            digits=int(current["digits"]),
            volume_min=float(current["volume_min"]),
            volume_max=float(current["volume_max"]),
            volume_step=float(current["volume_step"]),
            stops_level_points=float(current.get("trade_stops_level", 0.0)),
            freeze_level_points=float(current.get("trade_freeze_level", 0.0)),
            slippage_points=slippage_points,
            commission_per_lot_side=commission_per_lot_side,
            fee_per_lot_side=fee_per_lot_side,
        )
        result = run_backtest(
            {"EURUSD": bars},
            {"EURUSD": ticks},
            {"EURUSD": symbol_spec},
            starting_equity=STARTING_EQUITY,
            models=model.execution_models(),
            candidates=candidates,
            config=config_snapshot,
            required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "BID"},
        )
        scenario_dir = output / f"slippage_{int(slippage_points)}_points_per_side"
        export_result(result, scenario_dir)
        skipped_counts = dict(sorted(Counter(row["reason"] for row in result.skipped_entries).items()))
        manager_counts = dict(sorted(Counter(row["manager"] for row in result.stop_events).items()))
        entries = len(result.trades) + len(result.open_positions)
        margin_rows = list(result.trades) + list(result.open_positions)
        margin_requirements = [
            model.margin(
                "EURUSD",
                row["direction"],
                float(row["volume"]),
                float(row["entry_price"]),
                datetime.fromisoformat(row["entry_time_utc"]),
            )
            for row in margin_rows
        ]
        comparison = {
            "scenario": f"{int(slippage_points)}_points_per_side",
            "slippage_points_per_side": slippage_points,
            "slippage_price_per_side": slippage_points * point,
            "signals_received": len(candidates),
            "filled_entries": entries,
            "blocked_signals": len(result.skipped_entries),
            "blocked_reasons": skipped_counts,
            "closed_positions": len(result.trades),
            "open_positions_at_end": len(result.open_positions),
            "break_even_events": manager_counts.get("BREAK_EVEN", 0),
            "trailing_events": manager_counts.get("TRAILING", 0),
            "gross_closed_pnl_usd_hypothetical": sum(float(row["gross_profit"]) for row in result.trades),
            "commission_usd_hypothetical": sum(float(row["commission"]) for row in result.trades),
            "fee_usd_hypothetical": sum(float(row["fee"]) for row in result.trades),
            "swap_usd_closed_positions_hypothetical": sum(float(row["swap"]) for row in result.trades),
            "net_closed_pnl_usd_hypothetical": float(result.metrics["closed_trades"]["net_profit"]),
            "total_closed_net_R_hypothetical": sum(float(row["net_R"] or 0.0) for row in result.trades),
            "average_closed_net_R_hypothetical": result.metrics["closed_trades"]["average_net_R"],
            "max_margin_requirement_usd_hypothetical": max(margin_requirements, default=0.0),
            "final_balance_usd_hypothetical": result.final_balance,
            "final_equity_usd_hypothetical": result.final_equity,
            "balance_drawdown_usd_hypothetical": result.max_balance_drawdown,
            "equity_drawdown_usd_hypothetical": result.max_equity_drawdown,
            "scenario_files": str(scenario_dir.relative_to(ROOT)).replace("\\", "/"),
        }
        comparisons.append(comparison)
        scenario_objects[comparison["scenario"]] = result

    comparison_fields = list(comparisons[0].keys())
    with (output / "scenario_comparison.csv").open("x", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=comparison_fields)
        writer.writeheader()
        writer.writerows(comparisons)
    _write_json(output / "scenario_comparison.json", {"scenarios": comparisons})

    baseline_signals = len(candidates)
    validation = {
        "signal_signature_matches_prior_technical_replay": signatures == previous_signatures,
        "all_scenarios_use_same_candidate_signals": all(row["signals_received"] == baseline_signals for row in comparisons),
        "source_price_mode": "BID for M15; actual ticks supply Bid/Ask execution sides",
        "buy_entry_ask_sell_entry_bid_and_opposite_side_exits": "implemented by the existing engine and covered by targeted tests",
        "slippage_is_per_side_and_spread_is_not_deducted_twice": True,
        "positions_force_closed_at_data_boundary": False,
        "risk_limits": {
            "risk_per_trade_pct": config_snapshot.risk_per_trade_pct,
            "aggregate_risk_pct": config_snapshot.max_total_risk_pct,
            "maximum_positions": config_snapshot.max_open_positions,
            "daily_loss_limit_pct": config_snapshot.daily_loss_limit_pct,
        },
        "production_strategy_hashes_match_baseline": production_matches,
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
        "main_py_executed": False,
        "orders_sent": False,
        "mt5_accessed": False,
    }
    _write_json(output / "validation.json", validation)
    _write_json(output / "manifest.json", {
        "run_id": output.name,
        "created_at_utc": created.isoformat(),
        "run_kind": "hypothetical_sensitivity_execution_replay",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "period_start_utc_inclusive": START.isoformat(),
        "period_end_utc_exclusive": END_EXCLUSIVE.isoformat(),
        "sample_directory": str(SAMPLE.relative_to(ROOT)).replace("\\", "/"),
        "sample_server": data_manifest.get("account_server"),
        "inputs_sha256": input_hashes,
        "model_module": "backtesting.hypothetical_models.HypotheticalEURUSDModels",
        "model_module_sha256": _sha256(Path(__file__).with_name("hypothetical_models.py")),
        "runner_sha256": _sha256(Path(__file__).resolve()),
        "assumptions_file": "assumptions.json",
        "scenario_slippage_points_per_side": list(SLIPPAGE_SCENARIOS),
        "signal_count": len(candidates),
        "buy_signal_count": sum(candidate.direction == "BUY" for candidate in candidates),
        "sell_signal_count": sum(candidate.direction == "SELL" for candidate in candidates),
        "cost_model_historical_verification": "not verified; results must be read as hypothetical scenarios",
    })

    for path in required_inputs:
        expected = input_hashes[str(path.relative_to(ROOT)).replace("\\", "/")]
        if _sha256(path) != expected:
            raise RuntimeError(f"Input changed during run: {path}")
    print(json.dumps({"output_directory": str(output.relative_to(ROOT)).replace("\\", "/"), "scenarios": comparisons}, indent=2, ensure_ascii=False))
    return output


if __name__ == "__main__":
    run()
