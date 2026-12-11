"""One bounded read-only MT5 session, launched by run_tarea54_local.ps1."""

import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

from backtesting.diagnostics.tarea50_tick_compare import (
    query_independent_utc,
    serialize_original_tick,
    validate_demo_identity,
)
from backtesting.diagnostics.mt5_existing_terminal import TerminalChanged, guarded_terminal
from backtesting.multi_symbol_readiness import SERVER, SYMBOLS

UTC = timezone.utc
MAX_ROWS_PER_WINDOW = 1024
MAX_FILE_BYTES = 512 * 1024
CAPTURE_SECONDS = 6.0
INITIALIZE_TIMEOUT_MS = 10_000
SPEC_FIELDS = (
    "name", "select", "visible", "digits", "point", "chart_mode", "trade_mode",
    "trade_calc_mode", "trade_exemode", "filling_mode", "order_mode", "spread",
    "spread_float", "trade_tick_size", "trade_tick_value", "trade_tick_value_profit",
    "trade_tick_value_loss", "trade_contract_size", "currency_base", "currency_profit",
    "currency_margin", "volume_min", "volume_max", "volume_step", "volume_limit",
    "margin_initial", "margin_maintenance", "margin_hedged", "trade_stops_level",
    "trade_freeze_level", "swap_mode", "swap_long", "swap_short", "swap_rollover3days",
    "swap_sunday", "swap_monday", "swap_tuesday", "swap_wednesday", "swap_thursday",
    "swap_friday", "swap_saturday",
)


class IdentityBlocked(RuntimeError):
    pass


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds")


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _scalar(value):
    return value if type(value) in (bool, str) or _number(value) else None


def _fields(obj, names):
    return {name: _scalar(getattr(obj, name, None)) for name in names}


def safety_ok(cfg):
    return (cfg.TRADING_MODE == "signals" and cfg.ALLOW_REAL_TRADING is False
            and cfg.ENABLE_CONSERVATIVE_RISK is False and cfg.EXPECTED_SERVER == SERVER)


def guarded_account(api, cfg):
    try:
        account = api.account_info()
        terminal = api.terminal_info()
        identity = validate_demo_identity(account, terminal, cfg, api)
        namespace_matches = (bool(cfg.ACCOUNT_STATE_NAMESPACE) and cfg.ACCOUNT_STATE_NAMESPACE
                             == cfg.account_state_namespace(SERVER, cfg.EXPECTED_ACCOUNT_LOGIN))
        authorized = (identity["authorized_demo_ready"] and namespace_matches
                      and getattr(account, "currency", None) == "USD")
    except Exception as exc:
        raise IdentityBlocked("identity_query_failed") from exc
    if not authorized:
        raise IdentityBlocked("authorized_demo_usd_identity_not_confirmed")
    return account, terminal


def _error_code(api):
    try:
        return int(api.last_error()[0])
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def observed_tick(row, independent_epoch, system_epoch):
    raw = serialize_original_tick(row)
    msc = raw["time_msc"]
    if (not isinstance(msc, int) or msc <= 0 or raw["time"] != msc // 1000
            or not _number(raw["bid"]) or not _number(raw["ask"])
            or not 0 < raw["bid"] <= raw["ask"] or raw["flags"] is None):
        raise ValueError("invalid_live_tick")
    # Competing clock interpretations tested against the observed tick arrival.
    # They are diagnostic hypotheses rather than epoch transformations.
    residual = {offset: msc / 1000 - offset * 3600 - independent_epoch for offset in (0, 2, 3)}
    plausible = [offset for offset, delta in residual.items() if -3 <= delta <= 2]
    return {
        "original": raw, "observation_utc_independent": _iso(independent_epoch),
        "observation_utc_system": _iso(system_epoch), "raw_epoch_as_utc": _iso(msc / 1000),
        "offset_candidate_hours": plausible[0] if len(plausible) == 1 else None,
        "tick_minus_observation_seconds_by_offset": residual,
        "spread_price": float(Decimal(str(raw["ask"])) - Decimal(str(raw["bid"]))),
    }


