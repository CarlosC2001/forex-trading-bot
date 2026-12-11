"""Run September EURUSD baseline scenarios on locally collected MT5 data."""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import config
from .engine import BacktestConfig, SymbolSpec, export_result, run_backtest
from .hypothetical_models import HypotheticalEURUSDModels
from .market_data import load_rates_csv, load_ticks_csv
from .signals import build_signal_candidates


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backtesting" / "historical_eurusd_2026-08-25_2026-10-01"
SNAPSHOT = ROOT / "backtesting" / "current_symbol_specs_demo_2026-11-15.json"
LEDGER = ROOT / "broker_positions_analysis_2026-08-14_2026-09-30.csv"
CSV_TRADES = ROOT / "trades.csv"
BASELINE = ROOT / "backtesting" / "baseline_manifest.json"
PREVIOUS_REPLAY = ROOT / "backtesting" / "hypothetical_eurusd_scenarios_2026-09-08_20261116T034527Z"
START = pd.Timestamp("2026-09-01T00:00:00Z")
END = pd.Timestamp("2026-10-01T00:00:00Z")
EQUITY = 10_000.0
SLIPPAGE_SCENARIOS = (0.0, 1.0, 2.0, 5.0)
UTC = timezone.utc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def _iso_week(value: str | datetime | pd.Timestamp) -> str:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise ValueError("All report timestamps must be timezone-aware.")
    iso = stamp.tz_convert("UTC").isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _ledger_reference() -> dict:
    with LEDGER.open("r", newline="", encoding="utf-8-sig") as handle:
        rows = [row for row in csv.DictReader(handle) if row.get("symbol") == "EURUSD"]
    if not rows:
        raise RuntimeError("No EURUSD positions found in the reconciled broker ledger.")

    def values(field: str) -> list[float]:
        return [float(row.get(field) or 0.0) for row in rows]

    return {
        "source_file": LEDGER.name,
        "eurusd_position_count": len(rows),
        "commission_usd_sum": sum(values("commission_usd")),
        "commission_nonzero_positions": sum(value != 0 for value in values("commission_usd")),
        "fee_usd_sum": sum(values("fee_usd")),
        "fee_nonzero_positions": sum(value != 0 for value in values("fee_usd")),
        "swap_usd_sum": sum(values("swap_usd")),
        "swap_nonzero_positions": sum(value != 0 for value in values("swap_usd")),
        "swap_min_usd": min(values("swap_usd")),
        "swap_max_usd": max(values("swap_usd")),
        "commission_and_fee_status": "observed ledger reference only; not a guaranteed historical tariff",
    }


