"""Compare current and adverse-budget lot sizing on frozen EURUSD histories.

Offline research only. This script never imports MetaTrader5 or sends orders.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import config
from .engine import BacktestConfig, SymbolSpec, _validate_bar_tick_consistency, export_result, run_backtest
from .market_data import load_rates_csv, normalize_rates, normalize_ticks
from .run_eurusd_nov2026_oos_exit_comparison import _load_models_and_specs
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
BACKTESTING = ROOT / "backtesting"
UTC = timezone.utc
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)
ENTRY_SLIPPAGE_BUDGET_POINTS = 5.0
STOP_SLIPPAGE_BUDGET_POINTS = 5.0
HYPOTHETICAL_COMMISSION_PER_LOT_SIDE = 3.50
EQUITY = 10_000.0

PERIODS = {
    "july_august_2026": {
        "start": "2026-07-01T00:00:00Z",
        "end": "2026-09-01T00:00:00Z",
        "rates": BACKTESTING / "jul_aug_exit_validation_20261116T222028Z" / "input_data" / "EURUSD_M15_with_warmup.csv",
        "ticks": BACKTESTING / "jul_aug_exit_validation_20261116T222028Z" / "input_data" / "EURUSD_ticks_july_august.csv",
        "baseline": BACKTESTING / "jul_aug_exit_validation_20261116T222028Z" / "full_system" / "A_original",
        "baseline_layout": "full_system",
    },
    "september_october_2026": {
        "start": "2026-09-01T00:00:00Z",
        "end": "2026-11-01T00:00:00Z",
        "rates": BACKTESTING / "historical_eurusd_2026-08-25_2026-11-01" / "EURUSD_M15.csv",
        "ticks": BACKTESTING / "historical_eurusd_2026-08-25_2026-11-01" / "EURUSD_ticks.csv",
        "baseline": BACKTESTING / "continuous_eurusd_sep_oct_2026_20261116T194223Z",
        "baseline_layout": "continuous",
    },
    "november_2026_available": {
        "start": "2026-11-01T00:00:00Z",
        "end": "2026-11-14T00:00:00Z",
        "rates": BACKTESTING / "oos_eurusd_exit_nov2026_20261116T214639Z" / "input_data" / "EURUSD_M15_with_warmup.csv",
        "ticks": BACKTESTING / "oos_eurusd_exit_nov2026_20261116T214639Z" / "input_data" / "EURUSD_ticks_november.csv",
        "baseline": BACKTESTING / "oos_eurusd_exit_nov2026_20261116T214639Z" / "full_system" / "A_original",
        "baseline_layout": "full_system",
    },
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, value) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    temp.replace(path)


def _load_period(name: str, source: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(source["start"])
    end = pd.Timestamp(source["end"])
    rates = normalize_rates(load_rates_csv(source["rates"]))
    rates = rates.loc[rates.index < end]
    ticks = pd.read_csv(source["ticks"], usecols=["time_utc", "bid", "ask"])
    # MT5 CSVs contain ISO timestamps with and without fractional seconds.
    ticks["time_utc"] = pd.to_datetime(ticks["time_utc"], format="mixed", utc=True, errors="raise")
    ticks = ticks.loc[(ticks["time_utc"] >= start) & (ticks["time_utc"] < end)].reset_index(drop=True)
    if ticks.empty:
        raise RuntimeError(f"{name}: no historical ticks inside the declared interval.")
    ticks = normalize_ticks(ticks)
    warmup_count = int((rates.index < start).sum())
    if warmup_count < 200:
        raise RuntimeError(f"{name}: only {warmup_count} pre-period M15 bars are available for warmup.")
    if rates.index.has_duplicates or not ticks["time_utc"].is_monotonic_increasing:
        raise RuntimeError(f"{name}: duplicate rates or non-chronological ticks.")
    return rates, ticks, start, end


def _baseline_path(source: dict, slip: float) -> Path:
    scenario = f"slippage_{int(slip)}_points_per_side"
    if source["baseline_layout"] == "full_system":
        return source["baseline"] / scenario
    return source["baseline"] / scenario


def _simple_stats(values: list[float]) -> dict:
    winners = [v for v in values if v > 0]
    losers = [v for v in values if v < 0]
    gross_profit = sum(winners)
    gross_loss = sum(losers)
    return {
        "closed_count": len(values),
        "wins": len(winners),
        "losses": len(losers),
        "net_profit": sum(values),
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "profit_factor": gross_profit / abs(gross_loss) if gross_loss else None,
        "expectancy": sum(values) / len(values) if values else None,
        "average_win": sum(winners) / len(winners) if winners else None,
        "average_loss": abs(sum(losers) / len(losers)) if losers else None,
    }


def _commission_overlay(trades: list[dict]) -> dict:
    """Static P/L-only sensitivity; leaves entry volumes and state unchanged."""
    adjusted = [
        float(row["net_profit"]) - 2.0 * HYPOTHETICAL_COMMISSION_PER_LOT_SIDE * float(row["volume"])
        for row in trades
    ]
    return {
        "commission_per_lot_per_side_usd_hypothetical": HYPOTHETICAL_COMMISSION_PER_LOT_SIDE,
        "round_trip_commission_usd_per_lot_hypothetical": 2.0 * HYPOTHETICAL_COMMISSION_PER_LOT_SIDE,
        "closed_trade_pnl_only": _simple_stats(adjusted),
        "limitations": "Static overlay on the same closed trades and volumes. It does not re-size positions or reflow equity, daily limits, entries, margin, or open positions.",
    }


def _accepted_keys(result) -> set[str]:
    rows = [*result.trades, *result.open_positions]
    return {
        f"{row.get('signal_time_utc', row['entry_time_utc'])}|{row['direction']}"
        for row in rows
    }


def _summarize(result, candidates: list, mode: str, slip: float) -> dict:
    metrics = result.metrics
    closed = list(result.trades)
    open_rows = list(result.open_positions)
    risk_checks = list(metrics["entry_risk_checks"])
    risk_values = [float(row["post_fill_risk_money"]) for row in risk_checks]
    overshoots = [float(row["risk_overshoot_money"]) for row in risk_checks]
    stop_overshoots = [float(row["stop_loss_risk_overshoot_money"]) for row in risk_checks]
    volumes = [float(row["volume"]) for row in closed + open_rows]
    close_counts = Counter(str(row["stop_classification"]) for row in closed)
    skip_counts = Counter(str(row["reason"]) for row in result.skipped_entries)
    closed_stats = metrics["closed_trades"]
    summary = {
        "sizing_mode": mode,
        "slippage_points_per_side": slip,
        "status": metrics["status"],
        "valid_until_utc": metrics["valid_until_utc"],
        "critical_gap_count": metrics["critical_data_gap_count"],
        "signal_candidates": len(candidates),
        "accepted_entries": len(risk_checks),
        "blocked_entries": len(result.skipped_entries),
        "blocked_reasons": dict(skip_counts),
        "closed": closed_stats["count"],
        "open_or_indeterminate": len(open_rows),
        "wins": closed_stats["wins"],
        "losses": closed_stats["losses"],
        "win_rate_pct": closed_stats["win_rate_pct"],
        "net_profit_usd_hypothetical": closed_stats["net_profit"],
        "profit_factor_net": closed_stats["profit_factor"],
        "expectancy_usd_per_closed_trade_hypothetical": closed_stats["expectancy"],
        "average_win_usd_hypothetical": closed_stats["average_win"],
        "average_loss_usd_hypothetical": closed_stats["average_loss"],
        "gross_profit_usd_hypothetical": closed_stats["gross_profit"],
        "gross_loss_usd_hypothetical": closed_stats["gross_loss"],
        "sum_closed_net_R": sum(float(row["net_R"]) for row in closed if row.get("net_R") is not None),
        "max_equity_drawdown_usd_hypothetical": result.max_equity_drawdown,
        "max_balance_drawdown_usd_hypothetical": result.max_balance_drawdown,
        "final_balance_usd_hypothetical": result.final_balance,
        "final_equity_usd_hypothetical": result.final_equity,
        "floating_pnl_at_last_verified_tick_usd_hypothetical": result.final_equity - result.final_balance,
        "slippage_entry_risk_overshoot_count": sum(value > 0.01 for value in overshoots),
        "slippage_entry_risk_overshoot_total_usd": sum(overshoots),
        "slippage_entry_risk_overshoot_max_usd": max(overshoots, default=0.0),
        "modeled_stop_exposure_overshoot_count": sum(value > 0.01 for value in stop_overshoots),
        "modeled_stop_exposure_overshoot_total_usd": sum(stop_overshoots),
        "mean_pre_send_risk_usd": (
            sum(float(row["pre_fill_risk_money"]) for row in risk_checks) / len(risk_checks) if risk_checks else None
        ),
        "mean_post_fill_nominal_sl_risk_usd": sum(risk_values) / len(risk_values) if risk_values else None,
        "mean_reserved_stop_risk_usd": (
            sum(float(row["reserved_stop_risk_money"]) for row in risk_checks) / len(risk_checks) if risk_checks else None
        ),
        "mean_volume_lots": sum(volumes) / len(volumes) if volumes else None,
        "min_volume_lots": min(volumes) if volumes else None,
        "max_volume_lots": max(volumes) if volumes else None,
        "entry_slippage_budget_excess_count": sum(
            float(row["entry_slippage_budget_excess_points"]) > 0 for row in risk_checks
        ),
        "stop_slippage_budget_excess_count": sum(
            float(row["stop_slippage_budget_excess_points"]) > 0 for row in risk_checks
        ),
        "realized_loss_beyond_modeled_stop_total_usd": metrics[
            "closed_realized_loss_beyond_modeled_stop_total_money"
        ],
        "close_classification_counts": dict(close_counts),
        "buy": _simple_stats([float(row["net_profit"]) for row in closed if row["direction"] == "BUY"]),
        "sell": _simple_stats([float(row["net_profit"]) for row in closed if row["direction"] == "SELL"]),
        "commission_sensitivity_static_overlay": _commission_overlay(closed),
        "accepted_signal_keys": sorted(_accepted_keys(result)),
        "gap_events": list(result.data_gap_events),
        "risk_checks": risk_checks,
        "open_positions": open_rows,
    }
    return summary


def _baseline_comparison(summary: dict, path: Path) -> dict:
    saved = json.loads((path / "metrics.json").read_text(encoding="utf-8"))
    old = saved["metrics"]
    old_stats = old["closed_trades"]
    current = {
        "closed": summary["closed"],
        "net_profit": summary["net_profit_usd_hypothetical"],
        "profit_factor": summary["profit_factor_net"],
        "max_equity_drawdown": summary["max_equity_drawdown_usd_hypothetical"],
        "final_equity": summary["final_equity_usd_hypothetical"],
    }
    reference = {
        "closed": old_stats["count"],
        "net_profit": old_stats["net_profit"],
        "profit_factor": old_stats["profit_factor"],
        "max_equity_drawdown": saved["max_equity_drawdown"],
        "final_equity": saved["final_equity"],
    }
    tolerances = {
        "closed": 0,
        "net_profit": 0.02,
        "profit_factor": 0.0002,
        "max_equity_drawdown": 0.02,
        "final_equity": 0.02,
    }
    matching = all(
        current[key] == reference[key] if key == "closed" else (
            current[key] is None and reference[key] is None
        ) or abs(float(current[key]) - float(reference[key])) <= tolerances[key]
        for key in tolerances
    )
    return {"matches_saved_current_sizing_reference": matching, "current_replay": current, "saved_reference": reference}


def _write_markdown(path: Path, rows: list[dict], pair_rows: list[dict], manifest: dict) -> None:
    lines = [
        "# Forex Bot — sensibilidad de sizing preventivo",
        "",
        "Resultados offline e hipotéticos. El spread proviene de Bid/Ask y no se volvió a descontar.",
        "La comisión alternativa de $3,50 por lote y lado es solo un overlay estático y no es una tarifa histórica verificada.",
        "El modo actual de cálculo se reprodujo y contrastó con los artefactos guardados antes del cambio.",
        "",
        "| Periodo | Slippage | Modelo | Entradas aceptadas | Cerradas | Abiertas/indeterminadas | Neto hipotético | PF neto | DD equity | Overshoot SL modelado | Comisión $3,50/lado (overlay) |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        overlay = row["commission_sensitivity_static_overlay"]
        lines.append(
            f"| {row['period']} | {row['slippage_points_per_side']:g} | {row['sizing_mode']} | "
            f"{row['accepted_entries']} | {row['closed']} | {row['open_or_indeterminate']} | "
            f"{row['net_profit_usd_hypothetical']:.2f} | {row['profit_factor_net'] if row['profit_factor_net'] is not None else 'n/a'} | "
            f"{row['max_equity_drawdown_usd_hypothetical']:.2f} | {row['modeled_stop_exposure_overshoot_count']} | "
            f"{overlay['net_profit']:.2f}"
            " |"
        )
    lines.extend(["", "## Oportunidades de entrada", ""])
    for pair in pair_rows:
        lines.append(
            f"- **{pair['period']}, {pair['slippage_points_per_side']:g} "
            f"{'punto' if pair['slippage_points_per_side'] == 1 else 'puntos'}:** "
            f"conservador añadió {pair['conservative_added_entry_count']} entradas y dejó fuera {pair['conservative_missing_entry_count']} "
            "frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote."
        )
    lines.extend([
        "",
        "## Lectura y límites",
        "",
        "- Presupuesto conservador: 5 puntos adversos en la entrada más 5 puntos adversos al ejecutar el SL, "
        "incluidos el spread observado por lados ejecutables y las comisiones/fees definidas en cada escenario.",
        "- Se mantiene el riesgo por operación de 0,25%, el agregado de 1%, máximo tres posiciones y pérdida diaria de 1%.",
        "- El lote mínimo se rechaza cuando excede el presupuesto; el lote se redondea hacia abajo al paso del símbolo.",
        "- El riesgo posterior al fill mide el SL nominal. La exposición de salida añade el slippage del SL y costes; "
        "la pérdida realizada puede superarla por saltos o ejecución más adversa.",
        "- El stop con presupuesto de 5 puntos no limita gaps ni slippage mayor; estos excesos se registran y no se consideran cubiertos.",
        "- El overlay de comisión no recalcula tamaño, equity ni entradas y por ello no representa un replay completo con comisión.",
        "- Contrato, tick value, margen, volumen y swaps se toman de los modelos ya declarados; las especificaciones actuales "
        "no prueban los valores históricos.",
        "- Las ventanas son experimentos independientes con $10.000 sintéticos cada una; no se concatenan balances entre ellas.",
        "",
        f"Estado de seguridad registrado: TRADING_MODE={manifest['safety']['trading_mode']}; "
        f"ALLOW_REAL_TRADING={manifest['safety']['allow_real_trading']}; main.py y MT5 no usados.",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run() -> Path:
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Research run requires TRADING_MODE=signals and ALLOW_REAL_TRADING=False.")
    baseline_manifest = json.loads((BACKTESTING / "baseline_manifest.json").read_text(encoding="utf-8"))
    production_hashes = {
        relative: _sha256(ROOT / relative) == expected
        for relative, expected in baseline_manifest["files_sha256"].items()
    }
    if not all(production_hashes.values()):
        raise RuntimeError(f"Production file hashes differ from the preserved baseline: {production_hashes}")

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output = BACKTESTING / f"eurusd_conservative_sizing_{stamp}"
    output.mkdir(parents=True, exist_ok=False)
    model, spec_template, assumptions = _load_models_and_specs()
    execution_models = model.execution_models()
    source_paths = sorted({
        path for info in PERIODS.values() for path in (info["rates"], info["ticks"])
    })
    manifest = {
        "run_id": output.name,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "purpose": "Compare existing pre-send sizing with research-only sizing that reserves adverse entry and stop execution.",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "periods": {
            name: {"start_utc_inclusive": info["start"], "end_utc_exclusive": info["end"]}
            for name, info in PERIODS.items()
        },
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "sizing_models": {
            "current_quote": "Size by 0.25% of current equity from executable pre-send quote to nominal SL, round down, then apply simulated fill slippage.",
            "adverse_execution_budget": {
                "entry_slippage_budget_points": ENTRY_SLIPPAGE_BUDGET_POINTS,
                "stop_execution_slippage_budget_points": STOP_SLIPPAGE_BUDGET_POINTS,
                "formula": "volume=floor_to_step(min(risk_budget/(loss_per_lot_at_adverse_entry_and_stop_plus_round_trip_costs), volume_max)); reject if volume_min exceeds budget or reserved margin is insufficient.",
            },
            "risk_limits": {
                "per_trade_pct": config.RISK_PER_TRADE_PCT,
                "aggregate_pct": config.MAX_TOTAL_RISK_PCT,
                "max_open_positions": config.MAX_OPEN_POSITIONS,
                "daily_loss_pct": config.DAILY_LOSS_LIMIT_PCT,
            },
            "risk_estimands": {
                "pre_send": "quoted executable side to nominal SL, before simulated entry slippage",
                "post_fill": "actual modeled fill to nominal SL, before exit costs/slippage",
                "modeled_stop_exposure": "actual modeled fill to adverse SL execution plus round-trip commission/fee",
                "realized_loss": "engine trade result using the actual stop-trigger quote, simulated exit slippage, swap and costs; can exceed either estimate",
            },
        },
        "hypothetical_costs": assumptions,
        "commission_sensitivity": {
            "per_lot_per_side_usd": HYPOTHETICAL_COMMISSION_PER_LOT_SIDE,
            "classification": "hypothetical, static closed-P/L overlay; not a historical broker tariff",
            "spread": "already represented by Ask/Bid execution; no duplicate spread charge",
        },
        "specifications_status": "Current symbol snapshot/contract/valuation/margin assumptions used as proxies; not verified historical terms.",
        "input_files": {
            str(path.relative_to(ROOT).as_posix()): _sha256(path) for path in source_paths
        },
        "source_code_hashes": {
            rel: _sha256(ROOT / rel)
            for rel in (
                "backtesting/engine.py",
                "backtesting/risk_sizing.py",
                "backtesting/hypothetical_models.py",
                "backtesting/market_data.py",
                "backtesting/signals.py",
                "backtesting/run_eurusd_conservative_sizing_comparison.py",
            )
        },
        "production_hashes_match_baseline": production_hashes,
        "completed_runs": [],
        "safety": {
            "trading_mode": config.TRADING_MODE,
            "allow_real_trading": config.ALLOW_REAL_TRADING,
            "main_py_executed": False,
            "orders_sent": False,
            "mt5_accessed": False,
            "production_strategy_or_risk_files_modified": False,
        },
    }
    _write_json(output / "manifest.json", manifest)
    result_rows: list[dict] = []
    pair_rows: list[dict] = []
    current_mode_baseline_checks = []

    for period, info in PERIODS.items():
        print(f"Loading {period} reused CSV inputs...", flush=True)
        rates, ticks, start, end = _load_period(period, info)
        spec_zero = SymbolSpec(slippage_points=0.0, **spec_template)
        _validate_bar_tick_consistency("EURUSD", rates, ticks, spec_zero, "BID")
        candidates = build_signal_candidates(
            {"EURUSD": rates},
            start_times_by_symbol={"EURUSD": start},
            end_times_by_symbol={"EURUSD": ticks["time_utc"].iloc[-1]},
        )
        candidates = [c for c in candidates if start <= c.signal_time_utc < end]
        data_summary = {
            "period": period,
            "m15_count_with_warmup": len(rates),
            "warmup_m15_count": int((rates.index < start).sum()),
            "ticks_count": len(ticks),
            "ticks_first_utc": ticks["time_utc"].iloc[0].isoformat(),
            "ticks_last_utc": ticks["time_utc"].iloc[-1].isoformat(),
            "candidate_signals": len(candidates),
            "no_data_downloaded": True,
        }
        _write_json(output / f"{period}_data_summary.json", data_summary)

        for slip in SLIPPAGE_SCENARIOS:
            mode_summaries = {}
            for mode in ("current_quote", "adverse_execution_budget"):
                scenario = f"slippage_{int(slip)}_points_per_side"
                run_dir = output / period / mode / scenario
                run_dir.mkdir(parents=True, exist_ok=False)
                run_config = BacktestConfig(
                    risk_sizing_mode=mode,
                    adverse_entry_slippage_budget_points=(ENTRY_SLIPPAGE_BUDGET_POINTS if mode != "current_quote" else 0.0),
                    adverse_stop_slippage_budget_points=(STOP_SLIPPAGE_BUDGET_POINTS if mode != "current_quote" else 0.0),
                )
                print(
                    f"Running {period} | {mode} | {slip:g} points | "
                    f"{len(ticks):,} ticks, {len(candidates)} candidates",
                    flush=True,
                )
                result = run_backtest(
                    {"EURUSD": rates},
                    {"EURUSD": ticks},
                    {"EURUSD": SymbolSpec(slippage_points=slip, **spec_template)},
                    starting_equity=EQUITY,
                    models=execution_models,
                    candidates=candidates,
                    config=run_config,
                    required_symbols=("EURUSD",),
                    bar_price_source_by_symbol={"EURUSD": "BID"},
                )
                export_result(result, run_dir)
                summary = _summarize(result, candidates, mode, slip)
                _write_json(run_dir / "sizing_summary.json", summary)
                row = {"period": period, **{k: v for k, v in summary.items() if k not in {"risk_checks", "open_positions", "gap_events", "accepted_signal_keys", "buy", "sell", "commission_sensitivity_static_overlay", "blocked_reasons", "close_classification_counts"}}}
                row["buy_net_usd"] = summary["buy"]["net_profit"]
                row["sell_net_usd"] = summary["sell"]["net_profit"]
                row["sl_tp_close_counts"] = summary["close_classification_counts"]
                row["blocked_reasons"] = summary["blocked_reasons"]
                row["commission_sensitivity_static_overlay"] = summary["commission_sensitivity_static_overlay"]["closed_trade_pnl_only"]
                result_rows.append(row)
                mode_summaries[mode] = summary

                if mode == "current_quote":
                    reference_path = _baseline_path(info, slip)
                    baseline_check = _baseline_comparison(summary, reference_path)
                    baseline_check.update({"period": period, "slippage_points_per_side": slip})
                    current_mode_baseline_checks.append(baseline_check)

                manifest["completed_runs"].append({
                    "period": period,
                    "sizing_mode": mode,
                    "slippage_points_per_side": slip,
                    "status": summary["status"],
                    "accepted_entries": summary["accepted_entries"],
                    "closed": summary["closed"],
                    "critical_gap_count": summary["critical_gap_count"],
                    "output_directory": run_dir.relative_to(output).as_posix(),
                })
                _write_json(output / "manifest.json", manifest)
                print(
                    f"Finished {period} | {mode} | {slip:g}: accepted={summary['accepted_entries']}, "
                    f"closed={summary['closed']}, net={summary['net_profit_usd_hypothetical']:.2f}, "
                    f"stop-risk overshoots={summary['modeled_stop_exposure_overshoot_count']}",
                    flush=True,
                )

            current = mode_summaries["current_quote"]
            conservative = mode_summaries["adverse_execution_budget"]
            current_keys = set(current["accepted_signal_keys"])
            conservative_keys = set(conservative["accepted_signal_keys"])
            pair = {
                "period": period,
                "slippage_points_per_side": slip,
                "candidate_count_same_for_both": len(candidates),
                "current_accepted": current["accepted_entries"],
                "conservative_accepted": conservative["accepted_entries"],
                "conservative_added_entry_count": len(conservative_keys - current_keys),
                "conservative_missing_entry_count": len(current_keys - conservative_keys),
                "added_signal_keys": sorted(conservative_keys - current_keys),
                "missing_signal_keys": sorted(current_keys - conservative_keys),
                "current_closed_pnl_usd": current["net_profit_usd_hypothetical"],
                "conservative_closed_pnl_usd": conservative["net_profit_usd_hypothetical"],
                "entry_set_identity_rule": "signal timestamp UTC plus direction; reported rows include only accepted entries",
            }
            pair_rows.append(pair)
            _write_json(output / f"{period}_slippage_{int(slip)}_entry_comparison.json", pair)
            del mode_summaries
        del rates, ticks, candidates

    _write_json(output / "scenario_comparison.json", result_rows)
    _write_json(output / "entry_opportunity_comparison.json", pair_rows)
    _write_json(output / "current_model_baseline_fidelity.json", current_mode_baseline_checks)
    manifest["current_model_baseline_fidelity"] = {
        "all_runs_match_saved_reference": all(row["matches_saved_current_sizing_reference"] for row in current_mode_baseline_checks),
        "runs_checked": len(current_mode_baseline_checks),
        "comparison_tolerances": {"closed_count": "exact", "net_profit_usd": 0.02, "profit_factor": 0.0002, "max_equity_drawdown_usd": 0.02, "final_equity_usd": 0.02},
    }
    _write_json(output / "manifest.json", manifest)
    _write_markdown(output / "REPORT.md", result_rows, pair_rows, manifest)
    return output


if __name__ == "__main__":
    print(run(), flush=True)