def capture_ticks(api, symbol, ntp, *, mono=time.monotonic, wall=time.time, sleep=time.sleep):
    samples = []
    deadline = mono() + CAPTURE_SECONDS
    previous = None
    while mono() < deadline and len(samples) < 3:
        row = api.symbol_info_tick(symbol)
        if row is not None:
            estimate = ntp["estimated_epoch_at_receipt"] + mono() - ntp["mono_at_receipt"]
            sample = observed_tick(row, estimate, wall())
            current = sample["original"]["time_msc"]
            if previous is not None and current < previous:
                return samples, "tick_time_reversed"
            if previous is not None and current > previous:
                samples.append(sample)
            previous = current
        if len(samples) < 3:
            sleep(0.10)
    offsets = {sample["offset_candidate_hours"] for sample in samples}
    if len(samples) < 2:
        return samples, "insufficient_advancing_quotes"
    if len(offsets) != 1 or None in offsets:
        return samples, "ambiguous_live_offset"
    return samples, "observed_consistent_offset"


def price_matches(samples, rows, point):
    unit = Decimal(str(point))
    results = []
    for sample in samples:
        live = sample["original"]
        matched = [row for row in rows if row["time_msc"] == live["time_msc"]]
        for row in matched:
            if not all(_number(row[key]) for key in ("bid", "ask")):
                continue
            bid_delta, ask_delta = ((Decimal(str(row[key])) - Decimal(str(live[key]))) / unit
                                    for key in ("bid", "ask"))
            results.append({
                "time_msc": row["time_msc"], "same_epoch_count": len(matched),
                "live_flags": live["flags"], "historical_flags": row["flags"],
                "flags_match": live["flags"] == row["flags"],
                "bid_delta_points": float(bid_delta), "ask_delta_points": float(ask_delta),
                "spread_delta_points": float(ask_delta - bid_delta),
                "midpoint_delta_points": float((ask_delta + bid_delta) / 2),
            })
    return results


def query_window(api, symbol, centers, samples, point):
    start = min(centers) - timedelta(seconds=1)
    end = max(centers) + timedelta(seconds=1)
    if end - start > timedelta(seconds=9):
        raise ValueError("historical_window_too_large")
    report = {
        "start_utc": start.isoformat(), "end_utc": end.isoformat(), "flags": "COPY_TICKS_ALL",
        "call_started_utc": datetime.now(UTC).isoformat(),
    }
    result = api.copy_ticks_range(symbol, start, end, api.COPY_TICKS_ALL)
    report["call_finished_utc"] = datetime.now(UTC).isoformat()
    if result is None:
        return dict(report, status="api_error", error_code=_error_code(api))
    if len(result) > MAX_ROWS_PER_WINDOW:
        return dict(report, status="row_cap_exceeded", returned_count=len(result))
    rows = [serialize_original_tick(row) for row in result]
    start_ms, end_ms = round(start.timestamp() * 1000), round(end.timestamp() * 1000)
    return dict(report, status="returned" if rows else "empty", returned_count=len(rows),
                error_code=None if rows else _error_code(api),
                empty_error_code_may_be_stale=not rows, rows=rows,
                outside_requested_epoch_bounds=sum(
                    row["time_msc"] is not None and not start_ms <= row["time_msc"] <= end_ms for row in rows
                ),
                matches=price_matches(samples, rows, point))