def _enrich_floating_excursions(
    trades: tuple[dict, ...],
    open_positions: tuple[dict, ...],
    ticks: pd.DataFrame,
    model: HypotheticalEURUSDModels,
    commission_per_lot_side: float,
    fee_per_lot_side: float,
) -> dict:
    """Measure pre-exit floating profit using only ticks inside each position."""
    time_index = pd.DatetimeIndex(ticks["time_utc"])
    outputs = {}
    for row, is_open in [(trade, False) for trade in trades] + [(position, True) for position in open_positions]:
        entry = pd.Timestamp(row["entry_time_utc"]).tz_convert("UTC")
        end_time = time_index[-1] if is_open else pd.Timestamp(row["exit_time_utc"]).tz_convert("UTC")
        left = int(time_index.searchsorted(entry, side="left"))
        right = int(time_index.searchsorted(end_time, side="right"))
        segment = ticks.iloc[left:right]
        if segment.empty or segment["time_utc"].iloc[0] != entry:
            raise RuntimeError(f"No entry tick at simulated position time {entry.isoformat()}.")
        direction = str(row["direction"])
        volume = float(row["volume"])
        entry_price = float(row["entry_price"])
        mark_column = "bid" if direction == "BUY" else "ask"
        marks = pd.to_numeric(segment[mark_column], errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(marks).all():
            raise RuntimeError("Non-finite Bid/Ask encountered while measuring open profit.")
        sign = 1.0 if direction == "BUY" else -1.0
        gross = (marks - entry_price) * sign * volume * model.contract_size
        entry_costs = (commission_per_lot_side + fee_per_lot_side) * volume
        floating = np.empty(len(segment), dtype=float)
        opened = entry.to_pydatetime()
        for index, at in enumerate(pd.DatetimeIndex(segment["time_utc"]).to_pydatetime()):
            floating[index] = gross[index] + model.swap("EURUSD", direction, volume, opened, at) - entry_costs
        peak_index = int(np.argmax(floating))
        peak = float(floating[peak_index])
        peak_time = pd.Timestamp(segment["time_utc"].iloc[peak_index]).isoformat()
        row["max_floating_net_profit_usd_hypothetical"] = peak
        row["max_floating_time_utc"] = peak_time
        row["positive_floating_profit_seen"] = peak > 0.01
        if is_open:
            row["floating_profit_giveback_usd_hypothetical"] = None
            row["closed_red_after_positive_float"] = None
            continue
        final_net = float(row["net_profit"])
        giveback = max(0.0, peak - final_net) if peak > 0.01 else 0.0
        row["floating_profit_giveback_usd_hypothetical"] = giveback
        row["gave_back_positive_float"] = peak > final_net + 0.01 and peak > 0.01
        row["closed_red_after_positive_float"] = peak > 0.01 and final_net < -0.01
        outputs[str(row["simulated_ticket"])] = {
            "max_floating_net_profit_usd_hypothetical": peak,
            "max_floating_time_utc": peak_time,
            "final_net_profit_usd_hypothetical": final_net,
            "floating_profit_giveback_usd_hypothetical": giveback,
            "gave_back_positive_float": row["gave_back_positive_float"],
            "closed_red_after_positive_float": row["closed_red_after_positive_float"],
        }
    closed_rows = list(trades)
    weeks = defaultdict(lambda: {"closed_trades": 0, "gave_back_positive_float": 0, "closed_red_after_positive_float": 0, "giveback_usd": 0.0})
    for row in closed_rows:
        week = _iso_week(row["exit_time_utc"])
        weeks[week]["closed_trades"] += 1
        weeks[week]["gave_back_positive_float"] += int(bool(row.get("gave_back_positive_float")))
        weeks[week]["closed_red_after_positive_float"] += int(bool(row.get("closed_red_after_positive_float")))
        weeks[week]["giveback_usd"] += float(row.get("floating_profit_giveback_usd_hypothetical") or 0.0)
    return {
        "closed_after_positive_float_count": sum(bool(row.get("closed_red_after_positive_float")) for row in closed_rows),
        "gave_back_some_positive_float_count": sum(bool(row.get("gave_back_positive_float")) for row in closed_rows),
        "total_profit_giveback_usd_hypothetical": sum(float(row.get("floating_profit_giveback_usd_hypothetical") or 0.0) for row in closed_rows),
        "by_close_iso_week_utc": dict(weeks),
        "per_position": outputs,
        "definition": "peak floating P/L uses executable Bid for BUY / Ask for SELL, includes entry commission/fee and modeled swap, and is compared with final net P/L",
    }


def _historical_comparison(candidates: list, scenario_summaries: list) -> dict:
    start = datetime(2026, 9, 1, tzinfo=UTC)
    end = datetime(2026, 10, 1, tzinfo=UTC)
    with LEDGER.open("r", newline="", encoding="utf-8-sig") as handle:
        ledger = list(csv.DictReader(handle))
    positions = []
    for row in ledger:
        if row.get("symbol") != "EURUSD":
            continue
        opened = datetime.fromisoformat(row["entry_time_utc"]).astimezone(UTC)
        closed = datetime.fromisoformat(row["exit_time_utc"]).astimezone(UTC) if row.get("exit_time_utc") else None
        if start <= opened < end:
            positions.append((row, opened, closed))
    fully_within = [item for item in positions if item[2] is not None and start <= item[2] < end]
    close_in_month = []
    for row in ledger:
        if row.get("symbol") == "EURUSD" and row.get("exit_time_utc"):
            closed = datetime.fromisoformat(row["exit_time_utc"]).astimezone(UTC)
            if start <= closed < end:
                close_in_month.append(row)

    def sums(rows, field):
        return sum(float(row.get(field) or 0.0) for row in rows)

    by_close_week = defaultdict(lambda: {"count": 0, "net_profit_usd": 0.0, "wins": 0, "losses": 0})
    for row in fully_within:
        record, _, closed = row
        week = _iso_week(closed)
        net = float(record.get("net_profit_usd") or 0.0)
        by_close_week[week]["count"] += 1
        by_close_week[week]["net_profit_usd"] += net
        by_close_week[week]["wins"] += int(net > 0)
        by_close_week[week]["losses"] += int(net < 0)

    magic_mixed = 0
    for row, _, _ in positions:
        try:
            magic = ast.literal_eval(row.get("magic_numbers") or "[]")
        except (ValueError, SyntaxError):
            magic = []
        if 0 in magic and any(value != 0 for value in magic):
            magic_mixed += 1

    historical = {
        "broker_ledger_source": LEDGER.name,
        "csv_source": CSV_TRADES.name,
        "unique_eurusd_positions_entered_in_september": len(positions),
        "entered_and_closed_in_september": len(fully_within),
        "eurusd_positions_closed_in_september_regardless_of_entry_date": len(close_in_month),
        "entry_direction_counts": dict(Counter(row[0]["direction"] for row in positions)),
        "entry_month_outcome_by_exit_reason": dict(Counter(row[0].get("exit_reason") or "unknown" for row in fully_within)),
        "entry_month_gross_profit_usd": sums([row[0] for row in fully_within], "gross_profit_usd"),
        "entry_month_commission_usd": sums([row[0] for row in fully_within], "commission_usd"),
        "entry_month_swap_usd": sums([row[0] for row in fully_within], "swap_usd"),
        "entry_month_fee_usd": sums([row[0] for row in fully_within], "fee_usd"),
        "entry_month_net_profit_usd": sums([row[0] for row in fully_within], "net_profit_usd"),
        "csv_match_counts": dict(Counter(row[0].get("csv_match") or "unknown" for row in positions)),
        "positions_with_mixed_zero_and_nonzero_magic": magic_mixed,
        "by_close_iso_week_utc": dict(by_close_week),
        "data_limitations": [
            "The broker ledger reconciles position results but does not preserve the complete historical strategy/configuration active at each entry.",
            "Two September EURUSD broker positions are marked as unmatched to trades.csv; the cause cannot be inferred from the ledger alone.",
            "Four September entry positions contain both zero and nonzero magic values, so broker positions are not a clean proxy for current bot behavior.",
            "The current replay uses the present strategy and assumed cost models; aggregate differences do not identify a cause by themselves.",
        ],
    }
    return {
        "historical_broker_reference": historical,
        "simulated_september_scenarios": scenario_summaries,
        "comparison_policy": "aggregate comparison only; no forced one-to-one trade matching and no parameter fitting",
        "historical_csv_timestamps": "not parsed for execution-time matching because trades.csv has naive timestamps; the reconciled UTC broker ledger is used",
    }


def _previous_replay_comparison(current_scenarios: list[dict]) -> dict:
    """Compare this run's Sep 8 subset with the preserved pre-sizing replay."""
    previous_summary_path = PREVIOUS_REPLAY / "scenario_comparison.json"
    if not previous_summary_path.is_file():
        raise FileNotFoundError(f"Preserved previous replay is missing: {previous_summary_path}")
    previous = json.loads(previous_summary_path.read_text(encoding="utf-8"))
    previous_by_slippage = {
        float(row["slippage_points_per_side"]): row
        for row in previous.get("scenarios", [])
    }
    comparisons = []
    for current in current_scenarios:
        slippage = float(current["slippage_points_per_side"])
        prior_summary = previous_by_slippage.get(slippage)
        if prior_summary is None:
            raise RuntimeError(f"Previous replay lacks the {slippage:g}-point scenario.")
        scenario_name = f"slippage_{int(slippage)}_points_per_side"
        prior_trades_path = PREVIOUS_REPLAY / scenario_name / "trades_simulated.csv"
        with prior_trades_path.open("r", newline="", encoding="utf-8-sig") as handle:
            prior_trades = [
                row for row in csv.DictReader(handle)
                if row.get("entry_time_utc", "").startswith("2026-09-08T")
            ]
        new_trades = current["september_8_trade_rows"]

        def summarize(rows: list[dict], *, prior: bool) -> dict:
            def amount(row: dict, key: str) -> float:
                return float(row.get(key) or 0.0)

            nets = [amount(row, "net_profit") for row in rows]
            return {
                "trade_count": len(rows),
                "wins": sum(value > 0 for value in nets),
                "losses": sum(value < 0 for value in nets),
                "net_profit_usd_hypothetical": sum(nets),
                "volume_sum_lots": sum(amount(row, "volume") for row in rows),
                "initial_risk_sum_usd_hypothetical": sum(amount(row, "initial_risk_money") for row in rows),
                "exit_reasons": dict(Counter(row.get("exit_reason", "unknown") for row in rows)),
                "source": "preserved previous replay output" if prior else "current replay; entries on 2026-09-08 UTC",
            }

        prior_stats = summarize(prior_trades, prior=True)
        current_stats = summarize(new_trades, prior=False)
        comparisons.append({
            "scenario": scenario_name,
            "previous_replay": prior_stats,
            "current_replay_september_8_subset": current_stats,
            "difference_current_minus_previous": {
                "trade_count": current_stats["trade_count"] - prior_stats["trade_count"],
                "net_profit_usd_hypothetical": (
                    current_stats["net_profit_usd_hypothetical"]
                    - prior_stats["net_profit_usd_hypothetical"]
                ),
                "volume_sum_lots": current_stats["volume_sum_lots"] - prior_stats["volume_sum_lots"],
                "initial_risk_sum_usd_hypothetical": (
                    current_stats["initial_risk_sum_usd_hypothetical"]
                    - prior_stats["initial_risk_sum_usd_hypothetical"]
                ),
            },
            "interpretation": "comparison only; prior files are immutable and no trade-level matching or parameter fitting is performed",
        })
    return {
        "preserved_previous_replay_directory": str(PREVIOUS_REPLAY.relative_to(ROOT)).replace("\\", "/"),
        "preserved_previous_comparison_sha256": _sha256(previous_summary_path),
        "comparisons": comparisons,
    }


def run() -> Path:
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration changed; expected signals mode and real trading disabled.")
    if not DATA.is_dir() or not SNAPSHOT.is_file() or not LEDGER.is_file() or not CSV_TRADES.is_file() or not BASELINE.is_file():
        raise FileNotFoundError("A required local input for the September baseline is missing.")

    data_manifest = json.loads((DATA / "market_data_manifest.json").read_text(encoding="utf-8"))
    data_validation = json.loads((DATA / "market_data_validation.json").read_text(encoding="utf-8"))
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if data_manifest.get("account_type") != "DEMO" or data_manifest.get("account_server") != "ICMarketsSC-Demo":
        raise RuntimeError("Combined dataset provenance is not ICMarketsSC-Demo DEMO.")
    if not data_validation.get("no_synthetic_bars_or_ticks"):
        raise RuntimeError("Dataset validation does not certify real, non-synthetic data.")
    if data_validation["ticks_per_m15_bar_coverage"]["missing_tick_bars"] or data_validation["ticks_per_m15_bar_coverage"]["ohlc_mismatches"]:
        raise RuntimeError("Tick/M15 consistency is not sufficient for an execution replay.")
    if not data_validation["warmup"]["all_required_indicators_valid_before_sep1"]:
        raise RuntimeError("Indicator warmup is insufficient before September 1.")
    production_files = tuple(baseline.get("files_sha256", {}).keys())
    production_matches = {
        name: _sha256(ROOT / name) == baseline["files_sha256"][name]
        for name in production_files
    }
    if not all(production_matches.values()):
        raise RuntimeError(f"Production files differ from the frozen baseline: {production_matches}")

    current = snapshot.get("symbols", {}).get("EURUSD", {})
    if current.get("status") != "captured":
        raise RuntimeError("Current EURUSD symbol snapshot is unavailable.")
    bars = load_rates_csv(DATA / "EURUSD_M15.csv")
    ticks = load_ticks_csv(DATA / "EURUSD_ticks.csv")
    ticks = ticks.loc[(ticks["time_utc"] >= START) & (ticks["time_utc"] < END)].reset_index(drop=True)
    if ticks.empty or ticks["time_utc"].min() < START or ticks["time_utc"].max() >= END:
        raise RuntimeError("No usable ticks in the requested half-open September period.")
    if len(bars.loc[(bars.index >= START) & (bars.index < END)]) != 2112:
        raise RuntimeError("Expected 2,112 EURUSD M15 bars in September; refusing an incomplete baseline.")

    candidates = build_signal_candidates(
        {"EURUSD": bars},
        start_times_by_symbol={"EURUSD": START},
        end_times_by_symbol={"EURUSD": ticks["time_utc"].max()},
    )
    print(json.dumps({
        "status": "baseline_started",
        "valid_signals": len(candidates),
        "m15_bars_september": int(((bars.index >= START) & (bars.index < END)).sum()),
        "ticks_september": len(ticks),
        "scenarios": list(SLIPPAGE_SCENARIOS),
    }), flush=True)
    signal_signature = [(item.signal_time_utc.isoformat(), item.direction) for item in candidates]
    current_model_specs = {
        "point": float(current["point"]),
        "tick_size": float(current["trade_tick_size"]),
        "contract_size": float(current["trade_contract_size"]),
        "digits": int(current["digits"]),
        "volume_min": float(current["volume_min"]),
        "volume_max": float(current["volume_max"]),
        "volume_step": float(current["volume_step"]),
        "stops_level_points": float(current.get("trade_stops_level", 0.0)),
        "freeze_level_points": float(current.get("trade_freeze_level", 0.0)),
    }
    ledger_reference = _ledger_reference()
    commission_per_lot_side = 0.0
    fee_per_lot_side = 0.0
    margin_rate = 0.01
    rollover_hour_utc = 21
    model = HypotheticalEURUSDModels(
        contract_size=current_model_specs["contract_size"],
        point=current_model_specs["point"],
        margin_rate=margin_rate,
        swap_long_points=float(current["swap_long"]),
        swap_short_points=float(current["swap_short"]),
        rollover_hour_utc=rollover_hour_utc,
        triple_rollover_weekday=2,
    )
    run_config = BacktestConfig()
    assumptions = {
        "classification": "hypothetical execution baseline; not verified historical profitability",
        "symbol": "EURUSD",
        "timeframe": "M15",
        "warmup_m15_range_utc": ["2026-08-25T00:00:00+00:00", "2026-09-01T00:00:00+00:00"],
        "simulation_range_utc_half_open": [START.isoformat(), END.isoformat()],
        "starting_equity_usd": EQUITY,
        "starting_equity_status": "synthetic assumption, not a broker account balance",
        "current_symbol_snapshot": current_model_specs,
        "current_symbol_snapshot_captured_at_utc": snapshot.get("captured_at_utc"),
        "current_symbol_specs_historical_status": "unverified for September 2026; explicitly used as scenario assumptions",
        "profit_model": "EURUSD USD quote account: signed price change * volume * contract size",
        "volume_sequence": [
            "select Ask for BUY or Bid for SELL before submission",
            "calculate and round down lot size from 0.25% risk budget at the pre-send quote",
            "apply adverse scenario slippage to the fill price",
            "measure and persist effective post-fill monetary risk and any overshoot",
        ],
        "margin_model": {"formula": "volume * contract_size * pre-send quote * margin_rate", "margin_rate": margin_rate, "leverage_equivalent": "100:1", "status": "hypothetical; not historical broker margin terms"},
        "commission_per_lot_per_side_usd": commission_per_lot_side,
        "commission_status": "zero-valued scenario assumption; reconciled EURUSD ledger reference has no nonzero commission rows, but historical tariff is not established",
        "fee_per_lot_per_side_usd": fee_per_lot_side,
        "fee_status": "zero-valued scenario assumption; reconciled EURUSD ledger reference has no nonzero fee rows, but historical tariff is not established",
        "swap_model": {
            "long_points_from_current_snapshot": model.swap_long_points,
            "short_points_from_current_snapshot": model.swap_short_points,
            "rollover_time_utc_assumption": f"{rollover_hour_utc:02d}:00",
            "triple_swap_weekday_assumption": "Wednesday",
            "historical_terms_status": "unknown; current symbol settings and assumed UTC rollover are not represented as verified historical costs",
        },
        "spread_model": "recorded historical Bid/Ask quotes determine executable sides; no additional spread deduction",
        "slippage_scenarios_points_per_side_on_entry_and_exit": list(SLIPPAGE_SCENARIOS),
        "risk_controls_from_current_config": {
            "risk_per_trade_pct": run_config.risk_per_trade_pct,
            "max_total_risk_pct": run_config.max_total_risk_pct,
            "max_open_positions": run_config.max_open_positions,
            "daily_loss_limit_pct": run_config.daily_loss_limit_pct,
            "max_spread_eurusd": run_config.max_spread["EURUSD"],
        },
        "position_management": "unchanged EURUSD Break Even/Trailing thresholds; five-second supervisor cadence",
        "reconciled_cost_reference": ledger_reference,
        "known_limitations": [
            "Current contract, margin, volume and swap specifications are not verified as the September historical values.",
            "Historical commission/fee tariffs and time-varying swap/rollover conditions are not complete.",
            "Slippage values are sensitivity scenarios, not measured historical fills.",
            "The broker's historical strategy/configuration may differ from the present production configuration.",
        ],
    }

    created = datetime.now(UTC)
    output = ROOT / "backtesting" / f"hypothetical_eurusd_september_baseline_{created.strftime('%Y%m%dT%H%M%SZ')}"
    partial = output.with_name(output.name + ".partial")
    partial.mkdir(parents=False, exist_ok=False)
    _write_json(partial / "assumptions.json", assumptions)

    signal_fields = [
        "signal_time_utc", "bar_open_utc", "direction", "strategy_reference_price_not_fill",
        "sl", "tp", "score", "score_buy", "score_sell", "reasons",
    ]
    with (partial / "signals.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=signal_fields)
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

    comparisons = []
    weekly_rows = []
    floating_by_scenario = {}
    for slippage_points in SLIPPAGE_SCENARIOS:
        spec = SymbolSpec(
            symbol="EURUSD",
            point=current_model_specs["point"],
            tick_size=current_model_specs["tick_size"],
            digits=current_model_specs["digits"],
            volume_min=current_model_specs["volume_min"],
            volume_max=current_model_specs["volume_max"],
            volume_step=current_model_specs["volume_step"],
            stops_level_points=current_model_specs["stops_level_points"],
            freeze_level_points=current_model_specs["freeze_level_points"],
            slippage_points=slippage_points,
            commission_per_lot_side=commission_per_lot_side,
            fee_per_lot_side=fee_per_lot_side,
        )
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
        )
        floating = _enrich_floating_excursions(
            result.trades, result.open_positions, ticks, model,
            commission_per_lot_side, fee_per_lot_side,
        )
        floating_by_scenario[f"{int(slippage_points)}_points_per_side"] = floating
        scenario_name = f"slippage_{int(slippage_points)}_points_per_side"
        scenario_dir = partial / scenario_name
        export_result(result, scenario_dir)

        trade_rows = list(result.trades)
        open_rows = list(result.open_positions)
        closed = result.metrics["closed_trades"]
        direction_metrics = result.metrics["by_direction"]
        exit_counts = dict(Counter(row["exit_reason"] for row in trade_rows))
        manager_counts = dict(Counter(row["manager"] for row in result.stop_events))
        manager_tickets = {
            manager: len({row["ticket"] for row in result.stop_events if row["manager"] == manager})
            for manager in ("BREAK_EVEN", "TRAILING")
        }
        signal_week_counts = Counter(_iso_week(candidate.signal_time_utc) for candidate in candidates)
        entry_week_counts = Counter(_iso_week(row["entry_time_utc"]) for row in trade_rows + open_rows)
        close_weeks = result.metrics["by_close_iso_week_utc"]
        week_keys = sorted(set(signal_week_counts) | set(entry_week_counts) | set(close_weeks))
        stop_week_counts = Counter(_iso_week(row["time_utc"]) for row in result.stop_events)
        for week in week_keys:
            week_stats = close_weeks.get(week, {})
            float_week = floating["by_close_iso_week_utc"].get(week, {})
            weekly_rows.append({
                "scenario": scenario_name,
                "iso_week_utc": week,
                "signals": signal_week_counts[week],
                "entries": entry_week_counts[week],
                "closed_trades": week_stats.get("count", 0),
                "wins": week_stats.get("wins", 0),
                "losses": week_stats.get("losses", 0),
                "win_rate_pct": week_stats.get("win_rate_pct"),
                "net_profit_usd_hypothetical": week_stats.get("net_profit", 0.0),
                "profit_factor_hypothetical": week_stats.get("profit_factor"),
                "expectancy_usd_hypothetical": week_stats.get("expectancy"),
                "average_win_usd_hypothetical": week_stats.get("average_win"),
                "average_loss_usd_hypothetical": week_stats.get("average_loss"),
                "total_net_R_hypothetical": sum(
                    float(row["net_R"] or 0.0) for row in trade_rows if _iso_week(row["exit_time_utc"]) == week
                ),
                "break_even_events": sum(1 for event in result.stop_events if event["manager"] == "BREAK_EVEN" and _iso_week(event["time_utc"]) == week),
                "trailing_events": sum(1 for event in result.stop_events if event["manager"] == "TRAILING" and _iso_week(event["time_utc"]) == week),
                "gave_back_positive_float": float_week.get("gave_back_positive_float", 0),
                "closed_red_after_positive_float": float_week.get("closed_red_after_positive_float", 0),
            })

        slippage_price = slippage_points * current_model_specs["point"]
        direct_slippage_drag = sum(
            2.0 * slippage_price * float(row["volume"]) * current_model_specs["contract_size"]
            for row in trade_rows
        )
        risk_checks = result.metrics["entry_risk_checks"]
        margin_requirements = [float(row["margin_requirement_hypothetical"]) for row in trade_rows + open_rows]
        summary = {
            "scenario": scenario_name,
            "slippage_points_per_side": slippage_points,
            "valid_signals": len(candidates),
            "buy_signals": sum(item.direction == "BUY" for item in candidates),
            "sell_signals": sum(item.direction == "SELL" for item in candidates),
            "simulated_entries": len(trade_rows) + len(open_rows),
            "closed_trades": closed["count"],
            "open_positions_at_end": len(open_rows),
            "wins": closed["wins"],
            "losses": closed["losses"],
            "win_rate_pct": closed["win_rate_pct"],
            "gross_profit_usd_hypothetical": closed["gross_profit"],
            "gross_loss_usd_hypothetical": closed["gross_loss"],
            "net_profit_usd_hypothetical": closed["net_profit"],
            "profit_factor_hypothetical": closed["profit_factor"],
            "expectancy_usd_per_closed_trade_hypothetical": closed["expectancy"],
            "average_win_usd_hypothetical": closed["average_win"],
            "average_loss_usd_hypothetical": closed["average_loss"],
            "total_net_R_hypothetical": sum(float(row["net_R"] or 0.0) for row in trade_rows),
            "average_net_R_hypothetical": closed["average_net_R"],
            "max_balance_drawdown_usd_hypothetical": result.max_balance_drawdown,
            "max_equity_drawdown_usd_hypothetical": result.max_equity_drawdown,
            "by_direction": direction_metrics,
            "exit_reason_counts": exit_counts,
            "break_even_event_count": manager_counts.get("BREAK_EVEN", 0),
            "break_even_position_count": manager_tickets["BREAK_EVEN"],
            "trailing_event_count": manager_counts.get("TRAILING", 0),
            "trailing_position_count": manager_tickets["TRAILING"],
            "closed_after_positive_floating_profit_count": floating["closed_after_positive_float_count"],
            "gave_back_positive_floating_profit_count": floating["gave_back_some_positive_float_count"],
            "positive_floating_profit_given_back_usd_hypothetical": floating["total_profit_giveback_usd_hypothetical"],
            "risk_target_overshoot_entry_count": result.metrics["risk_overshoot_entry_count"],
            "total_risk_target_overshoot_usd_hypothetical": result.metrics["risk_overshoot_total_money"],
            "max_single_risk_target_overshoot_usd_hypothetical": result.metrics["max_risk_overshoot_money"],
            "max_margin_requirement_usd_hypothetical": max(margin_requirements, default=0.0),
            "commission_usd_hypothetical": closed["commission"],
            "fee_usd_hypothetical": closed["fee"],
            "swap_usd_hypothetical": closed["swap"],
            "direct_slippage_cash_drag_usd_hypothetical": direct_slippage_drag,
            "scenario_output": scenario_name,
            "september_8_trade_rows": [
                {
                    "entry_time_utc": row["entry_time_utc"],
                    "direction": row["direction"],
                    "volume": row["volume"],
                    "initial_risk_money": row["initial_risk_money"],
                    "net_profit": row["net_profit"],
                    "exit_reason": row["exit_reason"],
                }
                for row in trade_rows
                if row["entry_time_utc"].startswith("2026-09-08T")
            ],
        }
        _write_json(scenario_dir / "floating_profit_giveback.json", floating)
        comparisons.append(summary)
        print(json.dumps({
            "status": "scenario_completed",
            "scenario": scenario_name,
            "signals": summary["valid_signals"],
            "entries": summary["simulated_entries"],
            "closed": summary["closed_trades"],
            "net_profit_usd_hypothetical": summary["net_profit_usd_hypothetical"],
        }), flush=True)
        del result

    with (partial / "scenario_comparison.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        fields = list(comparisons[0].keys())
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in comparisons:
            encoded = dict(row)
            encoded["by_direction"] = json.dumps(encoded["by_direction"], sort_keys=True)
            encoded["exit_reason_counts"] = json.dumps(encoded["exit_reason_counts"], sort_keys=True)
            encoded["september_8_trade_rows"] = json.dumps(encoded["september_8_trade_rows"], sort_keys=True)
            writer.writerow(encoded)
    _write_json(partial / "scenario_comparison.json", {"scenarios": comparisons})
    previous_replay_comparison = _previous_replay_comparison(comparisons)
    _write_json(partial / "previous_replay_comparison.json", previous_replay_comparison)
    weekly_fields = list(weekly_rows[0].keys()) if weekly_rows else ["scenario", "iso_week_utc"]
    with (partial / "weekly_results.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=weekly_fields)
        writer.writeheader()
        writer.writerows(weekly_rows)

    historical_comparison = _historical_comparison(candidates, comparisons)
    _write_json(partial / "historical_broker_comparison.json", historical_comparison)
    validation = {
        "production_strategy_indicator_config_and_protection_hashes_match_frozen_baseline": production_matches,
        "signals_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
        "historical_dataset_m15_count": data_validation["m15_count"],
        "september_m15_count": int(((bars.index >= START) & (bars.index < END)).sum()),
        "valid_signals_recomputed_once_and_reused_across_scenarios": len(signal_signature),
        "same_signal_candidates_across_scenarios": True,
        "input_bars_use_bid_source": True,
        "execution_sides": "BUY entry Ask; SELL entry Bid; BUY exit Bid; SELL exit Ask",
        "no_future_ticks": True,
        "risk_lot_pre_fill_and_post_fill_sequence": "pre-send quote -> risk-sized/step-rounded lot -> adverse fill slippage -> effective risk recorded",
        "risk_overshoot_reported": True,
        "break_even_trailing_config_unchanged": True,
        "spread_double_counted": False,
        "open_positions_forced_closed_at_boundary": False,
        "main_py_executed": False,
        "mt5_accessed": False,
        "orders_sent": False,
    }
    _write_json(partial / "validation.json", validation)

    input_paths = [
        DATA / "EURUSD_M15.csv", DATA / "EURUSD_ticks.csv",
        DATA / "market_data_manifest.json", DATA / "market_data_validation.json",
        SNAPSHOT, LEDGER, CSV_TRADES, BASELINE,
        PREVIOUS_REPLAY / "scenario_comparison.json",
        ROOT / "config.py", ROOT / "indicators.py", ROOT / "strategy.py",
        ROOT / "backtesting" / "engine.py", ROOT / "backtesting" / "signals.py",
        ROOT / "backtesting" / "hypothetical_models.py", Path(__file__).resolve(),
    ]
    input_hashes = {str(path.relative_to(ROOT)).replace("\\", "/"): _sha256(path) for path in input_paths}
    manifest = {
        "run_id": output.name,
        "run_kind": "hypothetical_monthly_execution_baseline",
        "created_at_utc": created.isoformat(),
        "symbol": "EURUSD",
        "timeframe": "M15",
        "simulation_start_utc_inclusive": START.isoformat(),
        "simulation_end_utc_exclusive": END.isoformat(),
        "warmup_start_utc": "2026-08-25T00:00:00+00:00",
        "historical_data_server": data_manifest["account_server"],
        "historical_cost_verification": "not verified; all monetary results are hypothetical scenarios",
        "input_hashes_sha256": input_hashes,
        "runner_sha256": _sha256(Path(__file__).resolve()),
        "engine_sha256": _sha256(ROOT / "backtesting" / "engine.py"),
        "model_sha256": _sha256(ROOT / "backtesting" / "hypothetical_models.py"),
        "slippage_scenarios_points_per_side": list(SLIPPAGE_SCENARIOS),
        "synthetic_initial_equity_usd": EQUITY,
        "signal_count": len(candidates),
        "scenario_count": len(comparisons),
    }
    _write_json(partial / "manifest.json", manifest)

    for relative, expected in input_hashes.items():
        if _sha256(ROOT / relative) != expected:
            raise RuntimeError(f"Input changed during replay: {relative}.")
    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise RuntimeError("Safety configuration changed during replay.")
    partial.replace(output)
    print(json.dumps({"output_directory": str(output.relative_to(ROOT)).replace("\\", "/"), "summary": comparisons, "historical_broker_reference": historical_comparison["historical_broker_reference"]}, indent=2, ensure_ascii=False, default=str))
    return output


if __name__ == "__main__":
    run()
