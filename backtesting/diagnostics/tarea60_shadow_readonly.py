"""Isolated, read-only GBPUSD and USDJPY M15 shadow evaluation."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime

from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.diagnostics.tarea58_missing_readonly import (
    _reference_epoch, capture_missing_quotes, closed_m15_window, latest_m15_cutoff, value_current_signal,
)
from backtesting.engine import BacktestError
from backtesting.multi_symbol_readiness import _verified, load_registry
from conservative_risk import estimate_costs_per_lot, swap_reserve_details
from indicators import add_indicators
from strategy import generate_signal


SYMBOLS = ("GBPUSD", "USDJPY")
MAX_ACCOUNT_READ_SECONDS = 5
FEE_FIELDS = ("commission_entry_per_lot", "commission_exit_per_lot",
              "fee_entry_per_lot", "fee_exit_per_lot")


def review_costs(live, direction, now):
    """Collect independent missing, expired and invalid inputs in one pass."""
    blockers, usable = [], {}
    for key in ("execution_costs", "slippage", "swap", "cash_valuation", "bid_ask"):
        entry = live.get(key)
        try:
            _verified(entry, key, now=now)
        except ValueError as exc:
            kind = "missing_provenance" if "missing verified provenance" in str(exc) else "invalid_or_expired"
            blockers.append(f"{key}:{kind}")
        else:
            usable[key] = entry

    costs = {"currency": "USD"}
    fees = usable.get("execution_costs", {})
    for key in FEE_FIELDS:
        amount = fees.get(key)
        if not probe._number(amount) or amount < 0:
            blockers.append(f"execution_costs:{key}_missing_or_invalid")
        else:
            costs[key] = amount
    if fees:
        if fees.get("currency") != "USD":
            blockers.append("execution_costs:account_currency_mismatch")
        costs.update(execution_cost_source=fees["source"], execution_cost_as_of_utc=fees["as_of_utc"])

    slippage = usable.get("slippage", {})
    buffers = tuple(slippage.get(key) for key in ("entry_points", "stop_points"))
    if any(not probe._number(value) or value < 0 for value in buffers):
        blockers.append("slippage:entry_or_stop_buffer_missing_or_invalid")
        buffers = None

    reserve = usable.get("swap")
    swap_details = None
    if reserve:
        costs.update({key: value for key, value in reserve.items() if key.startswith("swap_")})
        costs.update(swap_reserve_source=reserve["source"], swap_reserve_as_of_utc=reserve["as_of_utc"])
        try:
            swap_details = swap_reserve_details(costs, "USD", direction)
        except ValueError as exc:
            blockers.append(f"swap:{exc}")
    else:
        blockers.append("swap:directional_reserve_and_calendar_unavailable")
    if usable.get("cash_valuation", {}).get("method") != "mt5_account_currency":
        blockers.append("cash_valuation:account_currency_method_unverified")
    if usable.get("bid_ask", {}).get("spread_model") != "embedded_in_executable_bid_ask":
        blockers.append("bid_ask:executable_spread_model_unverified")

    per_lot = None
    if not blockers:
        try:
            per_lot = estimate_costs_per_lot(costs, "USD", direction)
        except ValueError as exc:
            blockers.append(f"costs:{exc}")
    return {"blockers": blockers, "verified_buffers_points": buffers, "verified_swap": swap_details,
            "verified_execution_costs_per_lot": {key: costs.get(key) for key in FEE_FIELDS},
            "combined_verified_costs_per_lot_usd": per_lot}


def timed_account(api, cfg, ntp):
    started = time.monotonic()
    account, _ = probe.guarded_account(api, cfg)
    elapsed = time.monotonic() - started
    if elapsed > MAX_ACCOUNT_READ_SECONDS:
        raise ValueError("account_read_too_old")
    if not (probe._number(account.equity) and account.equity > 0
            and probe._number(account.margin_free) and account.margin_free >= 0):
        raise ValueError("account_equity_or_margin_unavailable")
    return account, _reference_epoch(ntp, time.monotonic)


def evaluate_economics(api, cfg, symbol, spec, sample, clock, signal, live, ntp, *, observation_deadline=None):
    now = _reference_epoch(ntp, time.monotonic)
    report = {"blockers": [], "price_model": "executable_bid_ask_no_extra_spread", "authorizes_order": False}
    blockers = report["blockers"]
    if observation_deadline is not None and now > observation_deadline:
        blockers.append("valuation:observation_window_elapsed_before_valuation")
        return report
    cost = review_costs(live, signal["signal"], datetime.fromtimestamp(now, probe.UTC))
    report["evidence"] = cost
    blockers.extend(cost["blockers"])
    try:
        if observation_deadline is not None and _reference_epoch(ntp, time.monotonic) > observation_deadline:
            raise ValueError("observation_window_elapsed_before_valuation")
        account, checked_at = timed_account(api, cfg, ntp)
        tick = api.symbol_info_tick(symbol)
        if tick is None:
            raise ValueError("valuation_quote_not_available")
        recent = probe.observed_tick(tick, _reference_epoch(ntp, time.monotonic), time.time())
        if observation_deadline is not None and _reference_epoch(ntp, time.monotonic) > observation_deadline:
            raise ValueError("observation_window_elapsed_before_valuation")
        if (recent["offset_candidate_hours"] != sample["offset_candidate_hours"]
                or recent["original"]["time_msc"] < sample["original"]["time_msc"]):
            raise ValueError("valuation_quote_stale_or_clock_unresolved")
        if latest_m15_cutoff(recent).isoformat() != clock["latest_closed_utc"]:
            raise ValueError("m15_boundary_changed_before_valuation")

        buffers = cost["verified_buffers_points"]
        label = "verified_adverse" if buffers else "illustrative_5_plus_5_points"
        entry_points, stop_points = buffers or (5, 5)
        report.update(account_observed_utc=probe._iso(checked_at), quote=recent,
                      account_currency="USD", profit_currency=spec.get("currency_profit"),
                      buffer_points={"entry": entry_points, "stop": stop_points})
        values = value_current_signal(api, symbol, spec, recent, account, signal,
                                      entry_points=entry_points, stop_points=stop_points, adverse_key=label)
        del values["all_in_status"]
        report["minimum_lot"] = values
        finished_at = _reference_epoch(ntp, time.monotonic)
        if observation_deadline is not None and finished_at > observation_deadline:
            blockers.append("observation_window_elapsed_during_valuation")
        if finished_at - checked_at > MAX_ACCOUNT_READ_SECONDS:
            blockers.append("account_snapshot_expired_during_valuation")
        tick_utc = recent["original"]["time_msc"] / 1000 - recent["offset_candidate_hours"] * 3600
        if finished_at - tick_utc > 3:
            blockers.append("quote_expired_during_valuation")
    except (ValueError, KeyError, BacktestError) as exc:
        blockers.append(f"valuation:{exc}")
        return report

    cases = values["cases"]
    if any(case["loss_usd"] is None for case in cases.values()):
        blockers.append("account_currency_profit_unavailable")
    if any(case["margin_usd"] is None for case in cases.values()):
        blockers.append("margin_calculation_unavailable")
    if any(case["margin_over_free"] for case in cases.values()):
        blockers.append("minimum_lot_margin_above_free_margin" if buffers
                        else "minimum_lot_margin_above_free_margin_in_scenario")
    if any(case["gross_over_budget"] for case in cases.values()):
        blockers.append("minimum_lot_price_risk_over_budget" if buffers
                        else "minimum_lot_price_risk_over_budget_in_scenario")
    per_lot = cost["combined_verified_costs_per_lot_usd"]
    if per_lot is not None and cases[label]["loss_usd"] is not None:
        complete = cases[label]["loss_usd"] + per_lot * values["volume_min"]
        report["minimum_lot_adverse_with_verified_costs_usd"] = complete
        if complete > values["budget_reference_usd"]:
            blockers.append("minimum_lot_adverse_risk_with_costs_over_budget")
    return report


def evaluate_symbol(api, cfg, symbol, ntp, live, db, *, expected_bar=None, observation_deadline=None):
    if symbol not in SYMBOLS:
        raise ValueError("symbol_outside_shadow_scope")

    def unavailable(reason, **details):
        now = datetime.fromtimestamp(_reference_epoch(ntp, time.monotonic), probe.UTC)
        return {"symbol": symbol, "status": reason, **details,
                "economic_evidence_without_signal": {
                    direction: review_costs(live, direction, now) for direction in ("BUY", "SELL")
                }}

    info = api.symbol_info(symbol)
    if info is None or getattr(info, "name", None) != symbol or not getattr(info, "select", False):
        return unavailable("symbol_unavailable_or_not_selected")
    quote = capture_missing_quotes(api, symbol, ntp)
    if quote["status"] != "advancing_and_offset_observed":
        return unavailable(quote["status"], quote_diagnostic=quote)

    sample = quote["samples"][-1]
    rates = api.copy_rates_from_pos(symbol, api.TIMEFRAME_M15, 0, cfg.CANDLES)
    if rates is None:
        return unavailable("m15_read_failed", code=probe._error_code(api))
    try:
        bars, clock = closed_m15_window(rates, sample)
    except (BacktestError, ValueError) as exc:
        return unavailable("m15_input_unverified", reason=str(exc))
    bar = clock["latest_closed_utc"]
    if expected_bar is not None and bar != expected_bar:
        return unavailable("unexpected_closed_bar", bar=clock, expected_bar_open_utc=expected_bar)
    if observation_deadline is not None and _reference_epoch(ntp, time.monotonic) > observation_deadline:
        return unavailable("observation_window_elapsed", bar=clock)
    key = (cfg.ACCOUNT_STATE_NAMESPACE, symbol)
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT bar FROM latest WHERE scope=? AND symbol=?", key).fetchone()
        if previous is not None and bar <= previous[0]:
            return {"symbol": symbol, "bar": clock, "status": "already_processed" if bar == previous[0]
                    else "bar_precedes_last_processed", "last_processed_utc": previous[0]}
        probe.guarded_account(api, cfg)
        if observation_deadline is not None and _reference_epoch(ntp, time.monotonic) > observation_deadline:
            return unavailable("observation_window_elapsed", bar=clock)

        filters = {}
        signal = generate_signal(add_indicators(bars), symbol, diagnostic=filters)
        report = {"symbol": symbol, "bar": clock, "filters": filters, "status": "no_signal",
                  "observation_quote": sample, "authorizes_order": False}
        if signal is None:
            report.update(unavailable("no_signal"))
        else:
            report.update(status="candidate_shadow_only",
                          candidate={key: signal[key] for key in ("signal", "entry", "sl", "tp")})
            report["economics"] = evaluate_economics(
                api, cfg, symbol, probe._fields(info, probe.SPEC_FIELDS), sample, clock, signal, live, ntp,
                observation_deadline=observation_deadline,
            )
        probe.guarded_account(api, cfg)
        encoded = json.dumps(report, allow_nan=False, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > probe.MAX_FILE_BYTES:
            raise ValueError("shadow_report_exceeds_file_limit")
        db.execute("INSERT OR REPLACE INTO latest VALUES (?, ?, ?, ?)", (*key, bar, encoded))
        return report


def read_reference(ntp_query):
    ntp = ntp_query()
    latency, clock_delta = ntp["round_trip_seconds"], ntp["system_minus_independent_seconds"]
    if (not probe._number(latency) or not 0 <= latency <= 2
            or not probe._number(clock_delta) or abs(clock_delta) > 5
            or not probe._number(ntp["estimated_epoch_at_receipt"]) or not probe._number(ntp["mono_at_receipt"])):
        raise ValueError("independent_utc_reference_outside_tolerance")
    return ntp


def open_shadow_store(folder):
    db = sqlite3.connect(folder / "shadow_m15.sqlite3", timeout=3)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS latest (scope TEXT, symbol TEXT, bar TEXT, report TEXT, "
                   "PRIMARY KEY (scope, symbol))")
    except sqlite3.Error:
        db.close()
        raise
    return db


def collect_shadow(api, cfg, output, *, ntp_query):
    summary = {"task": 60, "status": "blocked", "symbols": dict.fromkeys(SYMBOLS, "not_attempted"),
               "orders_sent": False, "telegram_sent": False, "authorizes_order": False,
               "production_entry_state": "not_accessed"}
    try:
        if not probe.safety_ok(cfg):
            raise ValueError("unsafe_configuration")
        probe.guarded_account(api, cfg)
        ntp = read_reference(ntp_query)
        account, observed_at = timed_account(api, cfg, ntp)
        summary["account"] = probe._account_snapshot(account)
        summary["account_observed_utc"] = probe._iso(observed_at)
        registry = load_registry()
        with closing(open_shadow_store(output.parent)) as db:
            for symbol in SYMBOLS:
                probe.guarded_account(api, cfg)
                probe._connection_stage(output, "task60_symbol_started", symbol=symbol)
                try:
                    result = evaluate_symbol(api, cfg, symbol, ntp, registry[symbol]["live"], db)
                except probe.IdentityBlocked:
                    raise
                except (ValueError, BacktestError, sqlite3.Error) as exc:
                    result = {"symbol": symbol, "status": "shadow_symbol_blocked", "reason": str(exc)}
                probe.guarded_account(api, cfg)
                with (output / f"{symbol}.json").open("x", encoding="utf-8") as stream:
                    json.dump(result, stream, allow_nan=False, ensure_ascii=False, indent=2)
                summary["symbols"][symbol] = result["status"]
                probe._connection_stage(output, "task60_symbol_finished", symbol=symbol, status=result["status"])
        summary["status"] = "finished"
    except (probe.IdentityBlocked, ValueError, sqlite3.Error) as exc:
        summary["reason"] = str(exc)
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, allow_nan=False, ensure_ascii=False, indent=2)
    return 0 if summary["status"] == "finished" else 2