def minimum_lot_probe(api, symbol, info, sample, account):
    # Absolute executable-side stop distances. Prices always round away from
    # the market on the symbol's tick grid, independent of point and digits.
    bid, ask = (Decimal(str(sample["original"][key])) for key in ("bid", "ask"))
    tick = Decimal(str(info.trade_tick_size))
    volume = float(info.volume_min)
    broker_min = Decimal(str(info.point)) * max(info.trade_stops_level, getattr(info, "trade_freeze_level", 0))
    results = []
    for side, action, entry, trigger, sign in (
        ("BUY", api.ORDER_TYPE_BUY, ask, bid, -1),
        ("SELL", api.ORDER_TYPE_SELL, bid, ask, 1),
    ):
        margin = api.order_calc_margin(action, symbol, volume, float(entry))
        margin_ok = _number(margin) and margin >= 0
        margin_error = None if margin_ok else _error_code(api)
        for distance_ticks in (10, 100):
            target = trigger + sign * max(tick * distance_ticks, broker_min)
            rounding = ROUND_CEILING if sign > 0 else ROUND_FLOOR
            stop = (target / tick).to_integral_value(rounding=rounding) * tick
            if not 0 < stop:
                continue
            pnl = api.order_calc_profit(action, symbol, volume, float(entry), float(stop))
            profit_ok = _number(pnl) and pnl < 0
            results.append({
                "direction": side, "volume_min": volume, "distance_ticks_scenario": distance_ticks,
                "entry": float(entry), "hypothetical_stop": float(stop),
                "margin_usd": margin if margin_ok else None, "margin_error": margin_error,
                "price_loss_usd": -pnl if profit_ok else None,
                "profit_error": None if profit_ok else _error_code(api),
                "within_observed_free_margin": margin <= account.margin_free if margin_ok else None,
                "within_gross_risk_budget": -pnl <= account.equity * 0.0025 if profit_ok else None,
            })
    return results


def _account_snapshot(account):
    return _fields(account, ("balance", "equity", "margin", "margin_free", "currency",
                             "leverage", "margin_mode", "trade_allowed", "trade_expert"))


def collect_symbol(api, cfg, symbol, ntp, report, stage):
    account, _ = guarded_account(api, cfg)
    report["account_at_symbol_start"] = _account_snapshot(account)
    info = api.symbol_info(symbol)
    if info is None or getattr(info, "name", None) != symbol:
        report.update(status="symbol_unavailable", error_code=_error_code(api))
        return
    spec = report["specification"] = _fields(info, SPEC_FIELDS)
    report["specification_observed_utc"] = datetime.now(UTC).isoformat()
    if (any(not _number(spec[key]) or spec[key] <= 0
            for key in ("point", "trade_tick_size", "volume_min"))
            or type(spec["trade_stops_level"]) is not int or spec["trade_stops_level"] < 0):
        report["status"] = "invalid_symbol_specification"
        return
    stage(symbol, "live_ticks")
    samples, capture_status = capture_ticks(api, symbol, ntp)
    report.update(live_samples=samples, live_status=capture_status)
    if capture_status != "observed_consistent_offset":
        report["status"] = "live_evidence_incomplete"
        return
    account, _ = guarded_account(api, cfg)
    if (_number(account.equity) and _number(account.margin_free)
            and account.equity > 0 and account.margin_free >= 0):
        stage(symbol, "minimum_lot_calculation")
        report["account_at_valuation"] = _account_snapshot(account)
        try:
            report["minimum_lot_price_and_margin_only"] = minimum_lot_probe(api, symbol, info, samples[-1], account)
        except Exception as exc:
            report["valuation_error_type"] = type(exc).__name__
    offset = samples[0]["offset_candidate_hours"]
    raw_times = [datetime.fromtimestamp(s["original"]["time_msc"] / 1000, UTC) for s in samples]
    windows = [("calibrated_candidate", [dt - timedelta(hours=offset) for dt in raw_times])]
    if offset:
        windows.append(("raw_epoch_as_utc", raw_times))
    report["historical_windows"] = {}
    # Let the upper bound pass in the observed clock before requesting history.
    time.sleep(1.1)
    for key, centers in windows:
        guarded_account(api, cfg)
        stage(symbol, key)
        try:
            report["historical_windows"][key] = query_window(api, symbol, centers, samples, info.point)
        except Exception as exc:
            report["historical_windows"][key] = {
                "status": "query_failed", "error_type": type(exc).__name__, "error_code": _error_code(api),
            }
    guarded_account(api, cfg)
    matches = [m for window in report["historical_windows"].values() for m in window.get("matches", [])
               if m["flags_match"] and m["same_epoch_count"] == 1]
    report["matched_spread_discrepancy"] = any(abs(m["spread_delta_points"]) > 1e-6 for m in matches)
    report["matched_price_discrepancy"] = any(
        max(abs(m["bid_delta_points"]), abs(m["ask_delta_points"])) > 1e-6 for m in matches
    )
    report["matched_live_epoch_count"] = len({m["time_msc"] for m in matches})
    report["status"] = "evidence_captured" if matches else "historical_correspondence_unresolved"


def collect_batch(api, cfg, output, *, ntp_query=query_independent_utc):
    def write(name, data):
        payload = json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False).encode()
        if len(payload) > MAX_FILE_BYTES:
            raise ValueError("report_file_cap_exceeded")
        with (output / name).open("xb") as stream:
            stream.write(payload)

    def stage(symbol, operation):
        with (output / "stages.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(utc=datetime.now(UTC).isoformat(),
                                         symbol=symbol, operation=operation)) + "\n")

    summary = {
        "status": "blocked", "server": SERVER, "symbols": dict.fromkeys(SYMBOLS, "not_attempted"),
        "api_version": _scalar(getattr(api, "__version__", None)),
        "python_version": sys.version.split()[0], "orders_sent": False, "gross_probe_risk_pct": 0.25,
    }
    try:
        stage(None, "authorized_account")
        account, terminal = guarded_account(api, cfg)
        summary["authorized_demo_usd"] = True
        summary["terminal_build"] = _scalar(getattr(terminal, "build", None))
        summary["account_at_start"] = _account_snapshot(account)
        positions, orders = api.positions_get(), api.orders_get()
        summary["positions"] = None if positions is None else len(positions)
        summary["pending_orders"] = None if orders is None else len(orders)
        stage(None, "independent_utc")
        ntp = ntp_query()
        if (not 0 <= ntp["round_trip_seconds"] <= 2
                or abs(ntp["system_minus_independent_seconds"]) > 5):
            raise ValueError("independent_utc_reference_outside_tolerance")
        summary["utc_reference"] = {key: ntp[key] for key in (
            "source", "system_minus_independent_seconds", "round_trip_seconds",
            "estimated_utc_at_receipt",
        )}
        for symbol in SYMBOLS:
            stage(symbol, "start")
            report = {"symbol": symbol, "server": SERVER}
            try:
                collect_symbol(api, cfg, symbol, ntp, report, stage)
            except IdentityBlocked:
                # Discard symbol evidence collected across an unverified transition.
                summary["symbols"][symbol] = "identity_lost"
                raise
            except Exception as exc:
                report.update(status="symbol_error", error_type=type(exc).__name__)
            guarded_account(api, cfg)
            write(f"{symbol}.json", report)
            summary["symbols"][symbol] = report["status"]
            stage(symbol, "saved")
        summary["status"] = "finished_with_per_symbol_results"
    except Exception as exc:
        summary["failure_type"] = type(exc).__name__
        if isinstance(exc, IdentityBlocked):
            summary["failure_reason"] = str(exc)
    write("summary.json", summary)
    return 0 if summary["status"] == "finished_with_per_symbol_results" else 2


def _connection_stage(output, stage, **details):
    with (output / "initialize.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"stage": stage, "utc": datetime.now(UTC).isoformat(), **details}) + "\n")


def _connection_failure(output, status, **details):
    _connection_stage(output, status, **details)
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump({"status": status, "symbols": dict.fromkeys(SYMBOLS, "not_attempted"), **details}, stream)
    return 2


def run_session(api, cfg, output, terminal_path, require_running, *, ntp_query=query_independent_utc, collector=None):
    """Attempt IPC once, then let the existing account gate control symbol reads."""
    if not safety_ok(cfg):
        return _connection_failure(output, "unsafe_configuration")
    try:
        require_running()
    except TerminalChanged:
        return _connection_failure(output, "original_terminal_disappeared", phase="before_initialize")
    _connection_stage(output, "initialize_started", timeout_ms=INITIALIZE_TIMEOUT_MS)
    started = time.monotonic()
    try:
        connected = api.initialize(path=str(terminal_path), timeout=INITIALIZE_TIMEOUT_MS)
    except Exception as exc:
        return _connection_failure(output, "initialize_failed", error_type=type(exc).__name__,
                                   elapsed_ms=round((time.monotonic() - started) * 1000))
    elapsed_ms = round((time.monotonic() - started) * 1000)
    if not connected:
        code = _error_code(api)
        return _connection_failure(output, "initialize_failed", error_code=code,
                                   failure_category="ipc_timeout" if code == -10005 else "initialize_error",
                                   elapsed_ms=elapsed_ms)
    try:
        _connection_stage(output, "initialize_finished", elapsed_ms=elapsed_ms)
        try:
            require_running()
        except TerminalChanged:
            return _connection_failure(output, "original_terminal_disappeared", phase="after_initialize")
        return (collector or collect_batch)(api, cfg, output, ntp_query=ntp_query)
    finally:
        try:
            _connection_stage(output, "shutdown_started")
        finally:
            try:
                api.shutdown()
            except Exception as exc:
                _connection_stage(output, "shutdown_failed", error_type=type(exc).__name__)
                raise
            _connection_stage(output, "shutdown_finished")


def main():
    output = Path(os.environ["TAREA54_OUTPUT"])
    _connection_stage(output, "python_started", python_version=sys.version.split()[0],
                      executable=sys.executable, pid=os.getpid())
    import config

    if (sys.version_info[:2] != (3, 10) or not safety_ok(config)
            or (sys.argv[1:] == ["--task66-preflight"] and config.ENABLE_DEMO_TIME_LIMIT is not False)):
        return _connection_failure(output, "python_version_or_configuration_blocked")
    terminal_path = Path(os.environ["TAREA54_EXISTING_TERMINAL"])
    terminal_pid = int(os.environ["TAREA54_EXISTING_TERMINAL_PID"])
    terminal_started = int(os.environ["TAREA54_EXISTING_TERMINAL_START"])
    _connection_stage(output, "terminal_guard_started", terminal_path=str(terminal_path), terminal_pid=terminal_pid)
    try:
        with guarded_terminal(terminal_pid, str(terminal_path), terminal_started) as require_running:
            _connection_stage(output, "terminal_guard_finished")
            try:
                import MetaTrader5 as mt5
            except (ImportError, OSError) as exc:
                return _connection_failure(output, "mt5_import_failed", error_type=type(exc).__name__)
            _connection_stage(output, "mt5_import_finished", api_version=_scalar(getattr(mt5, "__version__", None)))
            collector = None
            if len(sys.argv) == 3 and sys.argv[1] == "--task61-watch":
                from functools import partial
                from backtesting.diagnostics.tarea61_shadow_watch import MAX_WATCH_MINUTES, collect_watch

                if not sys.argv[2].isascii() or not sys.argv[2].isdigit() or len(sys.argv[2]) > 3:
                    return _connection_failure(output, "invalid_watch_duration")
                minutes = int(sys.argv[2])
                if not 1 <= minutes <= MAX_WATCH_MINUTES:
                    return _connection_failure(output, "invalid_watch_duration")
                collector = partial(collect_watch, minutes=minutes, require_running=require_running)
            elif sys.argv[1:] == ["--task63-economics"]:
                from backtesting.diagnostics.tarea63_economics_readonly import collect_economics

                collector = collect_economics
            elif sys.argv[1:] == ["--task66-preflight"]:
                from backtesting.diagnostics.tarea63_economics_readonly import collect_gbpusd_preflight

                collector = collect_gbpusd_preflight
            elif sys.argv[1:] == ["--task60-shadow"]:
                from backtesting.diagnostics.tarea60_shadow_readonly import collect_shadow

                collector = collect_shadow
            elif sys.argv[1:] == ["--task58-missing-only"]:
                from backtesting.diagnostics.tarea58_missing_readonly import collect_missing

                collector = collect_missing
            elif sys.argv[1:]:
                return _connection_failure(output, "unknown_diagnostic_option")
            return run_session(mt5, config, output, terminal_path, require_running, collector=collector)
    except (TerminalChanged, OSError) as exc:
        if not (output / "summary.json").exists():
            return _connection_failure(output, "terminal_guard_or_runtime_failed",
                                       error_type=type(exc).__name__, windows_error=getattr(exc, "winerror", None))
        raise


if __name__ == "__main__":
    raise SystemExit(main())
